from odoo import Command
from odoo.exceptions import UserError, ValidationError
from odoo.tests import Form, TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestLineDeliveryAddress(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.company = cls.env.company
        cls.warehouse = cls.env['stock.warehouse'].search([('company_id', '=', cls.company.id)], limit=1)
        cls.warehouse.delivery_steps = 'ship_only'
        cls.stock_location = cls.warehouse.lot_stock_id
        Partner = cls.env['res.partner']
        cls.customer = Partner.create({'name': 'Branchline Retail', 'is_company': True, 'city': 'Austin'})
        cls.north = Partner.create({'name': 'Branch North', 'type': 'delivery', 'parent_id': cls.customer.id,
                                    'street': '1 North Rd', 'city': 'Dallas'})
        cls.south = Partner.create({'name': 'Branch South', 'type': 'delivery', 'parent_id': cls.customer.id,
                                    'street': '9 South Ave', 'city': 'Houston'})
        cls.buyer = Partner.create({'name': 'Pat Buyer', 'type': 'contact', 'parent_id': cls.customer.id})
        cls.other_customer = Partner.create({'name': 'Other Customer', 'is_company': True})
        cls.other_site = Partner.create({'name': 'Other Site', 'type': 'delivery',
                                         'parent_id': cls.other_customer.id})
        Product = cls.env['product.product']
        cls.product_a = Product.create({'name': 'Product A', 'is_storable': True, 'list_price': 10.0,
                                        'weight': 1.0, 'taxes_id': [Command.clear()]})
        cls.product_b = Product.create({'name': 'Product B', 'is_storable': True, 'list_price': 20.0,
                                        'weight': 2.0, 'taxes_id': [Command.clear()]})
        cls.product_c = Product.create({'name': 'Product C', 'is_storable': True, 'list_price': 30.0,
                                        'weight': 3.0, 'taxes_id': [Command.clear()]})
        for product in cls.product_a | cls.product_b | cls.product_c:
            cls.env['stock.quant']._update_available_quantity(product, cls.stock_location, 100)
        ship_product = Product.create({'name': 'Standard Shipping', 'type': 'service', 'list_price': 15.0,
                                       'taxes_id': [Command.clear()]})
        cls.carrier = cls.env['delivery.carrier'].create({
            'name': 'Flat Rate Courier', 'delivery_type': 'fixed', 'product_id': ship_product.id,
            'fixed_price': 15.0})
        cls.salesman = new_test_user(cls.env, login='lda_salesman', groups='sales_team.group_sale_salesman')
        cls.other_salesman = new_test_user(cls.env, login='lda_salesman2', groups='sales_team.group_sale_salesman')

    def _order(self, lines, partner=None, **vals):
        """lines: list of (product, qty, address or None)."""
        order = self.env['sale.order'].create(dict({
            'partner_id': (partner or self.customer).id,
            'order_line': [Command.create({'product_id': p.id, 'product_uom_qty': q}) for p, q, _a in lines],
        }, **vals))
        for line, (_p, _q, address) in zip(order.order_line, lines):
            if address:
                line.delivery_address_id = address
        return order

    def _validate(self, picking, quantities=None, backorder=True):
        for move in picking.move_ids:
            move.quantity = (quantities or {}).get(move.product_id, move.product_uom_qty)
            move.picked = True
        ctx = {'skip_backorder': True}
        if not backorder:
            ctx['picking_ids_not_to_backorder'] = picking.ids
        picking.with_context(**ctx).button_validate()

    # ------------------------------------------------------------------ AC-02 / AC-03 / BR-01

    def test_ac02_default_address(self):
        form = Form(self.env['sale.order'])
        form.partner_id = self.customer
        with form.order_line.new() as line:
            line.product_id = self.product_a
            # The order's default delivery address is the customer's first delivery address.
            self.assertEqual(line.delivery_address_id.id, self.customer.address_get(['delivery'])['delivery'])
        order = form.save()
        self.assertEqual(order.order_line.delivery_address_id, order.partner_shipping_id)

    def test_ac03_restricted_choice(self):
        order = self._order([(self.product_a, 1, None)])
        allowed = order.allowed_line_delivery_address_ids
        self.assertIn(self.customer, allowed)
        self.assertIn(self.north, allowed)
        self.assertIn(self.south, allowed)
        self.assertNotIn(self.buyer, allowed, "Plain contacts are not delivery addresses")
        self.assertNotIn(self.other_site, allowed)
        self.assertNotIn(self.other_customer, allowed)
        with self.assertRaises(ValidationError):
            order.order_line.delivery_address_id = self.other_site
        with self.assertRaises(ValidationError):
            order.order_line.delivery_address_id = self.buyer

    def test_order_delivery_address_always_allowed(self):
        """The order's own delivery address (whatever its type) is always allowed on lines."""
        order = self._order([(self.product_a, 1, None)], partner_shipping_id=self.buyer.id)
        self.assertEqual(order.order_line.delivery_address_id, self.buyer)
        self.assertIn(self.buyer, order.allowed_line_delivery_address_ids)

    def test_order_address_change_on_quotation(self):
        order = self._order([(self.product_a, 1, None), (self.product_b, 1, None)])
        order.partner_shipping_id = self.north
        self.assertEqual(order.order_line.delivery_address_id, self.north, "Single-address lines follow the order")
        order.order_line[1].delivery_address_id = self.south
        order.partner_shipping_id = self.customer
        self.assertEqual(order.order_line[0].delivery_address_id, self.customer)
        self.assertEqual(order.order_line[1].delivery_address_id, self.south, "Explicit addresses are kept")

    # ------------------------------------------------------------------ AC-01 / AC-04

    def test_ac01_two_addresses_two_deliveries(self):
        order = self._order([(self.product_a, 2, self.north), (self.product_b, 3, self.north),
                             (self.product_c, 4, self.south)])
        self.assertTrue(order.has_multiple_delivery_addresses)
        self.assertEqual(order.delivery_address_count, 2)
        order.action_confirm()
        pickings = order.picking_ids
        self.assertEqual(len(pickings), 2)
        north_picking = pickings.filtered(lambda p: p.partner_id == self.north)
        south_picking = pickings.filtered(lambda p: p.partner_id == self.south)
        self.assertEqual(north_picking.move_ids.product_id, self.product_a | self.product_b)
        self.assertEqual(south_picking.move_ids.product_id, self.product_c)
        self.assertEqual(south_picking.move_ids.partner_id, self.south)
        # FR-05: summary rows
        self.env.invalidate_all()
        summary = order.delivery_address_summary_ids
        self.assertEqual(summary.partner_id, self.north | self.south)
        north_row = summary.filtered(lambda r: r.partner_id == self.north)
        self.assertEqual(north_row.line_count, 2)
        self.assertEqual(north_row.amount_untaxed, 80.0)
        self.assertEqual(north_row.picking_ids, north_picking)
        self.assertIn(north_row.delivery_status, ('ready', 'waiting'))

    def test_ac04_single_address_single_delivery(self):
        order = self._order([(self.product_a, 1, None), (self.product_b, 1, None), (self.product_c, 1, None)])
        self.assertFalse(order.has_multiple_delivery_addresses)
        order.action_confirm()
        self.assertEqual(len(order.picking_ids), 1)
        self.assertEqual(order.picking_ids.partner_id, order.partner_shipping_id)

    def test_line_added_after_confirmation(self):
        order = self._order([(self.product_a, 1, self.north), (self.product_b, 1, self.south)])
        order.action_confirm()
        order.write({'order_line': [Command.create({'product_id': self.product_c.id, 'product_uom_qty': 2,
                                                    'delivery_address_id': self.south.id})]})
        self.assertEqual(len(order.picking_ids), 2)
        south_picking = order.picking_ids.filtered(lambda p: p.partner_id == self.south)
        self.assertEqual(south_picking.move_ids.product_id, self.product_b | self.product_c)

    # ------------------------------------------------------------------ AC-05 / FR-07

    def test_ac05_one_invoice(self):
        order = self._order([(self.product_a, 2, self.north), (self.product_b, 3, self.north),
                             (self.product_c, 4, self.south)])
        order.action_confirm()
        for picking in order.picking_ids:
            self._validate(picking)
        self.assertTrue(all(p.state == 'done' for p in order.picking_ids))
        self.env.invalidate_all()
        self.assertTrue(all(r.delivery_status == 'done' for r in order.delivery_address_summary_ids))
        invoice = order._create_invoices()
        self.assertEqual(len(invoice), 1)
        self.assertEqual(invoice.invoice_line_ids.product_id, self.product_a | self.product_b | self.product_c)
        self.assertEqual(order.invoice_status, 'invoiced')

    # ------------------------------------------------------------------ AC-06 / FR-08

    def test_ac06_backorder_keeps_address(self):
        order = self._order([(self.product_a, 2, self.north), (self.product_c, 10, self.south)])
        order.action_confirm()
        south_picking = order.picking_ids.filtered(lambda p: p.partner_id == self.south)
        self._validate(south_picking, {self.product_c: 4})
        backorder = south_picking.backorder_ids
        self.assertEqual(len(backorder), 1)
        self.assertEqual(backorder.partner_id, self.south)
        self.assertEqual(backorder.move_ids.partner_id, self.south)
        self.assertEqual(backorder.move_ids.product_uom_qty, 6)
        self.env.invalidate_all()
        row = order.delivery_address_summary_ids.filtered(lambda r: r.partner_id == self.south)
        self.assertEqual(row.delivery_status, 'partial')
        self.assertEqual(row.picking_ids, south_picking | backorder)

    # ------------------------------------------------------------------ BR-02 + change after confirmation

    def test_change_address_after_confirmation_moves_goods(self):
        order = self._order([(self.product_a, 2, self.north), (self.product_b, 3, self.north),
                             (self.product_c, 4, self.south)])
        order.action_confirm()
        north_picking = order.picking_ids.filtered(lambda p: p.partner_id == self.north)
        line_c = order.order_line.filtered(lambda l: l.product_id == self.product_c)
        line_c.delivery_address_id = self.north
        self.assertEqual(order.picking_ids.filtered(lambda p: p.state != 'cancel'), north_picking,
                         "The emptied South delivery is removed")
        self.assertEqual(north_picking.move_ids.product_id, self.product_a | self.product_b | self.product_c)
        self.assertTrue(all(ml.picking_id == north_picking for ml in north_picking.move_ids.move_line_ids))
        # Split one line off to a new address: a new delivery is created for it.
        line_b = order.order_line.filtered(lambda l: l.product_id == self.product_b)
        line_b.delivery_address_id = self.customer
        new_picking = order.picking_ids.filtered(lambda p: p.partner_id == self.customer)
        self.assertEqual(new_picking.move_ids.product_id, self.product_b)
        self.assertEqual(new_picking.state, 'assigned')
        self.assertEqual(north_picking.move_ids.product_id, self.product_a | self.product_c)

    def test_change_whole_delivery_keeps_reference(self):
        order = self._order([(self.product_a, 2, self.north), (self.product_c, 4, self.south)])
        order.action_confirm()
        south_picking = order.picking_ids.filtered(lambda p: p.partner_id == self.south)
        order.order_line.filtered(lambda l: l.product_id == self.product_c).delivery_address_id = self.customer
        self.assertEqual(south_picking.partner_id, self.customer, "The delivery is readdressed in place")
        self.assertEqual(len(order.picking_ids), 2)

    def test_br02_shipped_line_locked(self):
        order = self._order([(self.product_a, 2, self.north), (self.product_c, 4, self.south)])
        order.action_confirm()
        south_picking = order.picking_ids.filtered(lambda p: p.partner_id == self.south)
        self._validate(south_picking, {self.product_c: 1})
        line_c = order.order_line.filtered(lambda l: l.product_id == self.product_c)
        self.assertTrue(line_c.delivery_address_locked)
        with self.assertRaises(UserError):
            line_c.delivery_address_id = self.north
        line_a = order.order_line.filtered(lambda l: l.product_id == self.product_a)
        self.assertFalse(line_a.delivery_address_locked)

    def test_order_address_change_after_confirmation(self):
        order = self._order([(self.product_a, 1, None), (self.product_b, 1, None)])
        order.action_confirm()
        picking = order.picking_ids
        order.partner_shipping_id = self.north
        self.assertEqual(order.order_line.delivery_address_id, self.north)
        self.assertEqual(order.picking_ids, picking)
        self.assertEqual(picking.partner_id, self.north)

    # ------------------------------------------------------------------ BR-05 shipping cost per address

    def test_br05_shipping_cost_per_address(self):
        order = self._order([(self.product_a, 2, self.north), (self.product_b, 3, self.north),
                             (self.product_c, 4, self.south)])
        wizard = Form.from_action(self.env, order.action_open_delivery_wizard())
        wizard.carrier_id = self.carrier
        self.assertEqual(wizard.display_price, 30.0, "Fixed 15.00 rated once per address")
        wizard.save().button_confirm()
        delivery_lines = order.order_line.filtered('is_delivery')
        self.assertEqual(len(delivery_lines), 2)
        self.assertEqual(delivery_lines.delivery_address_id, self.north | self.south)
        self.assertEqual(sum(delivery_lines.mapped('price_unit')), 30.0)
        self.assertEqual(order.delivery_address_count, 2, "Shipping lines don't count as addresses")
        self.env.invalidate_all()
        north_row = order.delivery_address_summary_ids.filtered(lambda r: r.partner_id == self.north)
        self.assertEqual(north_row.shipping_amount, 15.0)
        self.assertEqual(north_row.line_count, 2)
        order.action_confirm()
        self.assertEqual(len(order.picking_ids), 2)
        self.assertEqual(order.picking_ids.carrier_id, self.carrier)

    def test_br05_single_address_standard_shipping(self):
        order = self._order([(self.product_a, 2, None), (self.product_b, 1, None)])
        wizard = Form.from_action(self.env, order.action_open_delivery_wizard())
        wizard.carrier_id = self.carrier
        wizard.save().button_confirm()
        delivery_line = order.order_line.filtered('is_delivery')
        self.assertEqual(len(delivery_line), 1)
        self.assertEqual(delivery_line.price_unit, 15.0)

    def test_br05_rule_based_rate_uses_address_weight(self):
        rule_carrier = self.env['delivery.carrier'].create({
            'name': 'Weight Courier', 'delivery_type': 'base_on_rule', 'product_id': self.carrier.product_id.id,
            'price_rule_ids': [Command.create({
                'variable': 'weight', 'operator': '>=', 'max_value': 0.0,
                'list_base_price': 0.0, 'list_price': 1.0, 'variable_factor': 'weight'})],
        })
        order = self._order([(self.product_a, 2, self.north), (self.product_c, 4, self.south)])
        rates = order._rate_shipment_per_delivery_address(rule_carrier)
        prices = {r['address']: r['price'] for r in rates}
        self.assertEqual(prices[self.north], 2.0, "2 x 1 kg")
        self.assertEqual(prices[self.south], 12.0, "4 x 3 kg")

    # ------------------------------------------------------------------ AC-07 / FR-06

    def test_ac07_printed_order(self):
        order = self._order([(self.product_a, 2, self.north), (self.product_c, 4, self.south),
                             (self.product_b, 3, self.north)])
        html = self.env['ir.actions.report']._render_qweb_html('sale.action_report_saleorder', order.ids)[0]
        html = html.decode()
        self.assertIn('Deliver to: <span>Branch North</span>', html)
        self.assertIn('Deliver to: <span>Branch South</span>', html)
        self.assertIn('name="delivery_address_summary"', html)
        # Lines are grouped: both North lines come before the South heading.
        north = html.index('Deliver to: <span>Branch North</span>')
        south = html.index('Deliver to: <span>Branch South</span>')
        self.assertLess(north, html.index('Product B'))
        self.assertLess(html.index('Product B'), south)

    def test_single_address_print_unchanged(self):
        order = self._order([(self.product_a, 2, None)])
        html = self.env['ir.actions.report']._render_qweb_html('sale.action_report_saleorder', order.ids)[0].decode()
        self.assertNotIn('Deliver to:', html)
        self.assertNotIn('delivery_address_summary', html)

    # ------------------------------------------------------------------ security

    def test_summary_record_rules(self):
        own = self._order([(self.product_a, 1, self.north), (self.product_b, 1, self.south)],
                          user_id=self.salesman.id)
        other = self._order([(self.product_a, 1, self.north), (self.product_b, 1, self.south)],
                            user_id=self.other_salesman.id)
        Summary = self.env['sale.order.delivery.address'].with_user(self.salesman)
        rows = Summary.search([('order_id', 'in', (own | other).ids)])
        self.assertEqual(rows.order_id, own)
        self.assertEqual(len(own.with_user(self.salesman).delivery_address_summary_ids), 2)
        # The salesman can set line addresses on their own order.
        own.with_user(self.salesman).order_line[0].delivery_address_id = self.south
        self.assertEqual(own.delivery_address_count, 1)

    # ------------------------------------------------------------------ multi-step routes

    def test_pick_ship_splits_only_the_customer_step(self):
        self.warehouse.delivery_steps = 'pick_ship'
        order = self._order([(self.product_a, 2, self.north), (self.product_b, 3, self.north),
                             (self.product_c, 4, self.south)])
        order.action_confirm()
        picks = order.picking_ids.filtered(lambda p: p.picking_type_id == self.warehouse.pick_type_id)
        self.assertEqual(len(picks), 1, "Picking from stock stays one transfer")
        for pick in picks:
            self._validate(pick)
        ships = order.picking_ids.filtered(lambda p: p.picking_type_code == 'outgoing')
        self.assertEqual(len(ships), 2)
        self.assertEqual(ships.filtered(lambda p: p.partner_id == self.north).move_ids.product_id,
                         self.product_a | self.product_b)
        self.assertEqual(ships.filtered(lambda p: p.partner_id == self.south).move_ids.product_id,
                         self.product_c)

    # ------------------------------------------------------------------ BR-04: no split by date

    def test_br04_different_dates_same_address_one_delivery(self):
        order = self._order([(self.product_a, 1, self.north), (self.product_b, 1, self.north)])
        order.order_line[0].customer_lead = 0
        order.order_line[1].customer_lead = 20
        order.action_confirm()
        self.assertEqual(len(order.picking_ids), 1, "Requested dates don't split deliveries")
        self.assertEqual(order.picking_ids.partner_id, self.north)

    # ------------------------------------------------------------------ shipping billed on real cost

    def test_br05_real_cost_billed_per_address(self):
        self.carrier.invoice_policy = 'real'
        order = self._order([(self.product_a, 2, self.north), (self.product_c, 4, self.south)])
        wizard = Form.from_action(self.env, order.action_open_delivery_wizard())
        wizard.carrier_id = self.carrier
        wizard.save().button_confirm()
        delivery_lines = order.order_line.filtered('is_delivery')
        self.assertEqual(len(delivery_lines), 2)
        self.assertEqual(delivery_lines.mapped('price_unit'), [0.0, 0.0], "Billed on real cost after shipping")
        order.action_confirm()
        north_picking = order.picking_ids.filtered(lambda p: p.partner_id == self.north)
        self._validate(north_picking)
        north_line = delivery_lines.filtered(lambda l: l.delivery_address_id == self.north)
        south_line = delivery_lines.filtered(lambda l: l.delivery_address_id == self.south)
        self.assertEqual(north_line.price_unit, 15.0, "The North shipment cost goes to the North shipping line")
        self.assertEqual(south_line.price_unit, 0.0)
        self._validate(order.picking_ids.filtered(lambda p: p.partner_id == self.south))
        self.assertEqual(south_line.price_unit, 15.0)
        self.assertEqual(len(order.order_line.filtered('is_delivery')), 2, "No extra shipping line created")

    def test_service_only_address_not_rated(self):
        service = self.env['product.product'].create({'name': 'Installation', 'type': 'service', 'list_price': 50.0})
        order = self._order([(self.product_a, 1, self.north), (service, 2, self.south)])
        rates = order._rate_shipment_per_delivery_address(self.carrier)
        self.assertEqual([r['address'] for r in rates], [self.north], "Nothing ships to an address with services only")
        order.action_confirm()
        self.assertEqual(len(order.picking_ids), 1)
        self.env.invalidate_all()
        row = order.delivery_address_summary_ids.filtered(lambda r: r.partner_id == self.south)
        self.assertEqual(row.delivery_status, 'none')

    # ------------------------------------------------------------------ combo products

    def test_combo_item_lines_follow_combo_line(self):
        combo = self.env['product.combo'].create({
            'name': 'Store Starter Kit',
            'combo_item_ids': [Command.create({'product_id': self.product_a.id}),
                               Command.create({'product_id': self.product_b.id})],
        })
        combo_product = self.env['product.product'].create({
            'name': 'Starter Kit', 'type': 'combo', 'list_price': 50.0, 'combo_ids': [Command.link(combo.id)]})
        order = self.env['sale.order'].create({'partner_id': self.customer.id})
        parent = self.env['sale.order.line'].create({'order_id': order.id, 'product_id': combo_product.id})
        children = self.env['sale.order.line'].create([{
            'order_id': order.id, 'product_id': item.product_id.id, 'combo_item_id': item.id,
            'linked_line_id': parent.id} for item in combo.combo_item_ids])
        parent.delivery_address_id = self.south
        self.assertEqual(children.delivery_address_id, self.south)
        order.action_confirm()
        self.assertEqual(order.picking_ids.partner_id, self.south)
        self.assertEqual(order.picking_ids.move_ids.product_id, self.product_a | self.product_b)

    # ------------------------------------------------------------------ report with sections and notes

    def test_report_sections_travel_with_their_lines(self):
        order = self._order([(self.product_a, 1, self.north), (self.product_c, 1, self.south),
                             (self.product_b, 1, self.north)])
        line_a, line_c, line_b = order.order_line
        for seq, line in zip((10, 20, 30), (line_a, line_c, line_b)):
            line.sequence = seq
        section = self.env['sale.order.line'].create({
            'order_id': order.id, 'display_type': 'line_section', 'name': 'South fit-out',
            'sequence': line_c.sequence - 1})
        note = self.env['sale.order.line'].create({
            'order_id': order.id, 'display_type': 'line_note', 'name': 'Deliver before opening day',
            'sequence': line_b.sequence + 1})
        self.assertFalse(section.delivery_address_id, "Sections carry no address")
        lines = order._get_order_lines_to_report()
        sorted_lines, addresses = order._get_report_lines_by_delivery_address(lines)
        self.assertEqual(addresses[section.id], self.south, "A section goes with the next goods line")
        self.assertEqual(addresses[note.id], self.north, "A trailing note goes with the previous goods line")
        self.assertEqual(sorted_lines.ids, (line_a | line_b | note | section | line_c).ids)
        html = self.env['ir.actions.report']._render_qweb_html('sale.action_report_saleorder', order.ids)[0].decode()
        self.assertLess(html.index('Deliver to: <span>Branch South</span>'), html.index('South fit-out'))

    # ------------------------------------------------------------------ quotation edits

    def test_customer_change_resets_line_addresses(self):
        order = self._order([(self.product_a, 1, self.north), (self.product_b, 1, self.south)])
        order.partner_id = self.other_customer
        self.assertEqual(order.order_line.delivery_address_id, order.partner_shipping_id)
        self.assertEqual(order.partner_shipping_id.commercial_partner_id, self.other_customer)

    def test_duplicate_keeps_line_addresses(self):
        order = self._order([(self.product_a, 1, self.north), (self.product_b, 1, self.south)])
        copy = order.copy()
        self.assertEqual(copy.order_line.mapped('delivery_address_id'), order.order_line.mapped('delivery_address_id'))
        self.assertTrue(copy.has_multiple_delivery_addresses)

    # ------------------------------------------------------------------ confirmed order edits

    def test_quantity_increase_goes_to_address_delivery(self):
        order = self._order([(self.product_a, 1, self.north), (self.product_c, 2, self.south)])
        order.action_confirm()
        line_c = order.order_line.filtered(lambda l: l.product_id == self.product_c)
        line_c.product_uom_qty = 5
        self.assertEqual(len(order.picking_ids), 2)
        south_picking = order.picking_ids.filtered(lambda p: p.partner_id == self.south)
        self.assertEqual(sum(south_picking.move_ids.mapped('product_uom_qty')), 5)
        self.assertEqual(order.picking_ids.filtered(lambda p: p.partner_id == self.north).move_ids.product_id,
                         self.product_a)

    def test_cancelled_order(self):
        order = self._order([(self.product_a, 1, self.north), (self.product_c, 2, self.south)])
        order.action_confirm()
        order._action_cancel()
        self.assertTrue(all(p.state == 'cancel' for p in order.picking_ids))
        self.env.invalidate_all()
        self.assertEqual(set(order.delivery_address_summary_ids.mapped('delivery_status')), {'cancel'})
