from odoo import fields, models


class PurchaseOtifChangeReason(models.Model):
    _name = 'purchase.otif.change.reason'
    _description = 'Expected Date Change Reason'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    supplier_caused = fields.Boolean(
        string='Caused by Supplier', default=True,
        help='Tick when this reason is the supplier\'s responsibility, to separate supplier-driven changes '
             'from changes requested by your own company in the change log.')
    active = fields.Boolean(default=True)
