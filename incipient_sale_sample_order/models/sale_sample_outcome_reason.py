from odoo import fields, models


class SaleSampleOutcomeReason(models.Model):
    _name = 'sale.sample.outcome.reason'
    _description = 'Sample Outcome Reason'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    outcome = fields.Selection(
        [('not_converted', 'Not Converted'), ('still_testing', 'Still Testing'), ('both', 'Both')],
        string='Used For', required=True, default='not_converted',
        help='Outcome for which the reason can be selected.')
    description = fields.Text()
