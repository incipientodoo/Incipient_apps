from odoo import _, fields, models


class CrmWinReason(models.Model):
    _name = 'crm.win.reason'
    _description = 'Opportunity Win Reason'
    _order = 'sequence, id'

    name = fields.Char('Description', required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    leads_count = fields.Integer('Opportunities Count', compute='_compute_leads_count')

    def _compute_leads_count(self):
        """Count the opportunities, archived ones included, won for this reason."""
        counts = dict(self.env['crm.lead'].with_context(active_test=False)._read_group(
            [('win_reason_id', 'in', self.ids)], ['win_reason_id'], ['__count']))
        for reason in self:
            reason.leads_count = counts.get(reason, 0)

    def action_won_leads(self):
        """Open the opportunities won for these reasons."""
        return {
            'name': _('Won Opportunities'),
            'type': 'ir.actions.act_window',
            'res_model': 'crm.lead',
            'view_mode': 'list,form',
            'domain': [('win_reason_id', 'in', self.ids)],
            'context': {'create': False, 'active_test': False},
        }
