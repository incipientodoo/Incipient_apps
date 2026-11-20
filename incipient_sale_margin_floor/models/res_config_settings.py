from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    margin_floor_enabled = fields.Boolean(related='company_id.margin_floor_enabled', readonly=False)
