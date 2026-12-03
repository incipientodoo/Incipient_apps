from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    dispatch_frozen_horizon = fields.Float(related='company_id.dispatch_frozen_horizon', readonly=False)
    dispatch_default_rule = fields.Selection(related='company_id.dispatch_default_rule', readonly=False)
