from odoo import fields, models

from ..models.purchase_target_price import PPV_STATUS


class PurchasePpvReport(models.Model):
    _name = 'purchase.ppv.report'
    _description = 'Purchase Price Variance Analysis'
    _auto = False
    _order = 'date desc, id desc'
    _rec_name = 'move_id'
    _depends = {
        'account.move': ['invoice_date', 'date', 'move_type', 'commercial_partner_id', 'invoice_user_id', 'state'],
        'account.move.line': ['move_id', 'product_id', 'company_id', 'company_currency_id', 'display_type',
                              'purchase_line_id', 'ppv_uom_id', 'ppv_status', 'ppv_qty', 'ppv_billed_price',
                              'ppv_target_id', 'ppv_target_price', 'ppv_variance_total', 'ppv_po_variance_total',
                              'ppv_variance_percent'],
        'purchase.order.line': ['order_id'],
        'purchase.order': ['user_id'],
        'product.product': ['product_tmpl_id'],
        'product.template': ['categ_id'],
    }

    date = fields.Date(string='Bill Date', readonly=True)
    move_id = fields.Many2one('account.move', string='Vendor Bill', readonly=True)
    move_type = fields.Selection([('in_invoice', 'Vendor Bill'), ('in_refund', 'Vendor Refund')],
                                 string='Type', readonly=True)
    purchase_order_id = fields.Many2one('purchase.order', readonly=True)
    product_id = fields.Many2one('product.product', readonly=True)
    product_tmpl_id = fields.Many2one('product.template', string='Product Template', readonly=True)
    categ_id = fields.Many2one('product.category', string='Product Category', readonly=True)
    partner_id = fields.Many2one('res.partner', string='Vendor', readonly=True)
    buyer_id = fields.Many2one('res.users', readonly=True)
    company_id = fields.Many2one('res.company', readonly=True)
    currency_id = fields.Many2one('res.currency', readonly=True)
    uom_id = fields.Many2one('uom.uom', string='Comparison Unit', readonly=True)
    status = fields.Selection(PPV_STATUS, string='Price Status', readonly=True)
    quantity = fields.Float(digits='Product Unit', readonly=True)
    billed_amount = fields.Monetary(readonly=True)
    target_amount = fields.Monetary(readonly=True,
                                    help='Quantity valued at target price (lines with a target only).')
    variance = fields.Monetary(string='Net Variance', readonly=True,
                               help='Billed minus target amount. Positive means paying more than target.')
    unfavourable_variance = fields.Monetary(readonly=True)
    favourable_variance = fields.Monetary(readonly=True,
                                          help='Savings against target, shown as a positive amount.')
    po_variance = fields.Monetary(string='Variance vs PO', readonly=True,
                                  help='Billed minus purchase order amount for the billed quantity.')
    variance_percent = fields.Float(string='Variance %', digits=(16, 2), readonly=True, aggregator=None)

    @property
    def _table_query(self):
        """SQL source of the variance analysis: one row per product line of posted vendor bills and refunds."""
        return """
            SELECT aml.id AS id,
                   COALESCE(am.invoice_date, am.date) AS date,
                   am.id AS move_id,
                   am.move_type AS move_type,
                   pol.order_id AS purchase_order_id,
                   aml.product_id AS product_id,
                   pp.product_tmpl_id AS product_tmpl_id,
                   pt.categ_id AS categ_id,
                   am.commercial_partner_id AS partner_id,
                   COALESCE(po.user_id, am.invoice_user_id) AS buyer_id,
                   aml.company_id AS company_id,
                   aml.company_currency_id AS currency_id,
                   aml.ppv_uom_id AS uom_id,
                   aml.ppv_status AS status,
                   aml.ppv_qty AS quantity,
                   aml.ppv_billed_price * aml.ppv_qty AS billed_amount,
                   CASE WHEN aml.ppv_target_id IS NOT NULL
                        THEN aml.ppv_target_price * aml.ppv_qty ELSE 0 END AS target_amount,
                   COALESCE(aml.ppv_variance_total, 0) AS variance,
                   CASE WHEN aml.ppv_status = 'unfavourable' THEN aml.ppv_variance_total ELSE 0 END
                        AS unfavourable_variance,
                   CASE WHEN aml.ppv_status = 'favourable' THEN -aml.ppv_variance_total ELSE 0 END
                        AS favourable_variance,
                   COALESCE(aml.ppv_po_variance_total, 0) AS po_variance,
                   COALESCE(aml.ppv_variance_percent, 0) AS variance_percent
              FROM account_move_line aml
              JOIN account_move am ON am.id = aml.move_id
              JOIN product_product pp ON pp.id = aml.product_id
              JOIN product_template pt ON pt.id = pp.product_tmpl_id
         LEFT JOIN purchase_order_line pol ON pol.id = aml.purchase_line_id
         LEFT JOIN purchase_order po ON po.id = pol.order_id
             WHERE am.state = 'posted'
               AND am.move_type IN ('in_invoice', 'in_refund')
               AND aml.display_type = 'product'
               AND aml.ppv_status IS NOT NULL
        """
