from odoo import models

from .product import cost_history_context


class StockMove(models.Model):
    _inherit = 'stock.move'

    def _action_done(self, cancel_backorder=False):
        ctx = cost_history_context(self.env, 'stock_move', moves=self)
        if not ctx:
            return super()._action_done(cancel_backorder=cancel_backorder)
        moves = super(StockMove, self.with_context(**ctx))._action_done(cancel_backorder=cancel_backorder)
        return moves.with_env(self.env)

    def _set_value(self, correction_quantity=None):
        ctx = cost_history_context(self.env, 'stock_move', moves=self)
        if not ctx or not self:
            return super()._set_value(correction_quantity=correction_quantity)
        return super(StockMove, self.with_context(**ctx))._set_value(correction_quantity=correction_quantity)
