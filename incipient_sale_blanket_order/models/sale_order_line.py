from odoo import _, api, fields, models
from odoo.exceptions import UserError


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    blanket_line_id = fields.Many2one(
        'sale.blanket.order.line', string="Agreement Product", index='btree_not_null', copy=False,
        compute='_compute_blanket_line_id', store=True, readonly=False, precompute=True,
        domain="[('state', '=', 'confirmed'), ('product_id', '=', product_id),"
               " ('commercial_partner_id', '=', order_partner_id_commercial)]",
        help="Agreement whose balance this line consumes, at the agreed price.")
    blanket_order_id = fields.Many2one(related='blanket_line_id.agreement_id', store=True, string="Sales Agreement",
                                       index='btree_not_null')
    blanket_schedule_id = fields.Many2one('sale.blanket.order.schedule', string="Agreement Release",
                                          copy=False, readonly=True, index='btree_not_null')
    order_partner_id_commercial = fields.Many2one(related='order_id.partner_id.commercial_partner_id',
                                                  string="Customer Entity")
    blanket_remaining_qty = fields.Float(related='blanket_line_id.remaining_qty', string="Agreement Remaining")

    @api.depends('product_id', 'order_id.partner_id', 'order_id.date_order', 'order_id.company_id')
    def _compute_blanket_line_id(self):
        for line in self:
            if line.blanket_schedule_id or line.state in ('sale', 'cancel') or line.display_type:
                continue
            company = line.order_id.company_id or self.env.company
            if not line.product_id or not company.blanket_consume_normal_orders:
                line.blanket_line_id = False
                continue
            current = line.blanket_line_id
            if (current and current.product_id == line.product_id
                    and current.commercial_partner_id == line.order_id.partner_id.commercial_partner_id):
                continue
            line.blanket_line_id = line._find_blanket_line()

    def _find_blanket_line(self):
        """Confirmed agreement of the same customer for the product, valid on the order date (BR-07)."""
        self.ensure_one()
        order = self.order_id
        partner = order.partner_id.commercial_partner_id
        if not partner:
            return self.env['sale.blanket.order.line']
        date = fields.Date.context_today(self)
        if order.date_order:
            date = fields.Date.context_today(self, order.date_order)
        candidates = self.env['sale.blanket.order.line'].search([
            ('product_id', '=', self.product_id.id),
            ('commercial_partner_id', '=', partner.id),
            ('state', '=', 'confirmed'),
            ('company_id', '=', (order.company_id or self.env.company).id),
            ('date_start', '<=', date),
            ('date_end', '>=', date),
        ], order='date_end, id')
        return candidates.filtered(lambda cand: cand.remaining_qty > 0)[:1] or candidates[:1]

    @api.depends('blanket_line_id')
    def _compute_price_unit(self):
        return super()._compute_price_unit()

    @api.depends('blanket_line_id')
    def _compute_discount(self):
        res = super()._compute_discount()
        for line in self.filtered('blanket_line_id'):
            if not line.qty_invoiced:
                line.discount = 0.0
        return res

    def _get_display_price(self):
        if self.blanket_line_id:
            agreement_line = self.blanket_line_id
            price = agreement_line.price_unit
            if self.product_uom_id and agreement_line.product_uom_id != self.product_uom_id:
                price = agreement_line.product_uom_id._compute_price(price, self.product_uom_id)
            if agreement_line.currency_id and self.currency_id and agreement_line.currency_id != self.currency_id:
                price = agreement_line.currency_id._convert(
                    price, self.currency_id, self.company_id or self.env.company,
                    fields.Date.context_today(self, self.order_id.date_order) if self.order_id.date_order
                    else fields.Date.context_today(self))
            return price
        return super()._get_display_price()

    def _blanket_expected_price(self):
        self.ensure_one()
        line = self.with_company(self.company_id)
        price = line._get_display_price()
        product_taxes = line.product_id.taxes_id._filter_taxes_by_company(line.company_id)
        return line.product_id._get_tax_included_unit_price_from_price(
            price, product_taxes=product_taxes, fiscal_position=line.order_id.fiscal_position_id)

    def _check_blanket_price(self):
        """BR-01: only a sales manager may sell an agreement product at another price than agreed."""
        if self.env.su or self.env.user.has_group('sales_team.group_sale_manager'):
            return
        for line in self.filtered(lambda rec: rec.blanket_line_id and not rec.display_type):
            currency = line.currency_id or line.company_id.currency_id
            if currency.compare_amounts(line.price_unit, line._blanket_expected_price()) or line.discount:
                raise UserError(_(
                    "%(product)s is sold under agreement %(agreement)s at %(price)s. Only a sales manager can "
                    "override the agreed price or give a discount.",
                    product=line.product_id.display_name, agreement=line.blanket_line_id.agreement_id.name,
                    price=line.blanket_line_id.price_unit))

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines.filtered('blanket_schedule_id')._check_blanket_price()
        return lines

    def write(self, vals):
        res = super().write(vals)
        if ({'price_unit', 'discount', 'blanket_line_id'} & vals.keys()
                and not self.env.context.get('sale_write_from_compute')):
            self._check_blanket_price()
        return res

    @api.onchange('product_uom_qty', 'blanket_line_id')
    def _onchange_blanket_quantity_warning(self):
        agreement_line = self.blanket_line_id
        if not agreement_line or self.blanket_schedule_id or not self.product_uom_id:
            return None
        qty = self.product_uom_id._compute_quantity(self.product_uom_qty, agreement_line.product_uom_id)
        if agreement_line.product_uom_id.compare(qty, agreement_line.remaining_qty) > 0:
            return {'warning': {
                'title': _("Agreement quantity exceeded"),
                'message': _("Only %(remaining)s %(uom)s remain on agreement %(agreement)s for %(product)s.",
                             remaining=agreement_line.remaining_qty, uom=agreement_line.product_uom_id.name,
                             agreement=agreement_line.agreement_id.name,
                             product=agreement_line.product_id.display_name),
            }}
        return None
