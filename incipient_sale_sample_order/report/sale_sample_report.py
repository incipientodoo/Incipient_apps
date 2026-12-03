from odoo import fields, models

from ..models.sale_order import SAMPLE_OUTCOME, SAMPLE_STAGE


class SaleSampleReport(models.Model):
    _name = 'sale.sample.report'
    _description = 'Sample Analysis'
    _auto = False
    _order = 'date desc'
    _rec_name = 'order_id'

    date = fields.Datetime(string='Sample Date', readonly=True)
    delivery_date = fields.Date(string='Delivered On', readonly=True)
    conversion_date = fields.Date(string='Converted On', readonly=True)
    order_id = fields.Many2one('sale.order', string='Sample', readonly=True)
    line_id = fields.Many2one('sale.order.line', string='Sample Line', readonly=True)
    product_id = fields.Many2one('product.product', string='Product', readonly=True)
    product_tmpl_id = fields.Many2one('product.template', string='Product Template', readonly=True)
    categ_id = fields.Many2one('product.category', string='Product Category', readonly=True)
    partner_id = fields.Many2one('res.partner', string='Customer', readonly=True)
    user_id = fields.Many2one('res.users', string='Salesperson', readonly=True)
    team_id = fields.Many2one('crm.team', string='Sales Team', readonly=True)
    opportunity_id = fields.Many2one('crm.lead', string='Opportunity', readonly=True)
    converted_order_id = fields.Many2one('sale.order', string='Converted By', readonly=True)
    outcome_reason_id = fields.Many2one('sale.sample.outcome.reason', string='Outcome Reason', readonly=True)
    company_id = fields.Many2one('res.company', string='Company', readonly=True)
    currency_id = fields.Many2one('res.currency', string='Currency', readonly=True)
    stage = fields.Selection(SAMPLE_STAGE, string='Sample Status', readonly=True)
    outcome = fields.Selection(SAMPLE_OUTCOME, string='Sample Outcome', readonly=True)
    approval_state = fields.Selection(
        [('not_required', 'Not Required'), ('to_approve', 'Waiting Approval'), ('approved', 'Approved'),
         ('rejected', 'Rejected')], string='Approval', readonly=True)
    quantity = fields.Float(string='Quantity', readonly=True)
    sample_count = fields.Integer(string='# Samples', readonly=True, aggregator='sum')
    converted_count = fields.Integer(string='# Converted', readonly=True, aggregator='sum')
    conversion_rate = fields.Float(
        string='Conversion Rate (%)', readonly=True, aggregator='avg',
        help='Share of sample lines converted into a paid order.')
    product_cost = fields.Monetary(string='Product Cost', readonly=True)
    shipping_cost = fields.Monetary(string='Shipping Cost', readonly=True)
    sample_cost = fields.Monetary(string='Sample Cost', readonly=True)
    converted_revenue = fields.Monetary(string='Converted Revenue', readonly=True)

    @property
    def _table_query(self):
        """One row per product line of a confirmed (not cancelled) sample order."""
        return """
            SELECT l.id AS id,
                   l.id AS line_id,
                   o.id AS order_id,
                   o.date_order AS date,
                   o.sample_delivery_date AS delivery_date,
                   l.sample_conversion_date AS conversion_date,
                   l.product_id AS product_id,
                   p.product_tmpl_id AS product_tmpl_id,
                   t.categ_id AS categ_id,
                   COALESCE(partner.commercial_partner_id, o.partner_id) AS partner_id,
                   o.user_id AS user_id,
                   o.team_id AS team_id,
                   o.opportunity_id AS opportunity_id,
                   l.sample_converted_order_id AS converted_order_id,
                   o.sample_outcome_reason_id AS outcome_reason_id,
                   o.company_id AS company_id,
                   company.currency_id AS currency_id,
                   o.sample_stage AS stage,
                   o.sample_outcome AS outcome,
                   o.sample_approval_state AS approval_state,
                   l.product_uom_qty AS quantity,
                   1 AS sample_count,
                   CASE WHEN l.sample_converted THEN 1 ELSE 0 END AS converted_count,
                   CASE WHEN l.sample_converted THEN 100.0 ELSE 0.0 END AS conversion_rate,
                   COALESCE(l.sample_line_cost, 0.0) AS product_cost,
                   COALESCE(l.sample_shipping_share, 0.0) AS shipping_cost,
                   COALESCE(l.sample_line_cost, 0.0) + COALESCE(l.sample_shipping_share, 0.0) AS sample_cost,
                   COALESCE(l.sample_converted_revenue, 0.0) AS converted_revenue
              FROM sale_order_line l
              JOIN sale_order o ON o.id = l.order_id
              JOIN res_company company ON company.id = o.company_id
              JOIN product_product p ON p.id = l.product_id
              JOIN product_template t ON t.id = p.product_tmpl_id
              LEFT JOIN res_partner partner ON partner.id = o.partner_id
             WHERE o.is_sample
               AND o.state = 'sale'
               AND l.display_type IS NULL
        """
