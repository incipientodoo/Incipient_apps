from odoo import api, fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    health_use_frequency = fields.Boolean(related='company_id.health_use_frequency', readonly=False)
    health_weight_frequency = fields.Float(related='company_id.health_weight_frequency', readonly=False)
    health_use_spend = fields.Boolean(related='company_id.health_use_spend', readonly=False)
    health_weight_spend = fields.Float(related='company_id.health_weight_spend', readonly=False)
    health_use_overdue = fields.Boolean(related='company_id.health_use_overdue', readonly=False)
    health_weight_overdue = fields.Float(related='company_id.health_weight_overdue', readonly=False)
    health_use_tickets = fields.Boolean(related='company_id.health_use_tickets', readonly=False)
    health_weight_tickets = fields.Float(related='company_id.health_weight_tickets', readonly=False)
    health_band_healthy = fields.Integer(related='company_id.health_band_healthy', readonly=False)
    health_band_watch = fields.Integer(related='company_id.health_band_watch', readonly=False)
    health_alert_drop = fields.Integer(related='company_id.health_alert_drop', readonly=False)
    health_lookback_months = fields.Integer(related='company_id.health_lookback_months', readonly=False)
    health_min_orders = fields.Integer(related='company_id.health_min_orders', readonly=False)
    health_spend_period_days = fields.Integer(related='company_id.health_spend_period_days', readonly=False)
    health_frequency_max_ratio = fields.Float(related='company_id.health_frequency_max_ratio', readonly=False)
    health_overdue_days_limit = fields.Integer(related='company_id.health_overdue_days_limit', readonly=False)
    health_overdue_share_limit = fields.Float(related='company_id.health_overdue_share_limit', readonly=False)
    health_ticket_limit = fields.Integer(related='company_id.health_ticket_limit', readonly=False)
    health_complaint_tags = fields.Char(related='company_id.health_complaint_tags', readonly=False)
    health_helpdesk_installed = fields.Boolean(compute='_compute_health_helpdesk_installed')

    @api.depends('company_id')
    def _compute_health_helpdesk_installed(self):
        """Flag whether Helpdesk is installed, to enable the support tickets factor in the settings."""
        self.health_helpdesk_installed = self.env['crm.account.health']._health_helpdesk_available()
