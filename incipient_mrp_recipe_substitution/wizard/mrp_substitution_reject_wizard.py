from odoo import fields, models


class MrpSubstitutionRejectWizard(models.TransientModel):
    _name = 'mrp.substitution.reject.wizard'
    _description = 'Reject Substitution'

    substitution_ids = fields.Many2many('mrp.substitution', string='Substitutions', required=True)
    reason = fields.Text(string='Reason', required=True)

    def action_reject(self):
        self.ensure_one()
        self.substitution_ids._reject(self.reason)
        return {'type': 'ir.actions.act_window_close'}
