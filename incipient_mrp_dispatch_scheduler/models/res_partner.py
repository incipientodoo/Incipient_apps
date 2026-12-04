from odoo import fields, models

DISPATCH_PRIORITIES = [
    ('1', 'Low'),
    ('2', 'Normal'),
    ('3', 'High'),
    ('4', 'Critical'),
]


class ResPartner(models.Model):
    _inherit = 'res.partner'

    dispatch_priority = fields.Selection(
        DISPATCH_PRIORITIES, string='Customer Priority',
        help='Used by the customer-priority dispatch rule to sequence manufacturing work orders. '
             'Copied to new sales orders, where it can be overridden.')
