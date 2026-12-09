from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    cost_history_reason_required = fields.Boolean(
        related='company_id.cost_history_reason_required', readonly=False)
    cost_history_threshold = fields.Float(
        related='company_id.cost_history_threshold', readonly=False)
