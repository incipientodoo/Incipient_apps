from odoo import api, fields, models


class CrmLeadCompetitor(models.Model):
    _name = 'crm.lead.competitor'
    _description = 'Competitor on Opportunity'
    _order = 'lead_id desc, sequence, id'
    _rec_name = 'competitor_id'

    sequence = fields.Integer(default=10)
    lead_id = fields.Many2one('crm.lead', string='Opportunity', required=True, index=True, ondelete='cascade')
    competitor_id = fields.Many2one('crm.competitor', required=True, index=True,
                                    ondelete='restrict')
    price = fields.Monetary('Quoted Price', currency_field='currency_id',
                            help="Competitor's quoted price, when known. Leave 0 when unknown.")
    currency_id = fields.Many2one('res.currency', required=True,
                                  default=lambda self: self.env.company.currency_id)
    company_currency_id = fields.Many2one(related='lead_id.win_loss_currency_id', string='Company Currency')
    price_company = fields.Monetary(
        'Quoted Price (Company Currency)', currency_field='company_currency_id',
        compute='_compute_price_company', store=True,
        help='Quoted price converted to the company currency at the closing date (today while open).')
    note = fields.Char('Notes')
    is_winner = fields.Boolean('Won the Deal', compute='_compute_is_winner', store=True,
                               help='This competitor won the opportunity we lost.')

    # Stored copies of the opportunity for history, reporting and access rules
    won_status = fields.Selection(related='lead_id.won_status', store=True, string='Status')
    user_id = fields.Many2one(related='lead_id.user_id', store=True, string='Salesperson')
    team_id = fields.Many2one(related='lead_id.team_id', store=True, string='Sales Team')
    company_id = fields.Many2one(related='lead_id.company_id', store=True, string='Company')
    partner_id = fields.Many2one(related='lead_id.partner_id', store=True, string='Customer')
    date_closed = fields.Datetime(related='lead_id.date_closed', store=True, string='Closed Date')
    stage_id = fields.Many2one(related='lead_id.stage_id', string='Stage')
    lead_amount = fields.Monetary(related='lead_id.win_loss_amount', string='Our Price',
                                  currency_field='company_currency_id')

    _lead_competitor_uniq = models.Constraint(
        'UNIQUE(lead_id, competitor_id)', 'A competitor can only be added once per opportunity.')

    @api.depends('price', 'currency_id', 'lead_id.win_loss_currency_id', 'lead_id.company_id', 'lead_id.date_closed')
    def _compute_price_company(self):
        """Convert the competitor's quoted price to the opportunity's reporting currency at the closing date (today
        while open).
        """
        for line in self:
            target = line.lead_id.win_loss_currency_id
            if not line.price or not target or line.currency_id == target:
                line.price_company = line.price
                continue
            line.price_company = line.currency_id._convert(
                line.price, target, line.lead_id.company_id or self.env.company,
                (line.lead_id.date_closed or fields.Datetime.now()).date())

    @api.depends('lead_id.lost_competitor_id', 'lead_id.won_status', 'competitor_id')
    def _compute_is_winner(self):
        """Flag the competitor that won the opportunity we lost."""
        for line in self:
            line.is_winner = line.lead_id.won_status == 'lost' and line.lead_id.lost_competitor_id == line.competitor_id
