from odoo import api, fields, models

from .purchase_target_price import PPV_STATUS

PPV_BILL_FIELDS = [
    'ppv_target_id', 'ppv_uom_id', 'ppv_qty', 'ppv_billed_price', 'ppv_target_price', 'ppv_po_price',
    'ppv_variance_unit', 'ppv_variance_total', 'ppv_variance_percent', 'ppv_po_variance_unit',
    'ppv_po_variance_total', 'ppv_status',
]


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    ppv_target_id = fields.Many2one(
        'purchase.target.price', string='Target', compute='_compute_ppv', store=True, copy=False,
        help='Target valid on the purchase order date (bill date for bills without purchase order).')
    ppv_uom_id = fields.Many2one('uom.uom', string='Comparison Unit', compute='_compute_ppv', store=True)
    ppv_qty = fields.Float(
        string='Quantity (Comparison Unit)', digits='Product Unit', compute='_compute_ppv', store=True,
        help='Billed quantity in the comparison unit; negative on refunds.')
    ppv_billed_price = fields.Float(
        string='Billed Unit Price', min_display_digits='Product Price', compute='_compute_ppv', store=True,
        help='Billed unit price after discount, in company currency and comparison unit.')
    ppv_target_price = fields.Float(string='Target Price', min_display_digits='Product Price', compute='_compute_ppv',
                                    store=True)
    ppv_po_price = fields.Float(
        string='PO Unit Price', min_display_digits='Product Price', compute='_compute_ppv', store=True,
        help='Purchase order unit price after discount, in company currency and comparison unit.')
    ppv_variance_unit = fields.Float(
        string='Variance vs Target / Unit', min_display_digits='Product Price', compute='_compute_ppv', store=True)
    ppv_variance_total = fields.Monetary(
        string='Variance vs Target', currency_field='company_currency_id', compute='_compute_ppv', store=True)
    ppv_variance_percent = fields.Float(
        string='Variance vs Target %', digits=(16, 2), compute='_compute_ppv', store=True, aggregator='avg')
    ppv_po_variance_unit = fields.Float(
        string='Variance vs PO / Unit', min_display_digits='Product Price', compute='_compute_ppv', store=True)
    ppv_po_variance_total = fields.Monetary(
        string='Variance vs PO', currency_field='company_currency_id', compute='_compute_ppv', store=True)
    ppv_status = fields.Selection(PPV_STATUS, string='Price Status', compute='_compute_ppv', store=True)

    @api.depends('product_id', 'quantity', 'product_uom_id', 'price_unit', 'discount', 'display_type',
                 'currency_id', 'purchase_line_id', 'move_id.move_type', 'move_id.invoice_date',
                 'move_id.date', 'move_id.partner_id')
    def _compute_ppv(self):
        """Compare billed unit prices with the target valid on the PO date (or bill date) and with the PO price."""
        Target = self.env['purchase.target.price']
        for line in self:
            move = line.move_id
            if (move.move_type not in ('in_invoice', 'in_refund') or line.display_type != 'product'
                    or not line.product_id or not line.company_id):
                line.update(dict.fromkeys(PPV_BILL_FIELDS, False))
                continue
            bill_date = move.invoice_date or move.date or fields.Date.context_today(line)
            po_line = line.purchase_line_id
            target_date = fields.Date.to_date(po_line.order_id.date_order) if po_line else bill_date
            target = Target._ppv_find(line.product_id, target_date, move.partner_id, line.company_id)
            sign = -1 if move.move_type == 'in_refund' else 1
            values = target._ppv_compare(
                line.product_id, line.price_unit * (1 - (line.discount or 0.0) / 100.0), line.currency_id,
                line.product_uom_id, sign * line.quantity, bill_date, line.company_id)
            po_price = po_variance = po_variance_total = 0.0
            if po_line and values['status'] != 'uom_mismatch':
                po_values = target._ppv_compare(
                    po_line.product_id, po_line.price_unit * (1 - (po_line.discount or 0.0) / 100.0),
                    po_line.currency_id, po_line.product_uom_id, 0.0, bill_date, line.company_id)
                if po_values['uom'] == values['uom']:
                    po_price = po_values['actual']
                    po_variance = values['actual'] - po_price
                    po_variance_total = line.company_currency_id.round(po_variance * values['qty'])
            line.update({
                'ppv_target_id': values['target'].id,
                'ppv_uom_id': values['uom'].id,
                'ppv_qty': values['qty'],
                'ppv_billed_price': values['actual'],
                'ppv_target_price': values['target_price'],
                'ppv_po_price': po_price,
                'ppv_variance_unit': values['variance'],
                'ppv_variance_total': values['variance_total'],
                'ppv_variance_percent': values['percent'],
                'ppv_po_variance_unit': po_variance,
                'ppv_po_variance_total': po_variance_total,
                'ppv_status': values['status'],
            })

    def _ppv_recompute(self):
        """Force a recomputation of the stored bill variance fields, e.g. after target prices changed."""
        for fname in PPV_BILL_FIELDS:
            self.env.add_to_compute(self._fields[fname], self)
        self._recompute_recordset(PPV_BILL_FIELDS)
