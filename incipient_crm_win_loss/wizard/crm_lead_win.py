from markupsafe import Markup

from odoo import _, fields, models
from odoo.tools.mail import is_html_empty


class CrmLeadWin(models.TransientModel):
    _name = 'crm.lead.win'
    _description = 'Get Win Reason'

    lead_ids = fields.Many2many('crm.lead', string='Opportunities', context={'active_test': False})
    win_reason_id = fields.Many2one('crm.win.reason', required=True)
    win_feedback = fields.Html('Closing Note', sanitize=True)

    def action_win_reason_apply(self):
        """Store the win reason, then mark the opportunities won."""
        self.ensure_one()
        if not is_html_empty(self.win_feedback):
            self.lead_ids._track_set_log_message(
                Markup('<div style="margin-bottom: 4px;"><p>%s:</p>%s<br /></div>') % (
                    _('Won Comment'), self.win_feedback))
        self.lead_ids.write({'win_reason_id': self.win_reason_id.id})
        if len(self.lead_ids) == 1:
            return self.lead_ids.action_set_won_rainbowman()
        self.lead_ids.action_set_won()
        return {'type': 'ir.actions.act_window_close'}
