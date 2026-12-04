from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    ppv_approval_enabled = fields.Boolean(related='company_id.ppv_approval_enabled', readonly=False)
    ppv_approval_threshold = fields.Float(related='company_id.ppv_approval_threshold', readonly=False)
