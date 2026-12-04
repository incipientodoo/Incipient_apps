from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import format_amount

from .product_template import check_hts_format


class CustomsEntryLine(models.Model):
    _name = 'incipient.customs.entry.line'
    _description = 'US Customs Entry Line'
    _order = 'entry_id, sequence, id'
    _check_company_auto = True

    entry_id = fields.Many2one('incipient.customs.entry', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    line_number = fields.Char(string='Line No.', help="Line number on the entry summary (CBP Form 7501).")
    company_id = fields.Many2one(related='entry_id.company_id', store=True, index=True)
    currency_id = fields.Many2one(related='entry_id.currency_id', store=True)
    company_currency_id = fields.Many2one(related='entry_id.company_currency_id')
    entry_date = fields.Date(related='entry_id.entry_date', store=True)
    state = fields.Selection(related='entry_id.state', store=True, string='Entry Status')
    product_id = fields.Many2one(
        'product.product', required=True, check_company=True, index=True,
        domain="[('is_storable', '=', True)]")
    product_uom_id = fields.Many2one(related='product_id.uom_id', string='Unit')
    tracking = fields.Selection(related='product_id.tracking')
    lot_id = fields.Many2one(
        'stock.lot', string='Lot/Serial', check_company=True,
        domain="[('product_id', '=', product_id)]")
    move_id = fields.Many2one(
        'stock.move', string='Receipt Move', check_company=True, index='btree_not_null',
        domain="[('picking_id', 'in', allowed_picking_ids), ('product_id', '=', product_id), ('state', '=', 'done')]",
        help="Receipt move that receives this line's duties and fees as landed cost.")
    allowed_picking_ids = fields.Many2many(related='entry_id.picking_ids')
    picking_id = fields.Many2one(related='move_id.picking_id', store=True, string='Receipt')
    purchase_id = fields.Many2one(related='move_id.purchase_line_id.order_id', store=True, string='Purchase Order')
    vendor_id = fields.Many2one(
        'res.partner', string='Vendor', compute='_compute_vendor_id', store=True, readonly=False)
    hts_code = fields.Char(string='HTS Code', compute='_compute_hts_code', store=True, readonly=False)
    country_id = fields.Many2one(
        'res.country', string='Country of Origin', compute='_compute_country_id', store=True, readonly=False)
    quantity = fields.Float(digits='Product Unit', default=0.0)
    entered_value = fields.Monetary(
        help="Entered (customs) value of the line on the entry summary, in the entry currency.")
    duty_ids = fields.One2many('incipient.customs.entry.duty', 'line_id', string='Duty Layers', copy=True)
    duty_total = fields.Monetary(string='Duty', compute='_compute_duty_total', store=True)
    fee_total = fields.Monetary(
        string='Allocated Fees', compute='_compute_fee_total', store=True,
        help="Entry fees allocated to this line by entered value.")
    landed_total = fields.Monetary(
        string='Duty + Fees', compute='_compute_fee_total', store=True)
    duty_per_unit = fields.Monetary(string='Duty / Unit', compute='_compute_per_unit')
    landed_per_unit = fields.Monetary(string='Duty + Fees / Unit', compute='_compute_per_unit')
    duty_percent = fields.Float(
        string='Duty %', compute='_compute_per_unit', digits=(16, 2),
        help="Duty and fees as a percentage of the entered value (product cost).")
    duty_breakdown = fields.Char(string='Duty by Layer', compute='_compute_duty_breakdown')

    entered_value_company = fields.Monetary(
        string='Entered Value (Company Currency)', compute='_compute_company_amounts', store=True,
        currency_field='company_currency_id')
    duty_total_company = fields.Monetary(
        string='Duty (Company Currency)', compute='_compute_company_amounts', store=True,
        currency_field='company_currency_id')
    fee_total_company = fields.Monetary(
        string='Fees (Company Currency)', compute='_compute_company_amounts', store=True,
        currency_field='company_currency_id')

    @api.depends('product_id')
    def _compute_hts_code(self):
        for line in self:
            line.hts_code = line.product_id.hts_code or line.hts_code

    @api.depends('product_id', 'lot_id')
    def _compute_country_id(self):
        for line in self:
            template = line.product_id.product_tmpl_id
            country = line.lot_id.customs_origin_country_id or (
                template._get_customs_origin_country() if template else self.env['res.country'])
            line.country_id = country or line.country_id

    @api.depends('move_id')
    def _compute_vendor_id(self):
        for line in self:
            move = line.move_id
            line.vendor_id = move.purchase_line_id.order_id.partner_id or move.picking_id.partner_id or line.vendor_id

    @api.depends('duty_ids.amount')
    def _compute_duty_total(self):
        for line in self:
            line.duty_total = sum(line.duty_ids.mapped('amount'))

    @api.depends('entry_id.fee_ids.amount', 'entry_id.line_ids.entered_value', 'duty_total')
    def _compute_fee_total(self):
        for entry in self.entry_id:
            allocation = entry._get_fee_allocation()
            for line in entry.line_ids:
                fees = sum(per_line.get(line, 0.0) for per_line in allocation.values())
                line.fee_total = fees
                line.landed_total = line.duty_total + fees
        for line in self.filtered(lambda l: not l.entry_id):
            line.fee_total = 0.0
            line.landed_total = line.duty_total

    @api.depends('quantity', 'duty_total', 'landed_total', 'entered_value')
    def _compute_per_unit(self):
        for line in self:
            line.duty_per_unit = line.duty_total / line.quantity if line.quantity else 0.0
            line.landed_per_unit = line.landed_total / line.quantity if line.quantity else 0.0
            line.duty_percent = 100.0 * line.landed_total / line.entered_value if line.entered_value else 0.0

    @api.depends('duty_ids.amount', 'duty_ids.layer_id')
    def _compute_duty_breakdown(self):
        for line in self:
            parts = [
                f'{duty.layer_id.code} {format_amount(self.env, duty.amount, line.currency_id)}'
                for duty in line.duty_ids.sorted(lambda d: (d.layer_id.sequence, d.layer_id.id))
            ]
            line.duty_breakdown = ' · '.join(parts)

    @api.depends('entered_value', 'duty_total', 'fee_total', 'entry_id.entry_date', 'currency_id',
                 'company_id.currency_id')
    def _compute_company_amounts(self):
        for line in self:
            company = line.company_id or self.env.company
            date = line.entry_id.entry_date or fields.Date.context_today(line)
            currency = line.currency_id or company.currency_id

            def convert(amount):
                return currency._convert(amount, company.currency_id, company, date)
            line.entered_value_company = convert(line.entered_value)
            line.duty_total_company = convert(line.duty_total)
            line.fee_total_company = convert(line.fee_total)

    @api.depends('product_id', 'lot_id', 'line_number', 'entry_id.name')
    def _compute_display_name(self):
        for line in self:
            label = line.product_id.display_name or ''
            if line.lot_id:
                label = f'{label} ({line.lot_id.name})'
            line.display_name = f'{line.entry_id.name} / {line.line_number or line.sequence} - {label}'

    @api.onchange('product_id', 'lot_id')
    def _onchange_product_lot_move(self):
        if self.product_id and (not self.move_id or self.move_id.product_id != self.product_id):
            self.move_id = self._find_receipt_move(self.entry_id.picking_ids)

    def _find_receipt_move(self, pickings):
        """Done receipt move of the line's product (and lot) in ``pickings``."""
        self.ensure_one()
        moves = pickings.move_ids.filtered(lambda m: m.product_id == self.product_id and m.state == 'done')
        if self.lot_id:
            moves = moves.filtered(lambda m: self.lot_id in m.move_line_ids.lot_id) or moves
        return moves[:1]

    @api.constrains('hts_code')
    def _check_hts_code(self):
        for line in self:
            check_hts_format(self.env, line.hts_code)

    @api.constrains('quantity', 'entered_value')
    def _check_amounts(self):
        for line in self:
            if line.quantity < 0 or line.entered_value < 0:
                raise ValidationError(self.env._("Quantity and entered value of a customs entry line cannot be negative."))

    @api.constrains('move_id', 'product_id', 'entry_id')
    def _check_move(self):
        for line in self.filtered('move_id'):
            if line.move_id.product_id != line.product_id:
                raise ValidationError(self.env._(
                    "The receipt move of line %(line)s is for another product.", line=line.display_name))
            if line.move_id.picking_id not in line.entry_id.picking_ids:
                raise ValidationError(self.env._(
                    "The receipt move of line %(line)s is not on a receipt linked to the entry.",
                    line=line.display_name))

    @api.model_create_multi
    def create(self, vals_list):
        entries = self.env['incipient.customs.entry'].browse(
            [vals['entry_id'] for vals in vals_list if vals.get('entry_id')])
        entries._check_lines_editable()
        lines = super().create(vals_list)
        for line in lines.filtered(lambda l: not l.move_id and l.entry_id.picking_ids):
            line.move_id = line._find_receipt_move(line.entry_id.picking_ids)
        return lines

    def write(self, vals):
        self.entry_id._check_lines_editable()
        return super().write(vals)

    def unlink(self):
        self.entry_id._check_lines_editable()
        return super().unlink()


class CustomsEntry(models.Model):
    _inherit = 'incipient.customs.entry'

    def _check_lines_editable(self):
        if self.env.context.get('customs_entry_force_write'):
            return
        locked = self.filtered(lambda e: e.state != 'draft')
        if locked:
            raise UserError(self.env._(
                "Lines of confirmed or cancelled customs entries cannot be changed (%(entries)s). Cancel the entry "
                "and re-create it to record a correction.", entries=', '.join(locked.mapped('name'))))
