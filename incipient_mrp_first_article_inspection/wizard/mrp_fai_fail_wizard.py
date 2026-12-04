from odoo import fields, models


class MrpFaiFailWizard(models.TransientModel):
    _name = 'mrp.fai.fail.wizard'
    _description = 'Fail First-Article Inspection'

    fai_id = fields.Many2one('mrp.fai', string='Inspection', required=True, ondelete='cascade')
    reason = fields.Text(string='Failure Reason', required=True,
                         help='What is out of specification and the corrective action expected.')

    def action_confirm(self):
        self.ensure_one()
        self.fai_id._action_fail(self.reason)
        return {'type': 'ir.actions.act_window_close'}
