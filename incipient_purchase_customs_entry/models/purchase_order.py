from odoo import fields, models


class PurchaseOrder(models.Model):
    _inherit = 'purchase.order'

    customs_entry_count = fields.Integer(compute='_compute_customs_entry_count')

    def _get_customs_entries(self):
        self.ensure_one()
        return self.env['incipient.customs.entry'].search([('picking_ids', 'in', self.picking_ids.ids)]) \
            if self.picking_ids else self.env['incipient.customs.entry']

    def _compute_customs_entry_count(self):
        for order in self:
            order.customs_entry_count = len(order._get_customs_entries()) if order.id else 0

    def action_view_customs_entries(self):
        self.ensure_one()
        receipts = self.picking_ids.filtered(lambda p: p.picking_type_code == 'incoming' and p.state == 'done')
        return self._get_customs_entries()._get_customs_entries_action(
            {'default_picking_ids': receipts.ids, 'default_company_id': self.company_id.id})
