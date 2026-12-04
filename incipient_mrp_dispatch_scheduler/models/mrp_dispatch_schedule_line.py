from datetime import timedelta

from pytz import timezone, utc

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_datetime

from .res_partner import DISPATCH_PRIORITIES

LINE_TYPES = [
    ('resequence', 'Re-sequenced'),
    ('frozen', 'Frozen'),
    ('cascade', 'Downstream'),
]


class MrpDispatchScheduleLine(models.Model):
    _name = 'mrp.dispatch.schedule.line'
    _description = 'Dispatch Schedule Work Order'
    _order = 'schedule_id, workcenter_id, sequence, id'
    _rec_name = 'workorder_id'

    schedule_id = fields.Many2one('mrp.dispatch.schedule', required=True, ondelete='cascade', index=True)
    schedule_state = fields.Selection(related='schedule_id.state', string='Schedule Status')
    company_id = fields.Many2one(related='schedule_id.company_id', store=True, index=True)
    workorder_id = fields.Many2one('mrp.workorder', string='Work Order', required=True, ondelete='cascade',
                                   readonly=True)
    production_id = fields.Many2one(related='workorder_id.production_id', store=True, string='Manufacturing Order')
    product_id = fields.Many2one(related='workorder_id.product_id', string='Product')
    operation_name = fields.Char(related='workorder_id.name', string='Operation')
    workorder_state = fields.Selection(related='workorder_id.state', string='Work Order Status')
    workcenter_id = fields.Many2one('mrp.workcenter', string='Work Center', required=True, readonly=True)
    sale_ref = fields.Char(string='Sales Order', readonly=True)
    partner_id = fields.Many2one('res.partner', string='Customer', readonly=True)
    line_type = fields.Selection(LINE_TYPES, string='Type', required=True, readonly=True)
    rank = fields.Integer(string='Rule Rank', readonly=True, aggregator=False,
                          help='Position of this work order in the dispatch rule order.')
    old_sequence = fields.Integer(string='Queue Before', readonly=True, aggregator=False)
    sequence = fields.Integer(string='Queue After', readonly=True, aggregator=False)
    old_date_start = fields.Datetime(string='Start Before', readonly=True)
    old_date_finished = fields.Datetime(string='End Before', readonly=True)
    date_start = fields.Datetime(string='Start After')
    date_finished = fields.Datetime(string='End After')
    duration_expected = fields.Float(string='Remaining Duration (min)', readonly=True)
    due_date = fields.Datetime(readonly=True)
    dispatch_priority = fields.Selection(DISPATCH_PRIORITIES, string='Customer Priority', readonly=True)
    critical_ratio = fields.Float(readonly=True, digits=(16, 2), aggregator=False,
                                 help='Hours left to the due date divided by the remaining processing hours of '
                                      'the manufacturing order. Below 1 means it will be late.')
    manually_moved = fields.Boolean(string='Dragged', readonly=True)
    is_moved = fields.Boolean(string='Moved', compute='_compute_flags', store=True)
    delta_hours = fields.Float(string='Shift (h)', compute='_compute_flags', store=True, digits=(16, 1),
                               aggregator=False)
    was_late = fields.Boolean(string='Late Before', compute='_compute_flags', store=True)
    is_late = fields.Boolean(string='Late After', compute='_compute_flags', store=True)
    has_overlap = fields.Boolean(string='Overlap', compute='_compute_has_overlap',
                                 help='Another work order of this schedule uses the same work center at the same time.')
    blocked_by_line_ids = fields.Many2many(
        'mrp.dispatch.schedule.line', string='Previous Operations', compute='_compute_dependency_lines')
    needed_by_line_ids = fields.Many2many(
        'mrp.dispatch.schedule.line', string='Next Operations', compute='_compute_dependency_lines')

    @api.depends('date_start', 'date_finished', 'old_date_start', 'old_date_finished', 'due_date')
    def _compute_flags(self):
        for line in self:
            line.is_moved = bool(line.date_start and line.date_start != line.old_date_start)
            if line.date_start and line.old_date_start:
                line.delta_hours = (line.date_start - line.old_date_start).total_seconds() / 3600.0
            else:
                line.delta_hours = 0.0
            line.was_late = bool(line.due_date and line.old_date_finished and line.old_date_finished > line.due_date)
            line.is_late = bool(line.due_date and line.date_finished and line.date_finished > line.due_date)

    @api.depends('date_start', 'date_finished', 'workcenter_id', 'schedule_id.line_ids.date_start')
    def _compute_has_overlap(self):
        for line in self:
            if not (line.date_start and line.date_finished):
                line.has_overlap = False
                continue
            line.has_overlap = any(
                other.date_start and other.date_finished
                and other.date_start < line.date_finished and line.date_start < other.date_finished
                for other in line.schedule_id.line_ids
                if other != line and other.workcenter_id == line.workcenter_id)

    @api.depends('workorder_id.blocked_by_workorder_ids', 'workorder_id.needed_by_workorder_ids',
                 'schedule_id.line_ids')
    def _compute_dependency_lines(self):
        for line in self:
            siblings = line.schedule_id.line_ids
            line.blocked_by_line_ids = siblings.filtered(
                lambda rec: rec.workorder_id in line.workorder_id.blocked_by_workorder_ids)
            line.needed_by_line_ids = siblings.filtered(
                lambda rec: rec.workorder_id in line.workorder_id.needed_by_workorder_ids)

    # ------------------------------------------------------------------
    # Manual moves (drag-and-drop in the Gantt chart)
    # ------------------------------------------------------------------

    def write(self, vals):
        if self.env.context.get('dispatch_engine'):
            return super().write(vals)
        self.check_access('write')
        if 'workcenter_id' in vals and any(line.workcenter_id.id != vals['workcenter_id'] for line in self):
            raise UserError(_('A work order can only be moved in time here, not to another work center.'))
        if any(key in vals for key in ('blocked_by_line_ids', 'needed_by_line_ids')):
            raise UserError(_('Operation order comes from the routing and cannot be changed here.'))
        if 'date_start' not in vals and 'date_finished' not in vals:
            return super().write(vals)
        for line in self:
            if 'date_start' in vals and vals['date_start']:
                new_start = fields.Datetime.to_datetime(vals['date_start'])
            else:
                # Resizing a bar: the duration comes from the routing, keep the start.
                new_start = line.date_start
            line._move_to(new_start)
        other_vals = {k: v for k, v in vals.items() if k not in ('date_start', 'date_finished', 'workcenter_id')}
        if other_vals:
            super().write(other_vals)
        return True

    @api.model
    def web_gantt_reschedule(self, vals, reschedule_method, record_id, dependency_field_name,
                             dependency_inverted_field_name, start_date_field_name, stop_date_field_name):
        """Gantt drag-and-drop: move the pill with the app's own rules (working time, frozen horizon, previous
        operation) and push the following operations; Odoo's generic dependency rescheduling is not used."""
        record = self.browse(record_id)
        siblings = record.schedule_id.line_ids
        before = {line.id: (line.date_start, line.date_finished, line.manually_moved) for line in siblings}
        record.write(vals)
        old_vals = {}
        for line in siblings:
            start, stop, moved = before[line.id]
            if (line.date_start, line.date_finished, line.manually_moved) != (start, stop, moved):
                old_vals[line.id] = {
                    'date_start': fields.Datetime.to_string(start),
                    'date_finished': fields.Datetime.to_string(stop),
                    'manually_moved': moved,
                }
        pushed = len(old_vals) - 1 if record.id in old_vals else len(old_vals)
        message = _('Work order moved.')
        if pushed > 0:
            message = _('Work order moved; %(count)s following operation(s) pushed later.', count=pushed)
        return {'type': 'success', 'message': message, 'old_vals_per_pill_id': old_vals}

    def action_rollback_scheduling(self, old_vals_per_pill_id):
        """Undo of a Gantt move: restore the exact previous dates of every line the move changed."""
        self.check_access('write')
        for line in self:
            if line.schedule_id.state != 'review':
                raise UserError(_('Only a schedule that is still to review can be changed.'))
            vals = old_vals_per_pill_id.get(str(line.id), old_vals_per_pill_id.get(line.id))
            if vals:
                line.with_context(dispatch_engine=True).write({
                    key: value for key, value in vals.items()
                    if key in ('date_start', 'date_finished', 'manually_moved')})
        self.schedule_id._renumber_lines()
        return True

    def _move_to(self, new_start):
        """Move this line to ``new_start`` (snapped to working time) and cascade downstream (FR-05, FR-06)."""
        self.ensure_one()
        schedule = self.schedule_id
        if schedule.state != 'review':
            raise UserError(_('Only a schedule that is still to review can be changed.'))
        if self.line_type == 'frozen':
            raise UserError(_(
                '%(wo)s starts inside the frozen horizon and cannot be moved.', wo=self.workorder_id.display_name))
        if not new_start:
            raise UserError(_('A start date is required.'))
        new_start = self._next_working_time(new_start)
        if schedule.horizon_end and new_start < schedule.horizon_end:
            raise UserError(_(
                'The frozen horizon ends on %(date)s: a work order cannot be moved before it.',
                date=self._format_dt(schedule.horizon_end)))
        upstream = self._upstream_finish()
        if upstream and new_start < upstream:
            raise UserError(_(
                '%(wo)s cannot start before its previous operation finishes (%(date)s). '
                'Operation order within a manufacturing order is always kept.',
                wo=self.workorder_id.display_name, date=self._format_dt(upstream)))
        new_finish = self._plan_finish(new_start)
        super(MrpDispatchScheduleLine, self).write({
            'date_start': new_start, 'date_finished': new_finish, 'manually_moved': True})
        self._cascade_downstream()
        schedule._renumber_lines()
        return True

    def _cascade_downstream(self):
        """Push following operations of the same manufacturing order that would start too early."""
        for following in self.needed_by_line_ids:
            upstream = following._upstream_finish()
            if following.date_start and upstream and following.date_start >= upstream:
                continue
            if following.line_type == 'frozen':
                raise UserError(_(
                    'This move would push %(wo)s, which is inside the frozen horizon.',
                    wo=following.workorder_id.display_name))
            schedule = following.schedule_id
            movable = schedule.line_ids.filtered(lambda rec: rec.line_type != 'frozen')
            slots = [(rec.date_start, rec.date_finished) for rec in movable
                     if rec != following and rec.workcenter_id == following.workcenter_id
                     and rec.date_start and rec.date_finished]
            earliest = max(upstream or schedule.horizon_end, schedule.horizon_end)
            start, stop = following.workcenter_id._get_first_available_slot(
                earliest, following.duration_expected,
                leaves_to_ignore=movable.workorder_id.leave_id, extra_leaves_slots=slots)
            if not start:
                raise UserError(_('%(wo)s cannot be re-planned: %(reason)s',
                                  wo=following.workorder_id.display_name, reason=stop))
            following.with_context(dispatch_engine=True).write({'date_start': start, 'date_finished': stop})
            following._cascade_downstream()

    def _upstream_finish(self):
        """Latest finish of the previous operations (proposed dates when they are in the schedule)."""
        self.ensure_one()
        by_wo = {line.workorder_id.id: line for line in self.schedule_id.line_ids}
        finish = None
        for workorder in self.workorder_id.blocked_by_workorder_ids:
            if workorder.state in ('done', 'cancel'):
                continue
            pred = by_wo.get(workorder.id)
            end = pred.date_finished if pred else workorder.date_finished
            if end and (finish is None or end > finish):
                finish = end
        return finish

    def _plan_finish(self, start):
        calendar = self.workcenter_id.resource_calendar_id
        if not calendar:
            return start + timedelta(minutes=self.duration_expected)
        # Only real time off counts here: slots of other work orders (time type "other") on the same calendar
        # must not stretch the dragged work order; overlaps are flagged instead.
        return calendar.plan_hours(
            self.duration_expected / 60.0, start, compute_leaves=True,
            domain=[('time_type', '=', 'leave')], resource=self.workcenter_id.resource_id)

    def _next_working_time(self, dt):
        """First working moment of the work center at or after ``dt`` (naive UTC in and out)."""
        calendar = self.workcenter_id.resource_calendar_id
        resource = self.workcenter_id.resource_id
        if not calendar or not resource:
            return dt
        start = utc.localize(dt)
        intervals = calendar._work_intervals_batch(
            start, start + timedelta(days=30), resources=resource, tz=timezone(calendar.tz or 'UTC'))[resource.id]
        for begin, end, _records in intervals:
            if end > start:
                return max(begin, start).astimezone(utc).replace(tzinfo=None)
        return dt

    def _format_dt(self, dt):
        return format_datetime(self.env, dt)

    def action_open_workorder(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'mrp.workorder',
            'res_id': self.workorder_id.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
        }
