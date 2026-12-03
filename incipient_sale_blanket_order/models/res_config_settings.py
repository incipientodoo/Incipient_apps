from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    blanket_planning_horizon = fields.Integer(related='company_id.blanket_planning_horizon', readonly=False)
    blanket_release_lead_days = fields.Integer(related='company_id.blanket_release_lead_days', readonly=False)
    blanket_auto_release = fields.Boolean(related='company_id.blanket_auto_release', readonly=False)
    blanket_consume_normal_orders = fields.Boolean(
        related='company_id.blanket_consume_normal_orders', readonly=False)
