from odoo import api, fields, models
from odoo.tools import float_compare

from .purchase_target_price import PPV_STATUS

PPV_LINE_FIELDS = [
    'ppv_target_id', 'ppv_uom_id', 'ppv_qty', 'ppv_actual_price', 'ppv_target_price',
    'ppv_variance_unit', 'ppv_variance_total', 'ppv_variance_percent', 'ppv_status',
]


class PurchaseOrderLine(models.Model):
    _inherit = 'purchase.order.line'

    company_currency_id = fields.Many2one(related='company_id.currency_id', string='Company Currency')
    ppv_date_order = fields.Datetime(related='order_id.date_order', string='PO Order Date', store=True)
    ppv_target_id = fields.Many2one(
        'purchase.target.price', string='Target', compute='_compute_ppv', store=True, copy=False,
        help='Target price valid on the order date (a vendor-specific target wins over a general one).')
    ppv_uom_id = fields.Many2one(
        'uom.uom', string='Comparison Unit', compute='_compute_ppv', store=True,
        help='Unit of the target price; the purchase price and quantity are converted to it.')
    ppv_qty = fields.Float(string='Quantity (Comparison Unit)', digits='Product Unit',
                           compute='_compute_ppv', store=True)
    ppv_actual_price = fields.Float(
        string='Actual Unit Price', min_display_digits='Product Price', compute='_compute_ppv', store=True,
        help='Unit price after discount, in company currency and comparison unit.')
    ppv_target_price = fields.Float(
        string='Target Price', min_display_digits='Product Price', compute='_compute_ppv', store=True,
        help='Target unit price in company currency and comparison unit.')
    ppv_variance_unit = fields.Float(
        string='Variance / Unit', min_display_digits='Product Price', compute='_compute_ppv', store=True,
        help='Actual unit price minus target unit price. Positive means paying more than target.')
    ppv_variance_total = fields.Monetary(
        string='Total Variance', currency_field='company_currency_id', compute='_compute_ppv', store=True)
    ppv_variance_percent = fields.Float(
        string='Variance %', digits=(16, 2), compute='_compute_ppv', store=True, aggregator='avg')
    ppv_status = fields.Selection(PPV_STATUS, string='Price Status', compute='_compute_ppv', store=True)
    ppv_above_threshold = fields.Boolean(
        string='Needs Approval', compute='_compute_ppv_above_threshold',
        help='The price is above the target by more than the approval threshold.')

    @api.depends('product_id', 'product_qty', 'product_uom_id', 'price_unit', 'discount', 'display_type',
                 'order_id.date_order', 'order_id.partner_id', 'order_id.currency_id', 'company_id')
    def _compute_ppv(self):
        """Compare the discounted unit price with the target valid on the order date, in company currency and unit."""
        Target = self.env['purchase.target.price']
        for line in self:
            if line.display_type or not line.product_id or not line.company_id:
                line.update(dict.fromkeys(PPV_LINE_FIELDS, False))
                continue
            order = line.order_id
            date = fields.Date.to_date(order.date_order) or fields.Date.context_today(line)
            target = Target._ppv_find(line.product_id, date, order.partner_id, line.company_id)
            values = target._ppv_compare(
                line.product_id, line.price_unit * (1 - (line.discount or 0.0) / 100.0),
                order.currency_id, line.product_uom_id, line.product_qty, date, line.company_id)
            line.update({
                'ppv_target_id': values['target'].id,
                'ppv_uom_id': values['uom'].id,
                'ppv_qty': values['qty'],
                'ppv_actual_price': values['actual'],
                'ppv_target_price': values['target_price'],
                'ppv_variance_unit': values['variance'],
                'ppv_variance_total': values['variance_total'],
                'ppv_variance_percent': values['percent'],
                'ppv_status': values['status'],
            })

    @api.depends('ppv_status', 'ppv_variance_percent', 'product_id.categ_id', 'company_id')
    def _compute_ppv_above_threshold(self):
        """Flag unfavourable lines whose variance percentage exceeds the applicable approval threshold."""
        for line in self:
            line.ppv_above_threshold = (
                line.company_id.ppv_approval_enabled
                and line.ppv_status == 'unfavourable'
                and float_compare(line.ppv_variance_percent, line._ppv_threshold(), precision_digits=2) > 0
            )

    def _ppv_threshold(self):
        """Return the approval threshold: the nearest category override, else the company threshold."""
        self.ensure_one()
        category = self.product_id.categ_id
        while category and not category.ppv_threshold_override:
            category = category.parent_id
        if category:
            return category.ppv_approval_threshold
        return self.company_id.ppv_approval_threshold

    def _ppv_recompute(self):
        """Force a recomputation of the stored order line variance fields, e.g. after target prices changed."""
        for fname in PPV_LINE_FIELDS:
            self.env.add_to_compute(self._fields[fname], self)
        self._recompute_recordset(PPV_LINE_FIELDS)
