from odoo import api, fields, models
from odoo.exceptions import ValidationError


class CustomsEntryFee(models.Model):
    _name = 'incipient.customs.entry.fee'
    _description = 'US Customs Entry Fee'
    _order = 'entry_id, sequence, id'

    entry_id = fields.Many2one('incipient.customs.entry', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    fee_type_id = fields.Many2one('incipient.customs.fee.type', string='Fee', required=True, ondelete='restrict')
    rate = fields.Float(string='Rate %', digits=(16, 4))
    amount = fields.Monetary(required=True, default=0.0)
    currency_id = fields.Many2one(related='entry_id.currency_id', store=True)
    company_id = fields.Many2one(related='entry_id.company_id', store=True)
    note = fields.Char(string='Notes')

    @api.constrains('amount', 'rate')
    def _check_amount(self):
        for fee in self:
            if fee.amount < 0 or fee.rate < 0:
                raise ValidationError(self.env._("Fee amounts and rates cannot be negative."))

    @api.model_create_multi
    def create(self, vals_list):
        self.env['incipient.customs.entry'].browse(
            [vals['entry_id'] for vals in vals_list if vals.get('entry_id')])._check_lines_editable()
        return super().create(vals_list)

    def write(self, vals):
        self.entry_id._check_lines_editable()
        return super().write(vals)

    def unlink(self):
        self.entry_id._check_lines_editable()
        return super().unlink()
