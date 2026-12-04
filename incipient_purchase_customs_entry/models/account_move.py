from odoo import fields, models


class AccountMove(models.Model):
    _inherit = 'account.move'

    customs_entry_ids = fields.One2many('incipient.customs.entry', 'broker_bill_id', string='Customs Entries')
    customs_entry_count = fields.Integer(compute='_compute_customs_entry_count')

    def _compute_customs_entry_count(self):
        for move in self:
            move.customs_entry_count = len(move.customs_entry_ids)

    def action_view_customs_entries(self):
        self.ensure_one()
        return self.customs_entry_ids._get_customs_entries_action(
            {'default_broker_bill_id': self.id, 'default_broker_id': self.partner_id.id,
             'default_company_id': self.company_id.id})
