from odoo import fields, models

DISPATCH_RULES = [
    ('edd', 'Earliest Due Date'),
    ('priority', 'Customer Priority'),
    ('cr', 'Critical Ratio'),
    ('spt', 'Shortest Processing Time'),
]


class ResCompany(models.Model):
    _inherit = 'res.company'

    dispatch_frozen_horizon = fields.Float(
        string='Frozen Horizon (hours)', default=24.0,
        help='Work orders that start before now plus this number of hours are never re-sequenced.')
    dispatch_default_rule = fields.Selection(
        DISPATCH_RULES, string='Default Dispatch Rule', default='edd', required=True)
