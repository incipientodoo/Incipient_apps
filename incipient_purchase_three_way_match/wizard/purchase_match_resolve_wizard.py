from odoo import api, fields, models
from odoo.exceptions import UserError

from ..models.purchase_match_exception import OPEN_STATES

RESOLUTION_ACTIONS = [
    ('accept', 'Accept the variance'),
    ('credit_note', 'Request a credit note'),
    ('correct', 'Correct the bill'),
    ('wait_receipt', 'Wait for the goods'),
]


class PurchaseMatchResolveWizard(models.TransientModel):
    _name = 'purchase.match.resolve.wizard'
    _description = 'Resolve Three-Way Match Exception'

    bill_id = fields.Many2one('account.move', string='Vendor Bill', required=True, readonly=True)
    exception_ids = fields.Many2many(
        'purchase.match.exception', string='Exceptions', required=True,
        domain="[('bill_id', '=', bill_id), ('state', 'in', %s)]" % (list(OPEN_STATES),))
    action = fields.Selection(RESOLUTION_ACTIONS, string='Resolution', required=True, default='accept')
    reason = fields.Text(string='Reason')
    is_approver = fields.Boolean(compute='_compute_is_approver')
    has_qty_exception = fields.Boolean(compute='_compute_exception_flags')
    only_not_received = fields.Boolean(compute='_compute_exception_flags')
    amount_at_risk = fields.Monetary(compute='_compute_exception_flags', currency_field='currency_id')
    currency_id = fields.Many2one(related='bill_id.company_currency_id')
    action_help = fields.Text(compute='_compute_action_help')

    def _compute_is_approver(self):
        is_approver = self.env['purchase.match.exception']._is_approver()
        for wizard in self:
            wizard.is_approver = is_approver

    @api.depends('exception_ids')
    def _compute_exception_flags(self):
        for wizard in self:
            types = set(wizard.exception_ids.mapped('exception_type'))
            wizard.has_qty_exception = bool(types & {'not_received', 'over_billed'})
            wizard.only_not_received = types == {'not_received'}
            wizard.amount_at_risk = sum(wizard.exception_ids.mapped('amount_at_risk'))

    @api.depends('action', 'is_approver', 'bill_id.state')
    def _compute_action_help(self):
        env = self.env
        for wizard in self:
            if wizard.action == 'accept':
                wizard.action_help = (
                    env._('The variance is accepted with your approval: the lines become Matched and the '
                          'acceptance is logged. A larger variance later raises a new exception.')
                    if wizard.is_approver else
                    env._('You do not have approval rights: the acceptance is sent to a variance approver and '
                          'the exception waits for approval.'))
            elif wizard.action == 'credit_note':
                wizard.action_help = env._(
                    'The exception waits for a vendor credit note on this bill. It is resolved automatically when '
                    'a posted credit note reversing this bill covers the amount at risk.')
            elif wizard.action == 'correct':
                wizard.action_help = env._(
                    'The bill is reset to draft (if posted) so that quantities or prices can be corrected. The '
                    'match is re-checked when the bill is saved.')
            else:
                wizard.action_help = env._(
                    'The exception waits for the missing goods. It is resolved automatically when the remaining '
                    'quantity is received.')

    def action_confirm(self):
        self.ensure_one()
        exceptions = self.exception_ids.filtered(lambda e: e.state in OPEN_STATES and e.bill_id == self.bill_id)
        if not exceptions:
            raise UserError(self.env._('Select at least one open exception of this bill.'))
        exceptions._check_can_resolve()
        bill = self.bill_id
        reason = (self.reason or '').strip()
        if self.action == 'accept':
            if not reason:
                raise UserError(self.env._('Give the reason for accepting the variance.'))
            if self.is_approver:
                bill._match_accept_exceptions(exceptions, reason)
                return {'type': 'ir.actions.act_window_close'}
            exceptions.sudo().write({'state': 'to_approve', 'reason': reason, 'requested_by_id': self.env.user.id})
            exceptions._log('acceptance_requested', reason)
            approver = bill.company_id.match_approver_id
            if approver:
                bill.sudo().activity_schedule(
                    'incipient_purchase_three_way_match.mail_activity_type_match_approval',
                    user_id=approver.id,
                    summary=self.env._('Approve accepting the match variance on %s', bill.display_name),
                    note=reason)
            bill.sudo().message_post(body=self.env._(
                'Acceptance of %(refs)s requested by %(user)s: %(reason)s',
                refs=', '.join(exceptions.mapped('name')), user=self.env.user.name, reason=reason))
            return {'type': 'ir.actions.act_window_close'}
        if self.action == 'credit_note':
            exceptions.sudo().write({'state': 'credit_note_requested', 'reason': reason or False})
            exceptions._log('credit_note_requested', reason or False)
            bill.sudo().message_post(body=self.env._(
                'Credit note requested from the vendor for %(refs)s.%(reason)s',
                refs=', '.join(exceptions.mapped('name')), reason=(' ' + reason) if reason else ''))
            return {'type': 'ir.actions.act_window_close'}
        if self.action == 'wait_receipt':
            if exceptions.filtered(lambda e: e.exception_type != 'not_received'):
                raise UserError(self.env._('Only "Quantity Not Received" exceptions can wait for the goods.'))
            exceptions.sudo().write({'state': 'waiting_receipt', 'reason': reason or False})
            exceptions._log('waiting_receipt', reason or False)
            bill.sudo().message_post(body=self.env._(
                'Waiting for the remaining goods to resolve %s.', ', '.join(exceptions.mapped('name'))))
            return {'type': 'ir.actions.act_window_close'}
        # correct the bill
        if not self.env.user.has_group('account.group_account_invoice'):
            raise UserError(self.env._('Only accounting users can correct a vendor bill.'))
        exceptions._log('correction', reason or False)
        if bill.state == 'posted':
            bill.button_draft()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'account.move',
            'res_id': bill.id,
            'views': [(False, 'form')],
            'target': 'current',
        }
