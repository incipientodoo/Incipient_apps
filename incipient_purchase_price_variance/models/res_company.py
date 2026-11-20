from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    ppv_approval_enabled = fields.Boolean(
        string='Price Variance Approval', default=True,
        help='Purchase orders with a line above the variance threshold need a purchasing manager approval.')
    ppv_approval_threshold = fields.Float(
        string='Variance Approval Threshold (%)', default=5.0, digits=(16, 2),
        help='A purchase order line whose price is more than this percentage above its target price '
             'requires approval. Can be overridden per product category.')
