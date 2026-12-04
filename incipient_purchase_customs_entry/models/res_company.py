from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    customs_auto_validate_landed_cost = fields.Boolean(
        string='Validate Customs Landed Costs Automatically',
        help="Validate the landed cost as soon as a customs entry is confirmed. Otherwise the landed cost is "
             "created in draft for the inventory/accounting team to validate.")
    customs_bill_tolerance = fields.Monetary(
        string='Broker Bill Tolerance', currency_field='currency_id',
        help="Differences between the entry total and the broker bill up to this amount do not raise a warning.")
