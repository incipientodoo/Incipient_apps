from odoo import api, fields, models
from odoo.exceptions import ValidationError


class ProductCategory(models.Model):
    _inherit = 'product.category'

    margin_floor_set = fields.Boolean(
        string='Set Minimum Margin',
        help='Define a minimum margin for this category. Without it, the category uses the minimum margin of '
             'its parent category.')
    margin_floor = fields.Float(
        string='Minimum Margin (%)', digits=(16, 2),
        help='Quotation lines of products in this category (and its sub-categories without their own floor) '
             'with a lower margin need a sales manager approval.')
    margin_floor_effective = fields.Float(
        string='Applied Minimum Margin (%)', digits=(16, 2), compute='_compute_margin_floor_effective',
        recursive=True)
    margin_floor_effective_categ_id = fields.Many2one(
        'product.category', string='Minimum Margin From', compute='_compute_margin_floor_effective', recursive=True,
        help='Category whose minimum margin applies: this category or the closest parent with a floor.')

    @api.depends('margin_floor_set', 'margin_floor', 'parent_id.margin_floor_effective',
                 'parent_id.margin_floor_effective_categ_id')
    def _compute_margin_floor_effective(self):
        """Resolve the minimum margin that applies to the category, inherited from the closest parent with a floor."""
        for categ in self:
            source = categ._margin_floor_source_category()
            categ.margin_floor_effective_categ_id = source
            categ.margin_floor_effective = source.margin_floor if source else 0.0

    def _margin_floor_source_category(self):
        """Return this category or its closest parent that defines a minimum margin."""
        self.ensure_one()
        categ = self
        while categ:
            if categ.margin_floor_set:
                return categ
            categ = categ.parent_id
        return self.browse()

    @api.constrains('margin_floor')
    def _check_margin_floor(self):
        """Ensure a category minimum margin is between -100% (included) and 100% (excluded)."""
        for categ in self:
            if categ.margin_floor_set and not -100.0 <= categ.margin_floor < 100.0:
                raise ValidationError(self.env._(
                    'The minimum margin of category %s must be at least -100%% and below 100%%.',
                    categ.display_name))

    def write(self, vals):
        """Re-check open quotation lines of this category tree when its floor or parent changes."""
        res = super().write(vals)
        if {'margin_floor_set', 'margin_floor', 'parent_id'} & set(vals):
            self.env['sale.order.line']._margin_floor_refresh_open_lines(
                [('product_id.categ_id', 'child_of', self.ids)])
        return res
