from odoo import models


class StockMove(models.Model):
    _inherit = 'stock.move'

    def _splits_by_delivery_address(self):
        """Sales moves to the customer are grouped into deliveries per delivery address."""
        self.ensure_one()
        return bool(self.sale_line_id) and self.location_dest_id.usage == 'customer'

    def _compute_partner_id(self):
        # A sales move on a transfer shared by several delivery addresses (no partner on the transfer) keeps its
        # own address instead of being emptied.
        keep = self.filtered(lambda m: m.sale_line_id and m.partner_id and m.picking_id and not m.picking_id.partner_id)
        for move in keep:
            move.partner_id = move.partner_id
        return super(StockMove, self - keep)._compute_partner_id()

    def _key_assign_picking(self):
        keys = super()._key_assign_picking()
        if self._splits_by_delivery_address():
            keys += (self.partner_id,)
        return keys

    def _search_picking_for_assignation_domain(self):
        domain = super()._search_picking_for_assignation_domain()
        if self._splits_by_delivery_address():
            domain += [('partner_id', '=', self.partner_id.id)]
        return domain

    def _assign_picking(self):
        # A transfer shared by several delivery addresses (e.g. the pick step of pick + ship) gets its partner
        # cleared by the standard code; keep each sales move's own address so later steps still split per address.
        return super(StockMove, self.with_context(keep_sale_move_partners=True))._assign_picking()
