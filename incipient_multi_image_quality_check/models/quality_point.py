from odoo import models, fields

class QualityPoint(models.Model):
    _inherit = 'quality.point'

    minimum_pictures = fields.Integer(
        string='Minimum Pictures', 
        default=2,
        help="Minimum number of pictures required for 'Take Multiple Pictures' test type."
    )
