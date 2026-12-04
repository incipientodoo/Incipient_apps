from odoo import fields, models

from .crm_account_health import BANDS, FACTORS


class CrmAccountHealthHistory(models.Model):
    _name = 'crm.account.health.history'
    _description = 'Account Health History'
    _order = 'date desc, id desc'
    _rec_name = 'partner_id'

    health_id = fields.Many2one('crm.account.health', string='Account Health', required=True, index=True,
                                ondelete='cascade')
    partner_id = fields.Many2one(related='health_id.partner_id', store=True, index=True)
    company_id = fields.Many2one(related='health_id.company_id', store=True, index=True)
    user_id = fields.Many2one(related='health_id.user_id', string='Account Manager', store=True)
    date = fields.Datetime('Calculated On', required=True, default=fields.Datetime.now, readonly=True)
    state = fields.Selection([
        ('scored', 'Scored'),
        ('insufficient', 'Not enough history'),
    ], string='Status', required=True, readonly=True)
    score = fields.Integer('Health Score', aggregator='avg', readonly=True)
    band = fields.Selection(BANDS, readonly=True)
    score_change = fields.Integer('Change', aggregator=False, readonly=True)
    alert_sent = fields.Boolean(readonly=True,
                                help='An activity was scheduled for the account manager after this calculation.')
    main_reasons = fields.Text(readonly=True)
    factor_ids = fields.One2many('crm.account.health.factor', 'history_id', string='Factor Breakdown')


class CrmAccountHealthFactor(models.Model):
    _name = 'crm.account.health.factor'
    _description = 'Account Health Factor'
    _order = 'history_id, points_lost desc, id'

    history_id = fields.Many2one('crm.account.health.history', required=True, index=True, ondelete='cascade')
    health_id = fields.Many2one(related='history_id.health_id', store=True, index=True)
    company_id = fields.Many2one(related='history_id.company_id', store=True)
    user_id = fields.Many2one(related='history_id.user_id', store=True)
    factor = fields.Selection(FACTORS, required=True, readonly=True)
    value_display = fields.Char('Measured', readonly=True)
    subscore = fields.Float('Factor Score', digits=(16, 1), readonly=True, aggregator='avg',
                            help='Score of this factor alone, from 0 (worst) to 100 (best).')
    weight = fields.Float('Configured Weight', digits=(16, 1), readonly=True, aggregator=False)
    effective_weight = fields.Float('Effective Weight (%)', digits=(16, 1), readonly=True, aggregator=False,
                                    help='Weight after rebalancing over the factors that apply to this customer.')
    contribution = fields.Float('Contribution (pts)', digits=(16, 1), readonly=True,
                                help='Points this factor adds to the health score.')
    points_lost = fields.Float(digits=(16, 1), readonly=True)
