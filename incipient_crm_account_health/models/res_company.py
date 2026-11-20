from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class ResCompany(models.Model):
    _inherit = 'res.company'

    # Factors: which ones count and their weights (rebalanced over the factors that apply to a customer).
    health_use_frequency = fields.Boolean('Order Rhythm Factor', default=True)
    health_weight_frequency = fields.Float('Order Rhythm Weight', default=30.0)
    health_use_spend = fields.Boolean('Spend Trend Factor', default=True)
    health_weight_spend = fields.Float('Spend Trend Weight', default=30.0)
    health_use_overdue = fields.Boolean('Overdue Invoices Factor', default=True)
    health_weight_overdue = fields.Float('Overdue Invoices Weight', default=25.0)
    health_use_tickets = fields.Boolean('Support Tickets Factor', default=True)
    health_weight_tickets = fields.Float('Support Tickets Weight', default=15.0)

    # Bands and alerts.
    health_band_healthy = fields.Integer('Healthy From', default=70)
    health_band_watch = fields.Integer('Watch From', default=40)
    health_alert_drop = fields.Integer('Alert Drop (points)', default=15)

    # Eligibility.
    health_lookback_months = fields.Integer('Sales Look-back (months)', default=12)
    health_min_orders = fields.Integer('Minimum Orders', default=3)
    health_spend_period_days = fields.Integer('Spend Period (days)', default=90)

    # Scoring curves.
    health_frequency_max_ratio = fields.Float('Order Gap Limit (x rhythm)', default=3.0)
    health_overdue_days_limit = fields.Integer('Overdue Days Limit', default=90)
    health_overdue_share_limit = fields.Float('Overdue Share Limit (%)', default=50.0)
    health_ticket_limit = fields.Integer('Ticket Limit', default=5)
    health_complaint_tags = fields.Char('Complaint Tags', default='Complaint')

    @api.constrains('health_band_healthy', 'health_band_watch')
    def _check_health_bands(self):
        """Ensure the band thresholds are ordered: 0 < Watch < Healthy <= 100."""
        for company in self:
            if not 0 < company.health_band_watch < company.health_band_healthy <= 100:
                raise ValidationError(_('Health bands must satisfy 0 < Watch < Healthy <= 100.'))

    @api.constrains('health_weight_frequency', 'health_weight_spend', 'health_weight_overdue',
                    'health_weight_tickets', 'health_alert_drop', 'health_lookback_months', 'health_min_orders',
                    'health_spend_period_days', 'health_frequency_max_ratio', 'health_overdue_days_limit',
                    'health_overdue_share_limit', 'health_ticket_limit')
    def _check_health_parameters(self):
        """Ensure the health weights, limits and periods hold values the score calculation can use."""
        for company in self:
            weights = [company.health_weight_frequency, company.health_weight_spend,
                       company.health_weight_overdue, company.health_weight_tickets]
            if any(weight < 0 for weight in weights):
                raise ValidationError(_('Health factor weights cannot be negative.'))
            if company.health_frequency_max_ratio <= 1:
                raise ValidationError(_('The order gap limit must be greater than 1x the usual rhythm.'))
            if min(company.health_alert_drop, company.health_lookback_months, company.health_min_orders,
                   company.health_spend_period_days, company.health_overdue_days_limit,
                   company.health_overdue_share_limit, company.health_ticket_limit) <= 0:
                raise ValidationError(_('Health thresholds, periods and limits must be greater than zero.'))
            if company.health_min_orders < 2:
                raise ValidationError(_('At least two orders are needed to measure an order rhythm.'))
