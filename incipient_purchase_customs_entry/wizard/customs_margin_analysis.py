from collections import defaultdict

from dateutil.relativedelta import relativedelta

from odoo import Command, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_date

GROUP_BY = [
    ('product', 'Product'),
    ('vendor', 'Vendor'),
    ('country', 'Country of Origin'),
    ('hts', 'HTS Code'),
    ('month', 'Month'),
    ('quarter', 'Quarter'),
]


class CustomsMarginAnalysis(models.TransientModel):
    _name = 'incipient.customs.margin.analysis'
    _description = 'Duty & Margin Impact Analysis'

    date_from = fields.Date(required=True, default=lambda self: fields.Date.context_today(self) - relativedelta(months=6))
    date_to = fields.Date(required=True, default=fields.Date.context_today)
    group_by = fields.Selection(GROUP_BY, required=True, default='product')
    product_ids = fields.Many2many('product.product', 'incipient_customs_margin_product_rel', 'wizard_id', 'product_id',
                                   string='Products')
    vendor_ids = fields.Many2many('res.partner', 'incipient_customs_margin_vendor_rel', 'wizard_id', 'partner_id',
                                  string='Vendors')
    country_ids = fields.Many2many('res.country', 'incipient_customs_margin_country_rel', 'wizard_id', 'country_id',
                                   string='Origins')
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related='company_id.currency_id')
    line_ids = fields.One2many('incipient.customs.margin.analysis.line', 'wizard_id')

    @api.constrains('date_from', 'date_to')
    def _check_dates(self):
        for wizard in self:
            if wizard.date_from > wizard.date_to:
                raise UserError(self.env._("The start date must be before the end date."))

    def _get_entry_lines(self):
        domain = [
            ('state', '=', 'confirmed'),
            ('entry_date', '>=', self.date_from),
            ('entry_date', '<=', self.date_to),
            ('company_id', '=', self.company_id.id),
        ]
        if self.product_ids:
            domain.append(('product_id', 'in', self.product_ids.ids))
        if self.vendor_ids:
            domain.append(('vendor_id', 'in', self.vendor_ids.ids))
        if self.country_ids:
            domain.append(('country_id', 'in', self.country_ids.ids))
        return self.env['incipient.customs.entry.line'].search(domain)

    def _get_sale_prices(self, products):
        """Average invoiced unit price (company currency, product UoM) of each product on posted customer
        invoices and credit notes of the period; the product's sales price when it was not invoiced."""
        prices = {}
        if not products:
            return prices
        aml = self.env['account.move.line'].sudo()
        invoice_lines = aml.search([
            ('product_id', 'in', products.ids),
            ('company_id', '=', self.company_id.id),
            ('parent_state', '=', 'posted'),
            ('display_type', '=', 'product'),
            ('move_id.move_type', 'in', ('out_invoice', 'out_refund')),
            ('date', '>=', self.date_from),
            ('date', '<=', self.date_to),
        ])
        revenue = defaultdict(float)
        quantity = defaultdict(float)
        for line in invoice_lines:
            sign = -1 if line.move_id.move_type == 'out_refund' else 1
            qty = line.product_uom_id._compute_quantity(line.quantity, line.product_id.uom_id) \
                if line.product_uom_id else line.quantity
            revenue[line.product_id] += -line.balance
            quantity[line.product_id] += sign * qty
        for product in products:
            if quantity[product] > 0:
                prices[product] = (revenue[product] / quantity[product], 'invoice')
            else:
                price = product.currency_id._convert(
                    product.lst_price, self.company_id.currency_id, self.company_id, self.date_to) \
                    if product.currency_id else product.lst_price
                prices[product] = (price, 'list')
        return prices

    def _group_key(self, line):
        if self.group_by == 'product':
            return line.product_id, line.product_id.display_name
        if self.group_by == 'vendor':
            return line.vendor_id, line.vendor_id.display_name or self.env._('No vendor')
        if self.group_by == 'country':
            return line.country_id, line.country_id.name or self.env._('No origin')
        if self.group_by == 'hts':
            return line.hts_code, line.hts_code or self.env._('No HTS code')
        date = line.entry_date
        if self.group_by == 'month':
            start = date.replace(day=1)
            return start, format_date(self.env, start, date_format='MMMM yyyy')
        quarter = (date.month - 1) // 3
        start = date.replace(month=quarter * 3 + 1, day=1)
        return start, f'Q{quarter + 1} {start.year}'

    def action_compute(self):
        self.ensure_one()
        lines = self._get_entry_lines()
        if not lines:
            raise UserError(self.env._("No confirmed customs entry line matches the selected period and filters."))
        prices = self._get_sale_prices(lines.product_id)
        groups = {}
        for line in lines:
            key, label = self._group_key(line)
            data = groups.setdefault(key, {
                'label': label, 'quantity': 0.0, 'entered': 0.0, 'duty': 0.0, 'fees': 0.0, 'revenue': 0.0,
                'products': set(), 'list_price_used': False, 'sort': line.entry_date if self.group_by in
                ('month', 'quarter') else label,
            })
            price, source = prices[line.product_id]
            data['quantity'] += line.quantity
            data['entered'] += line.entered_value_company
            data['duty'] += line.duty_total_company
            data['fees'] += line.fee_total_company
            data['revenue'] += price * line.quantity
            data['products'].add(line.product_id.id)
            data['list_price_used'] = data['list_price_used'] or source == 'list'
        commands = [Command.clear()]
        for key, data in sorted(groups.items(), key=lambda item: str(item[1]['sort'])):
            commands.append(Command.create({
                'name': data['label'],
                'product_id': key.id if self.group_by == 'product' else False,
                'vendor_id': key.id if self.group_by == 'vendor' else False,
                'country_id': key.id if self.group_by == 'country' else False,
                'quantity': data['quantity'],
                'entered_value': data['entered'],
                'duty_amount': data['duty'],
                'fee_amount': data['fees'],
                'revenue': data['revenue'],
                'product_count': len(data['products']),
                'price_source': 'list' if data['list_price_used'] else 'invoice',
            }))
        self.line_ids = commands
        return {
            'name': self.env._('Duty & Margin Impact by %(group)s (%(start)s - %(end)s)',
                               group=dict(GROUP_BY)[self.group_by], start=self.date_from, end=self.date_to),
            'type': 'ir.actions.act_window',
            'res_model': 'incipient.customs.margin.analysis.line',
            'view_mode': 'list,graph',
            'views': [(self.env.ref('incipient_purchase_customs_entry.view_customs_margin_analysis_line_list').id,
                       'list'),
                      (self.env.ref('incipient_purchase_customs_entry.view_customs_margin_analysis_line_graph').id,
                       'graph')],
            'domain': [('wizard_id', '=', self.id)],
            'context': {'create': False, 'delete': False,
                        'hide_product': self.group_by != 'product'},
            'target': 'current',
        }


class CustomsMarginAnalysisLine(models.TransientModel):
    _name = 'incipient.customs.margin.analysis.line'
    _description = 'Duty & Margin Impact Analysis Line'
    _order = 'id'

    wizard_id = fields.Many2one('incipient.customs.margin.analysis', required=True, ondelete='cascade')
    currency_id = fields.Many2one(related='wizard_id.currency_id')
    name = fields.Char(string='Group', required=True)
    product_id = fields.Many2one('product.product')
    vendor_id = fields.Many2one('res.partner')
    country_id = fields.Many2one('res.country')
    product_count = fields.Integer(string='Products')
    quantity = fields.Float(digits='Product Unit')
    entered_value = fields.Monetary(string='Entered Value', help="Customs entered value (product cost).")
    duty_amount = fields.Monetary(string='Duty')
    fee_amount = fields.Monetary(string='Fees')
    landed_amount = fields.Monetary(string='Duty + Fees', compute='_compute_ratios', store=True)
    duty_per_unit = fields.Monetary(string='Duty / Unit', compute='_compute_ratios', store=True,
                                    aggregator=False)
    duty_percent = fields.Float(string='Duty % of Cost', compute='_compute_ratios', store=True, aggregator=False,
                                digits=(16, 2), help="(Duty + fees) / entered value.")
    revenue = fields.Monetary(string='Sales Value',
                              help="Quantity x average invoiced price in the period (sales price when not invoiced).")
    margin_before = fields.Float(string='Margin % before Duty', compute='_compute_ratios', store=True,
                                 aggregator=False, digits=(16, 2))
    margin_after = fields.Float(string='Margin % after Duty', compute='_compute_ratios', store=True,
                                aggregator=False, digits=(16, 2))
    margin_impact = fields.Float(string='Margin Impact (pts)', compute='_compute_ratios', store=True,
                                 aggregator=False, digits=(16, 2),
                                 help="Margin percentage points lost to duty and fees.")
    margin_impact_amount = fields.Monetary(string='Margin Impact', compute='_compute_ratios', store=True)
    price_source = fields.Selection([('invoice', 'Invoiced price'), ('list', 'Sales price (not invoiced)')],
                                    string='Price Basis')

    @api.depends('quantity', 'entered_value', 'duty_amount', 'fee_amount', 'revenue')
    def _compute_ratios(self):
        for line in self:
            landed = line.duty_amount + line.fee_amount
            line.landed_amount = landed
            line.margin_impact_amount = -landed
            line.duty_per_unit = landed / line.quantity if line.quantity else 0.0
            line.duty_percent = 100.0 * landed / line.entered_value if line.entered_value else 0.0
            if line.revenue:
                line.margin_before = 100.0 * (line.revenue - line.entered_value) / line.revenue
                line.margin_after = 100.0 * (line.revenue - line.entered_value - landed) / line.revenue
            else:
                line.margin_before = line.margin_after = 0.0
            line.margin_impact = line.margin_after - line.margin_before
