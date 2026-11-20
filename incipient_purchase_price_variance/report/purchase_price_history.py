from odoo import fields, models


class PurchasePriceHistory(models.Model):
    _name = 'purchase.price.history'
    _description = 'Purchase Price History'
    _auto = False
    _order = 'date desc, id desc'
    _rec_name = 'reference'
    _depends = {
        'purchase.target.price': ['product_id', 'product_tmpl_id', 'categ_id', 'partner_id', 'company_id',
                                  'uom_id', 'company_price', 'date_from', 'active'],
        'purchase.order': ['name', 'date_order', 'partner_id', 'state'],
        'purchase.order.line': ['order_id', 'product_id', 'company_id', 'display_type', 'ppv_uom_id',
                                'ppv_actual_price', 'ppv_qty', 'ppv_status'],
        'account.move': ['name', 'invoice_date', 'date', 'commercial_partner_id', 'state', 'move_type'],
        'account.move.line': ['move_id', 'product_id', 'company_id', 'company_currency_id', 'display_type',
                              'ppv_uom_id', 'ppv_billed_price', 'ppv_qty', 'ppv_status'],
        'product.product': ['product_tmpl_id'],
        'product.template': ['categ_id'],
    }

    date = fields.Date(readonly=True)
    source = fields.Selection([
        ('target', 'Target Price'),
        ('po', 'Purchase Order'),
        ('bill', 'Vendor Bill'),
    ], readonly=True)
    reference = fields.Char(readonly=True)
    product_id = fields.Many2one('product.product', readonly=True)
    product_tmpl_id = fields.Many2one('product.template', string='Product Template', readonly=True)
    categ_id = fields.Many2one('product.category', string='Product Category', readonly=True)
    partner_id = fields.Many2one('res.partner', string='Vendor', readonly=True)
    company_id = fields.Many2one('res.company', readonly=True)
    currency_id = fields.Many2one('res.currency', readonly=True)
    uom_id = fields.Many2one('uom.uom', string='Unit', readonly=True)
    price_unit = fields.Float(string='Unit Price', min_display_digits='Product Price', readonly=True, aggregator='avg',
                              help='In company currency, per unit shown.')
    quantity = fields.Float(digits='Product Unit', readonly=True)

    @property
    def _table_query(self):
        """SQL source of the price history: union of active targets, confirmed PO lines and posted bill lines."""
        # Ids are spread over three sources so they stay stable: 3n, 3n+1 and 3n+2.
        return """
            SELECT tp.id * 3 AS id,
                   tp.date_from AS date,
                   'target' AS source,
                   NULL AS reference,
                   tp.product_id, tp.product_tmpl_id, tp.categ_id,
                   tp.partner_id,
                   tp.company_id,
                   rc.currency_id AS currency_id,
                   tp.uom_id,
                   tp.company_price AS price_unit,
                   0 AS quantity
              FROM purchase_target_price tp
              JOIN res_company rc ON rc.id = tp.company_id
             WHERE tp.active
            UNION ALL
            SELECT pol.id * 3 + 1,
                   po.date_order::date,
                   'po',
                   po.name,
                   pol.product_id, pp.product_tmpl_id, pt.categ_id,
                   po.partner_id,
                   pol.company_id,
                   rc.currency_id,
                   pol.ppv_uom_id,
                   pol.ppv_actual_price,
                   pol.ppv_qty
              FROM purchase_order_line pol
              JOIN purchase_order po ON po.id = pol.order_id
              JOIN product_product pp ON pp.id = pol.product_id
              JOIN product_template pt ON pt.id = pp.product_tmpl_id
              JOIN res_company rc ON rc.id = pol.company_id
             WHERE po.state = 'purchase' AND pol.display_type IS NULL AND pol.ppv_status IS NOT NULL
            UNION ALL
            SELECT aml.id * 3 + 2,
                   COALESCE(am.invoice_date, am.date),
                   'bill',
                   am.name,
                   aml.product_id, pp.product_tmpl_id, pt.categ_id,
                   am.commercial_partner_id,
                   aml.company_id,
                   aml.company_currency_id,
                   aml.ppv_uom_id,
                   aml.ppv_billed_price,
                   aml.ppv_qty
              FROM account_move_line aml
              JOIN account_move am ON am.id = aml.move_id
              JOIN product_product pp ON pp.id = aml.product_id
              JOIN product_template pt ON pt.id = pp.product_tmpl_id
             WHERE am.state = 'posted' AND am.move_type = 'in_invoice'
               AND aml.display_type = 'product' AND aml.ppv_status IS NOT NULL
        """
