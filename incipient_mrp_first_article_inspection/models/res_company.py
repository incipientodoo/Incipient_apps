from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    fai_inspector_id = fields.Many2one(
        'res.users', string='Default FAI Inspector',
        help='Assigned to new first-article inspections and receives the inspection activity. '
             'When empty, the responsible of the manufacturing order is used.')
    fai_schedule_activity = fields.Boolean(
        string='Schedule FAI Activities', default=True,
        help='Schedule an activity for the inspector when an FAI is created and for the manufacturing '
             'order responsible when a drawing revision is missing.')
