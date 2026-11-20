from odoo import fields, models, tools
from odoo.tools import SQL


class CrmWinLossReport(models.Model):
    """One row per closed (won or lost) opportunity."""
    _name = 'crm.win.loss.report'
    _description = 'Win/Loss Analysis'
    _auto = False
    _rec_name = 'lead_id'
    _order = 'date_closed desc'

    _depends = {
        'crm.lead': [
            'type', 'won_status', 'date_closed', 'create_date', 'user_id', 'team_id', 'company_id',
            'partner_id', 'product_categ_id', 'win_reason_id', 'lost_reason_id', 'lost_competitor_id',
            'win_loss_currency_id', 'win_loss_amount', 'has_price_gap', 'winning_competitor_price',
            'price_gap', 'price_gap_percent',
        ],
        'crm.lead.competitor': ['lead_id'],
    }

    lead_id = fields.Many2one('crm.lead', string='Opportunity', readonly=True)
    date_closed = fields.Datetime('Closed Date', readonly=True)
    create_date = fields.Datetime('Created On', readonly=True)
    user_id = fields.Many2one('res.users', string='Salesperson', readonly=True)
    team_id = fields.Many2one('crm.team', string='Sales Team', readonly=True)
    company_id = fields.Many2one('res.company', readonly=True)
    partner_id = fields.Many2one('res.partner', string='Customer', readonly=True)
    product_categ_id = fields.Many2one('product.category', string='Product Category', readonly=True)
    won_status = fields.Selection([('won', 'Won'), ('lost', 'Lost')], string='Status', readonly=True)
    win_reason_id = fields.Many2one('crm.win.reason', readonly=True)
    lost_reason_id = fields.Many2one('crm.lost.reason', string='Loss Reason', readonly=True)
    lost_competitor_id = fields.Many2one('crm.competitor', string='Lost To', readonly=True)
    currency_id = fields.Many2one('res.currency', readonly=True)
    has_price_gap = fields.Boolean('Price Gap Known', readonly=True)

    nbr_closed = fields.Integer('# Closed', readonly=True)
    won_count = fields.Integer('# Won', readonly=True)
    lost_count = fields.Integer('# Lost', readonly=True)
    win_rate = fields.Float('Win Rate (%)', digits=(16, 1), aggregator='avg', readonly=True)
    competitor_count = fields.Integer('# Competitors', aggregator='avg', readonly=True)
    amount = fields.Monetary('Our Price', currency_field='currency_id', readonly=True)
    winning_price = fields.Monetary("Winning Competitor's Price", currency_field='currency_id', readonly=True)
    price_gap = fields.Monetary('Avg. Price Gap', currency_field='currency_id', aggregator='avg', readonly=True,
                                help="Our price minus the winning competitor's price, on lost opportunities where both "
                                     'are known.')
    price_gap_percent = fields.Float('Avg. Price Gap (%)', digits=(16, 1), aggregator='avg', readonly=True)

    def action_open_lead(self):
        """Open the opportunity of this analysis row."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'crm.lead',
            'res_id': self.lead_id.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'context': {'active_test': False},
        }

    def init(self):
        """Create the SQL view with one row per won or lost opportunity, with its reasons and price gap."""
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute(SQL("""
            CREATE OR REPLACE VIEW %s AS (
                SELECT
                    l.id AS id,
                    l.id AS lead_id,
                    l.date_closed,
                    l.create_date,
                    l.user_id,
                    l.team_id,
                    l.company_id,
                    l.partner_id,
                    l.product_categ_id,
                    l.won_status,
                    l.win_reason_id,
                    l.lost_reason_id,
                    l.lost_competitor_id,
                    l.win_loss_currency_id AS currency_id,
                    COALESCE(l.has_price_gap, FALSE) AS has_price_gap,
                    1 AS nbr_closed,
                    CASE WHEN l.won_status = 'won' THEN 1 ELSE 0 END AS won_count,
                    CASE WHEN l.won_status = 'lost' THEN 1 ELSE 0 END AS lost_count,
                    CASE WHEN l.won_status = 'won' THEN 100.0 ELSE 0.0 END AS win_rate,
                    (SELECT COUNT(*) FROM crm_lead_competitor c WHERE c.lead_id = l.id) AS competitor_count,
                    l.win_loss_amount AS amount,
                    CASE WHEN l.has_price_gap THEN l.winning_competitor_price END AS winning_price,
                    CASE WHEN l.has_price_gap THEN l.price_gap END AS price_gap,
                    CASE WHEN l.has_price_gap THEN l.price_gap_percent END AS price_gap_percent
                FROM crm_lead l
                WHERE l.type = 'opportunity' AND l.won_status IN ('won', 'lost')
            )
        """, SQL.identifier(self._table)))
