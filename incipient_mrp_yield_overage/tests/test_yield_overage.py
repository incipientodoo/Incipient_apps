from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, tagged
from odoo.tests.common import TransactionCase, new_test_user


@tagged('post_install', '-at_install')
class TestYieldOverage(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.kg = cls.env.ref('uom.product_uom_kgm')
        cls.unit = cls.env.ref('uom.product_uom_unit')
        cls.warehouse = cls.env['stock.warehouse'].search([('company_id', '=', cls.env.company.id)], limit=1)
        cls.stock = cls.warehouse.lot_stock_id

        def product(name, cost, uom=None):
            return cls.env['product.product'].create({
                'name': name, 'is_storable': True, 'standard_price': cost, 'uom_id': (uom or cls.kg).id,
            })

        cls.sauce = product('Tomato Sauce Batch', 0.0, cls.unit)
        cls.tomato = product('Tomato Paste', 2.0)
        cls.oil = product('Olive Oil', 10.0)
        cls.salt = product('Salt', 0.5)
        cls.bom = cls.env['mrp.bom'].create({
            'product_tmpl_id': cls.sauce.product_tmpl_id.id,
            'product_qty': 1.0,
            'product_uom_id': cls.unit.id,
            'expected_yield': 80.0,
            'yield_tolerance_control': True,
            'consumption_tolerance': 2.0,
            'consumption': 'warning',
            'bom_line_ids': [
                Command.create({'product_id': cls.tomato.id, 'product_qty': 100.0, 'product_uom_id': cls.kg.id,
                                'overage_percent': 5.0}),
                Command.create({'product_id': cls.oil.id, 'product_qty': 10.0, 'product_uom_id': cls.kg.id}),
                Command.create({'product_id': cls.salt.id, 'product_qty': 1.0, 'product_uom_id': cls.kg.id}),
            ],
        })
        cls.tomato_line = cls.bom.bom_line_ids.filtered(lambda line: line.product_id == cls.tomato)
        cls.reason = cls.env.ref('incipient_mrp_yield_overage.reason_spillage')
        cls.operator = new_test_user(cls.env, 'yo_operator', groups='mrp.group_mrp_user,stock.group_stock_user')
        cls.supervisor = new_test_user(
            cls.env, 'yo_supervisor',
            groups='incipient_mrp_yield_overage.group_mrp_consumption_supervisor,stock.group_stock_user')
        for prod, qty in ((cls.tomato, 10000), (cls.oil, 1000), (cls.salt, 1000)):
            cls.env['stock.quant']._update_available_quantity(prod, cls.stock, qty)

    def _create_mo(self, qty=1.0, user=None):
        form = Form(self.env['mrp.production'].with_user(user or self.operator))
        form.product_id = self.sauce
        form.bom_id = self.bom
        form.product_qty = qty
        production = form.save()
        production.action_confirm()
        production.action_assign()
        return production

    def _record(self, production, quantities):
        """Record production of the full quantity with the given actual consumption per product."""
        production.qty_producing = production.product_qty
        production._set_qty_producing()
        for move in production.move_raw_ids:
            if move.product_id in quantities:
                move.quantity = quantities[move.product_id]
            move.picked = True

    def _move(self, production, product):
        return production.move_raw_ids.filtered(lambda m: m.product_id == product)

    # ------------------------------------------------------------------ FR-01 .. FR-05
    def test_ac01_overage_in_requirement(self):
        production = self._create_mo()
        tomato_move = self._move(production, self.tomato)
        self.assertAlmostEqual(tomato_move.product_uom_qty, 105.0)
        self.assertEqual(tomato_move.overage_percent, 5.0)
        self.assertAlmostEqual(tomato_move.overage_qty, 5.0)
        self.assertAlmostEqual(self._move(production, self.oil).product_uom_qty, 10.0)
        self.assertAlmostEqual(self.tomato_line.product_qty_with_overage, 105.0)
        # the draft form shows the overage before confirmation too
        form = Form(self.env['mrp.production'])
        form.product_id = self.sauce
        form.bom_id = self.bom
        form.product_qty = 3
        draft = form.save()
        self.assertAlmostEqual(self._move(draft, self.tomato).product_uom_qty, 315.0)

    def test_quantity_change_keeps_overage(self):
        production = self._create_mo(qty=2)
        self.assertAlmostEqual(self._move(production, self.tomato).product_uom_qty, 210.0)
        self.env['change.production.qty'].create({
            'mo_id': production.id, 'product_qty': 4}).change_prod_qty()
        self.assertAlmostEqual(self._move(production, self.tomato).product_uom_qty, 420.0)

    def test_update_bom_reapplies_overage(self):
        production = self._create_mo()
        self.tomato_line.overage_percent = 10.0
        production.action_update_bom()
        move = self._move(production, self.tomato)
        self.assertAlmostEqual(move.product_uom_qty, 110.0)
        self.assertEqual(move.overage_percent, 10.0)

    def test_update_bom_adds_overage_to_line_without_overage(self):
        production = self._create_mo(qty=10)
        salt_line = self.bom.bom_line_ids.filtered(lambda line: line.product_id == self.salt)
        salt_line.overage_percent = 3.0
        production.action_update_bom()
        move = self._move(production, self.salt)
        self.assertAlmostEqual(move.product_uom_qty, 10.3)
        self.assertEqual(move.overage_percent, 3.0)
        # and back to no overage
        salt_line.overage_percent = 0.0
        production.action_update_bom()
        self.assertAlmostEqual(move.product_uom_qty, 10.0)
        self.assertEqual(move.overage_percent, 0.0)

    def test_kits_and_bom_explode_without_overage(self):
        _boms, lines = self.bom.explode(self.sauce, 1.0)
        qty = {line.product_id: data['qty'] for line, data in lines}
        self.assertAlmostEqual(qty[self.tomato], 100.0)

    def test_ac05_planning_includes_overage(self):
        orderpoint = self.env['stock.warehouse.orderpoint'].create({
            'product_id': self.tomato.id, 'location_id': self.stock.id,
            'product_min_qty': 0.0, 'product_max_qty': 0.0,
        })
        self.env['stock.quant']._update_available_quantity(self.tomato, self.stock, -10000)
        self._create_mo(qty=2)
        orderpoint.invalidate_recordset()
        self.assertAlmostEqual(orderpoint.qty_forecast, -210.0)
        self.assertAlmostEqual(orderpoint.qty_to_order, 210.0)

    def test_planned_cost_includes_expected_loss(self):
        production = self._create_mo(qty=2)
        # tomato 210 kg x 2 + oil 20 kg x 10 + salt 2 kg x 0.5
        self.assertAlmostEqual(production.yield_planned_cost, 420.0 + 200.0 + 1.0)
        self.assertAlmostEqual(production.yield_overage_cost, 20.0)
        self.assertAlmostEqual(production.expected_yield, 80.0)
        self.assertAlmostEqual(production.yield_expected_qty, 1.6)
        self.assertAlmostEqual(production.yield_zero_loss_unit_cost, (400.0 + 200.0 + 1.0) / 2, places=2)
        self.assertAlmostEqual(production.yield_planned_unit_cost, 621.0 / 1.6, places=2)
        self.assertAlmostEqual(self.bom.yield_planned_cost, 210.0 + 100.0 + 0.5)
        self.assertAlmostEqual(self.bom.yield_overage_cost, 10.0)
        self.assertAlmostEqual(self.bom.yield_cost_per_good_unit, 310.5 / 0.8, places=2)

    def test_constraints(self):
        with self.assertRaises(ValidationError):
            self.bom.expected_yield = 0
        with self.assertRaises(ValidationError):
            self.bom.expected_yield = 101
        with self.assertRaises(ValidationError):
            self.tomato_line.overage_percent = -1
        with self.assertRaises(ValidationError):
            self.bom.consumption_tolerance = -1

    # ------------------------------------------------------------------ FR-06 .. FR-10
    def test_ac02_within_tolerance_completes(self):
        production = self._create_mo()
        self._record(production, {self.tomato: 106.05})  # 1% above 105
        res = production.with_user(self.operator).button_mark_done()
        self.assertEqual(production.state, 'done', res)
        log = production.yield_variance_ids
        self.assertEqual(log.state, 'within')
        self.assertAlmostEqual(log.difference_percent, 1.0)
        self.assertEqual(production.yield_approval_state, 'none')

    def test_boundary_equal_to_tolerance_passes(self):
        production = self._create_mo()
        self._record(production, {self.tomato: 107.1})  # exactly 2% above 105
        production.with_user(self.operator).button_mark_done()
        self.assertEqual(production.state, 'done')
        self.assertEqual(production.yield_variance_ids.state, 'within')

    def test_ac03_above_tolerance_blocks_completion(self):
        production = self._create_mo()
        self._record(production, {self.tomato: 111.3})  # 6% above 105
        res = production.with_user(self.operator).button_mark_done()
        self.assertEqual(production.state, 'to_close')
        self.assertEqual(res['res_model'], 'mrp.consumption.approval.wizard')
        self.assertEqual(production.yield_approval_state, 'pending')
        pending = production.yield_variance_ids
        self.assertEqual(pending.state, 'pending')
        self.assertAlmostEqual(pending.planned_qty, 105.0)
        self.assertAlmostEqual(pending.actual_qty, 111.3)
        self.assertAlmostEqual(pending.difference_percent, 6.0)
        # retrying does not duplicate the log and still blocks
        production.with_user(self.operator).button_mark_done()
        self.assertEqual(len(production.yield_variance_ids), 1)
        self.assertEqual(production.state, 'to_close')

    def test_ac04_non_supervisor_cannot_approve(self):
        production = self._create_mo()
        self._record(production, {self.tomato: 111.3})
        res = production.with_user(self.operator).button_mark_done()
        wizard = self.env['mrp.consumption.approval.wizard'].with_user(self.operator).with_context(
            **res['context']).create({})
        self.assertFalse(wizard.is_supervisor)
        wizard.line_ids.reason_id = self.reason
        with self.assertRaises(AccessError):
            wizard.action_approve()
        with self.assertRaises(AccessError):
            production.yield_variance_ids.with_user(self.operator)._approve(
                {production.yield_variance_ids: self.reason})
        with self.assertRaises(AccessError):
            production.yield_variance_ids.with_user(self.operator).write({'state': 'approved'})
        self.assertEqual(production.yield_approval_state, 'pending')

    def test_request_approval_notifies_supervisors(self):
        production = self._create_mo()
        self._record(production, {self.tomato: 111.3})
        res = production.with_user(self.operator).button_mark_done()
        wizard = self.env['mrp.consumption.approval.wizard'].with_user(self.operator).with_context(
            **res['context']).create({})
        wizard.action_request_approval()
        activity_type = self.env.ref('incipient_mrp_yield_overage.mail_activity_consumption_approval')
        activities = production.activity_ids.filtered(lambda a: a.activity_type_id == activity_type)
        self.assertIn(self.supervisor, activities.user_id)
        self.assertNotIn(self.operator, activities.user_id)
        # a second request does not duplicate the activities
        wizard.action_request_approval()
        self.assertEqual(len(production.activity_ids.filtered(lambda a: a.activity_type_id == activity_type)),
                         len(activities))
        # approval closes them
        wizard_sup = self.env['mrp.consumption.approval.wizard'].with_user(self.supervisor).with_context(
            **res['context']).create({'default_reason_id': self.reason.id})
        wizard_sup.line_ids.reason_id = self.reason
        wizard_sup.action_approve()
        self.assertFalse(production.activity_ids.filtered(lambda a: a.activity_type_id == activity_type))

    def test_ac06_supervisor_approval_logged_and_completes(self):
        production = self._create_mo()
        self._record(production, {self.tomato: 111.3})
        res = production.with_user(self.operator).button_mark_done()
        wizard = self.env['mrp.consumption.approval.wizard'].with_user(self.supervisor).with_context(
            **res['context']).create({})
        self.assertTrue(wizard.is_supervisor)
        with self.assertRaises(UserError):
            wizard.action_approve()  # reason code required
        wizard.line_ids.reason_id = self.reason
        wizard.line_ids.note = 'Hose burst at filling'
        wizard.action_approve_and_produce()
        self.assertEqual(production.state, 'done')
        log = production.yield_variance_ids
        self.assertEqual(log.state, 'approved')
        self.assertEqual(log.product_id, self.tomato)
        self.assertAlmostEqual(log.planned_qty, 105.0)
        self.assertAlmostEqual(log.actual_qty, 111.3)
        self.assertAlmostEqual(log.difference_qty, 6.3)
        self.assertEqual(log.approver_id, self.supervisor)
        self.assertEqual(log.reason_id, self.reason)
        self.assertEqual(log.note, 'Hose burst at filling')
        self.assertTrue(log.approval_date)
        self.assertAlmostEqual(log.difference_cost, 12.6)
        self.assertEqual(production.yield_approval_state, 'approved')

    def test_operator_completes_after_approval(self):
        production = self._create_mo()
        self._record(production, {self.tomato: 111.3})
        production.with_user(self.operator).button_mark_done()
        production.yield_variance_ids.with_user(self.supervisor)._approve(
            {production.yield_variance_ids: self.reason})
        production.with_user(self.operator).button_mark_done()
        self.assertEqual(production.state, 'done')

    def test_changed_quantity_after_approval_needs_new_approval(self):
        production = self._create_mo()
        self._record(production, {self.tomato: 111.3})
        production.with_user(self.operator).button_mark_done()
        approved = production.yield_variance_ids
        approved.with_user(self.supervisor)._approve({approved: self.reason})
        self._move(production, self.tomato).quantity = 115.0
        res = production.with_user(self.operator).button_mark_done()
        self.assertEqual(res['res_model'], 'mrp.consumption.approval.wizard')
        self.assertEqual(production.state, 'to_close')
        self.assertEqual(set(production.yield_variance_ids.mapped('state')), {'approved', 'pending'})

    def test_under_consumption_needs_no_approval(self):
        self.bom.consumption = 'flexible'
        production = self._create_mo()
        self._record(production, {self.tomato: 100.0})
        production.with_user(self.operator).button_mark_done()
        self.assertEqual(production.state, 'done')
        self.assertEqual(production.yield_variance_ids.state, 'under')
        self.assertAlmostEqual(production.yield_variance_ids.difference_qty, -5.0)

    def test_extra_component_counts_as_over_consumption(self):
        production = self._create_mo()
        self._record(production, {})
        self._move(production, self.salt).quantity = 1.5  # 50% over
        res = production.with_user(self.operator).button_mark_done()
        self.assertEqual(res['res_model'], 'mrp.consumption.approval.wizard')
        self.assertEqual(production.yield_variance_ids.product_id, self.salt)

    def test_tolerance_control_disabled(self):
        self.bom.yield_tolerance_control = False
        self.bom.consumption = 'flexible'
        production = self._create_mo()
        self._record(production, {self.tomato: 150.0})
        production.with_user(self.operator).button_mark_done()
        self.assertEqual(production.state, 'done')
        self.assertFalse(production.yield_variance_ids)

    def test_cancel_removes_pending(self):
        production = self._create_mo()
        self._record(production, {self.tomato: 111.3})
        production.with_user(self.operator).button_mark_done()
        production.action_cancel()
        self.assertFalse(production.yield_variance_ids)
        self.assertEqual(production.yield_approval_state, 'none')

    def test_reason_code_maintenance_rights(self):
        Reason = self.env['mrp.consumption.reason']
        new = Reason.with_user(self.supervisor).create({'code': 'YO-TST', 'name': 'Leak'})
        self.assertEqual(new.display_name, '[YO-TST] Leak')
        with self.assertRaises(AccessError):
            Reason.with_user(self.operator).create({'code': 'X', 'name': 'X'})
        self.assertIn(new, Reason.with_user(self.operator).search([('code', '=', 'YO-TST')]))
        self.assertEqual(Reason.name_search('YO-TST')[0][0], new.id)
        with self.assertRaises(ValidationError):
            Reason.create({'code': 'YO-TST', 'name': 'Duplicate'})
