from odoo import models


class StockRule(models.Model):
    _inherit = 'stock.rule'

    def _update_purchase_order_line(self, product_id, product_qty, product_uom, company_id, values, line):
        """When Replenishment adds quantity to an RFQ line on which the buyer chose
        a vendor price line, keep that line and its price instead of the price
        standard Odoo selects for the order date."""
        res = super()._update_purchase_order_line(product_id, product_qty, product_uom, company_id, values, line)
        if line.vendor_pricelist_manual and line.vendor_pricelist_id \
                and not line._is_vendor_pricelist_locked() \
                and line._is_vendor_pricelist_allowed(line.vendor_pricelist_id):
            if 'product_uom_id' in res:
                # Keep the line's unit: convert the new total back to it.
                res['product_qty'] = res['product_uom_id']._compute_quantity(
                    res['product_qty'], line.product_uom_id, rounding_method='HALF-UP')
                del res['product_uom_id']
            price_unit = line._get_vendor_pricelist_price_unit()
            res['price_unit'] = price_unit
            res['technical_price_unit'] = price_unit
        return res
