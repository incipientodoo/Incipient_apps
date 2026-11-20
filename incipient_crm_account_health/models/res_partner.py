from odoo import api, fields, models

from .crm_account_health import BANDS


class ResPartner(models.Model):
    _inherit = 'res.partner'

    health_seasonal = fields.Boolean(
        'Seasonal Customer', company_dependent=True,
        help='Compare recent spend with the same period last year instead of the previous period.')
    health_record_id = fields.Many2one('crm.account.health', compute='_compute_health',
                                       groups='sales_team.group_sale_salesman')
    health_state = fields.Selection([
        ('scored', 'Scored'),
        ('insufficient', 'Not enough history'),
        ('inactive', 'No recent sales'),
    ], string='Health Status', compute='_compute_health', groups='sales_team.group_sale_salesman')
    health_score = fields.Integer(compute='_compute_health',
                                  groups='sales_team.group_sale_salesman')
    health_band = fields.Selection(BANDS, compute='_compute_health',
                                   groups='sales_team.group_sale_salesman')
    health_trend = fields.Selection([('up', 'Improving'), ('stable', 'Stable'), ('down', 'Declining'),
                                     ('new', 'New')], compute='_compute_health',
                                    groups='sales_team.group_sale_salesman')
    health_score_change = fields.Integer('Health Change', compute='_compute_health',
                                         groups='sales_team.group_sale_salesman')

    @api.depends_context('company')
    @api.depends('commercial_partner_id')
    def _compute_health(self):
        """Show the account health of the commercial partner in the current company on the customer."""
        records = self.env['crm.account.health'].search([
            ('partner_id', 'in', self.commercial_partner_id.ids), ('company_id', '=', self.env.company.id)])
        by_partner = {health.partner_id: health for health in records}
        for partner in self:
            health = by_partner.get(partner.commercial_partner_id, self.env['crm.account.health'])
            partner.health_record_id = health
            partner.health_state = health.state
            partner.health_score = health.score
            partner.health_band = health.band
            partner.health_trend = health.trend
            partner.health_score_change = health.score_change

    def action_compute_account_health(self):
        """Recalculate the account health of these customers in the current company."""
        self.env['crm.account.health'].check_access('read')
        self.env['crm.account.health']._compute_health_scores(self.env.company, self.commercial_partner_id)
        return True

    def action_view_account_health(self):
        """Open the account health record of this customer."""
        self.ensure_one()
        health = self.health_record_id
        return {
            'type': 'ir.actions.act_window',
            'name': self.commercial_partner_id.display_name,
            'res_model': 'crm.account.health',
            'res_id': health.id,
            'view_mode': 'form',
        }
