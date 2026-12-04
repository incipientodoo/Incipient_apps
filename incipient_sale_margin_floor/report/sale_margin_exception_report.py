from odoo import fields, models

from ..models.sale_margin_approval import APPROVAL_STATE, MARGIN_FLOOR_SOURCE


class SaleMarginExceptionReport(models.Model):
    _name = 'sale.margin.exception.report'
    _description = 'Margin Exception Analysis'
    _auto = False
    _order = 'request_date desc, id desc'
    _rec_name = 'approval_id'
    _depends = {
        'sale.margin.approval': ['order_id', 'company_id', 'partner_id', 'salesperson_id', 'team_id',
                                 'requested_by_id', 'request_date', 'reason_id', 'state', 'approver_id',
                                 'decision_date'],
        'sale.margin.approval.line': ['approval_id', 'product_id', 'categ_id', 'quantity', 'unit_price',
                                      'unit_cost', 'margin_percent', 'floor_percent', 'floor_source', 'status',
                                      'shortfall_amount'],
    }

    approval_id = fields.Many2one('sale.margin.approval', readonly=True)
    order_id = fields.Many2one('sale.order', string='Quotation', readonly=True)
    request_date = fields.Datetime(string='Requested On', readonly=True)
    decision_date = fields.Datetime(string='Decided On', readonly=True)
    state = fields.Selection(APPROVAL_STATE, string='Status', readonly=True)
    salesperson_id = fields.Many2one('res.users', readonly=True)
    team_id = fields.Many2one('crm.team', string='Sales Team', readonly=True)
    partner_id = fields.Many2one('res.partner', string='Customer', readonly=True)
    approver_id = fields.Many2one('res.users', string='Decided By', readonly=True)
    reason_id = fields.Many2one('sale.margin.approval.reason', readonly=True)
    product_id = fields.Many2one('product.product', readonly=True)
    categ_id = fields.Many2one('product.category', string='Product Category', readonly=True)
    company_id = fields.Many2one('res.company', readonly=True)
    currency_id = fields.Many2one('res.currency', readonly=True)
    floor_source = fields.Selection(MARGIN_FLOOR_SOURCE, string='Floor From', readonly=True)
    status = fields.Selection([('below', 'Below Floor'), ('cost_missing', 'Cost Missing')], string='Issue',
                              readonly=True)
    quantity = fields.Float(digits='Product Unit', readonly=True)
    revenue = fields.Monetary(readonly=True, help='Net price x quantity, in company currency.')
    cost = fields.Monetary(readonly=True)
    margin = fields.Monetary(readonly=True)
    margin_percent = fields.Float(string='Margin (%)', digits=(16, 2), readonly=True, aggregator='avg')
    floor_percent = fields.Float(string='Minimum Margin (%)', digits=(16, 2), readonly=True, aggregator='avg')
    shortfall_amount = fields.Monetary(string='Margin Shortfall', readonly=True)
    line_count = fields.Integer(string='# Lines', readonly=True)

    @property
    def _table_query(self):
        """SQL of the analysis: one row per flagged approval line, with its approval and company currency."""
        return """
            SELECT l.id AS id,
                   a.id AS approval_id,
                   a.order_id AS order_id,
                   a.request_date AS request_date,
                   a.decision_date AS decision_date,
                   a.state AS state,
                   a.salesperson_id AS salesperson_id,
                   a.team_id AS team_id,
                   a.partner_id AS partner_id,
                   a.approver_id AS approver_id,
                   a.reason_id AS reason_id,
                   l.product_id AS product_id,
                   l.categ_id AS categ_id,
                   a.company_id AS company_id,
                   c.currency_id AS currency_id,
                   l.floor_source AS floor_source,
                   l.status AS status,
                   l.quantity AS quantity,
                   COALESCE(l.unit_price, 0) * l.quantity AS revenue,
                   COALESCE(l.unit_cost, 0) * l.quantity AS cost,
                   (COALESCE(l.unit_price, 0) - COALESCE(l.unit_cost, 0)) * l.quantity AS margin,
                   l.margin_percent AS margin_percent,
                   l.floor_percent AS floor_percent,
                   COALESCE(l.shortfall_amount, 0) AS shortfall_amount,
                   1 AS line_count
              FROM sale_margin_approval_line l
              JOIN sale_margin_approval a ON a.id = l.approval_id
              JOIN res_company c ON c.id = a.company_id
        """
