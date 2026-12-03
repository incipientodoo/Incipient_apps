from odoo import api, fields, models


class StockMove(models.Model):
    _inherit = 'stock.move'

    overage_percent = fields.Float(
        string='Overage (%)', digits=(16, 2), compute='_compute_overage_percent', store=True, readonly=False,
        help='Planned overage of the BoM line included in the quantity to consume of this component. Set when '
             'the component is planned from its BoM line; later BoM changes apply with "Update BoM".')
    overage_qty = fields.Float(
        compute='_compute_overage_qty', string='Planned Overage', digits='Product Unit',
        help='Part of the quantity to consume that is planned waste (overage).')

    @api.depends('bom_line_id')
    def _compute_overage_percent(self):
        for move in self:
            move.overage_percent = move.bom_line_id.overage_percent if move.raw_material_production_id else 0.0

    @api.depends('product_uom_qty', 'overage_percent', 'product_uom')
    def _compute_overage_qty(self):
        for move in self:
            if move.overage_percent and move.product_uom_qty:
                base = move.product_uom_qty / (1.0 + move.overage_percent / 100.0)
                move.overage_qty = move.product_uom.round(move.product_uom_qty - base)
            else:
                move.overage_qty = 0.0
