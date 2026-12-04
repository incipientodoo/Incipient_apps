from odoo import api, models


class AccountPaymentRegister(models.TransientModel):
    _inherit = 'account.payment.register'

    @api.model
    def default_get(self, fields):
        """Refuse to open the payment wizard for bills in three-way match exception when payment is blocked."""
        context = self.env.context
        if context.get('active_model') == 'account.move' and context.get('active_ids'):
            self.env['account.move'].browse(context['active_ids'])._match_check_payment_allowed()
        elif context.get('active_model') == 'account.move.line' and context.get('active_ids'):
            self.env['account.move.line'].browse(context['active_ids']).move_id._match_check_payment_allowed()
        return super().default_get(fields)

    def _create_payments(self):
        self.line_ids.move_id._match_check_payment_allowed()
        return super()._create_payments()
