from odoo import models

from .product import cost_history_context


class StockLandedCost(models.Model):
    _inherit = 'stock.landed.cost'

    def button_validate(self):
        if self.env.context.get('cost_history_cause'):
            return super().button_validate()
        for cost in self:
            ctx = cost_history_context(self.env, 'landed_cost', source=cost, note=self.env._('Landed cost'))
            super(StockLandedCost, cost.with_context(**ctx)).button_validate()
        return True
