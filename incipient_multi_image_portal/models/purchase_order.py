from odoo import models, fields

class PurchaseOrder(models.Model):
    _inherit = 'purchase.order'

    portal_image_count = fields.Integer(compute='_compute_portal_image_count')

    def _compute_portal_image_count(self):
        for order in self:
            count = self.env['portal.multi.image'].sudo().search_count([
                ('res_model', '=', 'purchase.order.line'),
                ('res_id', 'in', order.order_line.ids)
            ])
            order.portal_image_count = count

    def action_view_portal_images(self):
        self.ensure_one()
        return {
            'name': 'Portal Images',
            'type': 'ir.actions.act_window',
            'res_model': 'portal.multi.image',
            'view_mode': 'kanban',
            'domain': [('res_model', '=', 'purchase.order.line'), ('res_id', 'in', self.order_line.ids)],
            'context': {'default_res_model': 'purchase.order.line', 'create': False}
        }

class PurchaseOrderLine(models.Model):
    _inherit = 'purchase.order.line'

    portal_image_count = fields.Integer(compute='_compute_portal_image_count')

    def _compute_portal_image_count(self):
        for line in self:
            count = self.env['portal.multi.image'].sudo().search_count([
                ('res_model', '=', 'purchase.order.line'),
                ('res_id', '=', line.id)
            ])
            line.portal_image_count = count

    def action_view_portal_images(self):
        self.ensure_one()
        return {
            'name': 'Portal Images',
            'type': 'ir.actions.act_window',
            'res_model': 'portal.multi.image',
            'view_mode': 'kanban',
            'domain': [('res_model', '=', 'purchase.order.line'), ('res_id', '=', self.id)],
            'context': {'default_res_model': 'purchase.order.line', 'default_res_id': self.id, 'create': False},
            'target': 'new',
        }
