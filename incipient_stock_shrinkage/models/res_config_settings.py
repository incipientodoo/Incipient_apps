from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    stock_adjustment_approval = fields.Boolean(related='company_id.stock_adjustment_approval', readonly=False)
    stock_adjustment_threshold = fields.Monetary(related='company_id.stock_adjustment_threshold', readonly=False)
    stock_adjustment_manager_bypass = fields.Boolean(
        related='company_id.stock_adjustment_manager_bypass', readonly=False)
