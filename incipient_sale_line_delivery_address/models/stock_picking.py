from odoo import _, models


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    def write(self, vals):
        if 'partner_id' not in vals or not self.env.context.get('keep_sale_move_partners'):
            return super().write(vals)
        saved = {move: move.partner_id for move in self.move_ids if move.sale_line_id and move.partner_id}
        res = super().write(vals)
        for move, partner in saved.items():
            if move.partner_id != partner:
                move.partner_id = partner
        return res

    def _get_matching_delivery_lines(self):
        """With one shipping line per delivery address, the real cost goes to this delivery's address line."""
        lines = super()._get_matching_delivery_lines()
        by_address = lines.filtered(lambda l: l.delivery_address_id == self.partner_id)
        if by_address and len(self.sale_id.order_line.filtered('is_delivery').delivery_address_id) > 1:
            return by_address
        return lines

    def _prepare_sale_delivery_line_vals(self):
        vals = super()._prepare_sale_delivery_line_vals()
        if self.env.context.get('line_delivery_address_id') and self.partner_id:
            vals['name'] = '%s\n%s' % (vals['name'], _("Deliver to: %s", self.partner_id.display_name))
        return vals

    def _add_delivery_cost_to_so(self):
        self.ensure_one()
        sale_order = self.sale_id
        if sale_order and sale_order.has_multiple_delivery_addresses and self.partner_id:
            return super(StockPicking, self.with_context(line_delivery_address_id=self.partner_id.id)) \
                ._add_delivery_cost_to_so()
        return super()._add_delivery_cost_to_so()
