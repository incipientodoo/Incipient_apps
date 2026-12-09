from odoo import models

from .product import cost_history_context


class AccountMove(models.Model):
    _inherit = 'account.move'

    def _post(self, soft=True):
        # Posting a vendor bill can correct the value of the received goods, and so their average cost.
        bills = self.filtered(lambda m: m.is_purchase_document(include_receipts=True))
        if not bills:
            return super()._post(soft)
        ctx = cost_history_context(
            self.env, 'receipt', source=bills if len(bills) == 1 else None, note=self.env._('Vendor bill price'))
        if not ctx:
            return super()._post(soft)
        return super(AccountMove, self.with_context(**ctx))._post(soft)
