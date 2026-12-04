from odoo import api, fields, models
from odoo.exceptions import AccessError

# Conversion fields written only by the conversion detection (FR-06).
SAMPLE_LINE_FLOW_FIELDS = {
    'sample_converted', 'sample_converted_order_id', 'sample_converted_revenue', 'sample_conversion_date',
}


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    sample_currency_id = fields.Many2one(related='company_id.currency_id', string='Company Currency')
    sample_unit_cost = fields.Monetary(
        currency_field='sample_currency_id', store=True, readonly=False,
        compute='_compute_sample_unit_cost',
        help='Product cost per unit of the line in company currency, taken when the sample is confirmed.')
    sample_line_cost = fields.Monetary(
        string='Sample Cost', currency_field='sample_currency_id', store=True, compute='_compute_sample_line_cost',
        help='Product cost x quantity.')
    sample_shipping_share = fields.Monetary(
        string='Shipping Share', currency_field='sample_currency_id', store=True,
        compute='_compute_sample_shipping_share',
        help='Part of the sample shipping cost allocated to this line, pro rata to its product cost.')
    sample_converted = fields.Boolean(string='Converted', copy=False, readonly=True)
    sample_converted_order_id = fields.Many2one(
        'sale.order', string='Converted By', copy=False, readonly=True, index='btree_not_null',
        help='Paid order of the customer that converted this sample line.')
    sample_converted_revenue = fields.Monetary(
        string='Converted Revenue', currency_field='sample_currency_id', copy=False, readonly=True,
        help='Untaxed revenue of the paid order lines that converted this sample line, in company currency.')
    sample_conversion_date = fields.Date(string='Converted On', copy=False, readonly=True)

    def _sample_product_unit_cost(self):
        """Return the product cost per unit of the line's unit of measure, in company currency."""
        self.ensure_one()
        product = self.product_id.with_company(self.company_id or self.env.company)
        cost = product.standard_price
        if self.product_uom_id and self.product_uom_id != product.uom_id:
            cost = product.uom_id._compute_price(cost, self.product_uom_id)
        return cost

    @api.depends('product_id', 'product_uom_id', 'order_id.is_sample')
    def _compute_sample_unit_cost(self):
        """Take the product cost of sample lines; other lines carry no sample cost."""
        for line in self:
            if line.order_id.is_sample and line.product_id and not line.display_type:
                line.sample_unit_cost = line._sample_product_unit_cost()
            else:
                line.sample_unit_cost = 0.0

    @api.depends('sample_unit_cost', 'product_uom_qty', 'order_id.is_sample')
    def _compute_sample_line_cost(self):
        """Sample cost of the line = unit cost x quantity (AC-01)."""
        for line in self:
            line.sample_line_cost = line.sample_unit_cost * line.product_uom_qty if line.order_id.is_sample else 0.0

    @api.depends('sample_line_cost', 'order_id.sample_shipping_cost', 'order_id.order_line.sample_line_cost',
                 'order_id.is_sample')
    def _compute_sample_shipping_share(self):
        """Allocate the shipping cost to the lines pro rata to their product cost (equally if no cost)."""
        for line in self:
            order = line.order_id
            lines = order.order_line.filtered(lambda sol: sol.product_id and not sol.display_type)
            if not order.is_sample or line not in lines or not order.sample_shipping_cost:
                line.sample_shipping_share = 0.0
                continue
            total = sum(lines.mapped('sample_line_cost'))
            ratio = line.sample_line_cost / total if total else 1.0 / len(lines)
            line.sample_shipping_share = order.sample_shipping_cost * ratio

    # ------------------------------------------------------------------
    # Free for the customer (FR-01)
    # ------------------------------------------------------------------

    @api.depends('order_id.is_sample')
    def _compute_price_unit(self):
        """Sample lines are at zero price."""
        samples = self.filtered(lambda sol: sol.order_id.is_sample and not sol.display_type and not sol.qty_invoiced)
        res = super(SaleOrderLine, self - samples)._compute_price_unit()
        for line in samples:
            line.with_context(sale_write_from_compute=True).update({'price_unit': 0.0, 'technical_price_unit': 0.0})
        return res

    @api.depends('order_id.is_sample')
    def _compute_discount(self):
        """No discount on free sample lines."""
        samples = self.filtered(lambda sol: sol.order_id.is_sample)
        res = super(SaleOrderLine, self - samples)._compute_discount()
        samples.discount = 0.0
        return res

    @api.depends('order_id.is_sample')
    def _compute_qty_to_invoice(self):
        """Nothing to invoice on samples."""
        res = super()._compute_qty_to_invoice()
        self.filtered(lambda sol: sol.order_id.is_sample).qty_to_invoice = 0.0
        return res

    @api.depends('order_id.is_sample')
    def _compute_invoice_status(self):
        """Samples are never invoiced (no 'to invoice' nor 'upselling')."""
        res = super()._compute_invoice_status()
        self.filtered(lambda sol: sol.order_id.is_sample).invoice_status = 'no'
        return res

    def write(self, vals):
        """Protect the conversion fields, set only by the conversion detection."""
        if SAMPLE_LINE_FLOW_FIELDS & set(vals) and not self.env.su:
            raise AccessError(self.env._('Sample conversions can only be set by the conversion detection.'))
        return super().write(vals)
