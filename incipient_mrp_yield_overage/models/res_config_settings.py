from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    yield_tolerance_control = fields.Boolean(related='company_id.yield_tolerance_control', readonly=False)
    yield_consumption_tolerance = fields.Float(related='company_id.yield_consumption_tolerance', readonly=False)
