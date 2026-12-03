from odoo import _, api, fields, models
from odoo.exceptions import UserError


class SaleBlanketExtensionWizard(models.TransientModel):
    _name = 'sale.blanket.extension.wizard'
    _description = 'Extend Sales Agreement'

    agreement_id = fields.Many2one('sale.blanket.order', required=True, ondelete='cascade')
    current_date_end = fields.Date(related='agreement_id.date_end', string="Current End Date")
    remaining_qty = fields.Float(related='agreement_id.remaining_qty', string="Remaining Quantity")
    date_end = fields.Date(string="New End Date", required=True)
    reason = fields.Text(string="Reason", required=True)
    is_sale_manager = fields.Boolean(compute='_compute_is_sale_manager')

    def _compute_is_sale_manager(self):
        is_manager = self.env.user.has_group('sales_team.group_sale_manager')
        for wizard in self:
            wizard.is_sale_manager = is_manager

    def action_confirm(self):
        self.ensure_one()
        agreement = self.agreement_id
        if agreement.state not in ('confirmed', 'expired'):
            raise UserError(_("Only confirmed or expired agreements can be extended."))
        if self.date_end <= agreement.date_end:
            raise UserError(_("The new end date must be after the current end date (%s).", agreement.date_end))
        if self.date_end < fields.Date.context_today(self):
            raise UserError(_("The new end date cannot be in the past."))
        if self.env.user.has_group('sales_team.group_sale_manager'):
            agreement._apply_extension(self.date_end, self.reason)
            return {'type': 'ir.actions.act_window_close'}
        agreement.write({'extension_date_end': self.date_end, 'extension_reason': self.reason,
                         'extension_user_id': self.env.user.id})
        note = _("%(user)s requests extending %(agreement)s from %(old)s to %(new)s. Reason: %(reason)s",
                 user=self.env.user.name, agreement=agreement.name, old=agreement.date_end, new=self.date_end,
                 reason=self.reason)
        agreement.message_post(body=note)
        agreement._schedule_manager_activity(_("Approve agreement extension"), note)
        return {'type': 'ir.actions.act_window_close'}
