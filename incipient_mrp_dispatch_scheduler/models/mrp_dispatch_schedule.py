from collections import defaultdict
from datetime import datetime, timedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import format_datetime

from .res_company import DISPATCH_RULES

OPEN_WO_STATES = ('blocked', 'ready')
OPEN_MO_STATES = ('confirmed', 'progress', 'to_close')


class MrpDispatchSchedule(models.Model):
    _name = 'mrp.dispatch.schedule'
    _description = 'Dispatch Schedule'
    _inherit = ['mail.thread']
    _order = 'id desc'
    _check_company_auto = True

    name = fields.Char(string='Reference', required=True, readonly=True, copy=False, default=lambda self: _('New'))
    state = fields.Selection([
        ('draft', 'Draft'),
        ('review', 'To Review'),
        ('done', 'Confirmed'),
        ('cancel', 'Cancelled'),
    ], string='Status', default='draft', required=True, readonly=True, copy=False, tracking=True, index=True)
    rule = fields.Selection(
        DISPATCH_RULES, string='Dispatch Rule', required=True, tracking=True,
        default=lambda self: self.env.company.dispatch_default_rule or 'edd',
        help="Earliest Due Date: earliest due date first.\n"
             "Customer Priority: highest customer priority first, then earliest due date.\n"
             "Critical Ratio: lowest (time left to due date / remaining processing time) first.\n"
             "Shortest Processing Time: shortest operation first.")
    workcenter_ids = fields.Many2many(
        'mrp.workcenter', 'mrp_dispatch_schedule_workcenter_rel', 'schedule_id', 'workcenter_id',
        string='Work Centers', required=True, check_company=True,
        domain="[('company_id', 'in', (company_id, False))]")
    frozen_horizon = fields.Float(
        string='Frozen Horizon (hours)', tracking=True,
        default=lambda self: self.env.company.dispatch_frozen_horizon,
        help='Work orders that start before the computation time plus this number of hours keep their dates.')
    company_id = fields.Many2one('res.company', required=True, readonly=True, default=lambda self: self.env.company)
    user_id = fields.Many2one('res.users', string='Planner', default=lambda self: self.env.user, tracking=True)
    computed_date = fields.Datetime(string='Computed On', readonly=True, copy=False)
    horizon_end = fields.Datetime(
        string='Frozen Until', readonly=True, copy=False,
        help='Work orders starting before this moment are inside the frozen horizon.')
    confirmed_date = fields.Datetime(string='Confirmed On', readonly=True, copy=False)
    confirmed_by_id = fields.Many2one('res.users', readonly=True, copy=False)
    line_ids = fields.One2many('mrp.dispatch.schedule.line', 'schedule_id', string='Work Orders', copy=False)
    warning_message = fields.Text(string='Warnings', readonly=True, copy=False)
    line_count = fields.Integer(compute='_compute_counts')
    resequenced_count = fields.Integer(string='Re-sequenced', compute='_compute_counts')
    moved_count = fields.Integer(string='Moved', compute='_compute_counts')
    frozen_count = fields.Integer(string='Frozen', compute='_compute_counts')
    cascade_count = fields.Integer(string='Downstream', compute='_compute_counts')
    late_before_count = fields.Integer(string='Late Before', compute='_compute_counts')
    late_after_count = fields.Integer(string='Late After', compute='_compute_counts')

    @api.depends('line_ids.line_type', 'line_ids.is_moved', 'line_ids.is_late', 'line_ids.was_late')
    def _compute_counts(self):
        for schedule in self:
            lines = schedule.line_ids
            schedule.line_count = len(lines)
            schedule.resequenced_count = len(lines.filtered(lambda rec: rec.line_type == 'resequence'))
            schedule.moved_count = len(lines.filtered('is_moved'))
            schedule.frozen_count = len(lines.filtered(lambda rec: rec.line_type == 'frozen'))
            schedule.cascade_count = len(lines.filtered(lambda rec: rec.line_type == 'cascade'))
            schedule.late_before_count = len(lines.filtered('was_late'))
            schedule.late_after_count = len(lines.filtered('is_late'))

    @api.constrains('frozen_horizon')
    def _check_frozen_horizon(self):
        for schedule in self:
            if schedule.frozen_horizon < 0:
                raise ValidationError(_('The frozen horizon cannot be negative.'))

    # ------------------------------------------------------------------
    # ORM
    # ------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('mrp.dispatch.schedule') or _('New')
        return super().create(vals_list)

    def write(self, vals):
        if any(key in vals for key in ('rule', 'workcenter_ids', 'frozen_horizon')):
            if any(schedule.state in ('done', 'cancel') for schedule in self):
                raise UserError(_('A confirmed or cancelled dispatch schedule cannot be changed.'))
            # The proposal no longer matches its parameters: drop it.
            to_reset = self.filtered(lambda s: s.state == 'review')
            if to_reset:
                to_reset.line_ids.unlink()
                vals = dict(vals, state='draft', warning_message=False, computed_date=False, horizon_end=False)
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_confirmed(self):
        if any(schedule.state == 'done' for schedule in self):
            raise UserError(_('A confirmed dispatch schedule cannot be deleted; it is the record of the applied plan.'))

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def action_compute(self):
        """Apply the dispatch rule: build the proposed sequence (FR-01..FR-03, FR-07)."""
        for schedule in self:
            if schedule.state not in ('draft', 'review'):
                raise UserError(_('Only draft schedules can be computed.'))
            schedule._compute_schedule()
        return True

    def action_confirm(self):
        """Write the proposed dates on the work orders (FR-08)."""
        for schedule in self:
            schedule._confirm_schedule()
        return True

    def action_cancel(self):
        """Discard the proposal: no work order is changed (AC-04)."""
        for schedule in self:
            if schedule.state == 'done':
                raise UserError(_('A confirmed dispatch schedule cannot be cancelled.'))
        self.write({'state': 'cancel'})
        for schedule in self:
            schedule.message_post(body=_('Schedule cancelled. No work order was changed.'))
        return True

    def action_reset_draft(self):
        for schedule in self:
            if schedule.state not in ('cancel', 'review'):
                raise UserError(_('Only cancelled or to-review schedules can be reset to draft.'))
        self.line_ids.unlink()
        self.write({'state': 'draft', 'warning_message': False, 'computed_date': False, 'horizon_end': False})
        return True

    def _action_lines(self, xmlid, name):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(xmlid)
        dated = self.line_ids.filtered(lambda rec: rec.date_start or rec.old_date_start)
        starts = [d for d in dated.mapped('date_start') + dated.mapped('old_date_start') if d]
        stops = [d for d in dated.mapped('date_finished') + dated.mapped('old_date_finished') if d]
        start = min(starts, default=False) or self.horizon_end or fields.Datetime.now()
        stop = max(stops, default=False) or start
        start = fields.Datetime.context_timestamp(self, start).date()
        # Two days of margin so that operations pushed by a drag stay visible.
        stop = max(fields.Datetime.context_timestamp(self, stop).date() + timedelta(days=2), start + timedelta(days=6))
        action.update({
            'name': name,
            'domain': [('schedule_id', '=', self.id)],
            'context': {
                'initialDate': fields.Datetime.to_string(fields.Datetime.now()),
                'default_start_date': fields.Date.to_string(start),
                'default_stop_date': fields.Date.to_string(stop),
            },
        })
        return action

    def action_open_gantt(self):
        """Proposed sequence in a Gantt chart where planners can drag work orders (FR-05)."""
        action = self._action_lines(
            'incipient_mrp_dispatch_scheduler.action_dispatch_line_gantt_after',
            _('%(name)s: Proposed Plan', name=self.name))
        if self.state != 'review' or not self.env.user.has_group(
                'incipient_mrp_dispatch_scheduler.group_dispatch_planner'):
            readonly = self.env.ref(
                'incipient_mrp_dispatch_scheduler.mrp_dispatch_schedule_line_view_gantt_after_readonly')
            action['views'] = [(readonly.id, 'gantt')] + [v for v in action['views'] if v[1] != 'gantt']
        return action

    def action_open_gantt_before(self):
        """Current plan (before re-sequencing), read-only (FR-07)."""
        return self._action_lines(
            'incipient_mrp_dispatch_scheduler.action_dispatch_line_gantt_before',
            _('%(name)s: Current Plan', name=self.name))

    def action_open_lines(self):
        return self._action_lines(
            'incipient_mrp_dispatch_scheduler.action_dispatch_line_list',
            _('%(name)s: Before / After', name=self.name))

    @api.model
    def action_create_from_workcenters(self, workcenters):
        """Entry point from the work center list: a draft schedule for the selected work centers."""
        workcenters = workcenters.filtered(lambda w: w.company_id in (self.env.company, self.env['res.company']))
        if not workcenters:
            raise UserError(_('Select at least one work center of the current company.'))
        schedule = self.create({'workcenter_ids': [(6, 0, workcenters.ids)]})
        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': schedule.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'current',
        }

    # ------------------------------------------------------------------
    # Engine
    # ------------------------------------------------------------------

    def _get_scope_workorders(self):
        """Open work orders on the selected work centers (BR-01: never in progress or done)."""
        self.ensure_one()
        return self.env['mrp.workorder'].search([
            ('workcenter_id', 'in', self.workcenter_ids.ids),
            ('state', 'in', OPEN_WO_STATES),
            ('production_id.state', 'in', OPEN_MO_STATES),
            ('production_id.company_id', '=', self.company_id.id),
        ])

    @api.model
    def _get_downstream_workorders(self, workorders, exclude):
        """Open work orders that follow ``workorders`` in their manufacturing orders, transitively."""
        result = self.env['mrp.workorder']
        seen = set()
        todo = workorders.needed_by_workorder_ids
        while todo:
            following = self.env['mrp.workorder']
            for workorder in todo:
                if workorder.id in seen:
                    continue
                seen.add(workorder.id)
                if workorder in exclude or workorder.state not in OPEN_WO_STATES:
                    continue
                result |= workorder
                following |= workorder.needed_by_workorder_ids
            todo = following
        return result

    def _rank_key(self, line):
        """Sort key of a re-sequenced line for the schedule's dispatch rule (lower comes first)."""
        production = line.production_id
        due = line.due_date or datetime.max
        priority = int(line.dispatch_priority or 0)
        star = int(production.priority or 0)
        tail = (production.date_start or datetime.max, production.id, line.workorder_id.id)
        if self.rule == 'priority':
            return (not line.dispatch_priority, -priority, due, -star) + tail
        if self.rule == 'cr':
            return (not line.due_date, line.critical_ratio if line.due_date else 0.0, due, -priority, -star) + tail
        if self.rule == 'spt':
            return (line.duration_expected, due, -priority, -star) + tail
        return (not line.due_date, due, -priority, -star) + tail

    def _compute_schedule(self):
        self.ensure_one()
        self.line_ids.unlink()
        now = fields.Datetime.now()
        horizon_end = now + timedelta(hours=self.frozen_horizon)
        scope = self._get_scope_workorders()
        if not scope:
            raise UserError(_('There are no open work orders to sequence on the selected work centers.'))
        movable = scope.filtered(lambda wo: not (wo.date_start and wo.date_start < horizon_end))
        downstream = self._get_downstream_workorders(movable, scope)

        Line = self.env['mrp.dispatch.schedule.line'].with_context(dispatch_engine=True)
        vals_list = []
        for workorder in scope | downstream:
            production = workorder.production_id
            sale_su = production.sudo().dispatch_sale_id  # planner may lack sales rights; only name/partner are copied
            frozen = bool(workorder.date_start and workorder.date_start < horizon_end)
            if frozen:
                line_type = 'frozen'
            elif workorder in scope:
                line_type = 'resequence'
            else:
                line_type = 'cascade'
            due = production.dispatch_due_date
            remaining_mo = sum(
                max(wo.duration_expected - wo.duration, 0.0)
                for wo in production.workorder_ids if wo.state in OPEN_WO_STATES + ('progress',))
            critical_ratio = 0.0
            if due and remaining_mo:
                critical_ratio = ((due - now).total_seconds() / 3600.0) / (remaining_mo / 60.0)
            vals_list.append({
                'schedule_id': self.id,
                'workorder_id': workorder.id,
                'workcenter_id': workorder.workcenter_id.id,
                'line_type': line_type,
                'old_date_start': workorder.date_start,
                'old_date_finished': workorder.date_finished,
                'date_start': workorder.date_start,
                'date_finished': workorder.date_finished,
                'duration_expected': max(workorder.duration_expected - workorder.duration, 1.0),
                'due_date': due,
                'sale_ref': sale_su.name,
                'partner_id': sale_su.partner_id.id,
                'dispatch_priority': production.dispatch_priority,
                'critical_ratio': critical_ratio,
            })
        lines = Line.create(vals_list)
        self.write({'state': 'review', 'computed_date': now, 'horizon_end': horizon_end})

        warnings = self._place_lines(lines, horizon_end)
        self._renumber_lines(lines)

        resequenced = lines.filtered(lambda rec: rec.line_type == 'resequence')
        if self.rule == 'priority':
            missing = resequenced.filtered(lambda rec: not rec.dispatch_priority).production_id
            if missing:
                warnings.insert(0, _(
                    'No customer priority on %(count)s manufacturing order(s): %(names)s. '
                    'Their work orders were sequenced after the prioritised ones.',
                    count=len(missing), names=', '.join(missing.mapped('name'))))
        if self.rule in ('edd', 'cr'):
            missing = resequenced.filtered(lambda rec: not rec.due_date).production_id
            if missing:
                warnings.insert(0, _(
                    'No due date on %(count)s manufacturing order(s): %(names)s. '
                    'Their work orders were sequenced last.',
                    count=len(missing), names=', '.join(missing.mapped('name'))))
        self.warning_message = '\n'.join(warnings) or False
        rule_label = dict(self._fields['rule'].selection)[self.rule]
        body = Markup('<p>%s</p>') % _(
            'Rule "%(rule)s" applied: %(moved)s of %(total)s work order(s) get new dates, '
            '%(frozen)s frozen (until %(until)s).',
            rule=rule_label, moved=self.moved_count, total=self.line_count, frozen=self.frozen_count,
            until=format_datetime(self.env, horizon_end))
        if warnings:
            body += Markup('<ul>%s</ul>') % Markup().join(Markup('<li>%s</li>') % w for w in warnings)
        self.message_post(body=body)

    def _place_lines(self, lines, horizon_end):
        """Place re-sequenced lines on their work-center calendar in rule order, then push downstream
        lines so that each operation starts after the previous one finishes (BR-02).

        Uses list scheduling: the best-ranked line whose predecessors are already placed goes next.
        Returns a list of warning messages.
        """
        warnings = []
        by_wo = {line.workorder_id.id: line for line in lines}
        frozen = lines.filtered(lambda rec: rec.line_type == 'frozen')
        resequence = lines.filtered(lambda rec: rec.line_type == 'resequence')
        cascade = lines.filtered(lambda rec: rec.line_type == 'cascade')
        ranked = sorted(resequence, key=self._rank_key)
        for rank, line in enumerate(ranked, start=1):
            line.rank = rank
        # Downstream operations are pushed in the rule order of their manufacturing order, so that the
        # most urgent orders get the first free slots on the downstream work centers.
        mo_rank = {}
        for line in ranked:
            mo_rank.setdefault(line.production_id.id, line.rank)
        cascade_sorted = sorted(cascade, key=lambda rec: (
            mo_rank.get(rec.production_id.id, len(ranked) + 1), rec.old_date_start or datetime.max, rec.id))
        pending = list(ranked) + cascade_sorted
        movable = resequence | cascade
        leaves_to_ignore = movable.workorder_id.leave_id
        new_dates = {line.id: (line.old_date_start, line.old_date_finished) for line in frozen}
        placed = set(frozen.ids)

        def pred_lines(line):
            return [by_wo[wo.id] for wo in line.workorder_id.blocked_by_workorder_ids if wo.id in by_wo]

        def upstream_finish(line):
            finish = None
            for workorder in line.workorder_id.blocked_by_workorder_ids:
                if workorder.state in ('done', 'cancel'):
                    continue
                pred = by_wo.get(workorder.id)
                end = new_dates.get(pred.id, (None, pred.old_date_finished))[1] if pred else workorder.date_finished
                if end and (finish is None or end > finish):
                    finish = end
            return finish

        def busy_slots(line):
            """Slots already taken on the line's work center by lines of this schedule placed before it."""
            return [new_dates[other.id] for other in movable
                    if other != line and other.workcenter_id == line.workcenter_id and other.id in new_dates
                    and new_dates[other.id][0] and new_dates[other.id][1]]

        def overlaps(start, stop, slots):
            return any(s < stop and start < e for s, e in slots)

        while pending:
            line = next(
                (rec for rec in pending if all(p.id in placed for p in pred_lines(rec))),
                pending[0])
            pending.remove(line)
            placed.add(line.id)
            upstream = upstream_finish(line)
            slots = busy_slots(line)
            earliest = max(horizon_end, upstream) if upstream else horizon_end
            if line.line_type == 'cascade' and line.old_date_start:
                # Downstream operations only move later, and only when their upstream operation or a job
                # placed before them now needs their slot (FR-06).
                if not (upstream and upstream > line.old_date_start) \
                        and not overlaps(line.old_date_start, line.old_date_finished, slots):
                    new_dates[line.id] = (line.old_date_start, line.old_date_finished)
                    continue
                earliest = max(earliest, line.old_date_start)
            start, stop = line.workcenter_id._get_first_available_slot(
                earliest, line.duration_expected,
                leaves_to_ignore=leaves_to_ignore, extra_leaves_slots=slots)
            if not start:
                warnings.append(_('%(wo)s could not be placed on %(wc)s: %(reason)s. Its dates are kept.',
                                  wo=line.workorder_id.display_name, wc=line.workcenter_id.name, reason=stop))
                new_dates[line.id] = (line.old_date_start, line.old_date_finished)
                continue
            new_dates[line.id] = (start, stop)

        for line in movable:
            start, stop = new_dates[line.id]
            line.with_context(dispatch_engine=True).write({'date_start': start, 'date_finished': stop})
        return warnings

    def _renumber_lines(self, lines=None):
        """Queue position per work center, before and after."""
        lines = lines if lines is not None else self.line_ids
        by_wc = defaultdict(lambda: self.env['mrp.dispatch.schedule.line'])
        for line in lines:
            by_wc[line.workcenter_id.id] |= line
        def before_key(rec):
            return (not rec.old_date_start, rec.old_date_start or datetime.max, rec.workorder_id.id)

        def after_key(rec):
            return (not rec.date_start, rec.date_start or datetime.max, rec.workorder_id.id)

        for wc_lines in by_wc.values():
            for position, line in enumerate(wc_lines.sorted(before_key), start=1):
                line.with_context(dispatch_engine=True).old_sequence = position
            for position, line in enumerate(wc_lines.sorted(after_key), start=1):
                line.with_context(dispatch_engine=True).sequence = position

    def _confirm_schedule(self):
        self.ensure_one()
        if self.state != 'review':
            raise UserError(_('Compute the schedule before confirming it.'))
        stale = self.line_ids.filtered(
            lambda rec: rec.workorder_id.state not in OPEN_WO_STATES
            or rec.workorder_id.date_start != rec.old_date_start
            or rec.workorder_id.date_finished != rec.old_date_finished)
        if stale:
            raise UserError(_(
                'These work orders changed since the schedule was computed: %(names)s.\n'
                'Apply the rule again to get an up-to-date proposal.',
                names=', '.join(stale.workorder_id.mapped('display_name'))))
        to_write = self.line_ids.filtered(
            lambda rec: rec.line_type != 'frozen' and rec.date_start
            and (rec.date_start != rec.old_date_start or rec.date_finished != rec.old_date_finished))
        for line in to_write.sorted('date_start'):
            line.workorder_id.with_context(bypass_duration_calculation=True).write({
                'date_start': line.date_start,
                'date_finished': line.date_finished,
            })
        for line in self.line_ids:
            line.workorder_id.write({'dispatch_sequence': line.sequence, 'dispatch_schedule_id': self.id})
        self.write({'state': 'done', 'confirmed_date': fields.Datetime.now(), 'confirmed_by_id': self.env.user.id})
        productions = to_write.production_id
        self.message_post(body=_(
            'Schedule confirmed: %(count)s work order(s) of %(mos)s manufacturing order(s) got new dates.',
            count=len(to_write), mos=len(productions)))
        for production in productions:
            production.message_post(body=_('Work orders re-planned by dispatch schedule %(name)s.', name=self.name))
