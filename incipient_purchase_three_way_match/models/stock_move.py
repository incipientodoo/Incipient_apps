from odoo import models


class StockMove(models.Model):
    _inherit = 'stock.move'

    def _action_done(self, cancel_backorder=False):
        """Re-check the vendor bills of the purchase order lines once goods are received or returned."""
        moves = super()._action_done(cancel_backorder=cancel_backorder)
        po_lines = moves.purchase_line_id
        if po_lines:
            bills = po_lines.invoice_lines.move_id.filtered(lambda m: m.move_type == 'in_invoice')
            if bills:
                bills._match_sync('receipt')
        return moves
