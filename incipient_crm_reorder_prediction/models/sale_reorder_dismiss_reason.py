from odoo import fields, models


class SaleReorderDismissReason(models.Model):
    _name = 'sale.reorder.dismiss.reason'
    _description = 'Reorder Dismiss Reason'
    _order = 'sequence, id'

    name = fields.Char('Reason', required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
