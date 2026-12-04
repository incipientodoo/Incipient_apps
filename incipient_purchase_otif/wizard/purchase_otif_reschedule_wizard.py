from markupsafe import Markup

from odoo import api, fields, models, _
from odoo.exceptions import UserError
from odoo.tools import format_date


class PurchaseOtifRescheduleWizard(models.TransientModel):
    _name = 'purchase.otif.reschedule.wizard'
    _description = 'Reschedule Purchase Lines'

    line_ids = fields.One2many('purchase.otif.reschedule.wizard.line', 'wizard_id', string='Lines')
    reason_id = fields.Many2one('purchase.otif.change.reason', required=True)
    note = fields.Text(string='Details', help='What the vendor told you, reference of the vendor message, ...')
    new_date = fields.Datetime(
        string='Set All To', help='Apply this expected date to every line below; you can still adjust each line.')

    @api.onchange('new_date')
    def _onchange_new_date(self):
        """Apply the "Set All To" date to every line of the wizard."""
        if self.new_date:
            self.line_ids.new_date_planned = self.new_date

    def action_apply(self):
        """Move the expected date of the changed lines with the chosen reason and post a summary on each order."""
        self.ensure_one()
        changes = self.line_ids.filtered(
            lambda wiz_line: wiz_line.new_date_planned
            and wiz_line.new_date_planned != wiz_line.purchase_line_id.date_planned)
        if not changes:
            raise UserError(_('Set a new expected date on at least one line.'))
        reason = self.note or self.reason_id.name
        for wiz_line in changes:
            line = wiz_line.purchase_line_id
            old = line.date_planned
            line.with_context(otif_change_reason=reason, otif_change_reason_id=self.reason_id.id).write(
                {'date_planned': wiz_line.new_date_planned})
            line.order_id.message_post(body=Markup(
                '<p>%s</p><ul><li>%s</li><li>%s</li><li>%s</li><li>%s</li></ul>') % (
                _('Expected date of %s rescheduled', line.product_id.display_name),
                _('From %(old)s to %(new)s', old=format_date(self.env, line._otif_local_date(old)),
                  new=format_date(self.env, line._otif_local_date(line.date_planned))),
                _('Confirmed date: %s', format_date(self.env, line.otif_confirmed_date) or _('not confirmed')),
                _('Reason: %s', self.reason_id.name),
                _('Details: %s', self.note or '-'),
            ))
        return {'type': 'ir.actions.act_window_close'}


class PurchaseOtifRescheduleWizardLine(models.TransientModel):
    _name = 'purchase.otif.reschedule.wizard.line'
    _description = 'Reschedule Purchase Line'

    wizard_id = fields.Many2one('purchase.otif.reschedule.wizard', required=True, ondelete='cascade')
    purchase_line_id = fields.Many2one('purchase.order.line', required=True,
                                       ondelete='cascade')
    order_id = fields.Many2one(related='purchase_line_id.order_id')
    product_id = fields.Many2one(related='purchase_line_id.product_id')
    otif_confirmed_date = fields.Date(related='purchase_line_id.otif_confirmed_date')
    date_planned = fields.Datetime(related='purchase_line_id.date_planned', string='Current Expected Date')
    new_date_planned = fields.Datetime(
        string='New Expected Date', compute='_compute_new_date_planned', store=True, readonly=False)

    @api.depends('purchase_line_id')
    def _compute_new_date_planned(self):
        """Start each wizard line from the current expected date of the purchase line."""
        for line in self:
            line.new_date_planned = line.purchase_line_id.date_planned
