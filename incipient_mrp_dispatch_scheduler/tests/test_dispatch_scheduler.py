from datetime import datetime, timedelta

from freezegun import freeze_time

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase

# Monday 1 March 2027, 07:00 UTC: one hour before the shift starts.
NOW = datetime(2027, 3, 1, 7, 0)


@tagged('post_install', '-at_install')
@freeze_time(NOW)
class TestDispatchScheduler(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True, tz='UTC'))
        cls.env.user.tz = 'UTC'
        cls.env.user.group_ids += cls.env.ref('mrp.group_mrp_routings')
        cls.company = cls.env.company
        cls.company.dispatch_frozen_horizon = 0.0
        cls.env.ref('stock.route_warehouse0_mto').active = True
        cls.calendar = cls.env['resource.calendar'].create({
            'name': 'Day shift (UTC)',
            'tz': 'UTC',
            'attendance_ids': [Command.clear()] + [
                Command.create({'name': f'Day {day}', 'dayofweek': str(day), 'hour_from': 8, 'hour_to': 17,
                                'day_period': 'full_day'})
                for day in range(5)
            ],
        })
        cls.wc_cut = cls.env['mrp.workcenter'].create({
            'name': 'Cutting', 'resource_calendar_id': cls.calendar.id, 'time_efficiency': 100,
            'time_start': 0, 'time_stop': 0,
        })
        cls.wc_assembly = cls.env['mrp.workcenter'].create({
            'name': 'Assembly', 'resource_calendar_id': cls.calendar.id, 'time_efficiency': 100,
            'time_start': 0, 'time_stop': 0,
        })
        routes = [Command.set([cls.env.ref('mrp.route_warehouse0_manufacture').id,
                               cls.env.ref('stock.route_warehouse0_mto').id])]
        cls.panel = cls.env['product.product'].create({
            'name': 'Panel', 'type': 'consu', 'is_storable': True, 'route_ids': routes})
        cls.cabinet = cls.env['product.product'].create({
            'name': 'Cabinet', 'type': 'consu', 'is_storable': True, 'route_ids': routes})
        cls.bom_panel = cls.env['mrp.bom'].create({
            'product_tmpl_id': cls.panel.product_tmpl_id.id, 'product_qty': 1,
            'operation_ids': [Command.create({
                'name': 'Cut', 'workcenter_id': cls.wc_cut.id, 'time_mode': 'manual', 'time_cycle_manual': 60})],
        })
        cls.bom_cabinet = cls.env['mrp.bom'].create({
            'product_tmpl_id': cls.cabinet.product_tmpl_id.id, 'product_qty': 1,
            'operation_ids': [
                Command.create({'name': 'Cut', 'workcenter_id': cls.wc_cut.id, 'sequence': 10,
                                'time_mode': 'manual', 'time_cycle_manual': 60}),
                Command.create({'name': 'Assemble', 'workcenter_id': cls.wc_assembly.id, 'sequence': 20,
                                'time_mode': 'manual', 'time_cycle_manual': 60}),
            ],
        })
        cls.Schedule = cls.env['mrp.dispatch.schedule']

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _at(self, days, hour):
        return datetime(2027, 3, 1) + timedelta(days=days, hours=hour)

    def _mo(self, product=None, deadline=None):
        product = product or self.panel
        mo = self.env['mrp.production'].create({
            'product_id': product.id,
            'bom_id': (self.bom_cabinet if product == self.cabinet else self.bom_panel).id,
            'product_qty': 1,
            'date_start': NOW,
        })
        mo.action_confirm()
        if deadline:
            mo.date_deadline = deadline
        mo.button_plan()
        return mo

    def _schedule(self, rule='edd', workcenters=None, horizon=0.0):
        schedule = self.Schedule.create({
            'rule': rule,
            'workcenter_ids': [Command.set((workcenters or self.wc_cut).ids)],
            'frozen_horizon': horizon,
        })
        schedule.action_compute()
        return schedule

    def _line(self, schedule, workorder):
        return schedule.line_ids.filtered(lambda rec: rec.workorder_id == workorder)

    def _sale(self, partner, commitment, product=None):
        order = self.env['sale.order'].create({
            'partner_id': partner.id,
            'commitment_date': commitment,
            'order_line': [Command.create({'product_id': (product or self.panel).id, 'product_uom_qty': 1})],
        })
        order.action_confirm()
        mo = self.env['mrp.production'].search(
            [('product_id', '=', (product or self.panel).id)], order='id desc', limit=1)
        mo.button_plan()
        return order, mo

    # ------------------------------------------------------------------
    # Acceptance criteria
    # ------------------------------------------------------------------

    def test_ac01_earliest_due_date(self):
        """Three work orders confirmed in reverse due-date order are re-sequenced earliest due first."""
        mo1 = self._mo(deadline=self._at(4, 17))
        mo2 = self._mo(deadline=self._at(2, 17))
        mo3 = self._mo(deadline=self._at(1, 17))
        self.assertLess(mo1.workorder_ids.date_start, mo3.workorder_ids.date_start, 'planned in confirmation order')

        schedule = self._schedule('edd')
        self.assertEqual(schedule.state, 'review')
        lines = [self._line(schedule, mo.workorder_ids) for mo in (mo3, mo2, mo1)]
        self.assertEqual([rec.date_start for rec in lines], [self._at(0, 8), self._at(0, 9), self._at(0, 10)])
        self.assertEqual([rec.sequence for rec in lines], [1, 2, 3])
        # FR-08: nothing changes before confirmation.
        self.assertEqual(mo3.workorder_ids.date_start, self._at(0, 10))

        schedule.action_confirm()
        self.assertEqual(schedule.state, 'done')
        self.assertEqual(mo3.workorder_ids.date_start, self._at(0, 8))
        self.assertEqual(mo2.workorder_ids.date_start, self._at(0, 9))
        self.assertEqual(mo1.workorder_ids.date_start, self._at(0, 10))
        self.assertEqual(mo1.workorder_ids.date_finished, self._at(0, 11))
        self.assertEqual(mo3.workorder_ids.dispatch_sequence, 1)
        self.assertEqual(mo3.workorder_ids.dispatch_schedule_id, schedule)

    def test_ac02_frozen_horizon_and_boundary(self):
        """A work order starting inside the horizon keeps its dates; one starting exactly at its end moves."""
        mo1 = self._mo(deadline=self._at(4, 17))  # 08:00, inside a 2-hour horizon (07:00-09:00)
        mo2 = self._mo(deadline=self._at(3, 17))  # 09:00, exactly at the end of the horizon
        mo3 = self._mo(deadline=self._at(1, 17))  # 10:00
        schedule = self._schedule('edd', horizon=2.0)
        self.assertEqual(schedule.horizon_end, self._at(0, 9))
        frozen = self._line(schedule, mo1.workorder_ids)
        self.assertEqual(frozen.line_type, 'frozen')
        self.assertEqual(frozen.date_start, self._at(0, 8))
        self.assertEqual(self._line(schedule, mo2.workorder_ids).line_type, 'resequence')
        self.assertEqual(self._line(schedule, mo3.workorder_ids).date_start, self._at(0, 9))
        self.assertEqual(self._line(schedule, mo2.workorder_ids).date_start, self._at(0, 10))
        schedule.action_confirm()
        self.assertEqual(mo1.workorder_ids.date_start, self._at(0, 8))
        self.assertEqual(mo1.workorder_ids.date_finished, self._at(0, 9))
        # A frozen line cannot be dragged, and nothing can be dragged into the horizon.
        schedule2 = self._schedule('edd', horizon=2.0)
        with self.assertRaises(UserError):
            self._line(schedule2, mo1.workorder_ids).write({'date_start': self._at(1, 8)})
        with self.assertRaises(UserError):
            self._line(schedule2, mo2.workorder_ids).write({'date_start': self._at(0, 8)})

    def test_ac03_drag_cascades_downstream(self):
        """Dragging the first operation later pushes the second one after it (FR-05, FR-06)."""
        mo = self._mo(self.cabinet, deadline=self._at(2, 17))
        wo_cut, wo_assembly = mo.workorder_ids.sorted('sequence')
        self.assertIn(wo_cut, wo_assembly.blocked_by_workorder_ids)
        schedule = self._schedule('edd')
        cut_line = self._line(schedule, wo_cut)
        assembly_line = self._line(schedule, wo_assembly)
        self.assertEqual(assembly_line.line_type, 'cascade')
        self.assertEqual(assembly_line.blocked_by_line_ids, cut_line)

        cut_line.write({'date_start': '2027-03-01 14:00:00', 'date_finished': '2027-03-01 15:00:00'})
        self.assertEqual(cut_line.date_start, self._at(0, 14))
        self.assertTrue(cut_line.manually_moved)
        self.assertGreaterEqual(assembly_line.date_start, cut_line.date_finished)
        self.assertEqual(assembly_line.date_start, self._at(0, 15))

        schedule.action_confirm()
        self.assertEqual(wo_cut.date_start, self._at(0, 14))
        self.assertGreaterEqual(wo_assembly.date_start, wo_cut.date_finished)

    def test_gantt_reschedule_and_undo(self):
        """The Gantt drag endpoint uses the app's cascade, and Undo restores every line it changed."""
        mo = self._mo(self.cabinet)
        wo_cut, wo_assembly = mo.workorder_ids.sorted('sequence')
        schedule = self._schedule('edd')
        cut_line, assembly_line = self._line(schedule, wo_cut), self._line(schedule, wo_assembly)
        before = {line: (line.date_start, line.date_finished) for line in cut_line | assembly_line}
        # Another work order booked on the same calendar (other work center) must not stretch the dragged one.
        self.env['resource.calendar.leaves'].create({
            'name': 'Other job', 'calendar_id': self.calendar.id, 'resource_id': self.wc_assembly.resource_id.id,
            'date_from': self._at(0, 14), 'date_to': self._at(0, 16), 'time_type': 'other'})
        Line = self.env['mrp.dispatch.schedule.line']
        result = Line.web_gantt_reschedule(
            {'date_start': '2027-03-01 14:00:00', 'date_finished': '2027-03-01 15:00:00'}, 'maintainBuffer',
            cut_line.id, 'blocked_by_line_ids', 'needed_by_line_ids', 'date_start', 'date_finished')
        self.assertEqual(result['type'], 'success')
        self.assertEqual(set(result['old_vals_per_pill_id']), {cut_line.id, assembly_line.id})
        self.assertEqual(cut_line.date_finished, self._at(0, 15))
        self.assertGreaterEqual(assembly_line.date_start, self._at(0, 15))
        old_vals = {str(k): v for k, v in result['old_vals_per_pill_id'].items()}
        (cut_line | assembly_line).action_rollback_scheduling(old_vals)
        self.assertEqual({line: (line.date_start, line.date_finished) for line in before}, before)
        self.assertFalse(cut_line.manually_moved)

    def test_drag_before_upstream_is_blocked(self):
        """Test scenario 3: a work order cannot be dragged before its upstream operation finishes."""
        mo = self._mo(self.cabinet)
        wo_cut, wo_assembly = mo.workorder_ids.sorted('sequence')
        schedule = self._schedule('spt', workcenters=self.wc_cut | self.wc_assembly)
        assembly_line = self._line(schedule, wo_assembly)
        with self.assertRaises(UserError):
            assembly_line.write({'date_start': self._at(0, 8)})
        # A drag outside working hours snaps to the next working moment.
        assembly_line.write({'date_start': self._at(0, 20)})
        self.assertEqual(assembly_line.date_start, self._at(1, 8))
        with self.assertRaises(UserError):
            assembly_line.write({'workcenter_id': self.wc_cut.id})

    def test_ac04_cancel_changes_nothing(self):
        mo1 = self._mo(deadline=self._at(4, 17))
        mo2 = self._mo(deadline=self._at(1, 17))
        before = {wo: (wo.date_start, wo.date_finished) for wo in (mo1 | mo2).workorder_ids}
        schedule = self._schedule('edd')
        self._line(schedule, mo1.workorder_ids).write({'date_start': self._at(2, 10)})
        schedule.action_cancel()
        self.assertEqual(schedule.state, 'cancel')
        self.assertEqual({wo: (wo.date_start, wo.date_finished) for wo in before}, before)
        with self.assertRaises(UserError):
            schedule.action_confirm()

    def test_ac05_customer_priority(self):
        """Customer priority comes from the customer, can be overridden on the sales order, and work orders
        without a priority go last with a warning."""
        vip = self.env['res.partner'].create({'name': 'VIP Retail', 'dispatch_priority': '4'})
        normal = self.env['res.partner'].create({'name': 'Normal Retail', 'dispatch_priority': '2'})
        unknown = self.env['res.partner'].create({'name': 'Walk-in Customer'})
        so_unknown, mo_unknown = self._sale(unknown, self._at(1, 12))
        so_normal, mo_normal = self._sale(normal, self._at(2, 12))
        so_vip, mo_vip = self._sale(vip, self._at(4, 12))
        self.assertEqual(so_vip.dispatch_priority, '4')
        self.assertEqual(mo_vip.dispatch_priority, '4')
        self.assertFalse(mo_unknown.dispatch_priority)

        schedule = self._schedule('priority')
        order = schedule.line_ids.sorted('sequence').production_id
        self.assertEqual(order, mo_vip | mo_normal | mo_unknown)
        self.assertEqual(order[0], mo_vip)
        self.assertEqual(order[-1], mo_unknown)
        self.assertIn(mo_unknown.name, schedule.warning_message)

        # Override on the sales order.
        so_unknown.dispatch_priority = '3'
        schedule.action_compute()
        self.assertEqual(schedule.line_ids.sorted('sequence').production_id[1], mo_unknown)
        self.assertFalse(schedule.warning_message)

    def test_integration_sale_delivery_date(self):
        """Test scenario 4: changing a sales order delivery date moves its work orders on re-apply."""
        customer = self.env['res.partner'].create({'name': 'Fast Furniture'})
        so_a, mo_a = self._sale(customer, self._at(1, 12))
        so_b, mo_b = self._sale(customer, self._at(3, 12))
        self.assertEqual(mo_b.dispatch_due_date, self._at(3, 12))
        schedule = self._schedule('edd')
        self.assertEqual(schedule.line_ids.sorted('sequence').production_id[0], mo_a)
        schedule.action_cancel()

        so_b.commitment_date = self._at(0, 16)
        self.assertEqual(mo_b.dispatch_due_date, self._at(0, 16))
        schedule = self._schedule('edd')
        self.assertEqual(schedule.line_ids.sorted('sequence').production_id[0], mo_b)
        schedule.action_confirm()
        self.assertLess(mo_b.workorder_ids.date_start, mo_a.workorder_ids.date_start)

    # ------------------------------------------------------------------
    # Rules and business rules
    # ------------------------------------------------------------------

    def test_spt_and_critical_ratio(self):
        long_op = self.env['mrp.bom'].create({
            'product_tmpl_id': self.cabinet.product_tmpl_id.id, 'product_qty': 1, 'sequence': 1,
            'operation_ids': [Command.create({'name': 'Long cut', 'workcenter_id': self.wc_cut.id,
                                              'time_mode': 'manual', 'time_cycle_manual': 240})],
        })
        mo_long = self.env['mrp.production'].create({
            'product_id': self.cabinet.id, 'bom_id': long_op.id, 'product_qty': 1, 'date_start': NOW})
        mo_long.action_confirm()
        mo_long.date_deadline = self._at(1, 12)
        mo_long.button_plan()
        mo_short = self._mo(deadline=self._at(4, 17))

        spt = self._schedule('spt')
        self.assertEqual(spt.line_ids.sorted('sequence').production_id[0], mo_short)
        spt.action_cancel()

        cr = self._schedule('cr')
        long_line = self._line(cr, mo_long.workorder_ids)
        short_line = self._line(cr, mo_short.workorder_ids)
        # 29h / 4h = 7.25 against 106h / 1h = 106: the long, urgent order is more critical.
        self.assertAlmostEqual(long_line.critical_ratio, 7.25, places=2)
        self.assertLess(long_line.critical_ratio, short_line.critical_ratio)
        self.assertEqual(long_line.sequence, 1)

    def test_br01_in_progress_never_resequenced(self):
        mo1 = self._mo(deadline=self._at(4, 17))
        mo2 = self._mo(deadline=self._at(1, 17))
        mo1.workorder_ids.button_start()
        self.assertEqual(mo1.workorder_ids.state, 'progress')
        dates = (mo1.workorder_ids.date_start, mo1.workorder_ids.date_finished)
        schedule = self._schedule('edd')
        self.assertNotIn(mo1.workorder_ids, schedule.line_ids.workorder_id)
        self.assertIn(mo2.workorder_ids, schedule.line_ids.workorder_id)
        schedule.action_confirm()
        self.assertEqual((mo1.workorder_ids.date_start, mo1.workorder_ids.date_finished), dates)

    def test_confirm_refuses_stale_proposal(self):
        mo1 = self._mo(deadline=self._at(4, 17))
        self._mo(deadline=self._at(1, 17))
        schedule = self._schedule('edd')
        mo1.workorder_ids.write({'date_start': self._at(3, 8), 'date_finished': self._at(3, 9)})
        with self.assertRaises(UserError):
            schedule.action_confirm()
        schedule.action_compute()
        schedule.action_confirm()
        self.assertEqual(schedule.state, 'done')

    def test_changing_parameters_resets_proposal(self):
        self._mo(deadline=self._at(1, 17))
        schedule = self._schedule('edd')
        self.assertTrue(schedule.line_ids)
        schedule.rule = 'spt'
        self.assertEqual(schedule.state, 'draft')
        self.assertFalse(schedule.line_ids)

    def test_no_open_work_orders(self):
        schedule = self.Schedule.create({'workcenter_ids': [Command.set(self.wc_assembly.ids)]})
        with self.assertRaises(UserError):
            schedule.action_compute()

    def test_access_rights(self):
        self._mo(deadline=self._at(1, 17))
        operator = self.env['res.users'].create({
            'name': 'Olga Operator', 'login': 'olga_dispatch', 'tz': 'UTC',
            'group_ids': [Command.set([self.env.ref('mrp.group_mrp_user').id])],
        })
        planner = self.env['res.users'].create({
            'name': 'Paul Planner', 'login': 'paul_dispatch', 'tz': 'UTC',
            'group_ids': [Command.set([self.env.ref('incipient_mrp_dispatch_scheduler.group_dispatch_planner').id,
                                       self.env.ref('mrp.group_mrp_routings').id])],
        })
        self.assertTrue(self.env.ref('mrp.group_mrp_manager').all_implied_ids
                        & self.env.ref('incipient_mrp_dispatch_scheduler.group_dispatch_planner'))
        with self.assertRaises(AccessError):
            self.Schedule.with_user(operator).create({'workcenter_ids': [Command.set(self.wc_cut.ids)]})
        schedule = self.Schedule.with_user(planner).create({'workcenter_ids': [Command.set(self.wc_cut.ids)]})
        schedule.action_compute()
        schedule.action_confirm()
        self.assertEqual(schedule.state, 'done')
        # The operator can read the result but not change it.
        self.assertEqual(schedule.with_user(operator).state, 'done')
        with self.assertRaises(AccessError):
            schedule.line_ids[:1].with_user(operator).write({'date_start': self._at(2, 8)})
