from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestShipRules(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.company = cls.env.company
        cls.warehouse = cls.env['stock.warehouse'].search([('company_id', '=', cls.company.id)], limit=1)
        cls.stock_location = cls.warehouse.lot_stock_id
        cls.stock_user = new_test_user(
            cls.env, login='ship_stock_user', groups='stock.group_stock_user,sales_team.group_sale_salesman')
        cls.stock_manager = new_test_user(
            cls.env, login='ship_stock_manager', groups='stock.group_stock_manager,sales_team.group_sale_salesman')
        cls.salesman = new_test_user(cls.env, login='ship_salesman', groups='sales_team.group_sale_salesman')
        cls.product_a = cls.env['product.product'].create({
            'name': 'Product A', 'is_storable': True, 'list_price': 65.0, 'taxes_id': [Command.clear()]})
        cls.product_b = cls.env['product.product'].create({
            'name': 'Product B', 'is_storable': True, 'list_price': 20.0, 'taxes_id': [Command.clear()]})

    def _customer(self, rule, minimum=0.0):
        return self.env['res.partner'].create({
            'name': 'Customer %s' % rule, 'is_company': True, 'ship_rule': rule, 'ship_min_value': minimum})

    def _stock(self, product, qty):
        self.env['stock.quant']._update_available_quantity(product, self.stock_location, qty)

    def _order(self, partner, lines, **vals):
        order = self.env['sale.order'].create(dict({
            'partner_id': partner.id,
            'order_line': [Command.create({'product_id': p.id, 'product_uom_qty': q, 'price_unit': p.list_price})
                           for p, q in lines],
        }, **vals))
        order.action_confirm()
        return order

    def _process_backorder(self, res, backorder=True):
        self.assertEqual(res.get('res_model'), 'stock.backorder.confirmation')
        wizard = Form.from_action(self.env, res).save()
        return wizard.process() if backorder else wizard.process_cancel_backorder()

    # ------------------------------------------------------------------ defaults (FR-01..03, BR-01, BR-05)
    def test_defaults_and_order_copy(self):
        partner = self.env['res.partner'].create({'name': 'No rule'})
        self.assertEqual(partner.ship_rule, 'partial')
        contact = self.env['res.partner'].create({'name': 'Buyer', 'parent_id': self._customer('ship_complete').id})
        self.assertEqual(contact.ship_rule, 'ship_complete', "Rule is a commercial field shared with contacts")
        order = self.env['sale.order'].create({'partner_id': contact.id})
        self.assertEqual(order.ship_rule, 'ship_complete')
        self.assertEqual(order.picking_policy, 'one', "Ship complete sets Odoo's 'When all products are ready'")
        self.assertFalse(order.ship_rule_customized)
        with self.assertRaises(ValidationError):
            self._customer('partial_min', 0.0)

    def test_partial_allowed_keeps_standard_policy(self):
        self.env['ir.default'].set('sale.order', 'picking_policy', 'one')
        order = self.env['sale.order'].create({'partner_id': self._customer('partial').id})
        self.assertEqual(order.picking_policy, 'one', "Partial allowed keeps the company's default policy")
        order = self.env['sale.order'].create({'partner_id': self._customer('partial').id, 'picking_policy': 'direct'})
        self.assertEqual(order.picking_policy, 'direct')

    def test_minimum_converted_to_order_currency(self):
        eur = self.env.ref('base.EUR')
        eur.active = True
        self.env['res.currency.rate'].create({'currency_id': eur.id, 'rate': 2.0, 'company_id': self.company.id,
                                              'name': '2000-01-01'})
        pricelist = self.env['product.pricelist'].create({'name': 'EUR', 'currency_id': eur.id})
        partner = self._customer('partial_min', 500.0)
        order = self.env['sale.order'].create({'partner_id': partner.id, 'pricelist_id': pricelist.id})
        if self.company.currency_id != eur:
            self.assertAlmostEqual(order.ship_min_value, 1000.0)
        self.assertFalse(order.ship_rule_customized)

    # ------------------------------------------------------------------ AC-01 / scenario 1
    def test_ac01_ship_complete_not_ready(self):
        self._stock(self.product_a, 10)
        order = self._order(self._customer('ship_complete'), [(self.product_a, 5), (self.product_b, 5)])
        picking = order.picking_ids
        self.assertEqual(picking.ship_rule, 'ship_complete')
        self.assertEqual(picking.state, 'confirmed', "Not ready to ship while B is missing")
        self.assertFalse(picking.ship_rule_ready)
        # A stock user forcing the available part through is blocked
        with self.assertRaises(UserError):
            picking.with_user(self.stock_user).button_validate()

    def test_ship_complete_everything_available(self):
        self._stock(self.product_a, 10)
        self._stock(self.product_b, 10)
        order = self._order(self._customer('ship_complete'), [(self.product_a, 5), (self.product_b, 5)])
        picking = order.picking_ids
        self.assertEqual(picking.state, 'assigned')
        picking.with_user(self.stock_user).button_validate()
        self.assertEqual(picking.state, 'done')
        self.assertEqual(len(order.picking_ids), 1, "Ships in one delivery")

    # ------------------------------------------------------------------ AC-02 / scenario 3
    def test_ac02_line_complete(self):
        self._stock(self.product_a, 10)
        self._stock(self.product_b, 5)
        order = self._order(self._customer('line_complete'), [(self.product_a, 10), (self.product_b, 10)])
        picking = order.picking_ids
        self.assertEqual(picking.state, 'assigned', "A can ship complete")
        self.assertTrue(picking.ship_has_partial_line)
        with self.assertRaises(UserError):
            picking.with_user(self.stock_user).button_validate()
        picking.with_user(self.stock_user).action_ship_keep_complete_lines()
        res = picking.with_user(self.stock_user).button_validate()
        self._process_backorder(res)
        move_a = picking.move_ids.filtered(lambda m: m.product_id == self.product_a)
        self.assertEqual(picking.state, 'done')
        self.assertEqual(move_a.quantity, 10)
        self.assertNotIn(self.product_b, picking.move_ids.filtered(lambda m: m.state == 'done').product_id)
        backorder = order.picking_ids - picking
        self.assertEqual(backorder.ship_rule, 'line_complete')
        self.assertEqual(backorder.move_ids.product_id, self.product_b)

    def test_line_complete_nothing_full_not_ready(self):
        self._stock(self.product_a, 3)
        order = self._order(self._customer('line_complete'), [(self.product_a, 10)])
        self.assertEqual(order.picking_ids.state, 'confirmed')

    # ------------------------------------------------------------------ AC-03 / AC-04 / scenarios 2 and 4
    def test_ac03_minimum_met_and_backorder_follows(self):
        self._stock(self.product_a, 10)  # 10 x 65 = 650
        order = self._order(self._customer('partial_min', 500.0), [(self.product_a, 20), (self.product_b, 5)])
        picking = order.picking_ids
        self.assertEqual(picking.state, 'assigned')
        self.assertAlmostEqual(picking.ship_available_value, 650.0)
        res = picking.with_user(self.stock_user).button_validate()
        self._process_backorder(res)
        self.assertEqual(picking.state, 'done')
        backorder = order.picking_ids - picking
        self.assertEqual(len(backorder), 1)
        self.assertEqual(backorder.ship_rule, 'partial_min')
        self.assertAlmostEqual(backorder.ship_min_value, 500.0)
        # Backorder follows the same minimum: 2 x 65 = 130 available -> not ready, blocked
        self._stock(self.product_a, 2)
        backorder.action_assign()
        self.assertEqual(backorder.state, 'confirmed')
        with self.assertRaises(UserError):
            backorder.with_user(self.stock_user).button_validate()

    def test_ac04_minimum_not_met(self):
        self._stock(self.product_b, 15)  # 15 x 20 = 300
        order = self._order(self._customer('partial_min', 500.0), [(self.product_a, 10), (self.product_b, 15)])
        picking = order.picking_ids
        self.assertEqual(picking.state, 'confirmed')
        self.assertAlmostEqual(picking.ship_available_value, 300.0)
        with self.assertRaises(UserError):
            picking.with_user(self.stock_user).button_validate()

    def test_boundary_minimum_equal(self):
        self._stock(self.product_b, 25)  # 25 x 20 = 500
        order = self._order(self._customer('partial_min', 500.0), [(self.product_a, 10), (self.product_b, 25)])
        picking = order.picking_ids
        self.assertEqual(picking.state, 'assigned')
        self._process_backorder(picking.with_user(self.stock_user).button_validate())
        self.assertEqual(picking.state, 'done')

    def test_complete_shipment_below_minimum_allowed(self):
        self._stock(self.product_b, 5)  # 100 < 500, but complete
        order = self._order(self._customer('partial_min', 500.0), [(self.product_b, 5)])
        picking = order.picking_ids
        self.assertEqual(picking.state, 'assigned')
        picking.with_user(self.stock_user).button_validate()
        self.assertEqual(picking.state, 'done')

    def test_value_uses_discounted_untaxed_price(self):
        self._stock(self.product_a, 10)
        order = self.env['sale.order'].create({
            'partner_id': self._customer('partial_min', 500.0).id,
            'order_line': [Command.create({'product_id': self.product_a.id, 'product_uom_qty': 20,
                                           'price_unit': 65.0, 'discount': 50.0})],
        })
        order.action_confirm()
        self.assertAlmostEqual(order.picking_ids.ship_available_value, 325.0)
        self.assertEqual(order.picking_ids.state, 'confirmed')

    # ------------------------------------------------------------------ AC-05
    def test_ac05_manager_override(self):
        self._stock(self.product_b, 15)
        order = self._order(self._customer('partial_min', 500.0), [(self.product_a, 10), (self.product_b, 15)])
        picking = order.picking_ids
        res = picking.with_user(self.stock_manager).button_validate()
        self.assertEqual(res['res_model'], 'ship.rule.override.wizard')
        wizard = self.env['ship.rule.override.wizard'].browse(res['res_id'])
        with self.assertRaises(AccessError):
            wizard.with_user(self.stock_user).action_override_validate()
        wizard = wizard.with_user(self.stock_manager)
        wizard.reason = 'Customer approved by phone'
        res = wizard.action_override_validate()
        self._process_backorder(res)
        self.assertEqual(picking.state, 'done')
        log = self.env['ship.rule.override'].search([('picking_id', '=', picking.id)])
        self.assertEqual(len(log), 1)
        self.assertEqual(log.reason, 'Customer approved by phone')
        self.assertEqual(log.user_id, self.stock_manager)
        self.assertEqual(log.partner_id, order.partner_id)
        self.assertEqual(log.ship_rule, 'partial_min')
        self.assertAlmostEqual(log.shipped_value, 300.0)

    def test_override_bound_to_quantities(self):
        self._stock(self.product_a, 10)
        order = self._order(self._customer('line_complete'), [(self.product_a, 20)])
        picking = order.picking_ids
        picking.move_ids.quantity = 10
        picking.with_user(self.stock_manager)._ship_log_override('Approved')
        picking.move_ids.quantity = 5
        with self.assertRaises(UserError):
            picking.with_user(self.stock_user).button_validate()

    # ------------------------------------------------------------------ AC-06
    def test_ac06_per_order_change(self):
        self._stock(self.product_a, 10)
        partner = self._customer('ship_complete')
        with self.assertRaises(ValidationError):
            self.env['sale.order'].with_user(self.salesman).create({
                'partner_id': partner.id, 'ship_rule': 'partial', 'user_id': self.salesman.id})
        order = self.env['sale.order'].with_user(self.salesman).create({
            'partner_id': partner.id, 'user_id': self.salesman.id, 'ship_rule': 'partial',
            'ship_rule_reason': 'Customer accepts partials for this project',
            'order_line': [Command.create({'product_id': self.product_a.id, 'product_uom_qty': 5}),
                           Command.create({'product_id': self.product_b.id, 'product_uom_qty': 5})],
        })
        self.assertTrue(order.ship_rule_customized)
        self.assertEqual(order.picking_policy, 'direct')
        order.sudo().action_confirm()  # test: confirm as superuser
        picking = order.picking_ids
        self.assertEqual(picking.state, 'assigned')
        self._process_backorder(picking.with_user(self.stock_user).button_validate())
        self.assertEqual(picking.state, 'done')

    def test_rule_change_after_confirmation_propagates(self):
        self._stock(self.product_a, 10)
        order = self._order(self._customer('partial'), [(self.product_a, 5), (self.product_b, 5)])
        picking = order.picking_ids
        self.assertEqual(picking.state, 'assigned')
        order.write({'ship_rule': 'ship_complete', 'ship_rule_reason': 'Retail compliance'})
        self.assertEqual(order.picking_policy, 'one')
        self.assertEqual(picking.move_type, 'one')
        self.assertEqual(picking.ship_rule, 'ship_complete')
        self.assertEqual(picking.state, 'confirmed')

    def test_multi_step_only_final_step_enforced(self):
        self.warehouse.delivery_steps = 'pick_ship'
        self._stock(self.product_a, 10)
        order = self._order(self._customer('line_complete'), [(self.product_a, 20)])
        pick = self.env['stock.picking'].search([('origin', '=', order.name)])
        self.assertEqual(pick.picking_type_id, self.warehouse.pick_type_id)
        self.assertFalse(pick.ship_rule, "Internal pick step stays standard")
        # 10 of 20 picked: the pick step can be validated partially (no rule there)
        self._process_backorder(pick.with_user(self.stock_user).button_validate())
        self.assertEqual(pick.state, 'done')
        ship = self.env['stock.picking'].search([('origin', '=', order.name),
                                                 ('picking_type_id', '=', self.warehouse.out_type_id.id)])
        self.assertEqual(len(ship), 1)
        self.assertEqual(ship.ship_rule, 'line_complete')
        self.assertNotEqual(ship.state, 'assigned', "Half a line is not a shipment the customer accepts")
        with self.assertRaises(UserError):
            ship.with_user(self.stock_user).button_validate()
