from odoo import models
from odoo.tools import float_compare


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    def write(self, vals):
        """Re-check open quotation lines of these products when their category or product type changes."""
        res = super().write(vals)
        if {'categ_id', 'type'} & set(vals):
            self.env['sale.order.line']._margin_floor_refresh_open_lines(
                [('product_id.product_tmpl_id', 'in', self.ids)])
        return res


class ProductProduct(models.Model):
    _inherit = 'product.product'

    def write(self, vals):
        """Propagate a cost change to open quotation lines still on the old cost, so the floor check follows."""
        if 'standard_price' not in vals:
            return super().write(vals)
        # Odoo copies the product cost onto quotation lines once. When the product cost changes (manually or by
        # inventory valuation), refresh the cost of open quotation lines that still use the old product cost, so
        # their margin and floor check follow it. Costs edited by hand on a line are left as they are.
        lines = self.env['sale.order.line'].sudo().search([  # cost editors may have no access to sales
            ('product_id', 'in', self.ids), ('state', 'in', ('draft', 'sent'))])
        following = lines.filtered(lambda line: not float_compare(
            line.purchase_price,
            line._margin_floor_default_cost(line.product_id.with_company(line.company_id).standard_price),
            precision_digits=6))
        res = super().write(vals)
        for line in following:
            cost = line._margin_floor_default_cost(line.product_id.with_company(line.company_id).standard_price)
            if float_compare(cost, line.purchase_price, precision_digits=6):
                line.purchase_price = cost
        return res
