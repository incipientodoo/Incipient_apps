import math
from collections import defaultdict
from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError
from odoo.tools import format_datetime

# Dates are compared at minute precision.
TOLERANCE = timedelta(minutes=1)
# Rounds of propagation from a delayed sub-assembly to the orders consuming it.
MAX_PROPAGATION = 5


def format_delay(hours):
    """Human readable delay: '3d 4h', '6h 30m'."""
    minutes = int(round((hours or 0.0) * 60))
    if minutes <= 0:
        return ''
    days, rest = divmod(minutes, 24 * 60)
    hrs, mins = divmod(rest, 60)
    if days:
        return f'{days}d {hrs}h' if hrs else f'{days}d'
    return f'{hrs}h {mins}m' if mins else f'{hrs}h'


def _overlaps(start, stop, slots):
    """Whether the period from ``start`` to ``stop`` overlaps any of the (start, stop) ``slots``."""
    return any(start < slot_stop and slot_start < stop for slot_start, slot_stop in slots)


class DisruptionRescheduleEngine:
    """Calculate new dates for confirmed manufacturing orders under the current disruptions.

    The engine never writes to the database. It looks at the situation as it is now:
    component supply (on-hand stock, receipts at the vendor's expected date, manufacturing
    outputs) allocated first-come first-served to the open demands of each warehouse, the
    maintenance windows that block work centers, and the work already planned on each work
    center. Each manufacturing order keeps its current dates unless one of these constraints
    pushes it later; work orders that are moved are booked in memory so that orders moved
    later in the same run do not take the same slot.
    """

    def __init__(self, env, company, now=None):
        """Prepare a run for ``company``: the reaction threshold, maintenance windows and empty bookings."""
        self.env = env
        self.company = company
        self.now = (now or fields.Datetime.now()).replace(second=0, microsecond=0)
        self.min_delay = max(company.disruption_min_delay, 0.0)
        self.windows = self._maintenance_windows()      # workcenter id -> [(start, stop, label)]
        self.bookings = defaultdict(list)               # workcenter id -> [(start, stop)]
        self.supply_overrides = {}                      # production id -> new finish date
        self._allocations = {}

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def run(self, productions):
        """Reschedule ``productions`` (and the orders consuming their output).

        :return: {'productions': [dict per delayed order], 'sales': [dict per order at risk]}
        """
        candidates = productions.filtered(lambda p: p.state == 'confirmed' and p.company_id == self.company)
        results = {}
        for _round in range(MAX_PROPAGATION):
            self.bookings = defaultdict(list)
            self._allocations = {}
            results = {}
            for production in candidates.sorted(lambda p: (p.date_start, p.id)):
                result = self._reschedule(production)
                if result and result['delay_hours'] >= self._threshold():
                    results[production.id] = result
            overrides = {pid: res['new_finish'] for pid, res in results.items()}
            consumers = self._consuming_productions(results) - candidates
            if not consumers and overrides == self.supply_overrides:
                break
            self.supply_overrides = overrides
            candidates |= consumers
        delayed = sorted(results.values(), key=lambda r: (r['current_start'], r['production'].id))
        return {'productions': delayed, 'sales': self._sales_at_risk(delayed)}

    def _threshold(self):
        """Minimum delay in hours for a manufacturing order to be proposed."""
        # A minute is the smallest delay worth reporting, even with a threshold of 0.
        return max(self.min_delay, 1 / 60)

    # ------------------------------------------------------------------
    # Manufacturing orders
    # ------------------------------------------------------------------

    def _reschedule(self, production):
        """New dates of a manufacturing order under component and work-center constraints.

        :return: dict with current/new dates, delay, reasons and work order slots, or None when the
            order does not finish later than planned.
        """
        material_date, material_reason = self._material_ready(production)
        workorders = production.workorder_ids.filtered(lambda wo: wo.state in ('blocked', 'ready'))
        current_start, current_finish = production.date_start, production.date_finished or production.date_start
        reasons = [material_reason] if material_reason and material_date > current_start + TOLERANCE else []
        workorder_slots = []
        if workorders and all(wo.leave_id for wo in workorders):
            new_start, new_finish, workorder_slots, capacity_reasons = self._reschedule_planned(
                production, workorders, material_date)
        elif workorders:
            new_start, new_finish, capacity_reasons = self._reschedule_unplanned(
                production, workorders, material_date)
        else:
            new_start = max(current_start, material_date or current_start)
            new_finish = current_finish + (new_start - current_start)
            capacity_reasons = []
        reasons += capacity_reasons
        if new_finish <= current_finish + TOLERANCE:
            return None
        return {
            'production': production,
            'current_start': current_start,
            'current_finish': current_finish,
            'new_start': max(new_start, current_start),
            'new_finish': new_finish,
            'delay_hours': (new_finish - current_finish).total_seconds() / 3600,
            'reason': '\n'.join(reasons),
            'workorders': workorder_slots,
        }

    def _ordered_workorders(self, workorders):
        """Sort the work orders by planned slot, then by routing sequence."""
        return workorders.sorted(lambda wo: (wo.leave_id.date_from or wo.production_id.date_start, wo.sequence, wo.id))

    def _predecessors(self, workorder, ordered):
        """Work orders that must finish before ``workorder``: its explicit blockers, else the previous one."""
        if workorder.blocked_by_workorder_ids:
            return workorder.blocked_by_workorder_ids
        if workorder.production_id.bom_id.allow_operation_dependencies:
            return workorder.browse()
        index = list(ordered).index(workorder)
        return ordered[index - 1:index] if index else workorder.browse()

    def _blocked_slots(self, workcenter, with_windows=True):
        """Periods the work center cannot be used: slots booked in this run and, optionally, maintenance."""
        slots = list(self.bookings[workcenter.id])
        if with_windows:
            slots += [(start, stop) for start, stop, _label in self.windows.get(workcenter.id, [])]
        return slots

    def _window_reason(self, workcenter, start, stop):
        """Label of the maintenance window overlapping the period on the work center, or False."""
        for w_start, w_stop, label in self.windows.get(workcenter.id, []):
            if start < w_stop and w_start < stop:
                return label
        return False

    def _first_slot(self, workcenter, start, duration, **kwargs):
        """First free slot of the work center from ``start``; raises when it has no calendar or no slot."""
        if not workcenter.resource_calendar_id:
            raise UserError(self.env._('There is no defined calendar on work center %s.', workcenter.display_name))
        slot_start, slot_stop = workcenter._get_first_available_slot(start, duration, **kwargs)
        if not slot_start:
            raise UserError(slot_stop or self.env._('Impossible to plan on work center %s.', workcenter.display_name))
        return slot_start, slot_stop

    def _reschedule_planned(self, production, workorders, material_date):
        """Work orders already have a slot: keep each slot unless a constraint invalidates it."""
        ordered = self._ordered_workorders(workorders)
        own_leaves = ordered.leave_id
        new, slots, reasons = {}, [], []
        for workorder in ordered:
            workcenter = workorder.workcenter_id
            current_start, current_stop = workorder.leave_id.date_from, workorder.leave_id.date_to
            earliest = current_start
            if material_date and material_date > earliest:
                earliest = material_date
            for predecessor in self._predecessors(workorder, ordered):
                if predecessor.id in new and new[predecessor.id][1] > earliest:
                    earliest = new[predecessor.id][1]
            blocked = self._blocked_slots(workcenter)
            if earliest <= current_start + TOLERANCE and not _overlaps(current_start, current_stop, blocked):
                start, stop = current_start, current_stop
            else:
                start, stop = self._first_slot(
                    workcenter, earliest, workorder.duration_expected,
                    leaves_to_ignore=own_leaves, extra_leaves_slots=blocked)
                label = self._window_reason(workcenter, earliest, stop)
                if label and label not in reasons:
                    reasons.append(label)
                self.bookings[workcenter.id].append((start, stop))
            new[workorder.id] = (start, stop)
            slots.append({
                'workorder': workorder,
                'workcenter': workcenter,
                'current_start': current_start,
                'current_finish': current_stop,
                'new_start': start,
                'new_finish': stop,
            })
        new_start = min(start for start, _stop in new.values())
        new_finish = max(stop for _start, stop in new.values())
        return new_start, new_finish, slots, reasons

    def _simulate(self, workorders, start, with_windows):
        """Plan the work orders one after another from ``start`` without saving anything.

        :return: (first start, last end, {work order id: (start, stop)})
        """
        first, cursor, ends = None, start, {}
        for workorder in workorders:
            slot_start, slot_stop = self._first_slot(
                workorder.workcenter_id, cursor, workorder.duration_expected,
                extra_leaves_slots=self._blocked_slots(workorder.workcenter_id, with_windows))
            first = first or slot_start
            cursor = slot_stop
            ends[workorder.id] = (slot_start, slot_stop)
        return first, cursor, ends

    def _reschedule_unplanned(self, production, workorders, material_date):
        """Work orders without a slot: compare a simulation of the routing under the
        disruptions with the same simulation without them, and shift the order dates by the
        difference."""
        ordered = workorders.sorted(lambda wo: (wo.sequence, wo.id))
        start = production.date_start
        base_first, base_end, _ends = self._simulate(ordered, start, with_windows=False)
        new_from = max(start, material_date or start)
        new_first, new_end, ends = self._simulate(ordered, new_from, with_windows=True)
        reasons = []
        _plain_first, plain_end, _plain_ends = self._simulate(ordered, new_from, with_windows=False)
        if new_end > plain_end + TOLERANCE:
            # The routing was pushed by a maintenance window it had to skip.
            for workcenter in ordered.workcenter_id:
                label = self._window_reason(workcenter, new_from, new_end)
                if label and label not in reasons:
                    reasons.append(label)
        start_shift = max(new_first - base_first, timedelta())
        finish_shift = max(new_end - base_end, timedelta())
        if finish_shift > TOLERANCE:
            for workorder in ordered:
                self.bookings[workorder.workcenter_id.id].append(ends[workorder.id])
        current_finish = production.date_finished or base_end
        return start + start_shift, current_finish + finish_shift, reasons

    def _consuming_productions(self, results):
        """Confirmed orders that consume the products of the delayed orders."""
        delayed = self.env['mrp.production'].browse(list(results))
        if not delayed:
            return delayed
        return self.env['mrp.production'].search([
            ('company_id', '=', self.company.id),
            ('state', '=', 'confirmed'),
            ('move_raw_ids', 'any', [
                ('product_id', 'in', delayed.product_id.ids),
                ('state', 'not in', ('done', 'cancel')),
            ]),
        ])

    # ------------------------------------------------------------------
    # Component supply
    # ------------------------------------------------------------------

    def _warehouse(self, production):
        """Warehouse whose stock and supply feed the components of the manufacturing order."""
        return production.picking_type_id.warehouse_id or production.location_src_id.warehouse_id

    def _material_ready(self, production):
        """Latest date at which a component of ``production`` becomes available, or None
        when every component is in stock."""
        warehouse = self._warehouse(production)
        ready, reason = None, False
        if not warehouse:
            return ready, reason
        for move in production.move_raw_ids:
            if move.state in ('done', 'cancel') or not move.product_id.is_storable:
                continue
            date, why = self._allocation(move.product_id, warehouse).get(move.id, (None, False))
            if date and (not ready or date > ready):
                ready, reason = date, why
        return ready, reason

    def _allocation(self, product, warehouse):
        """Allocate on-hand stock and incoming supply to the open demands of the warehouse,
        first come first served by date.

        :return: {move id: (date the move is covered or None when in stock, reason)}
        """
        key = (product.id, warehouse.id)
        if key in self._allocations:
            return self._allocations[key]
        rounding = product.uom_id.rounding
        moves = self.env['stock.move'].search([
            ('product_id', '=', product.id),
            ('company_id', '=', self.company.id),
            ('state', 'not in', ('draft', 'done', 'cancel')),
            '|',
            '&', ('location_dest_id.warehouse_id', '=', warehouse.id), ('location_id.warehouse_id', '!=', warehouse.id),
            '&', ('location_id.warehouse_id', '=', warehouse.id), ('location_dest_id.warehouse_id', '!=', warehouse.id),
        ])
        supplies, demands, reserved_total = [], [], 0.0
        for move in moves:
            if move.location_dest_id.warehouse_id == warehouse:
                supplies.append((self._supply_date(move), move.id, move.product_qty, move))
            else:
                reserved = min(move.product_uom._compute_quantity(move.quantity, product.uom_id), move.product_qty)
                reserved_total += reserved
                demands.append((move.date, move.id, move.product_qty - reserved, move))
        supplies.sort(key=lambda s: (s[0], s[1]))
        demands.sort(key=lambda d: (d[0], d[1]))

        on_hand = product.with_context(warehouse_id=warehouse.id).qty_available
        pool = on_hand - reserved_total
        index, last_supply = 0, None
        allocation = {}
        for _date, move_id, need, _move in demands:
            if product.uom_id.compare(need, 0.0) <= 0:
                allocation[move_id] = (None, False)
                continue
            pool -= need
            while pool < -rounding / 2 and index < len(supplies):
                last_supply = supplies[index]
                pool += last_supply[2]
                index += 1
            if pool >= -rounding / 2:
                if last_supply:
                    date = max(last_supply[0], self.now)
                    allocation[move_id] = (date, self._supply_reason(product, last_supply[3], date))
                else:
                    allocation[move_id] = (None, False)
            else:
                allocation[move_id] = self._replenishment(product, -pool)
        self._allocations[key] = allocation
        return allocation

    def _supply_date(self, move):
        """Date an incoming move brings stock: its delayed MO finish in this run, the vendor date or the move date."""
        if move.production_id.id in self.supply_overrides:
            return self.supply_overrides[move.production_id.id]
        if move.purchase_line_id:
            return move.purchase_line_id.date_planned or move.date
        return move.date

    def _supply_reason(self, product, move, date):
        """Explain which supply document makes the component available at ``date``."""
        origin = (move.purchase_line_id.order_id.name or move.production_id.name
                  or move.picking_id.name or move.reference or '')
        return self.env._('Component %(product)s available on %(date)s (%(origin)s)',
                          product=product.display_name, date=self._format(date), origin=origin)

    def _replenishment(self, product, shortage):
        """Date at which a shortage with no planned supply can be covered: manufacturing
        lead time for in-house products, otherwise vendor lead time."""
        bom = self.env['mrp.bom']._bom_find(product, company_id=self.company.id, bom_type='normal')[product]
        if bom:
            days = bom.produce_delay + bom.days_to_prepare_mo
        else:
            seller = product._select_seller(quantity=shortage, uom_id=product.uom_id)
            days = (seller.delay + self.company.days_to_purchase) if seller else 0
        date = self.now + timedelta(days=days)
        return date, self.env._(
            'Component %(product)s short by %(qty)s %(uom)s with no planned supply (lead time %(days)s days)',
            product=product.display_name, qty=product.uom_id.round(shortage), uom=product.uom_id.name,
            days=int(days) if float(days).is_integer() else days)

    # ------------------------------------------------------------------
    # Work-center downtime
    # ------------------------------------------------------------------

    def _maintenance_windows(self):
        """Upcoming maintenance downtimes per work center, with a label used as delay reason."""
        windows = defaultdict(list)
        if not self.company.disruption_maintenance:
            return windows
        requests = self.env['maintenance.request'].search([
            ('company_id', '=', self.company.id),
            ('archive', '=', False),
            ('stage_id.done', '=', False),
            ('schedule_date', '!=', False),
            ('schedule_end', '>', self.now),
        ])
        for request in requests:
            workcenter = request._get_disruption_workcenter()
            if workcenter and request.schedule_end > request.schedule_date:
                label = self.env._('Work center %(wc)s under maintenance %(start)s → %(stop)s (%(request)s)',
                                   wc=workcenter.display_name, start=self._format(request.schedule_date),
                                   stop=self._format(request.schedule_end), request=request.name)
                windows[workcenter.id].append((request.schedule_date, request.schedule_end, label))
        return windows

    # ------------------------------------------------------------------
    # Sales orders
    # ------------------------------------------------------------------

    def _sales_at_risk(self, delayed):
        """Confirmed sales orders not fully delivered whose delayed MOs finish after the committed date."""
        expected, productions = {}, defaultdict(lambda: self.env['mrp.production'])
        for result in delayed:
            production = result['production']
            orders = production.reference_ids.sale_ids | production.sale_line_id.order_id
            for order in orders.filtered(lambda o: o.state == 'sale' and o.company_id == self.company):
                if order.delivery_status == 'full':
                    continue
                expected[order] = max(expected.get(order, result['new_finish']), result['new_finish'])
                productions[order] |= production
        sales = []
        for order, new_date in expected.items():
            committed = order.commitment_date or order.expected_date
            if not committed or new_date <= committed + TOLERANCE:
                continue
            sales.append({
                'order': order,
                'committed_date': committed,
                'new_date': new_date,
                'days_late': math.ceil((new_date - committed).total_seconds() / 86400),
                'productions': productions[order],
            })
        return sorted(sales, key=lambda s: (-s['days_late'], s['order'].id))

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _format(self, date):
        """Format a date with time in the user's or company's timezone for delay reasons."""
        tz = self.env.context.get('tz') or self.env.user.tz or self.company.partner_id.tz or 'UTC'
        return format_datetime(self.env, date, tz=tz, dt_format='d MMM HH:mm')
