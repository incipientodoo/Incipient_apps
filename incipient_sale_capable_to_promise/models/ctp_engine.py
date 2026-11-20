from collections import defaultdict
from datetime import timedelta

from pytz import timezone, utc

from odoo import fields
from odoo.tools import format_datetime
from odoo.tools.date_utils import localized
from odoo.tools.float_utils import float_compare, float_round

# Simulation slots are compared at minute precision.
TOLERANCE = timedelta(minutes=1)
# Same horizon as mrp.workcenter._get_first_available_slot (50 x 14 days).
SEARCH_WINDOW = timedelta(days=14)
SEARCH_ITERATIONS = 50


class CapableToPromiseSimulation:
    """Read-only capable-to-promise simulation for one warehouse.

    The simulation never writes to the database. Work-center bookings made during the run
    are kept in memory (``extra_slots``) and fed to Odoo's own slot search through its
    ``extra_leaves_slots`` argument, and component consumption is kept in ``consumed``.
    One instance can simulate several lines in sequence, so that a later line of the same
    quotation sees the capacity and material taken by the earlier ones.
    """

    def __init__(self, env, company, warehouse, now=None):
        """Set up an empty in-memory simulation for ``warehouse`` using the company CTP settings."""
        self.env = env
        self.company = company
        self.warehouse = warehouse
        self.now = (now or fields.Datetime.now()).replace(second=0, microsecond=0)
        self.max_depth = max(company.ctp_max_bom_depth, 0)
        self.include_unplanned = company.ctp_include_unplanned_load
        self.extra_slots = defaultdict(list)    # workcenter id -> [(start, stop)]
        self.consumed = defaultdict(list)       # product id -> [(date, -qty)]
        self._supply_cache = {}                 # product id -> (on hand, [(date, delta)])
        self._backlog_loaded = set()
        self._warehouse_location_ids = None
        self.details = []

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def simulate(self, product, quantity, uom):
        """Simulate producing ``quantity`` ``uom`` of ``product``.

        :return: dict with ``state`` ('na', 'missing' or 'ok') and, depending on the state,
                 ``message`` or ``date``, ``constraint_type``, ``constraint`` and ``details``.
        """
        _ = self.env._
        self.details = []
        bom = self._find_bom(product)
        if not bom and not self._has_manufacture_route(product):
            return {'state': 'na'}
        missing = self._check_data(product, bom)
        if missing:
            return {'state': 'missing', 'message': missing}
        qty_bom = uom._compute_quantity(quantity, bom.product_uom_id)
        self.details.append(_("Production of %(qty)s %(uom)s %(product)s (BoM %(bom)s)",
                              qty=quantity, uom=uom.name, product=product.display_name,
                              bom=bom.display_name))
        result = self._simulate_production(product, bom, qty_bom, depth=0)
        if 'error' in result:
            return {'state': 'missing', 'message': result['error']}
        cause_type, cause_label = result['cause']
        self.details.append(_("Earliest feasible completion: %(date)s", date=self._format(result['date'])))
        self.details.append(_("Binding constraint: %(label)s", label=cause_label))
        return {
            'state': 'ok',
            'date': result['date'],
            'constraint_type': cause_type,
            'constraint': cause_label,
            'details': '\n'.join(self.details),
        }

    # ------------------------------------------------------------------
    # Master data
    # ------------------------------------------------------------------

    def _find_bom(self, product):
        """Return the normal BoM used to manufacture ``product`` in this warehouse."""
        return self.env['mrp.bom']._bom_find(
            product, picking_type=self.warehouse.manu_type_id,
            company_id=self.company.id, bom_type='normal')[product]

    def _has_manufacture_route(self, product):
        """Return True when the product or its category has a Manufacture route."""
        routes = product.route_ids | product.categ_id.total_route_ids
        return 'manufacture' in routes.rule_ids.mapped('action')

    def _operations(self, product, bom):
        """Return the BoM operations that apply to this product variant, in routing order."""
        return bom.operation_ids.filtered(
            lambda op: not op._skip_operation_line(product)
        ).sorted(lambda op: (op.sequence, op.id))

    def _check_data(self, product, bom):
        """Return a message describing the missing master data, or False."""
        _ = self.env._
        if not bom:
            return _("No bill of materials found for %s.", product.display_name)
        operations = self._operations(product, bom)
        if not operations:
            return _("Routing is missing: bill of materials %s has no operations.",
                     bom.display_name)
        for workcenter in operations.workcenter_id:
            if not workcenter.resource_calendar_id:
                return _("Work center %s has no working calendar.", workcenter.display_name)
        return False

    # ------------------------------------------------------------------
    # Production simulation
    # ------------------------------------------------------------------

    def _simulate_production(self, product, bom, qty_bom, depth):
        """Book the routing of ``bom`` for ``qty_bom`` (in BoM unit) in memory.

        :return: {'date': completion datetime, 'cause': (type, label)} or {'error': message}
        """
        _ = self.env._
        indent = '    ' * (depth + 1)
        operations = self._operations(product, bom)

        # Component requirements per operation. Components not linked to an operation are
        # needed by the first one. Non-storable components are considered always available.
        factor = qty_bom / (bom.product_qty or 1.0)
        _boms, bom_lines = bom.explode(product, factor, picking_type=bom.picking_type_id)
        requirements = defaultdict(lambda: defaultdict(float))
        for line, line_data in bom_lines:
            component = line.product_id
            if not component.is_storable:
                continue
            if line.bom_id == bom:
                operation = line.operation_id
            else:
                parent_line = line_data.get('parent_line')
                operation = parent_line.operation_id if parent_line else line.operation_id
            if operation not in operations:
                operation = operations[:1]
            requirements[operation.id][component] += line.product_uom_id._compute_quantity(
                line_data['qty'], component.uom_id)

        component_ready = {}
        for operation in operations:
            ready_date, ready_cause = self.now, None
            for component, qty in requirements[operation.id].items():
                date, cause = self._component_ready(component, qty, depth, indent)
                if date > ready_date:
                    ready_date, ready_cause = date, cause
            component_ready[operation.id] = (ready_date, ready_cause)

        default_cause = ('routing', _("Routing duration (capacity and components available)"))
        finish, causes = {}, {}
        previous = operations.browse()
        for operation in self._ordered_operations(bom, operations):
            start_min, cause = self.now, default_cause
            if bom.allow_operation_dependencies:
                predecessors = operation.blocked_by_operation_ids & operations
            else:
                predecessors = previous
            for predecessor in predecessors:
                if finish[predecessor.id] > start_min:
                    start_min, cause = finish[predecessor.id], causes[predecessor.id]
            ready_date, ready_cause = component_ready[operation.id]
            if ready_cause and ready_date > start_min:
                start_min, cause = ready_date, ready_cause

            booking = self._book_operation(operation, product, bom, qty_bom, start_min)
            if 'error' in booking:
                return booking
            workcenter = booking['workcenter']
            if booking['start'] > self._first_working_moment(workcenter, start_min) + TOLERANCE:
                cause = ('workcenter', _("Work Center: %(wc)s (fully booked until %(date)s)",
                                         wc=workcenter.display_name, date=self._format(booking['start'])))
            finish[operation.id] = booking['stop']
            causes[operation.id] = cause
            self.details.append(_("%(indent)sOperation %(op)s on %(wc)s: %(start)s → %(stop)s (%(minutes)s min)",
                                  indent=indent, op=operation.name, wc=workcenter.display_name,
                                  start=self._format(booking['start']), stop=self._format(booking['stop']),
                                  minutes=round(booking['duration'])))
            previous = operation

        last = max(operations, key=lambda op: finish[op.id])
        return {'date': finish[last.id], 'cause': causes[last.id]}

    def _ordered_operations(self, bom, operations):
        """Operations in an order where every predecessor comes first."""
        if not bom.allow_operation_dependencies:
            return operations
        ordered, remaining = [], list(operations)
        while remaining:
            done = set(op.id for op in ordered)
            ready = [op for op in remaining if all(p.id in done for p in op.blocked_by_operation_ids & operations)]
            # A cycle is prevented by a constraint on mrp.routing.workcenter; never loop forever anyway.
            ready = ready or remaining[:1]
            ordered += ready
            remaining = [op for op in remaining if op not in ready]
        return ordered

    def _operation_duration(self, operation, workcenter, product, bom, qty_bom):
        """Expected duration in minutes, computed like mrp.workorder._get_duration_expected."""
        capacity, setup, cleanup = workcenter._get_capacity(product, bom.product_uom_id, bom.product_qty or 1)
        cycle_number = float_round(qty_bom / (capacity or 1.0), precision_digits=0, rounding_method='UP')
        return setup + cleanup + cycle_number * operation.time_cycle * 100.0 / (workcenter.time_efficiency or 100.0)

    def _book_operation(self, operation, product, bom, qty_bom, start_min):
        """Find the earliest slot among the operation work center and its alternatives,
        then book it in memory."""
        best = None
        workcenters = operation.workcenter_id | operation.workcenter_id.alternative_workcenter_ids
        for workcenter in workcenters:
            if not workcenter.resource_calendar_id:
                continue
            duration = self._operation_duration(operation, workcenter, product, bom, qty_bom)
            self._load_backlog(workcenter)
            start, stop = workcenter._get_first_available_slot(
                start_min, duration, extra_leaves_slots=self.extra_slots[workcenter.id])
            if not start:
                continue
            if not best or stop < best['stop']:
                best = {'workcenter': workcenter, 'start': start, 'stop': stop, 'duration': duration}
        if not best:
            return {'error': self.env._(
                "No free slot found within the planning horizon for operation %s.",
                operation.name)}
        self.extra_slots[best['workcenter'].id].append((best['start'], best['stop']))
        return best

    def _load_backlog(self, workcenter):
        """Queue the remaining work of unplanned work orders on the work center.

        Planned work orders already block the calendar through their leave, so only the
        work orders without a leave are added here, in manufacturing order start order."""
        if not self.include_unplanned or workcenter.id in self._backlog_loaded:
            return
        self._backlog_loaded.add(workcenter.id)
        workorders = self.env['mrp.workorder'].search([
            ('workcenter_id', '=', workcenter.id),
            ('state', 'in', ('blocked', 'ready', 'progress')),
            ('leave_id', '=', False),
            ('production_id.state', 'in', ('confirmed', 'progress', 'to_close')),
        ])
        for workorder in workorders.sorted(
                lambda wo: (wo.production_id.date_start or self.now, wo.production_id.id, wo.id)):
            remaining = workorder.duration_expected - workorder.duration
            if remaining <= 0:
                continue
            start_min = max(self.now, workorder.production_id.date_start or self.now)
            start, stop = workcenter._get_first_available_slot(
                start_min, remaining, extra_leaves_slots=self.extra_slots[workcenter.id])
            if start:
                self.extra_slots[workcenter.id].append((start, stop))

    def _first_working_moment(self, workcenter, date):
        """First moment at or after ``date`` that is working time on the work-center calendar,
        ignoring any booked work. Used to tell a busy work center from plain non-working hours."""
        calendar = workcenter.resource_calendar_id
        resource = workcenter.resource_id
        start = localized(date)
        for n in range(SEARCH_ITERATIONS):
            window_start = start + SEARCH_WINDOW * n
            intervals = calendar._work_intervals_batch(
                window_start, window_start + SEARCH_WINDOW, resources=resource, tz=timezone(calendar.tz))[resource.id]
            for interval_start, interval_stop, _records in intervals:
                if interval_stop > start:
                    return max(interval_start, start).astimezone(utc).replace(tzinfo=None)
        return date

    # ------------------------------------------------------------------
    # Component supply
    # ------------------------------------------------------------------

    def _component_ready(self, component, qty, depth, indent):
        """Earliest date ``qty`` of ``component`` can be consumed without taking stock already
        promised to other documents, and the constraint that set it (None when in stock)."""
        _ = self.env._
        rounding = component.uom_id.rounding
        points = self._projection(component)

        # Suffix minimum: the stock never drops below this value from the point onwards.
        suffix, running = [], float('inf')
        for date, balance in reversed(points):
            running = min(running, balance)
            suffix.append((date, running))
        suffix.reverse()

        for date, min_balance in suffix:
            if float_compare(min_balance, qty, precision_rounding=rounding) >= 0:
                self.consumed[component.id].append((date, -qty))
                if date <= self.now:
                    self.details.append(_("%(indent)sComponent %(c)s × %(q)s: available in stock",
                                          indent=indent, c=component.display_name, q=qty))
                    return self.now, None
                self.details.append(_("%(indent)sComponent %(c)s × %(q)s: available from incoming supply on %(date)s",
                                      indent=indent, c=component.display_name, q=qty, date=self._format(date)))
                return date, ('component', _("Component: %(c)s (incoming supply on %(date)s)",
                                             c=component.display_name, date=self._format(date)))

        available = max(suffix[0][1], 0.0)
        shortage = qty - available
        date, cause = self._replenish(component, shortage, depth, indent)
        # The replenished quantity is consumed on arrival, only the available part leaves the stock.
        self.consumed[component.id].append((date, -available))
        return date, cause

    def _replenish(self, component, qty, depth, indent):
        """Date at which a shortage of ``qty`` can be covered: simulated production for
        in-house sub-assemblies, otherwise lead time."""
        _ = self.env._
        bom = self._find_bom(component)
        if bom:
            if depth + 1 <= self.max_depth and not self._check_data(component, bom):
                self.details.append(_("%(indent)sComponent %(c)s × %(q)s: short, simulating sub-assembly production",
                                      indent=indent, c=component.display_name, q=qty))
                sub = self._simulate_production(
                    component, bom, component.uom_id._compute_quantity(qty, bom.product_uom_id), depth + 1)
                if 'error' not in sub:
                    return sub['date'], ('component', _("Component: %(c)s (sub-assembly) ← %(cause)s",
                                                        c=component.display_name, cause=sub['cause'][1]))
            days = self._days(bom.produce_delay + bom.days_to_prepare_mo)
            date = self.now + timedelta(days=days)
            self.details.append(_("%(indent)sComponent %(c)s × %(q)s: short, manufacturing lead time %(days)s days",
                                  indent=indent, c=component.display_name, q=qty, days=days))
            return date, ('component', _("Component: %(c)s (manufacturing lead time %(days)s days)",
                                         c=component.display_name, days=days))

        seller = component._select_seller(quantity=qty, uom_id=component.uom_id)
        if seller:
            days = self._days(seller.delay + self.company.days_to_purchase)
            date = self.now + timedelta(days=days)
            self.details.append(_(
                "%(indent)sComponent %(c)s × %(q)s: short, vendor lead time %(days)s days (%(vendor)s)",
                indent=indent, c=component.display_name, q=qty, days=days,
                vendor=seller.partner_id.display_name))
            return date, ('component', _("Component: %(c)s (vendor lead time %(days)s days)",
                                         c=component.display_name, days=days))

        self.details.append(_("%(indent)sComponent %(c)s × %(q)s: short and no vendor or bill of materials configured",
                              indent=indent, c=component.display_name, q=qty))
        return self.now, ('component', _("Component: %(c)s (short, no supply source configured)",
                                         c=component.display_name))

    def _projection(self, component):
        """Projected stock of the warehouse as [(date, balance)], first point is now."""
        on_hand, events = self._supply(component)
        balance = on_hand
        future = defaultdict(float)
        for date, delta in events + self.consumed[component.id]:
            if date <= self.now:
                balance += delta
            else:
                future[date] += delta
        points = [(self.now, balance)]
        for date in sorted(future):
            balance += future[date]
            points.append((date, balance))
        return points

    def _supply(self, component):
        """On-hand quantity and planned stock moves in and out of the warehouse:
        receipts, manufacturing outputs, deliveries and manufacturing consumption."""
        if component.id not in self._supply_cache:
            location_ids = self._get_warehouse_location_ids()
            moves = self.env['stock.move'].search([
                ('product_id', '=', component.id),
                ('company_id', '=', self.company.id),
                ('state', 'not in', ('draft', 'done', 'cancel')),
                '|',
                '&', ('location_dest_id', 'in', location_ids), ('location_id', 'not in', location_ids),
                '&', ('location_id', 'in', location_ids), ('location_dest_id', 'not in', location_ids),
            ])
            events = []
            for move in moves:
                sign = 1 if move.location_dest_id.id in location_ids else -1
                events.append((move.date, sign * move.product_qty))
            on_hand = component.with_context(warehouse_id=self.warehouse.id).qty_available
            self._supply_cache[component.id] = (on_hand, events)
        return self._supply_cache[component.id]

    def _get_warehouse_location_ids(self):
        """Return (and cache) the ids of all stock locations of the warehouse."""
        if self._warehouse_location_ids is None:
            self._warehouse_location_ids = set(self.env['stock.location'].search([
                ('warehouse_id', '=', self.warehouse.id),
            ]).ids)
        return list(self._warehouse_location_ids)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _days(self, days):
        """Return a day count as an int when it is whole, for readable detail messages."""
        return int(days) if float(days).is_integer() else days

    def _format(self, date):
        """Format a datetime in the user's timezone for the simulation details."""
        return format_datetime(
            self.env, date, tz=self.env.context.get('tz') or self.env.user.tz or 'UTC', dt_format='short')
