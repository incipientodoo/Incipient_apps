from odoo import fields, models


class MrpRescheduleRejectWizard(models.TransientModel):
    _name = 'mrp.reschedule.reject.wizard'
    _description = 'Reject Reschedule Proposal'

    proposal_id = fields.Many2one('mrp.reschedule.proposal', required=True, readonly=True)
    description = fields.Char(related='proposal_id.description')
    reason = fields.Text()

    def action_reject(self):
        """Reject the proposal with the reason entered in the wizard."""
        self.ensure_one()
        self.proposal_id._action_reject(self.reason)
        return {'type': 'ir.actions.act_window_close'}
