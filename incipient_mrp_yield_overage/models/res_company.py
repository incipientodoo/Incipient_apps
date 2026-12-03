from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    yield_tolerance_control = fields.Boolean(
        string='Consumption Tolerance Control', default=True,
        help='Default for new bills of materials: compare actual with planned component consumption when a '
             'manufacturing order is completed and require supervisor approval above the tolerance.')
    yield_consumption_tolerance = fields.Float(
        string='Default Consumption Tolerance (%)', default=0.0, digits=(16, 2),
        help='Default over-consumption tolerance of new bills of materials, in percent of the planned '
             'consumption (overage included).')
