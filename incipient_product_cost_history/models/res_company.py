from odoo import api, fields, models
from odoo.exceptions import ValidationError


class ResCompany(models.Model):
    _inherit = 'res.company'

    cost_history_reason_required = fields.Boolean(
        string='Require Reason for Manual Cost Changes',
        help='Manual changes to a product cost must be saved together with a reason.')
    cost_history_threshold = fields.Float(
        string='Cost Change Alert Threshold (%)', default=10.0,
        help='Cost changes larger than this percentage (up or down) are flagged in the cost history. '
             'Set 0 to disable flagging.')

    @api.constrains('cost_history_threshold')
    def _check_cost_history_threshold(self):
        for company in self:
            if company.cost_history_threshold < 0:
                raise ValidationError(self.env._('The cost change alert threshold cannot be negative.'))
