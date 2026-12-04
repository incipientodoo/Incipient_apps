from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

EXCEPTION_TYPES = [
    ('not_received', 'Quantity Not Received'),
    ('over_billed', 'Over-billed Quantity'),
    ('price', 'Price Above PO'),
]

EXCEPTION_STATES = [
    ('open', 'Open'),
    ('waiting_receipt', 'Waiting for Receipt'),
    ('credit_note_requested', 'Credit Note Requested'),
    ('to_approve', 'Acceptance to Approve'),
    ('resolved', 'Resolved'),
    ('cancelled', 'Cancelled'),
]

OPEN_STATES = ('open', 'waiting_receipt', 'credit_note_requested', 'to_approve')

RESOLUTIONS = [
    ('accepted', 'Variance Accepted'),
    ('credit_note', 'Credit Note Received'),
    ('corrected', 'Bill Corrected'),
    ('received', 'Goods Received'),
    ('po_updated', 'Purchase Order Updated'),
    ('recheck', 'Matched on Re-check'),
]

LOG_EVENTS = [
    ('opened', 'Exception Opened'),
    ('updated', 'Amount Updated'),
    ('waiting_receipt', 'Waiting for Receipt'),
    ('credit_note_requested', 'Credit Note Requested'),
    ('credit_note_short', 'Credit Note Insufficient'),
    ('correction', 'Bill Correction Started'),
    ('acceptance_requested', 'Acceptance Requested'),
    ('acceptance_rejected', 'Acceptance Rejected'),
    ('reopened', 'Reopened'),
    ('reassigned', 'Owner Changed'),
    ('resolved', 'Resolved'),
    ('cancelled', 'Cancelled'),
]


class PurchaseMatchException(models.Model):
    _name = 'purchase.match.exception'
    _description = 'Three-Way Match Exception'
    _order = 'date_opened desc, id desc'
    _rec_name = 'name'

    name = fields.Char(string='Reference', required=True, readonly=True, copy=False, default='/')
    bill_id = fields.Many2one('account.move', string='Vendor Bill', required=True, ondelete='cascade', index=True,
                              readonly=True)
    company_id = fields.Many2one(related='bill_id.company_id', store=True, index=True)
    partner_id = fields.Many2one(related='bill_id.commercial_partner_id', string='Vendor', store=True)
    bill_state = fields.Selection(related='bill_id.state', string='Bill Status')
    bill_payment_state = fields.Selection(related='bill_id.payment_state', string='Payment Status')
    invoice_date = fields.Date(related='bill_id.invoice_date', string='Bill Date')
    purchase_order_ids = fields.Many2many(
        'purchase.order', string='Purchase Orders', compute='_compute_purchase_order_ids', store=True)
    exception_type = fields.Selection(EXCEPTION_TYPES, string='Exception Type', required=True, readonly=True)
    state = fields.Selection(EXCEPTION_STATES, string='Status', default='open', required=True, readonly=True,
                             index=True)
    user_id = fields.Many2one('res.users', string='Owner', index=True, domain=[('share', '=', False)],
                              help='Price exceptions go to the buyer of the purchase order, quantity exceptions '
                                   'to accounts payable.')
    currency_id = fields.Many2one(related='company_id.currency_id', string='Currency')
    amount_at_risk = fields.Monetary(
        string='Amount at Risk', currency_field='currency_id', readonly=True,
        help='Value of the variance outside tolerance, in company currency.')
    detail = fields.Text(string='Details', readonly=True)
    date_opened = fields.Datetime(string='Opened On', default=fields.Datetime.now, required=True, readonly=True)
    date_resolved = fields.Datetime(string='Closed On', readonly=True)
    age_days = fields.Integer(string='Age (Days)', compute='_compute_age_days',
                              help='Days since the exception was opened (until it was closed).')
    resolution = fields.Selection(RESOLUTIONS, string='Resolution', readonly=True)
    reason = fields.Text(string='Reason', readonly=True)
    requested_by_id = fields.Many2one('res.users', string='Acceptance Requested By', readonly=True)
    approved_by_id = fields.Many2one('res.users', string='Approved By', readonly=True)
    resolved_by_id = fields.Many2one('res.users', string='Closed By', readonly=True)
    credit_note_id = fields.Many2one('account.move', string='Credit Note', readonly=True)
    activity_id = fields.Many2one('mail.activity', string='Owner Activity', readonly=True, ondelete='set null')
    log_ids = fields.One2many('purchase.match.exception.log', 'exception_id', string='Log', readonly=True)
    is_open = fields.Boolean(compute='_compute_is_open', search='_search_is_open')

    @api.depends('bill_id.invoice_line_ids.purchase_line_id')
    def _compute_purchase_order_ids(self):
        for exc in self:
            exc.purchase_order_ids = exc.bill_id.invoice_line_ids.purchase_line_id.order_id

    @api.depends('date_opened', 'date_resolved')
    def _compute_age_days(self):
        now = fields.Datetime.now()
        for exc in self:
            end = exc.date_resolved or now
            exc.age_days = max(0, (end - exc.date_opened).days) if exc.date_opened else 0

    @api.depends('state')
    def _compute_is_open(self):
        for exc in self:
            exc.is_open = exc.state in OPEN_STATES

    def _search_is_open(self, operator, value):
        if operator not in ('=', '!='):
            return NotImplemented
        positive = (operator == '=') == bool(value)
        return [('state', 'in' if positive else 'not in', list(OPEN_STATES))]

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', '/') == '/':
                vals['name'] = self.env['ir.sequence'].sudo().next_by_code('purchase.match.exception') or '/'
        return super().create(vals_list)

    def write(self, vals):
        if 'user_id' in vals:
            for exc in self.filtered(lambda e: e.user_id.id != vals['user_id']):
                new_user = self.env['res.users'].browse(vals['user_id'])
                exc._log('reassigned', self.env._('Owner changed from %(old)s to %(new)s.',
                                                  old=exc.user_id.name or '-', new=new_user.name or '-'))
        res = super().write(vals)
        if 'user_id' in vals:
            for exc in self.filtered(lambda e: e.activity_id and e.user_id):
                exc.activity_id.sudo().user_id = exc.user_id
        return res

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _log(self, event, note=False):
        """Record an event in the exception log."""
        self.env['purchase.match.exception.log'].sudo().create([{
            'exception_id': exc.id,
            'event': event,
            'note': note,
            'user_id': self.env.user.id,
        } for exc in self])

    @api.model
    def _is_approver(self):
        return self.env.user.has_group('incipient_purchase_three_way_match.group_match_approver')

    def _schedule_owner_activity(self):
        """Schedule a to-do for the owner on the bill."""
        for exc in self:
            if not exc.user_id or not exc.company_id.match_schedule_activity:
                continue
            activity = exc.bill_id.sudo().activity_schedule(
                'incipient_purchase_three_way_match.mail_activity_type_match_exception',
                user_id=exc.user_id.id,
                summary=self.env._('%(type)s (%(ref)s)', type=exc._type_label(), ref=exc.name),
                note=Markup('<br/>').join((exc.detail or '').split('\n')),
            )
            exc.sudo().activity_id = activity

    def _close_activity(self, feedback):
        for exc in self.filtered('activity_id'):
            exc.activity_id.sudo().action_feedback(feedback=feedback)

    def _type_label(self):
        self.ensure_one()
        return dict(EXCEPTION_TYPES)[self.exception_type]

    def _resolve(self, resolution, reason=False, approved_by=False, credit_note=False):
        """Close the exceptions with the given resolution and log it on the exception and the bill."""
        label = dict(RESOLUTIONS)[resolution]
        for exc in self:
            exc.sudo().write({
                'state': 'resolved',
                'resolution': resolution,
                'reason': reason or exc.reason,
                'approved_by_id': approved_by.id if approved_by else exc.approved_by_id.id,
                'resolved_by_id': self.env.user.id,
                'credit_note_id': credit_note.id if credit_note else exc.credit_note_id.id,
                'date_resolved': fields.Datetime.now(),
            })
            note = label + (': %s' % reason if reason else '')
            exc._log('resolved', note)
            exc._close_activity(note)
            exc.bill_id.sudo().message_post(body=self.env._(
                'Three-way match exception %(ref)s (%(type)s) resolved: %(note)s',
                ref=exc.name, type=exc._type_label(), note=note))

    def _cancel(self, note):
        for exc in self:
            exc.sudo().write({'state': 'cancelled', 'date_resolved': fields.Datetime.now(),
                              'resolved_by_id': self.env.user.id})
            exc._log('cancelled', note)
            exc._close_activity(note)

    def _check_can_resolve(self):
        """Owners, accounts payable and purchase users may act on exceptions."""
        user = self.env.user
        if not (user.has_group('account.group_account_invoice') or user.has_group('purchase.group_purchase_user')):
            raise AccessError(self.env._('Only purchase or accounting users can resolve three-way match exceptions.'))
        closed = self.filtered(lambda e: e.state not in OPEN_STATES)
        if closed:
            raise UserError(self.env._('Exception %s is already closed.', closed[0].name))

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def action_open_bill(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'account.move',
            'res_id': self.bill_id.id,
            'views': [(False, 'form')],
            'target': 'current',
        }

    def action_resolve(self):
        """Open the resolution wizard for these exceptions (all of the same bill)."""
        if len(self.bill_id) != 1:
            raise UserError(self.env._('Select exceptions of a single vendor bill.'))
        self._check_can_resolve()
        return self.bill_id._match_resolve_action(self)

    def action_approve(self):
        """Approve the requested acceptance of the variance."""
        if not self._is_approver():
            raise AccessError(self.env._('Only variance approvers can accept a three-way match variance.'))
        for exc in self:
            if exc.state != 'to_approve':
                raise UserError(self.env._('Exception %s has no acceptance to approve.', exc.name))
        for bill in self.bill_id:
            bill._match_accept_exceptions(self.filtered(lambda e: e.bill_id == bill), False)
        return True

    def action_reject(self):
        """Reject the requested acceptance: the exception goes back to open."""
        if not self._is_approver():
            raise AccessError(self.env._('Only variance approvers can reject a requested acceptance.'))
        for exc in self:
            if exc.state != 'to_approve':
                raise UserError(self.env._('Exception %s has no acceptance to reject.', exc.name))
            exc.sudo().state = 'open'
            exc._log('acceptance_rejected')
            exc.bill_id.sudo().message_post(body=self.env._(
                'Acceptance of three-way match exception %(ref)s was rejected.', ref=exc.name))
        self.bill_id._match_close_approval_activities(self.env._('Acceptance rejected by %s', self.env.user.name))
        return True

    def action_recheck(self):
        self.bill_id._match_sync('recheck')
        return True


class PurchaseMatchExceptionLog(models.Model):
    _name = 'purchase.match.exception.log'
    _description = 'Three-Way Match Exception Log'
    _order = 'date desc, id desc'

    exception_id = fields.Many2one('purchase.match.exception', required=True, ondelete='cascade', index=True)
    bill_id = fields.Many2one(related='exception_id.bill_id', store=True)
    company_id = fields.Many2one(related='exception_id.company_id', store=True)
    exception_type = fields.Selection(related='exception_id.exception_type', store=True)
    date = fields.Datetime(default=fields.Datetime.now, required=True)
    user_id = fields.Many2one('res.users', string='User', default=lambda self: self.env.user)
    event = fields.Selection(LOG_EVENTS, required=True)
    note = fields.Text()
