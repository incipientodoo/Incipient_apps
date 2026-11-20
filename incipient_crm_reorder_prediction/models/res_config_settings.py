from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    reorder_min_orders = fields.Integer(related='company_id.reorder_min_orders', readonly=False)
    reorder_history_months = fields.Integer(related='company_id.reorder_history_months', readonly=False)
    reorder_lead_days = fields.Integer(related='company_id.reorder_lead_days', readonly=False)
    reorder_tolerance_days = fields.Integer(related='company_id.reorder_tolerance_days', readonly=False)
    reorder_followup_type = fields.Selection(related='company_id.reorder_followup_type', readonly=False)
    reorder_default_user_id = fields.Many2one(related='company_id.reorder_default_user_id', readonly=False)
    reorder_skip_low_confidence = fields.Boolean(related='company_id.reorder_skip_low_confidence', readonly=False)
