from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    customs_auto_validate_landed_cost = fields.Boolean(
        related='company_id.customs_auto_validate_landed_cost', readonly=False)
    customs_bill_tolerance = fields.Monetary(
        related='company_id.customs_bill_tolerance', readonly=False, currency_field='company_currency_id')
