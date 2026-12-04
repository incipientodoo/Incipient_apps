from odoo import fields, models


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    reorder_excluded = fields.Boolean(
        'Exclude from Reorder Prediction',
        help='No reorder prediction and no follow-up for this product.')

    def write(self, vals):
        """ Update the exclusion of the predictions of these products when their exclusion flag changes. """
        res = super().write(vals)
        if 'reorder_excluded' in vals:
            self.env['sale.reorder.prediction'].sudo().search(  # every salesperson's predictions of the products
                [('product_id.product_tmpl_id', 'in', self.ids)])._update_exclusion()
        return res


class ProductCategory(models.Model):
    _inherit = 'product.category'

    reorder_excluded = fields.Boolean(
        'Exclude from Reorder Prediction',
        help='No reorder prediction and no follow-up for the products of this category and its subcategories.')

    def write(self, vals):
        """ Update the exclusion of the predictions of these categories' products when exclusion or parent changes. """
        res = super().write(vals)
        if 'reorder_excluded' in vals or 'parent_id' in vals:
            self.env['sale.reorder.prediction'].sudo().search(  # every salesperson's predictions in the categories
                [('product_id.categ_id', 'child_of', self.ids)])._update_exclusion()
        return res

    def _is_reorder_excluded(self):
        """ True when this category or one of its parents is excluded. """
        self.ensure_one()
        parent_ids = [int(cid) for cid in self.parent_path.split('/') if cid] if self.parent_path else self.ids
        return any(self.browse(parent_ids).mapped('reorder_excluded'))
