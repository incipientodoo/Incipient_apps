from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    fai_inspector_id = fields.Many2one(related='company_id.fai_inspector_id', readonly=False)
    fai_schedule_activity = fields.Boolean(related='company_id.fai_schedule_activity', readonly=False)
