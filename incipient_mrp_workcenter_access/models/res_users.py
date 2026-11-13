# -*- coding: utf-8 -*-

from odoo import models, fields

class ResUsers(models.Model):
    _inherit = 'res.users'

    workcenter_ids = fields.Many2many(
        'mrp.workcenter',
        string='Assigned Work Centers',
        help='Work centers this user is authorized to operate.'
    )
