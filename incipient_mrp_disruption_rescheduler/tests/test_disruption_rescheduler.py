from datetime import datetime, timedelta

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install')
class TestDisruptionRescheduler(TransactionCase):

    @classmethod
    def setUpClass(cls):
        """Create a day-shift work center, a component bought with a 30-day lead time and an MTO
        product manufactured from it, with all disruption types enabled.
        """
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True, tz='UTC'))
        cls.company = cls.env.company
        cls.company.write({
            'disruption_late_po': True, 'disruption_maintenance': True, 'disruption_scrap': True,
            'disruption_short_receipt': True, 'disruption_min_delay': 4.0,
        })
        cls.warehouse = cls.env['stock.warehouse'].search([('company_id', '=', cls.company.id)], limit=1)
        cls.stock_location = cls.warehouse.lot_stock_id
        cls.env.ref('stock.route_warehouse0_mto').active = True

        # Monday 8:00-17:00 working days in UTC, at least a week ahead.
        today = fields.Date.today()
        cls.monday = datetime.combine(today + timedelta(days=(7 - today.weekday()) % 7 + 7), datetime.min.time())
        cls.calendar = cls.env['resource.calendar'].create({
            'name': 'Day shift (UTC)',
            'tz': 'UTC',
            'attendance_ids': [Command.clear()] + [
                Command.create({'name': f'Day {day}', 'dayofweek': str(day), 'hour_from': 8, 'hour_to': 17,
                                'day_period': 'full_day'})
                for day in range(5)
            ],
        })
        cls.workcenter = cls.env['mrp.workcenter'].create({
            'name': 'Assembly Line', 'resource_calendar_id': cls.calendar.id, 'time_efficiency': 100,
            'time_start': 0, 'time_stop': 0,
        })
        cls.vendor = cls.env['res.partner'].create({'name': 'Vendor Tops Ltd.'})
        cls.customer = cls.env['res.partner'].create({'name': 'Customer Fashion Co.'})
        cls.salesperson = cls.env['res.users'].create({
            'name': 'Sam Seller', 'login': 'sam_seller_disruption', 'email': 'sam@example.com',
            'group_ids': [Command.set([cls.env.ref('sales_team.group_sale_salesman').id])],
        })
        cls.component = cls.env['product.product'].create({
            'name': 'Tops', 'type': 'consu', 'is_storable': True,
            'seller_ids': [Command.create({'partner_id': cls.vendor.id, 'delay': 30, 'price': 2})],
        })
        cls.finished = cls.env['product.product'].create({
            'name': 'T-Shirt', 'type': 'consu', 'is_storable': True,
            'route_ids': [Command.set([cls.env.ref('mrp.route_warehouse0_manufacture').id,
                                       cls.env.ref('stock.route_warehouse0_mto').id])],
        })
        cls.bom = cls.env['mrp.bom'].create({
            'product_tmpl_id': cls.finished.product_tmpl_id.id,
            'product_qty': 1,
            'bom_line_ids': [Command.create({'product_id': cls.component.id, 'product_qty': 1})],
            'operation_ids': [Command.create({
                'name': 'Sew', 'workcenter_id': cls.workcenter.id, 'time_mode': 'manual', 'time_cycle_manual': 60,
            })],
        })
        cls.Event = cls.env['mrp.disruption.event']
        cls.Proposal = cls.env['mrp.reschedule.proposal']

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _at(self, days, hour):
        """Datetime ``days`` after the reference Monday at ``hour`` (UTC)."""
        return self.monday + timedelta(days=days, hours=hour)

    def _set_stock(self, qty):
        """Put ``qty`` of the component in the warehouse stock."""
        self.env['stock.quant']._update_available_quantity(self.component, self.stock_location, qty)

    def _purchase(self, qty, date_planned):
        """Confirmed purchase order of ``qty`` components expected on ``date_planned``."""
        order = self.env['purchase.order'].create({
            'partner_id': self.vendor.id,
            'order_line': [Command.create({
                'product_id': self.component.id, 'product_qty': qty, 'price_unit': 2, 'date_planned': date_planned,
            })],
        })
        order.button_confirm()
        return order

    def _sale_with_mo(self, qty=5, commitment=None, start=None):
        """Confirmed sales order whose MTO manufacturing order is planned from ``start``."""
        order = self.env['sale.order'].create({
            'partner_id': self.customer.id,
            'user_id': self.salesperson.id,
            'commitment_date': commitment or self._at(1, 17),
            'order_line': [Command.create({'product_id': self.finished.id, 'product_uom_qty': qty})],
        })
        order.action_confirm()
        production = self.env['mrp.production'].search([('product_id', '=', self.finished.id)],
                                                        order='id desc', limit=1)
        self.assertIn(order, production.reference_ids.sale_ids | production.sale_line_id.order_id)
        production.write({'date_start': start or self._at(0, 10)})
        production.button_plan()
        return order, production

    def _process(self):
        """Run the disruption analysis as the scheduled job would."""
        self.Event._process_pending_disruptions()

    # ------------------------------------------------------------------
    # Late purchase order
    # ------------------------------------------------------------------

    def test_late_po_proposal_accept(self):
        """AC-01, AC-06, FR-07/08: a late vendor date gives a proposal; accepting it moves the MO,
        flags the sales order and notifies the salesperson once."""
        order_po = self._purchase(10, self._at(0, 8))
        order, production = self._sale_with_mo()
        self.assertEqual(production.date_start, self._at(0, 10))
        self.assertEqual(production.date_finished, self._at(0, 15))

        order_po.order_line.date_planned = self._at(3, 8)
        event = self.Event.search([('purchase_line_id', '=', order_po.order_line.id)])
        self.assertEqual(len(event), 1)
        self.assertEqual((event.event_type, event.state), ('late_po', 'new'))
        self.assertIn(order_po.name, event.description)

        self._process()
        self.assertEqual(event.state, 'proposed')
        proposal = event.proposal_id
        self.assertEqual(proposal.state, 'open')
        line = proposal.production_line_ids
        self.assertEqual(line.production_id, production)
        self.assertEqual(line.date_start_new, self._at(3, 8))
        self.assertEqual(line.date_finished_new, self._at(3, 13))
        self.assertAlmostEqual(line.delay_hours, 3 * 24 - 2)
        self.assertEqual(proposal.sale_line_ids.order_id, order)
        self.assertEqual(proposal.sale_line_ids.days_late, 2)
        # BR-01: nothing changes before acceptance.
        self.assertEqual(production.date_start, self._at(0, 10))
        self.assertFalse(order.delivery_at_risk)

        proposal.action_accept()
        self.assertEqual(proposal.state, 'accepted')
        self.assertEqual(event.state, 'closed')
        self.assertEqual(production.date_start, self._at(3, 8))
        self.assertEqual(production.date_finished, self._at(3, 13))
        self.assertEqual(production.workorder_ids.date_start, self._at(3, 8))
        self.assertTrue(order.delivery_at_risk)
        self.assertEqual(order.delivery_risk_date, self._at(3, 13))
        self.assertIn(order_po.name, order.delivery_risk_reason)
        activity = order.activity_ids.filtered(lambda a: a.user_id == self.salesperson)
        self.assertEqual(len(activity), 1)
        self.assertIn(f'Delivery at risk: {order.name}', str(activity.note))
        self.assertTrue(order.message_ids.filtered(lambda m: f'Delivery at risk: {order.name}' in str(m.body)))

        with self.assertRaises(UserError):
            proposal.action_accept()
        self.assertEqual(len(order.activity_ids.filtered(lambda a: a.user_id == self.salesperson)), 1)

    def test_late_po_absorbed_by_stock(self):
        """AC-05: enough stock on hand, the late vendor date has no impact."""
        self._set_stock(10)
        order_po = self._purchase(10, self._at(0, 8))
        _order, production = self._sale_with_mo()
        order_po.order_line.date_planned = self._at(3, 8)
        self._process()
        event = self.Event.search([('purchase_line_id', '=', order_po.order_line.id)])
        self.assertEqual(event.state, 'no_impact')
        self.assertFalse(self.Proposal.search([('production_line_ids.production_id', '=', production.id)]))

    def test_minimum_delay_threshold(self):
        """A delay below the minimum delay to react gives no proposal."""
        self.company.disruption_min_delay = 100
        order_po = self._purchase(10, self._at(0, 8))
        self._sale_with_mo()
        order_po.order_line.date_planned = self._at(3, 8)
        self._process()
        event = self.Event.search([('purchase_line_id', '=', order_po.order_line.id)])
        self.assertEqual(event.state, 'no_impact')

    def test_disabled_event_type(self):
        """No event is recorded for a late PO when that event type is disabled."""
        self.company.disruption_late_po = False
        order_po = self._purchase(10, self._at(0, 8))
        self._sale_with_mo()
        order_po.order_line.date_planned = self._at(3, 8)
        self.assertFalse(self.Event.search([('purchase_line_id', '=', order_po.order_line.id)]))

    def test_earlier_date_and_duplicates(self):
        """An earlier date is ignored, repeated changes update the pending event and give one proposal."""
        order_po = self._purchase(10, self._at(0, 8))
        self._sale_with_mo()
        line = order_po.order_line
        line.date_planned = self._at(-1, 8)     # earlier: not a disruption
        self.assertFalse(self.Event.search([('purchase_line_id', '=', line.id)]))
        line.date_planned = self._at(2, 8)
        line.date_planned = self._at(3, 8)      # still pending: same event updated
        event = self.Event.search([('purchase_line_id', '=', line.id)])
        self.assertEqual(len(event), 1)
        self.assertEqual((event.date_old, event.date_new), (self._at(-1, 8), self._at(3, 8)))
        self._process()
        self._process()
        self.assertEqual(len(self.Proposal.search([('event_ids', 'in', event.ids)])), 1)

    # ------------------------------------------------------------------
    # Reject
    # ------------------------------------------------------------------

    def test_reject_keeps_dates(self):
        """AC-04: rejecting changes no date and logs the reason."""
        order_po = self._purchase(10, self._at(0, 8))
        order, production = self._sale_with_mo()
        order_po.order_line.date_planned = self._at(3, 8)
        self._process()
        proposal = self.Proposal.search([('production_line_ids.production_id', '=', production.id)])
        wizard = self.env['mrp.reschedule.reject.wizard'].create({
            'proposal_id': proposal.id, 'reason': 'Vendor ships by air'})
        wizard.action_reject()
        self.assertEqual(proposal.state, 'rejected')
        self.assertEqual(proposal.rejection_reason, 'Vendor ships by air')
        self.assertEqual(proposal.event_ids.state, 'closed')
        self.assertEqual(production.date_start, self._at(0, 10))
        self.assertEqual(production.date_finished, self._at(0, 15))
        self.assertFalse(order.delivery_at_risk)
        self.assertFalse(order.activity_ids)
        self.assertTrue(proposal.message_ids.filtered(lambda m: 'Vendor ships by air' in str(m.body)))
        with self.assertRaises(UserError):
            proposal.action_accept()

    # ------------------------------------------------------------------
    # Maintenance, short receipt, scrap
    # ------------------------------------------------------------------

    def test_maintenance_moves_workorders(self):
        """AC-02: the work orders planned in a maintenance window move after the downtime."""
        self._set_stock(10)
        _order, production = self._sale_with_mo(commitment=self._at(0, 17))
        equipment = self.env['maintenance.equipment'].create({
            'name': 'Sewing Robot', 'disruption_workcenter_id': self.workcenter.id})
        request = self.env['maintenance.request'].create({
            'name': 'Replace needle head', 'equipment_id': equipment.id,
            'schedule_date': self._at(0, 9), 'schedule_end': self._at(0, 17),
        })
        event = self.Event.search([('maintenance_request_id', '=', request.id)])
        self.assertEqual((event.event_type, event.workcenter_id), ('maintenance', self.workcenter))
        self._process()
        proposal = event.proposal_id
        self.assertTrue(proposal)
        wo_line = proposal.workorder_line_ids
        self.assertEqual((wo_line.date_start_new, wo_line.date_finished_new), (self._at(1, 8), self._at(1, 13)))
        self.assertEqual(proposal.sale_line_ids.days_late, 1)
        proposal.action_accept()
        self.assertEqual(production.workorder_ids.date_start, self._at(1, 8))
        self.assertEqual(production.date_finished, self._at(1, 13))

    def test_maintenance_native_workcenter_request(self):
        """Odoo Enterprise (mrp_maintenance): a request made for the work center itself."""
        Request = self.env['maintenance.request']
        if 'maintenance_for' not in Request._fields:
            self.skipTest('mrp_maintenance is not installed')
        self._set_stock(10)
        _order, production = self._sale_with_mo(commitment=self._at(0, 17))
        request = Request.create({
            'name': 'Calibrate', 'maintenance_for': 'workcenter', 'workcenter_id': self.workcenter.id,
            'schedule_date': self._at(0, 9), 'schedule_end': self._at(0, 17),
        })
        event = self.Event.search([('maintenance_request_id', '=', request.id)])
        self.assertEqual(event.workcenter_id, self.workcenter)
        self._process()
        self.assertEqual(event.proposal_id.production_line_ids.production_id, production)

    def test_short_receipt(self):
        """AC-03: a receipt closed short leaves the manufacturing order without components."""
        order_po = self._purchase(5, self._at(-7, 8))
        _order, production = self._sale_with_mo()
        picking = order_po.picking_ids
        picking.move_ids.write({'quantity': 3, 'picked': True})
        picking.with_context(skip_backorder=True, picking_ids_not_to_backorder=picking.ids).button_validate()
        event = self.Event.search([('picking_id', '=', picking.id)])
        self.assertEqual((event.event_type, event.quantity), ('short_receipt', 2))
        self._process()
        self.assertEqual(event.state, 'proposed')
        self.assertIn(production, event.proposal_id.production_line_ids.production_id)

    def test_scrap(self):
        """Scrapping components with no planned supply delays the MO by the vendor lead time."""
        self._set_stock(5)
        _order, production = self._sale_with_mo()
        scrap = self.env['stock.scrap'].create({
            'product_id': self.component.id, 'scrap_qty': 3, 'location_id': self.stock_location.id})
        scrap.do_scrap()
        event = self.Event.search([('scrap_id', '=', scrap.id)])
        self.assertEqual(event.event_type, 'scrap')
        self._process()
        self.assertEqual(event.state, 'proposed')
        # Short with no planned supply: vendor lead time (30 days) from now.
        line = event.proposal_id.production_line_ids
        self.assertEqual(line.production_id, production)
        self.assertGreater(line.date_start_new, production.date_start)

    # ------------------------------------------------------------------
    # Several events, supersede, outdated proposals
    # ------------------------------------------------------------------

    def test_events_on_same_mo_give_one_proposal_then_supersede(self):
        """Test scenario 3: events affecting the same order are analysed together; a later event
        supersedes the open proposal."""
        order_po = self._purchase(10, self._at(0, 8))
        _order, production = self._sale_with_mo()
        order_po.order_line.date_planned = self._at(2, 8)
        equipment = self.env['maintenance.equipment'].create({
            'name': 'Sewing Robot', 'disruption_workcenter_id': self.workcenter.id})
        self.env['maintenance.request'].create({
            'name': 'Overhaul', 'equipment_id': equipment.id,
            'schedule_date': self._at(2, 8), 'schedule_end': self._at(2, 17),
        })
        self._process()
        first = self.Proposal.search([('production_line_ids.production_id', '=', production.id)])
        self.assertEqual(len(first), 1)
        self.assertEqual(len(first.event_ids), 2)
        self.assertEqual(first.production_line_ids.date_start_new, self._at(3, 8))

        order_po.order_line.date_planned = self._at(4, 8)
        self._process()
        second = self.Proposal.search([('production_line_ids.production_id', '=', production.id),
                                       ('state', '=', 'open')])
        self.assertEqual(first.state, 'superseded')
        self.assertEqual(first.superseded_by_id, second)
        self.assertEqual(len(second.event_ids), 3)
        self.assertEqual(second.production_line_ids.date_start_new, self._at(4, 8))
        with self.assertRaises(UserError):
            first.action_accept()

    def test_event_without_additional_delay_keeps_open_proposal(self):
        """A later disruption that changes no date does not duplicate the open proposal."""
        order_po = self._purchase(10, self._at(0, 8))
        _order, production = self._sale_with_mo()
        order_po.order_line.date_planned = self._at(3, 8)
        self._process()
        proposal = self.Proposal.search([('production_line_ids.production_id', '=', production.id)])
        # Maintenance on a day the order no longer uses.
        equipment = self.env['maintenance.equipment'].create({
            'name': 'Sewing Robot', 'disruption_workcenter_id': self.workcenter.id})
        request = self.env['maintenance.request'].create({
            'name': 'Oil change', 'equipment_id': equipment.id,
            'schedule_date': self._at(0, 8), 'schedule_end': self._at(0, 17),
        })
        self._process()
        event = self.Event.search([('maintenance_request_id', '=', request.id)])
        self.assertEqual(event.state, 'no_impact')
        self.assertIn(proposal.name, event.impact_note)
        self.assertEqual(proposal.state, 'open')

    def test_outdated_proposal_cannot_be_accepted(self):
        """A proposal cannot be accepted once its manufacturing order is no longer confirmed."""
        order_po = self._purchase(10, self._at(0, 8))
        _order, production = self._sale_with_mo()
        order_po.order_line.date_planned = self._at(3, 8)
        self._process()
        proposal = self.Proposal.search([('production_line_ids.production_id', '=', production.id)])
        production.action_cancel()
        with self.assertRaises(UserError):
            proposal.action_accept()

    def test_in_progress_orders_excluded(self):
        """Manufacturing orders already in progress are not rescheduled."""
        order_po = self._purchase(10, self._at(0, 8))
        _order, production = self._sale_with_mo()
        production.action_start()
        self.assertEqual(production.state, 'progress')
        order_po.order_line.date_planned = self._at(3, 8)
        self._process()
        event = self.Event.search([('purchase_line_id', '=', order_po.order_line.id)])
        self.assertEqual(event.state, 'no_impact')

    # ------------------------------------------------------------------
    # Sales order and security
    # ------------------------------------------------------------------

    def test_clear_risk_on_new_commitment(self):
        """A new commitment date that meets the expected date clears the delivery risk."""
        order_po = self._purchase(10, self._at(0, 8))
        order, _production = self._sale_with_mo()
        order_po.order_line.date_planned = self._at(3, 8)
        self._process()
        self.Proposal.search([('sale_line_ids.order_id', '=', order.id)]).action_accept()
        self.assertTrue(order.delivery_at_risk)
        self.assertIn(order, self.env['sale.order'].search([('delivery_at_risk', '=', True)]))
        order.commitment_date = self._at(4, 17)
        self.assertFalse(order.delivery_at_risk)

    def test_access_rights_and_companies(self):
        """Other companies cannot see proposals, salespeople cannot accept them and MRP users can."""
        order_po = self._purchase(10, self._at(0, 8))
        self._sale_with_mo()
        order_po.order_line.date_planned = self._at(3, 8)
        self._process()
        proposal = self.Proposal.search([('state', '=', 'open')], limit=1)

        other_company = self.env['res.company'].create({'name': 'Other Plant'})
        outsider = self.env['res.users'].create({
            'name': 'Other Planner', 'login': 'other_planner_disruption',
            'company_id': other_company.id, 'company_ids': [Command.set(other_company.ids)],
            'group_ids': [Command.set([self.env.ref('mrp.group_mrp_user').id])],
        })
        self.assertFalse(self.Proposal.with_user(outsider).search([('id', '=', proposal.id)]))
        self.assertFalse(self.Event.with_user(outsider).search([('proposal_id', '=', proposal.id)]))

        self.assertRaises(AccessError, proposal.with_user(self.salesperson).action_accept)

        planner = self.env['res.users'].create({
            'name': 'Planner', 'login': 'planner_disruption',
            'group_ids': [Command.set([self.env.ref('mrp.group_mrp_user').id])],
        })
        proposal.with_user(planner).action_accept()
        self.assertEqual(proposal.state, 'accepted')
