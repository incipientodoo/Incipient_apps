from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    sale_version_suffix = fields.Char(related='company_id.sale_version_suffix', readonly=False)
