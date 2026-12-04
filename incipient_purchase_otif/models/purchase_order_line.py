from datetime import timedelta

from odoo import api, fields, models, _
from odoo.exceptions import AccessError
from odoo.fields import Domain

OTIF_SCORE_FIELDS = [
    'otif_state', 'otif_receipt_date', 'otif_delay_days', 'otif_on_time', 'otif_in_full', 'otif_ok',
    'otif_on_time_score', 'otif_in_full_score', 'otif_score', 'otif_on_time_tolerance', 'otif_qty_tolerance',
    'otif_early_limit', 'otif_qty_deviation', 'otif_score_date',
]


class PurchaseOrderLine(models.Model):
    _inherit = 'purchase.order.line'

    # Dates (FR-01, FR-02)
    otif_requested_date = fields.Date(
        string='Requested Date', copy=False,
        help='Date the buyer asked the vendor to deliver. It follows the expected date while the order is a '
             'request for quotation and is then kept.')
    otif_confirmed_date = fields.Date(
        string='Confirmed Date', copy=False,
        help='Date the vendor first confirmed. It is filled from the expected date when the order is confirmed, '
             'is locked once set and can then only be changed by purchasing managers.')
    otif_confirmed_locked = fields.Boolean(compute='_compute_otif_confirmed_locked')
    otif_expected_date = fields.Date(
        string='Expected Date', compute='_compute_otif_expected_date',
        help='Current expected arrival date (date part of the expected arrival).')
    otif_reference_date = fields.Date(
        string='Promise Date', compute='_compute_otif_reference_date', store=True,
        help='Date OTIF is measured against: the confirmed date, or the requested date when the line is '
             'unconfirmed.')
    otif_unconfirmed = fields.Boolean(string='Unconfirmed', compute='_compute_otif_reference_date', store=True)
    otif_expected_slipped = fields.Boolean(
        string='Expected After Promise', compute='_compute_otif_reference_date', store=True,
        help='The current expected date is later than the promise date.')

    # Dimensions for the OTIF analysis (FR-07)
    otif_vendor_id = fields.Many2one(
        'res.partner', string='Vendor (Company)', compute='_compute_otif_vendor_id', store=True, index=True)
    otif_buyer_id = fields.Many2one(related='order_id.user_id', string='Buyer', store=True)
    otif_categ_id = fields.Many2one(related='product_id.categ_id', string='Category', store=True)

    # Change log (FR-03)
    otif_date_log_ids = fields.One2many('purchase.otif.date.log', 'line_id', string='Date Changes')
    otif_date_change_count = fields.Integer(string='Date Change Count', compute='_compute_otif_date_change_count')

    # Scoring (FR-04, FR-05, FR-06)
    otif_state = fields.Selection(
        [('na', 'Not Applicable'), ('open', 'Open'), ('scored', 'Scored')],
        string='OTIF Status', compute='_compute_otif_scores', store=True, index=True)
    otif_receipt_date = fields.Date(
        string='Receipt Date', compute='_compute_otif_scores', store=True,
        help='Date of the last receipt of the line; the whole line is scored on this date.')
    otif_score_date = fields.Date(
        string='Score Date', compute='_compute_otif_scores', store=True, index=True,
        help='Date the line counts in the vendor score: the receipt date, or the promise date when nothing was '
             'delivered.')
    otif_delay_days = fields.Integer(
        string='Delay (days)', compute='_compute_otif_scores', store=True, aggregator='avg',
        help='Receipt date minus promise date; negative values are early deliveries.')
    otif_qty_deviation = fields.Float(
        string='Quantity Deviation (%)', compute='_compute_otif_scores', store=True, digits=(16, 2),
        aggregator='avg', help='Received quantity minus ordered quantity, in percent of the ordered quantity.')
    otif_on_time = fields.Boolean(string='On Time', compute='_compute_otif_scores', store=True)
    otif_in_full = fields.Boolean(string='In Full', compute='_compute_otif_scores', store=True)
    otif_ok = fields.Boolean(string='OTIF', compute='_compute_otif_scores', store=True)
    otif_on_time_score = fields.Float(
        string='On Time %', compute='_compute_otif_scores', store=True, aggregator='avg', digits=(16, 1))
    otif_in_full_score = fields.Float(
        string='In Full %', compute='_compute_otif_scores', store=True, aggregator='avg', digits=(16, 1))
    otif_score = fields.Float(
        string='OTIF %', compute='_compute_otif_scores', store=True, aggregator='avg', digits=(16, 1))
    otif_on_time_tolerance = fields.Integer(
        string='On-Time Tolerance Used (days)', compute='_compute_otif_scores', store=True, aggregator=False)
    otif_qty_tolerance = fields.Float(
        string='Quantity Tolerance Used (%)', compute='_compute_otif_scores', store=True, aggregator=False)
    otif_early_limit = fields.Integer(
        string='Early Limit Used (days)', compute='_compute_otif_scores', store=True, aggregator=False)

    # Expediting (FR-08)
    otif_qty_open = fields.Float(string='Open Qty', compute='_compute_otif_qty_open', digits='Product Unit')
    otif_days_to_promise = fields.Integer(
        string='Days to Promise', compute='_compute_otif_expedite',
        help='Promise date minus today; negative values are days late.')
    otif_expedite_status = fields.Selection(
        [('late', 'Late'), ('due', 'Due Soon'), ('slipped', 'Slipped'), ('on_track', 'On Track')],
        string='Expediting Status', compute='_compute_otif_expedite', search='_search_otif_expedite_status')

    # Line badge on the purchase order: expediting status while open, OTIF result once scored
    otif_status_label = fields.Char(string='OTIF Badge', compute='_compute_otif_status')
    otif_status_tone = fields.Selection(
        [('success', 'Success'), ('warning', 'Warning'), ('danger', 'Danger')], compute='_compute_otif_status')

    # ------------------------------------------------------------------
    # Computes
    # ------------------------------------------------------------------
    @api.onchange('date_planned')
    def _onchange_otif_requested_date(self):
        """Make the requested date follow the expected date while the order is still an RFQ."""
        for line in self:
            if line.date_planned and (not line.otif_requested_date or line._otif_is_rfq()):
                line.otif_requested_date = line._otif_local_date(line.date_planned)

    def _otif_is_rfq(self):
        """Whether the order is still a request for quotation (not confirmed yet)."""
        return self.order_id.state in ('draft', 'sent', 'to approve')

    @api.depends('date_planned')
    def _compute_otif_expected_date(self):
        """Date part of the expected arrival, in the order's timezone."""
        for line in self:
            line.otif_expected_date = line.date_planned and line._otif_local_date(line.date_planned)

    @api.depends_context('uid')
    def _compute_otif_confirmed_locked(self):
        """Lock the confirmed date once set, except for purchasing managers."""
        is_manager = self.env.user.has_group('purchase.group_purchase_manager')
        for line in self:
            line.otif_confirmed_locked = bool(line._origin.otif_confirmed_date) and not is_manager

    @api.depends('otif_confirmed_date', 'otif_requested_date', 'date_planned')
    def _compute_otif_reference_date(self):
        """Set the promise date (confirmed, else requested) and flag unconfirmed and slipped lines."""
        for line in self:
            line.otif_reference_date = line.otif_confirmed_date or line.otif_requested_date
            line.otif_unconfirmed = not line.otif_confirmed_date and not line.display_type
            line.otif_expected_slipped = bool(
                line.otif_reference_date and line.date_planned
                and line._otif_local_date(line.date_planned) > line.otif_reference_date)

    @api.depends('order_id.partner_id.commercial_partner_id')
    def _compute_otif_vendor_id(self):
        """Store the commercial vendor of the line for the OTIF analysis."""
        for line in self:
            line.otif_vendor_id = line.order_id.partner_id.commercial_partner_id

    def _compute_otif_date_change_count(self):
        """Count the logged date changes of the line."""
        groups = self.env['purchase.otif.date.log']._read_group(
            [('line_id', 'in', self.ids)], ['line_id'], ['__count'])
        counts = {line.id: count for line, count in groups}
        for line in self:
            line.otif_date_change_count = counts.get(line.id, 0)

    @api.depends('qty_received', 'product_qty')
    def _compute_otif_qty_open(self):
        """Quantity still to be received on the line."""
        for line in self:
            line.otif_qty_open = max(line.product_qty - line.qty_received, 0.0)

    @api.depends('order_id.state', 'product_id.type', 'display_type', 'product_qty', 'qty_received',
                 'move_ids.state', 'move_ids.date', 'otif_reference_date')
    def _compute_otif_scores(self):
        """Compute the OTIF status and scores of the line; non-applicable lines get neutral values."""
        for line in self:
            vals = dict.fromkeys(OTIF_SCORE_FIELDS, False)
            vals.update(otif_state='na', otif_delay_days=0, otif_qty_deviation=0.0, otif_on_time_score=0.0,
                        otif_in_full_score=0.0, otif_score=0.0, otif_on_time_tolerance=0, otif_qty_tolerance=0.0,
                        otif_early_limit=0)
            if line._otif_applicable():
                vals.update(line._otif_score_values())
            line.update(vals)

    def _otif_applicable(self):
        """Whether the line is scored: a goods line with quantity on a confirmed purchase order."""
        self.ensure_one()
        return (not self.display_type and self.product_id.type == 'consu'
                and self.order_id.state == 'purchase' and self.product_qty > 0)

    def _otif_receipt_moves(self):
        """Stock moves of the line that receive goods, excluding returns to the vendor."""
        self.ensure_one()
        return self._get_po_line_moves().filtered(lambda m: not m._is_purchase_return())

    def _otif_score_values(self):
        """Score the line as a whole (BR-03, BR-05): once nothing is left to receive, using the last
        receipt date against the promise date and the received quantity against the ordered quantity."""
        self.ensure_one()
        moves = self._otif_receipt_moves()
        done_moves = moves.filtered(lambda m: m.state == 'done')
        pending = moves.filtered(lambda m: m.state not in ('done', 'cancel'))
        fully_received = self.product_uom_id.compare(self.qty_received, self.product_qty) >= 0
        if not moves or (pending and not fully_received):
            return {'otif_state': 'open'}

        on_time_tol, qty_tol, early_limit = self.order_id.partner_id._otif_tolerances(self.company_id)
        receipt_date = self._otif_local_date(max(done_moves.mapped('date'))) if done_moves else False
        promise = self.otif_reference_date
        delay = (receipt_date - promise).days if receipt_date and promise else 0
        on_time = bool(receipt_date) and delay <= on_time_tol and (not early_limit or -delay <= early_limit)
        deviation = (self.qty_received - self.product_qty) / self.product_qty * 100
        in_full = round(abs(deviation), 6) <= qty_tol
        return {
            'otif_state': 'scored',
            'otif_receipt_date': receipt_date,
            'otif_score_date': receipt_date or promise or self._otif_local_date(self.order_id.date_order),
            'otif_delay_days': delay,
            'otif_qty_deviation': deviation,
            'otif_on_time': on_time,
            'otif_in_full': in_full,
            'otif_ok': on_time and in_full,
            'otif_on_time_score': 100.0 if on_time else 0.0,
            'otif_in_full_score': 100.0 if in_full else 0.0,
            'otif_score': 100.0 if on_time and in_full else 0.0,
            'otif_on_time_tolerance': on_time_tol,
            'otif_qty_tolerance': qty_tol,
            'otif_early_limit': early_limit,
        }

    def _otif_rescore(self):
        """Recompute and store the OTIF scores of the lines, e.g. after the tolerances changed."""
        for fname in OTIF_SCORE_FIELDS:
            self.env.add_to_compute(self._fields[fname], self)
        self.flush_recordset(OTIF_SCORE_FIELDS)

    @api.depends('otif_reference_date', 'otif_state', 'otif_expected_slipped')
    @api.depends_context('company')
    def _compute_otif_expedite(self):
        """Classify open lines for expediting (late, due soon, slipped, on track) and count days to promise."""
        today = fields.Date.context_today(self)
        horizon = today + timedelta(days=self.env.company.otif_expedite_horizon)
        for line in self:
            promise = line.otif_reference_date
            line.otif_days_to_promise = (promise - today).days if promise else 0
            if line.otif_state != 'open' or not promise:
                line.otif_expedite_status = False
            elif promise < today:
                line.otif_expedite_status = 'late'
            elif promise <= horizon:
                line.otif_expedite_status = 'due'
            elif line.otif_expected_slipped:
                line.otif_expedite_status = 'slipped'
            else:
                line.otif_expedite_status = 'on_track'

    @api.depends('otif_state', 'otif_expedite_status', 'otif_ok', 'otif_on_time', 'otif_in_full',
                 'otif_delay_days', 'otif_qty_deviation', 'otif_receipt_date')
    @api.depends_context('company')
    def _compute_otif_status(self):
        """Badge text and colour: the expediting status of open lines, the OTIF result of scored lines."""
        tones = {'late': 'danger', 'due': 'warning', 'slipped': 'warning', 'on_track': 'success'}
        labels = dict(self._fields['otif_expedite_status']._description_selection(self.env))
        for line in self:
            if line.otif_state == 'open' and line.otif_expedite_status:
                line.otif_status_label = labels[line.otif_expedite_status]
                line.otif_status_tone = tones[line.otif_expedite_status]
            elif line.otif_state == 'scored':
                line.otif_status_label, line.otif_status_tone = line._otif_result_badge()
            else:
                line.otif_status_label = line.otif_status_tone = False

    def _otif_result_badge(self):
        """(label, tone) of a scored line, e.g. ('OTIF', 'success') or ('Late +23d', 'danger')."""
        self.ensure_one()
        if self.otif_ok:
            return _('OTIF'), 'success'
        if not self.otif_receipt_date:
            return _('Not Delivered'), 'danger'
        parts = []
        if not self.otif_on_time:
            parts.append(_('Late +%sd', self.otif_delay_days) if self.otif_delay_days > 0
                         else _('Early %sd', -self.otif_delay_days))
        if not self.otif_in_full:
            parts.append(_('Short %s%%', round(self.otif_qty_deviation)) if self.otif_qty_deviation < 0
                         else _('Over +%s%%', round(self.otif_qty_deviation)))
        return ' · '.join(parts), 'danger'

    def _search_otif_expedite_status(self, operator, value):
        """Search open lines by expediting status, using the same rules as the compute."""
        if operator not in ('in', 'not in'):
            return NotImplemented
        today = fields.Date.context_today(self)
        horizon = today + timedelta(days=self.env.company.otif_expedite_horizon)
        status_domains = {
            'late': [('otif_reference_date', '<', today)],
            'due': [('otif_reference_date', '>=', today), ('otif_reference_date', '<=', horizon)],
            'slipped': [('otif_reference_date', '>', horizon), ('otif_expected_slipped', '=', True)],
            'on_track': [('otif_reference_date', '>', horizon), ('otif_expected_slipped', '=', False)],
        }
        statuses = [status for status in value if status in status_domains]
        domain = Domain('otif_state', '=', 'open') & Domain.OR(Domain(status_domains[s]) for s in statuses)
        return domain if operator == 'in' else ~domain

    def _otif_local_date(self, value):
        """Datetime to date in the order's timezone, consistently for every user."""
        self.ensure_one()
        tz = self.order_id.get_order_timezone() if self.order_id else None
        return fields.Datetime.context_timestamp(self.with_context(tz=tz and tz.zone), value).date()

    # ------------------------------------------------------------------
    # Lock and change log
    # ------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        """Default the requested date to the expected date, in the order's timezone."""
        lines = super().create(vals_list)
        for line, vals in zip(lines, vals_list):
            if not vals.get('otif_requested_date') and not line.display_type and line.date_planned:
                line.otif_requested_date = line._otif_local_date(line.date_planned)
        # Lines added to an already confirmed order are confirmed with their expected date, like at confirmation.
        lines.filtered(lambda line: line.order_id.state == 'purchase')._otif_set_confirmed_dates()
        return lines

    def write(self, vals):
        """Keep the requested date in sync on RFQs, lock the confirmed date for non-managers and log
        every change of the expected or confirmed date.
        """
        sync_requested = self.browse()
        if vals.get('date_planned') and 'otif_requested_date' not in vals:
            sync_requested = self.filtered(
                lambda line: not line.display_type and (line._otif_is_rfq() or not line.otif_requested_date))
        if 'otif_confirmed_date' in vals and not self.env.su:
            new_confirmed = fields.Date.to_date(vals['otif_confirmed_date'])
            changed = self.filtered(
                lambda line: line.otif_confirmed_date and line.otif_confirmed_date != new_confirmed)
            if changed and not self.env.user.has_group('purchase.group_purchase_manager'):
                raise AccessError(_(
                    'The confirmed date of %(lines)s is locked. Only purchasing managers can change it.',
                    lines=', '.join(changed.mapped(
                        lambda line: f'{line.order_id.name} - {line.product_id.display_name}'))))
        logs = []
        if 'date_planned' in vals or 'otif_confirmed_date' in vals:
            logs = self._otif_prepare_date_logs(vals)
        result = super().write(vals)
        for line in sync_requested:
            super(PurchaseOrderLine, line).write({'otif_requested_date': line._otif_local_date(line.date_planned)})
        if logs:
            self.env['purchase.otif.date.log'].sudo().create(logs)  # audit log is read-only for every user
        return result

    def _otif_prepare_date_logs(self, vals):
        """Log values for the expected and confirmed date changes in ``vals`` on confirmed lines."""
        reason = self.env.context.get('otif_change_reason')
        reason_id = self.env.context.get('otif_change_reason_id')
        logs = []
        for line in self.filtered(lambda line: not line.display_type and line.otif_confirmed_date):
            if 'date_planned' in vals and vals['date_planned'] and line.date_planned:
                old = line._otif_local_date(line.date_planned)
                new = line._otif_local_date(fields.Datetime.to_datetime(vals['date_planned']))
                if old != new:
                    logs.append(line._otif_log_vals(
                        'expected', old, new, reason_id,
                        reason or _('Expected date changed without the Reschedule wizard.')))
            if 'otif_confirmed_date' in vals:
                new = fields.Date.to_date(vals['otif_confirmed_date'])
                if new != line.otif_confirmed_date:
                    logs.append(line._otif_log_vals(
                        'confirmed', line.otif_confirmed_date, new, reason_id,
                        reason or _('Confirmed date changed by a purchasing manager.')))
        return logs

    def _otif_log_vals(self, date_type, old, new, reason_id, reason):
        """Values of one date change log entry of the line."""
        self.ensure_one()
        return {
            'line_id': self.id, 'date_type': date_type, 'old_date': old, 'new_date': new,
            'shift_days': (new - old).days if old and new else 0, 'confirmed_date': self.otif_confirmed_date,
            'reason_id': reason_id, 'reason': reason, 'user_id': self.env.uid,
        }

    def _otif_set_confirmed_dates(self):
        """Capture the expected date as the confirmed date on lines that have none yet."""
        for line in self.filtered(
                lambda line: not line.display_type and not line.otif_confirmed_date and line.date_planned):
            line.otif_confirmed_date = line._otif_local_date(line.date_planned)

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def action_otif_reschedule(self):
        """Open the reschedule wizard for the lines of confirmed purchase orders."""
        lines = self.filtered(lambda line: not line.display_type and line.order_id.state == 'purchase')
        return {
            'name': _('Reschedule Expected Date'),
            'type': 'ir.actions.act_window',
            'res_model': 'purchase.otif.reschedule.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_line_ids': [(0, 0, {'purchase_line_id': line.id}) for line in lines]},
        }

    def action_otif_view_date_logs(self):
        """Open the date change log of the line."""
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('incipient_purchase_otif.action_purchase_otif_date_log')
        action['domain'] = [('line_id', '=', self.id)]
        action['context'] = {}
        return action

    def action_otif_open_order(self):
        """Open the purchase order of the line from the expediting list."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'purchase.order',
            'res_id': self.order_id.id,
            'view_mode': 'form',
        }
