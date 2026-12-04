from odoo import fields, models


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    customs_entry_ids = fields.Many2many(
        'incipient.customs.entry', 'incipient_customs_entry_picking_rel', 'picking_id', 'entry_id',
        string='Customs Entries', copy=False)
    customs_entry_count = fields.Integer(compute='_compute_customs_entry_count')

    def _compute_customs_entry_count(self):
        for picking in self:
            picking.customs_entry_count = len(picking.customs_entry_ids)

    def action_view_customs_entries(self):
        self.ensure_one()
        return self.customs_entry_ids._get_customs_entries_action(
            {'default_picking_ids': [self.id], 'default_company_id': self.company_id.id})

    def action_create_customs_entry(self):
        self.ensure_one()
        return {
            'name': self.env._('New Customs Entry'),
            'type': 'ir.actions.act_window',
            'res_model': 'incipient.customs.entry',
            'view_mode': 'form',
            'views': [(False, 'form')],
            'context': {'default_picking_ids': [self.id], 'default_company_id': self.company_id.id},
        }
