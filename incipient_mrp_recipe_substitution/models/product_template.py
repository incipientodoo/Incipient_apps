from odoo import fields, models


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    allergen_ids = fields.Many2many(
        'mrp.allergen', 'product_template_mrp_allergen_rel', 'product_tmpl_id', 'allergen_id',
        string='Allergens',
        help='Allergens contained in this product. A substitute component is blocked on a manufacturing order '
             'when it would introduce an allergen that is neither declared on the finished product nor present '
             'in its original components.')
