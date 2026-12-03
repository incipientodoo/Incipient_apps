from odoo import api, fields, models


class SaleSampleOutcomeWizard(models.TransientModel):
    _name = 'sale.sample.outcome.wizard'
    _description = 'Record Sample Outcome'

    order_id = fields.Many2one('sale.order', string='Sample', required=True, readonly=True)
    partner_id = fields.Many2one(related='order_id.partner_id')
    sample_delivery_date = fields.Date(related='order_id.sample_delivery_date')
    sample_conversion_deadline = fields.Date(related='order_id.sample_conversion_deadline')
    outcome = fields.Selection(
        [('not_converted', 'Not Converted'), ('still_testing', 'Still Testing')], required=True,
        default='not_converted')
    reason_id = fields.Many2one(
        'sale.sample.outcome.reason', string='Reason',
        domain="[('outcome', 'in', (outcome, 'both'))]")
    note = fields.Text()

    @api.onchange('outcome')
    def _onchange_outcome(self):
        """Drop a reason that does not fit the chosen outcome."""
        if self.reason_id and self.reason_id.outcome not in (self.outcome, 'both'):
            self.reason_id = False

    def action_record(self):
        """Record the outcome and reason on the sample."""
        self.ensure_one()
        self.order_id._sample_record_outcome(self.outcome, self.reason_id, self.note)
        return {'type': 'ir.actions.act_window_close'}
