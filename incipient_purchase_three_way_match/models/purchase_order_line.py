from odoo import models

PO_LINE_MATCH_FIELDS = {'price_unit', 'discount', 'product_qty', 'product_uom_id', 'qty_received', 'qty_received_manual'}


class PurchaseOrderLine(models.Model):
    _inherit = 'purchase.order.line'

    def write(self, vals):
        res = super().write(vals)
        if PO_LINE_MATCH_FIELDS.intersection(vals):
            bills = self.invoice_lines.move_id.filtered(lambda m: m.move_type == 'in_invoice')
            if bills:
                trigger = 'receipt' if {'qty_received', 'qty_received_manual'}.intersection(vals) else 'po'
                bills._match_sync(trigger)
        return res
