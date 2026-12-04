from odoo import api, fields, models
from odoo.tools import format_amount


class CustomsConfirmWizard(models.TransientModel):
    _name = 'incipient.customs.confirm.wizard'
    _description = 'Confirm Customs Entry with Broker Bill Difference'

    entry_id = fields.Many2one('incipient.customs.entry', required=True, ondelete='cascade')
    currency_id = fields.Many2one(related='entry_id.currency_id')
    amount_total = fields.Monetary(related='entry_id.amount_total', string='Entry Total')
    bill_amount = fields.Monetary(related='entry_id.bill_amount')
    bill_difference = fields.Monetary(related='entry_id.bill_difference', string='Difference')
    broker_bill_id = fields.Many2one(related='entry_id.broker_bill_id')
    message = fields.Text(compute='_compute_message')

    @api.depends('entry_id')
    def _compute_message(self):
        for wizard in self:
            entry = wizard.entry_id
            wizard.message = self.env._(
                "The total of customs entry %(entry)s (%(total)s) differs from the broker bill %(bill)s "
                "(%(bill_amount)s) by %(diff)s. Check the duty layers and fees against the broker's entry summary "
                "before confirming.",
                entry=entry.name, total=format_amount(self.env, entry.amount_total, entry.currency_id),
                bill=entry.broker_bill_id.display_name,
                bill_amount=format_amount(self.env, entry.bill_amount, entry.currency_id),
                diff=format_amount(self.env, abs(entry.bill_difference), entry.currency_id))

    def action_confirm_anyway(self):
        self.ensure_one()
        self.entry_id.with_context(customs_skip_bill_check=True).action_confirm()
        return {'type': 'ir.actions.act_window_close'}
