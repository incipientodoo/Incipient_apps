from odoo import fields, models


class SaleOrderVersionReason(models.Model):
    _name = 'sale.order.version.reason'
    _description = "Order Revision Reason"
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
