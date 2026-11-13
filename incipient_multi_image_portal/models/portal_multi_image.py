# -*- coding: utf-8 -*-
from odoo import models, fields, api

class PortalMultiImage(models.Model):
    _name = 'portal.multi.image'
    _description = 'Portal Multi Image Gallery'

    name = fields.Char(string='Name', required=True)
    image_1920 = fields.Image("Image", max_width=1920, max_height=1920)
    res_model = fields.Char(string='Resource Model', required=True, index=True)
    res_id = fields.Integer(string='Resource ID', required=True, index=True)
    
    @api.model
    def create(self, vals):
        # We could link this to ir.attachment if we wanted to
        return super(PortalMultiImage, self).create(vals)
