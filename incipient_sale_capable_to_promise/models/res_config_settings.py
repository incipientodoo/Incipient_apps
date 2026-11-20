from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    ctp_max_bom_depth = fields.Integer(related='company_id.ctp_max_bom_depth', readonly=False)
    ctp_include_unplanned_load = fields.Boolean(related='company_id.ctp_include_unplanned_load', readonly=False)
    ctp_auto_commitment_date = fields.Boolean(related='company_id.ctp_auto_commitment_date', readonly=False)
