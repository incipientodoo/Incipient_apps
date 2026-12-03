from odoo import fields, models


class MrpWorkorder(models.Model):
    _inherit = 'mrp.workorder'

    dispatch_sequence = fields.Integer(
        copy=False, readonly=True, aggregator=False,
        help='Position of this work order in its work center queue after the last confirmed dispatch schedule.')
    dispatch_schedule_id = fields.Many2one(
        'mrp.dispatch.schedule', copy=False, readonly=True, index='btree_not_null',
        help='Last confirmed dispatch schedule that planned this work order.')
