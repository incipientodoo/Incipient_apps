from odoo import fields, models, tools
from odoo.tools import SQL


class CrmCompetitorReport(models.Model):
    """One row per competitor recorded on a closed (won or lost) opportunity."""
    _name = 'crm.competitor.report'
    _description = 'Competitor Win/Loss Analysis'
    _auto = False
    _rec_name = 'competitor_id'
    _order = 'date_closed desc'

    _depends = {
        'crm.lead': [
            'type', 'won_status', 'date_closed', 'create_date', 'user_id', 'team_id', 'company_id',
            'partner_id', 'product_categ_id', 'win_reason_id', 'lost_reason_id', 'lost_competitor_id',
            'win_loss_currency_id', 'win_loss_amount', 'has_price_gap', 'winning_competitor_price',
            'price_gap', 'price_gap_percent',
        ],
        'crm.lead.competitor': ['lead_id', 'competitor_id', 'price_company', 'is_winner'],
    }

    competitor_id = fields.Many2one('crm.competitor', readonly=True)
    lead_id = fields.Many2one('crm.lead', string='Opportunity', readonly=True)
    date_closed = fields.Datetime('Closed Date', readonly=True)
    user_id = fields.Many2one('res.users', string='Salesperson', readonly=True)
    team_id = fields.Many2one('crm.team', string='Sales Team', readonly=True)
    company_id = fields.Many2one('res.company', readonly=True)
    partner_id = fields.Many2one('res.partner', string='Customer', readonly=True)
    product_categ_id = fields.Many2one('product.category', string='Product Category', readonly=True)
    won_status = fields.Selection([('won', 'Won'), ('lost', 'Lost')], string='Status', readonly=True)
    win_reason_id = fields.Many2one('crm.win.reason', readonly=True)
    lost_reason_id = fields.Many2one('crm.lost.reason', string='Loss Reason', readonly=True)
    is_winner = fields.Boolean('Competitor Won', readonly=True)
    currency_id = fields.Many2one('res.currency', readonly=True)

    nbr_deals = fields.Integer('# Deals', readonly=True)
    won_count = fields.Integer('# Won', readonly=True)
    lost_count = fields.Integer('# Lost', readonly=True)
    win_rate = fields.Float('Win Rate (%)', digits=(16, 1), aggregator='avg', readonly=True,
                            help='Won / (Won + Lost) for closed opportunities where the competitor was recorded.')
    amount = fields.Monetary('Our Price', currency_field='currency_id', aggregator='avg', readonly=True)
    competitor_price = fields.Monetary("Avg. Competitor's Price", currency_field='currency_id', aggregator='avg',
                                       readonly=True)
    price_gap = fields.Monetary('Avg. Price Gap', currency_field='currency_id', aggregator='avg', readonly=True,
                                help="Our price minus this competitor's price, on deals it won from us.")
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
        """Create the SQL view with one row per competitor recorded on a won or lost opportunity."""
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute(SQL("""
            CREATE OR REPLACE VIEW %s AS (
                SELECT
                    c.id AS id,
                    c.competitor_id,
                    c.lead_id,
                    l.date_closed,
                    l.user_id,
                    l.team_id,
                    l.company_id,
                    l.partner_id,
                    l.product_categ_id,
                    l.won_status,
                    l.win_reason_id,
                    l.lost_reason_id,
                    c.is_winner,
                    l.win_loss_currency_id AS currency_id,
                    1 AS nbr_deals,
                    CASE WHEN l.won_status = 'won' THEN 1 ELSE 0 END AS won_count,
                    CASE WHEN l.won_status = 'lost' THEN 1 ELSE 0 END AS lost_count,
                    CASE WHEN l.won_status = 'won' THEN 100.0 ELSE 0.0 END AS win_rate,
                    l.win_loss_amount AS amount,
                    NULLIF(c.price_company, 0) AS competitor_price,
                    CASE WHEN c.is_winner AND l.has_price_gap THEN l.price_gap END AS price_gap,
                    CASE WHEN c.is_winner AND l.has_price_gap THEN l.price_gap_percent END AS price_gap_percent
                FROM crm_lead_competitor c
                JOIN crm_lead l ON l.id = c.lead_id
                WHERE l.type = 'opportunity' AND l.won_status IN ('won', 'lost')
            )
        """, SQL.identifier(self._table)))
