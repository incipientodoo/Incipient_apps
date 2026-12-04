from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import float_compare, formatLang
from odoo.tools.sql import column_exists

from .account_move_line import MATCH_STATES
from .purchase_match_exception import EXCEPTION_TYPES, EXCEPTION_STATES, OPEN_STATES

# account.move fields whose change can alter the match of a vendor bill.
MATCH_TRIGGER_FIELDS = {
    'invoice_line_ids', 'line_ids', 'state', 'partner_id', 'invoice_date', 'date', 'currency_id', 'move_type',
}

QTY_TYPES = ('not_received', 'over_billed')


class AccountMove(models.Model):
    _inherit = 'account.move'

    def _auto_init(self):
        if not column_exists(self.env.cr, 'account_move', 'match_state'):
            self.env.cr.execute("ALTER TABLE account_move ADD COLUMN match_state VARCHAR DEFAULT 'none'")
            self.env.cr.execute("ALTER TABLE account_move ALTER COLUMN match_state DROP DEFAULT")
        return super()._auto_init()

    match_state = fields.Selection(
        MATCH_STATES, string='Three-Way Match', compute='_compute_match_state', store=True, copy=False,
        index=True, tracking=True,
        help='Matched: every purchase order line on the bill matches the order and the receipts within tolerance.\n'
             'Exception: at least one line is outside tolerance.\n'
             'Not Matched: the bill has no purchase order lines (services, utilities) and is excluded.')
    match_exception_ids = fields.One2many('purchase.match.exception', 'bill_id', string='Match Exceptions')
    match_open_exception_count = fields.Integer(
        string='Open Exceptions', compute='_compute_match_exception_stats')
    match_exception_count = fields.Integer(string='Exceptions', compute='_compute_match_exception_stats')
    match_amount_at_risk = fields.Monetary(
        string='Amount at Risk', currency_field='company_currency_id', compute='_compute_match_exception_stats')
    match_payment_blocked = fields.Boolean(
        string='Payment Blocked by Match', compute='_compute_match_blocked',
        help='The bill is in three-way match exception and the company blocks payment of such bills.')
    match_posting_blocked = fields.Boolean(string='Posting Blocked by Match', compute='_compute_match_blocked')
    match_panel_data = fields.Json(string='Three-Way Match Panel', compute='_compute_match_panel_data')

    @api.depends('move_type', 'state', 'invoice_line_ids.match_state')
    def _compute_match_state(self):
        for move in self:
            states = set(move.invoice_line_ids.mapped('match_state')) - {'none'}
            if move.move_type != 'in_invoice' or move.state == 'cancel' or not states:
                move.match_state = 'none'
            else:
                move.match_state = 'exception' if 'exception' in states else 'matched'

    @api.depends('match_exception_ids.state', 'match_exception_ids.amount_at_risk')
    def _compute_match_exception_stats(self):
        for move in self:
            open_exc = move.match_exception_ids.filtered(lambda e: e.state in OPEN_STATES)
            move.match_open_exception_count = len(open_exc)
            move.match_exception_count = len(move.match_exception_ids)
            move.match_amount_at_risk = sum(open_exc.mapped('amount_at_risk'))

    @api.depends('match_state', 'company_id.match_block_mode')
    def _compute_match_blocked(self):
        for move in self:
            mode = move.company_id.match_block_mode
            in_exception = move.match_state == 'exception'
            move.match_payment_blocked = in_exception and mode in ('payment', 'both')
            move.match_posting_blocked = in_exception and mode in ('posting', 'both')

    # ------------------------------------------------------------------
    # Panel
    # ------------------------------------------------------------------

    @api.depends(
        'move_type', 'state', 'partner_id', 'currency_id', 'company_id.match_block_mode',
        'invoice_line_ids.match_state', 'invoice_line_ids.quantity', 'invoice_line_ids.price_unit',
        'invoice_line_ids.discount', 'invoice_line_ids.product_uom_id', 'invoice_line_ids.purchase_line_id',
        'invoice_line_ids.match_accepted_price_variance', 'match_exception_ids.state',
        'match_exception_ids.user_id', 'match_exception_ids.amount_at_risk')
    def _compute_match_panel_data(self):
        for move in self:
            move.match_panel_data = move._match_panel_values()

    def _match_panel_values(self):
        """Data rendered by the three-way match panel of the vendor bill form."""
        self.ensure_one()
        if self.move_type != 'in_invoice':
            return {'visible': False}
        env = self.env
        lines = self.invoice_line_ids.filtered(lambda l: l.display_type == 'product')
        values = lines._match_values()
        qty_fmt = lambda q: formatLang(env, q, dp='Product Unit')
        type_labels = dict(EXCEPTION_TYPES)
        panel_lines = []
        states = set()
        for line in lines:
            vals = values[line]
            if not vals['applicable']:
                continue
            states.add(vals['state'])
            cur = vals['po_currency']
            uom = vals['po_uom'].name if vals['po_uom'] else ''
            chips = []
            if 'not_received' in vals['exceptions']:
                chips.append({'kind': 'danger', 'text': env._('%(qty)s not received', qty=qty_fmt(vals['not_received']))})
            if 'over_billed' in vals['exceptions']:
                chips.append({'kind': 'danger', 'text': env._('%(qty)s over-billed', qty=qty_fmt(vals['over_billed']))})
            if 'price' in vals['exceptions']:
                chips.append({'kind': 'danger', 'text': env._(
                    'Price +%(amount)s / unit', amount=formatLang(env, vals['price_variance'], currency_obj=cur))})
            for accepted in vals['accepted']:
                chips.append({'kind': 'info', 'text': env._('%(type)s accepted', type=type_labels[accepted])})
            panel_lines.append({
                'id': line.id if isinstance(line.id, int) else False,
                'product': line.product_id.display_name or line.name or '',
                'po': line.purchase_line_id.order_id.name or '',
                'uom': uom,
                'state': vals['state'],
                'ordered': qty_fmt(vals['ordered']),
                'received': qty_fmt(vals['received']),
                'prev_billed': qty_fmt(vals['prev_billed']),
                'bill_qty': qty_fmt(vals['bill_qty']),
                'qty_variance': qty_fmt(vals['qty_variance']),
                'qty_variance_sign': float_compare(vals['qty_variance'], 0.0, precision_digits=4),
                'po_price': formatLang(env, vals['po_price'], currency_obj=cur),
                'bill_price': formatLang(env, vals['bill_price'], currency_obj=cur),
                'price_variance': formatLang(env, vals['price_variance'], currency_obj=cur),
                'price_variance_pct': '%.2f %%' % vals['price_variance_pct'],
                'price_variance_sign': float_compare(vals['price_variance'], 0.0, precision_digits=6),
                'chips': chips,
                'bill_on_ordered': vals['bill_on_ordered'],
            })
        if not panel_lines:
            return {
                'visible': True,
                'applicable': False,
                'message': env._('This bill has no purchase order lines (services, utilities) and is excluded '
                                 'from three-way matching.'),
            }
        tol = self.partner_id._match_tolerances(self.company_id)
        company_cur = self.company_id.currency_id
        tol_texts = []
        for kind, label, unit in (('price', env._('Price'), None), ('qty', env._('Quantity'), env._('units'))):
            ttype = tol['match_%s_tolerance_type' % kind]
            pct = '%g %%' % tol['match_%s_tolerance_pct' % kind]
            if kind == 'price':
                amount = formatLang(env, tol['match_price_tolerance_amount'], currency_obj=company_cur) + env._(' / unit')
            else:
                amount = '%g %s' % (tol['match_qty_tolerance_qty'], unit)
            text = {'percent': pct, 'amount': amount, 'both': '%s & %s' % (pct, amount)}[ttype]
            tol_texts.append('%s %s' % (label, text))
        exceptions = []
        state_labels = dict(EXCEPTION_STATES)
        for exc in self.match_exception_ids.filtered(lambda e: e.state in OPEN_STATES).sorted('id'):
            exceptions.append({
                'id': exc.id,
                'name': exc.name,
                'type': type_labels[exc.exception_type],
                'state': exc.state,
                'state_label': state_labels[exc.state],
                'owner': exc.user_id.name or '',
                'amount': formatLang(env, exc.amount_at_risk, currency_obj=exc.currency_id),
                'age': exc.age_days,
            })
        bill_state = 'exception' if 'exception' in states else 'matched'
        mode = self.company_id.match_block_mode
        blocked = []
        if bill_state == 'exception' and mode in ('posting', 'both') and self.state == 'draft':
            blocked.append(env._('posting'))
        if bill_state == 'exception' and mode in ('payment', 'both'):
            blocked.append(env._('payment'))
        return {
            'visible': True,
            'applicable': True,
            'state': bill_state,
            'lines': panel_lines,
            'matched_count': sum(1 for l in panel_lines if l['state'] == 'matched'),
            'exception_count': sum(1 for l in panel_lines if l['state'] == 'exception'),
            'tolerance': ' · '.join(tol_texts),
            'tolerance_source': env._('Vendor tolerance') if tol['source'] == 'vendor' else env._('Company tolerance'),
            'exceptions': exceptions,
            'blocked': ' & '.join(blocked),
            'saved': bool(self._origin.id) and self.state != 'cancel',
            'dirty_note': env._('Save the bill to update the exception log.'),
        }

    # ------------------------------------------------------------------
    # Exception synchronisation
    # ------------------------------------------------------------------

    def _match_exception_data(self):
        """Per exception type: amount at risk (company currency), detail text and lines."""
        self.ensure_one()
        lines = self.invoice_line_ids.filtered(lambda l: l.display_type == 'product')
        values = lines._match_values()
        data = {}
        for line in lines:
            vals = values[line]
            texts = line._match_type_texts(vals) if vals['exceptions'] else {}
            for etype, amount in vals['exceptions'].items():
                entry = data.setdefault(etype, {'amount': 0.0, 'details': [], 'lines': self.env['account.move.line']})
                entry['amount'] += vals['po_currency']._convert(
                    amount, self.company_id.currency_id, self.company_id, vals['date'], round=False)
                entry['details'].append('%s: %s' % (line.product_id.display_name or line.name, texts[etype]))
                entry['lines'] |= line
        for entry in data.values():
            entry['amount'] = self.company_id.currency_id.round(entry['amount'])
            entry['detail'] = '\n'.join(entry['details'])
        return data

    def _match_owner(self, exception_type, lines):
        """Buyer of the purchase order for price exceptions, accounts payable for quantity exceptions."""
        self.ensure_one()
        if exception_type == 'price':
            buyer = lines.purchase_line_id.order_id.user_id[:1]
            if buyer:
                return buyer
        return self.company_id.match_ap_user_id or self.invoice_user_id or self.create_uid

    def _match_sync(self, trigger='recheck'):
        """Open, update or close the exception records of the bills from their current match.

        :param trigger: what caused the re-check: 'receipt', 'bill', 'po', 'credit_note' or 'recheck'
        """
        if self.env.context.get('match_sync_running'):
            return
        bills = self.exists().filtered(lambda m: m.move_type == 'in_invoice').with_context(match_sync_running=True)
        if not bills:
            return
        self.env.flush_all()
        Exception = self.env['purchase.match.exception'].sudo()
        type_labels = dict(EXCEPTION_TYPES)
        resolution_by_trigger = {'receipt': 'received', 'bill': 'corrected', 'po': 'po_updated'}
        for bill in bills:
            open_exc = bill.match_exception_ids.filtered(lambda e: e.state in OPEN_STATES)
            if bill.state == 'cancel' or bill.match_state == 'none':
                open_exc._cancel(self.env._('Bill cancelled or no longer linked to a purchase order.'))
                continue
            data = bill._match_exception_data()
            for etype, _label in EXCEPTION_TYPES:
                exc = open_exc.filtered(lambda e: e.exception_type == etype)[:1]
                info = data.get(etype)
                if info and not exc:
                    exc = Exception.create({
                        'bill_id': bill.id,
                        'exception_type': etype,
                        'user_id': bill._match_owner(etype, info['lines']).id,
                        'amount_at_risk': info['amount'],
                        'detail': info['detail'],
                    })
                    exc._log('opened', info['detail'])
                    exc._schedule_owner_activity()
                    bill.sudo().message_post(body=self.env._(
                        'Three-way match exception %(ref)s opened: %(type)s, amount at risk %(amount)s, owner %(owner)s.',
                        ref=exc.name, type=type_labels[etype],
                        amount=formatLang(self.env, info['amount'], currency_obj=bill.company_id.currency_id),
                        owner=exc.user_id.name or '-'))
                elif info and exc:
                    if (exc.currency_id.compare_amounts(exc.amount_at_risk, info['amount']) != 0
                            or exc.detail != info['detail']):
                        exc._log('updated', self.env._('Amount at risk %(old)s → %(new)s',
                                 old=formatLang(self.env, exc.amount_at_risk, currency_obj=exc.currency_id),
                                 new=formatLang(self.env, info['amount'], currency_obj=exc.currency_id)))
                        exc.sudo().write({'amount_at_risk': info['amount'], 'detail': info['detail']})
                elif exc:
                    if exc.state == 'waiting_receipt' and etype in QTY_TYPES:
                        resolution = 'received'
                    else:
                        resolution = resolution_by_trigger.get(trigger, 'recheck')
                    exc._resolve(resolution)
        return True

    @api.model
    def _match_open_bills_domain(self):
        return [
            ('move_type', '=', 'in_invoice'),
            ('state', 'in', ('draft', 'posted')),
            ('payment_state', 'not in', ('paid', 'reversed')),
            ('invoice_line_ids.purchase_line_id', '!=', False),
        ]

    @api.model
    def _match_recheck_open_bills(self, extra_domain=None):
        """Recompute the match of open vendor bills and synchronise their exceptions."""
        bills = self.sudo().search(self._match_open_bills_domain() + list(extra_domain or []))
        if not bills:
            return
        lines = bills.invoice_line_ids
        self.env.add_to_compute(self.env['account.move.line']._fields['match_state'], lines)
        self.env.add_to_compute(self._fields['match_state'], bills)
        bills._match_sync('recheck')

    @api.model
    def _cron_match_recheck(self):
        self._match_recheck_open_bills()

    def _match_related_bills(self):
        """These bills plus the other bills sharing their purchase order lines."""
        po_lines = self.invoice_line_ids.purchase_line_id
        return self | po_lines.invoice_lines.move_id.filtered(lambda m: m.move_type == 'in_invoice')

    # ------------------------------------------------------------------
    # ORM / workflow hooks
    # ------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        moves = super().create(vals_list)
        bills = moves.filtered(lambda m: m.move_type == 'in_invoice' and m.invoice_line_ids.purchase_line_id)
        if bills:
            bills._match_related_bills()._match_sync('bill')
        return moves

    def write(self, vals):
        if self.env.context.get('match_sync_running') or not MATCH_TRIGGER_FIELDS.intersection(vals):
            return super().write(vals)
        before = self._match_related_bills() if any(m.move_type == 'in_invoice' for m in self) else self.browse()
        # Lines are re-checked once for the whole bill below, not on each line write.
        res = super(AccountMove, self.with_context(match_skip_line_sync=True)).write(vals)
        bills = (before | self._match_related_bills()).filtered(lambda m: m.move_type == 'in_invoice')
        if bills:
            bills._match_sync('bill')
        return res

    def _post(self, soft=True):
        to_check = self.filtered(lambda m: m.move_type == 'in_invoice' and m.match_posting_blocked)
        if to_check:
            raise UserError(self.env._(
                'The following vendor bills are in three-way match exception and cannot be posted until the '
                'exception is resolved:\n%s', '\n'.join(
                    '- %s (%s)' % (m.display_name, ', '.join(m.invoice_line_ids.filtered(
                        lambda l: l.match_state == 'exception').mapped('match_label')))
                    for m in to_check)))
        posted = super()._post(soft=soft)
        bills = posted.filtered(lambda m: m.move_type == 'in_invoice')
        if bills:
            bills._match_related_bills()._match_sync('bill')
        refunds = posted.filtered(lambda m: m.move_type == 'in_refund' and m.reversed_entry_id)
        for refund in refunds:
            refund.reversed_entry_id._match_check_credit_note(refund)
        return posted

    def _match_check_payment_allowed(self):
        """Raise when one of these bills is in exception and the company blocks payment."""
        blocked = self.filtered(lambda m: m.move_type == 'in_invoice' and m.match_payment_blocked)
        if blocked:
            raise UserError(self.env._(
                'Payment is blocked: the following vendor bills are in three-way match exception. Resolve the '
                'exception (accept the variance, request a credit note, correct the bill or wait for the '
                'goods) before paying.\n%s', '\n'.join('- %s' % m.display_name for m in blocked)))

    # ------------------------------------------------------------------
    # Resolutions
    # ------------------------------------------------------------------

    def _match_resolve_action(self, exceptions=None):
        self.ensure_one()
        exceptions = exceptions or self.match_exception_ids.filtered(lambda e: e.state in OPEN_STATES)
        return {
            'name': self.env._('Resolve Match Exception'),
            'type': 'ir.actions.act_window',
            'res_model': 'purchase.match.resolve.wizard',
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
            'context': {
                'default_bill_id': self.id,
                'default_exception_ids': [fields.Command.set(exceptions.ids)],
            },
        }

    def action_match_resolve(self):
        self.ensure_one()
        exceptions = self.match_exception_ids.filtered(lambda e: e.state in OPEN_STATES)
        if not exceptions:
            raise UserError(self.env._('This bill has no open three-way match exception.'))
        exceptions._check_can_resolve()
        return self._match_resolve_action(exceptions)

    def action_match_recheck(self):
        bills = self.filtered(lambda m: m.move_type == 'in_invoice')
        self.env.add_to_compute(self.env['account.move.line']._fields['match_state'], bills.invoice_line_ids)
        self.env.add_to_compute(self._fields['match_state'], bills)
        bills._match_sync('recheck')
        return True

    def action_view_match_exceptions(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'incipient_purchase_three_way_match.action_purchase_match_exception_all')
        action['domain'] = [('bill_id', '=', self.id)]
        action['context'] = {'search_default_bill_id': self.id, 'create': False}
        return action

    def _match_accept_exceptions(self, exceptions, reason):
        """Accept the variances of the exceptions (approvers only) and close them."""
        self.ensure_one()
        if not self.env['purchase.match.exception']._is_approver():
            raise AccessError(self.env._('Only variance approvers can accept a three-way match variance.'))
        lines = self.invoice_line_ids.filtered(lambda l: l.match_state == 'exception')
        lines._match_accept(set(exceptions.mapped('exception_type')))
        for exc in exceptions:
            exc._resolve('accepted', reason=reason or exc.reason, approved_by=self.env.user)
        self._match_close_approval_activities(self.env._('Variance accepted by %s', self.env.user.name))
        self._match_sync('recheck')

    def _match_close_approval_activities(self, feedback):
        """Mark the 'Approve Match Variance' activities of the bills done once nothing waits for approval."""
        activity_type = self.env.ref('incipient_purchase_three_way_match.mail_activity_type_match_approval',
                                     raise_if_not_found=False)
        if not activity_type:
            return
        for bill in self:
            if bill.match_exception_ids.filtered(lambda e: e.state == 'to_approve'):
                continue
            activities = bill.sudo().activity_ids.filtered(lambda a: a.activity_type_id == activity_type)
            if activities:
                activities.action_feedback(feedback=feedback)

    def _match_check_credit_note(self, refund):
        """A posted credit note on a bill resolves the exceptions waiting for it when it covers them."""
        self.ensure_one()
        waiting = self.match_exception_ids.filtered(lambda e: e.state == 'credit_note_requested')
        if not waiting:
            return
        refunds = self.reversal_move_ids.filtered(lambda m: m.state == 'posted' and m.move_type == 'in_refund')
        credited = abs(sum(refunds.mapped('amount_total_signed')))
        needed = sum(waiting.mapped('amount_at_risk'))
        currency = self.company_id.currency_id
        if currency.compare_amounts(credited, needed) >= 0:
            lines = self.invoice_line_ids.filtered(lambda l: l.match_state == 'exception')
            lines._match_accept(set(waiting.mapped('exception_type')))
            for exc in waiting:
                exc._resolve('credit_note', reason=self.env._('Credit note %s', refund.display_name),
                             credit_note=refund)
            self._match_sync('credit_note')
        else:
            waiting._log('credit_note_short', self.env._(
                'Credit note %(ref)s posted: %(credited)s credited, %(needed)s at risk.',
                ref=refund.display_name, credited=formatLang(self.env, credited, currency_obj=currency),
                needed=formatLang(self.env, needed, currency_obj=currency)))
