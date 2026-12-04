from odoo import api, fields, models
from odoo.exceptions import ValidationError


class ProductCategory(models.Model):
    _inherit = 'product.category'

    ppv_threshold_override = fields.Boolean(
        string='Own Variance Threshold',
        help='Use a specific purchase price variance approval threshold for products of this category '
             'instead of the company threshold.')
    ppv_approval_threshold = fields.Float(string='Variance Approval Threshold (%)', digits=(16, 2))

    @api.constrains('ppv_threshold_override', 'ppv_approval_threshold')
    def _check_ppv_approval_threshold(self):
        """Prevent a negative category-specific variance approval threshold."""
        if any(categ.ppv_threshold_override and categ.ppv_approval_threshold < 0 for categ in self):
            raise ValidationError(self.env._('The variance approval threshold cannot be negative.'))
