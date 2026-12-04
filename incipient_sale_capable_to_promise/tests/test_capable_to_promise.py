from datetime import timedelta

from odoo import Command, fields
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestCapableToPromise(TransactionCase):

    @classmethod
    def setUpClass(cls):
        """Create work centers, stocked steel, a vendor-supplied bolt and manufactured products to promise."""
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.write({
            'ctp_max_bom_depth': 3,
            'ctp_include_unplanned_load': True,
            'ctp_auto_commitment_date': True,
        })
        cls.warehouse = cls.env['stock.warehouse'].search([('company_id', '=', cls.company.id)], limit=1)
        cls.calendar = cls.company.resource_calendar_id
        cls.customer = cls.env['res.partner'].create({'name': 'CTP Customer'})
        cls.vendor = cls.env['res.partner'].create({'name': 'CTP Vendor'})
        manufacture_route = cls.warehouse.manufacture_pull_id.route_id

        cls.wc_cut = cls.env['mrp.workcenter'].create({
            'name': 'CTP Cutting', 'resource_calendar_id': cls.calendar.id, 'time_efficiency': 100})
        cls.wc_assembly = cls.env['mrp.workcenter'].create({
            'name': 'CTP Assembly', 'resource_calendar_id': cls.calendar.id, 'time_efficiency': 100})

        def storable(name, **vals):
            """Create a storable test product."""
            return cls.env['product.product'].create(dict({'name': name, 'type': 'consu', 'is_storable': True}, **vals))

        cls.steel = storable('CTP Steel')
        cls.bolt = storable('CTP Bolt', seller_ids=[Command.create({'partner_id': cls.vendor.id, 'delay': 10})])
        cls.env['stock.quant']._update_available_quantity(cls.steel, cls.warehouse.lot_stock_id, 1000)

        # The Manufacture route is warehouse-only by default in Odoo 19; allow it on categories.
        manufacture_route.product_categ_selectable = True
        cls.made_in_house = cls.env['product.category'].create({
            'name': 'CTP Made In-House', 'route_ids': [Command.set(manufacture_route.ids)]})

        def manufactured(name, components, operations=True):
            """Create a manufactured product with a BoM of ``components`` and optionally a Cut + Assemble routing."""
            product = storable(name, categ_id=cls.made_in_house.id)
            cls.env['mrp.bom'].create({
                'product_tmpl_id': product.product_tmpl_id.id,
                'product_qty': 1,
                'bom_line_ids': [Command.create({'product_id': c.id, 'product_qty': q}) for c, q in components],
                'operation_ids': [
                    Command.create({'name': 'Cut', 'workcenter_id': cls.wc_cut.id, 'time_mode': 'manual',
                                    'time_cycle_manual': 60, 'sequence': 1}),
                    Command.create({'name': 'Assemble', 'workcenter_id': cls.wc_assembly.id, 'time_mode': 'manual',
                                    'time_cycle_manual': 30, 'sequence': 2}),
                ] if operations else [],
            })
            return product

        cls.table = manufactured('CTP Table', [(cls.steel, 2)])
        cls.cabinet = manufactured('CTP Cabinet', [(cls.steel, 1), (cls.bolt, 4)])
        cls.no_routing = manufactured('CTP No Routing', [(cls.steel, 1)], operations=False)

    def _quotation(self, product, qty=1.0):
        """Create a quotation for ``qty`` of ``product``."""
        return self.env['sale.order'].create({
            'partner_id': self.customer.id,
            'order_line': [Command.create({'product_id': product.id, 'product_uom_qty': qty})],
        })

    def _free_routing_end(self, qty=1.0, start=None):
        """End of Cut + Assemble booked one after the other on the calendars, as Odoo plans it."""
        start = start or fields.Datetime.now().replace(second=0, microsecond=0)
        _s, cut_end = self.wc_cut._get_first_available_slot(start, 60 * qty)
        _s, assembly_end = self.wc_assembly._get_first_available_slot(cut_end, 30 * qty)
        return assembly_end

    def _purchase(self, product, qty, days):
        """Confirm a purchase order receiving ``qty`` of ``product`` in ``days``; return the receipt move date."""
        order = self.env['purchase.order'].create({
            'partner_id': self.vendor.id,
            'order_line': [Command.create({
                'product_id': product.id, 'product_qty': qty, 'price_unit': 1,
                'date_planned': fields.Datetime.now() + timedelta(days=days),
            })],
        })
        order.button_confirm()
        return order.picking_ids.move_ids.date

    def assertDatesClose(self, first, second, minutes=2):
        """Assert that two datetimes differ by at most ``minutes``."""
        self.assertLessEqual(abs(first - second), timedelta(minutes=minutes), f"{first} != {second}")

    def test_01_date_calculated(self):
        """AC-01 / scenario 1: free capacity and stock, the date equals the routing duration from now."""
        order = self._quotation(self.table)
        line = order.order_line
        self.assertEqual(line.ctp_state, 'ok')
        self.assertEqual(line.ctp_constraint_type, 'routing')
        self.assertTrue(line.ctp_constraint)
        self.assertDatesClose(line.ctp_promise_date, self._free_routing_end())
        self.assertEqual(order.commitment_date, line.ctp_promise_date)

    def test_02_capacity_constraint(self):
        """AC-02 / scenario 2: the first work center is booked, the date moves after the booking."""
        booked_until = fields.Datetime.now() + timedelta(days=5)
        self.env['resource.calendar.leaves'].create({
            'name': 'Booked', 'calendar_id': self.calendar.id, 'resource_id': self.wc_cut.resource_id.id,
            'date_from': fields.Datetime.now() - timedelta(hours=1), 'date_to': booked_until, 'time_type': 'other',
        })
        line = self._quotation(self.table).order_line
        self.assertGreater(line.ctp_promise_date, booked_until)
        self.assertEqual(line.ctp_constraint_type, 'workcenter')
        self.assertIn(self.wc_cut.name, line.ctp_constraint)

    def test_03_material_constraint(self):
        """AC-03: the component only comes from a purchase order, no operation starts before it."""
        receipt_date = self._purchase(self.bolt, 100, days=7)
        line = self._quotation(self.cabinet).order_line
        self.assertGreaterEqual(line.ctp_promise_date, receipt_date + timedelta(minutes=90))
        self.assertDatesClose(line.ctp_promise_date, self._free_routing_end(start=receipt_date))
        self.assertEqual(line.ctp_constraint_type, 'component')
        self.assertIn(self.bolt.name, line.ctp_constraint)

    def test_04_no_side_effects(self):
        """AC-04: nothing is created, changed or reserved by the simulation."""
        self._purchase(self.bolt, 100, days=7)
        models = ['mrp.production', 'mrp.workorder', 'stock.move', 'stock.move.line', 'resource.calendar.leaves',
                  'purchase.order']
        before = {model: self.env[model].search_count([]) for model in models}
        quants_before = self.env['stock.quant'].search_read([], ['quantity', 'reserved_quantity'])
        order = self._quotation(self.cabinet, 3)
        order.action_ctp_recompute()
        self.assertEqual(order.order_line.ctp_state, 'ok')
        self.assertEqual({model: self.env[model].search_count([]) for model in models}, before)
        self.assertEqual(self.env['stock.quant'].search_read([], ['quantity', 'reserved_quantity']), quants_before)

    def test_05_missing_routing(self):
        """AC-05 / scenario 3: no routing, no date and a message naming the routing."""
        order = self._quotation(self.no_routing)
        line = order.order_line
        self.assertEqual(line.ctp_state, 'missing')
        self.assertFalse(line.ctp_promise_date)
        self.assertIn('routing is missing', line.ctp_constraint.lower())
        self.assertFalse(order.commitment_date)

    def test_05b_missing_bom(self):
        """FR-08: manufactured through its category route but without a bill of materials."""
        product = self.env['product.product'].create({
            'name': 'CTP No BoM', 'type': 'consu', 'is_storable': True, 'categ_id': self.made_in_house.id})
        line = self._quotation(product).order_line
        self.assertEqual(line.ctp_state, 'missing')
        self.assertIn('no bill of materials', line.ctp_constraint.lower())

    def test_06_quantity_change(self):
        """AC-06: increasing the quantity recalculates the date."""
        line = self._quotation(self.table).order_line
        first_date = line.ctp_promise_date
        line.product_uom_qty = 20
        self.assertGreater(line.ctp_promise_date, first_date)
        self.assertDatesClose(line.ctp_promise_date, self._free_routing_end(qty=20))
        self.assertEqual(line.order_id.commitment_date, line.ctp_promise_date)

    def test_07_earlier_purchase_moves_promise_earlier(self):
        """Scenario 4: a new purchase order with an earlier receipt moves the promise earlier."""
        self._purchase(self.bolt, 100, days=20)
        order = self._quotation(self.cabinet)
        late_date = order.order_line.ctp_promise_date
        self._purchase(self.bolt, 100, days=5)
        order.action_ctp_recompute()
        self.assertLess(order.order_line.ctp_promise_date, late_date)

    def test_08_short_component_uses_vendor_lead_time(self):
        """Without stock nor incoming supply, the vendor lead time sets the date."""
        line = self._quotation(self.cabinet).order_line
        self.assertEqual(line.ctp_constraint_type, 'component')
        self.assertGreaterEqual(line.ctp_promise_date, fields.Datetime.now() + timedelta(days=10))

    def test_09_purchased_product_not_evaluated(self):
        """BR-01: purchased products keep standard behaviour."""
        order = self._quotation(self.bolt)
        self.assertEqual(order.order_line.ctp_state, 'na')
        self.assertFalse(order.order_line.ctp_promise_date)
        self.assertFalse(order.commitment_date)

    def test_10_lines_simulated_in_sequence(self):
        """A second line of the same quotation is booked after the first one."""
        order = self.env['sale.order'].create({
            'partner_id': self.customer.id,
            'order_line': [
                Command.create({'product_id': self.table.id, 'product_uom_qty': 5}),
                Command.create({'product_id': self.table.id, 'product_uom_qty': 5}),
            ],
        })
        first, second = order.order_line
        self.assertGreater(second.ctp_promise_date, first.ctp_promise_date)
        self.assertEqual(order.commitment_date, second.ctp_promise_date)

    def test_11_unplanned_manufacturing_orders_count_as_load(self):
        """Confirmed but unplanned manufacturing orders take capacity when the option is on."""
        production = self.env['mrp.production'].create({'product_id': self.table.id, 'product_qty': 30})
        production.action_confirm()
        self.assertFalse(production.workorder_ids.leave_id)
        line = self._quotation(self.table).order_line
        self.assertEqual(line.ctp_constraint_type, 'workcenter')
        self.assertGreater(line.ctp_promise_date, self._free_routing_end())

        self.company.ctp_include_unplanned_load = False
        line.order_id.action_ctp_recompute()
        self.assertEqual(line.ctp_constraint_type, 'routing')
        self.assertDatesClose(line.ctp_promise_date, self._free_routing_end())

    def test_12_delivery_date_reaches_delivery_order(self):
        """The delivery date set from the promise date becomes the delivery scheduled date."""
        order = self._quotation(self.table)
        order.action_confirm()
        self.assertTrue(order.commitment_date)
        picking = order.picking_ids.filtered(lambda p: p.picking_type_code == 'outgoing')
        self.assertTrue(picking)
        expected = order.commitment_date - timedelta(days=self.company.security_lead)
        self.assertDatesClose(picking.scheduled_date, expected)

    def test_13_auto_delivery_date_disabled(self):
        """With the automatic delivery date disabled, the promise date is calculated but not copied to the order."""
        self.company.ctp_auto_commitment_date = False
        order = self._quotation(self.table)
        self.assertEqual(order.order_line.ctp_state, 'ok')
        self.assertFalse(order.commitment_date)
