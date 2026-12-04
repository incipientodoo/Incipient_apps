from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, tagged
from odoo.tools import mute_logger
from odoo.tests.common import TransactionCase, new_test_user


@tagged('post_install', '-at_install')
class TestRecipeSubstitution(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.kg = cls.env.ref('uom.product_uom_kgm')
        cls.unit = cls.env.ref('uom.product_uom_unit')
        cls.warehouse = cls.env['stock.warehouse'].search([('company_id', '=', cls.env.company.id)], limit=1)
        cls.stock = cls.warehouse.lot_stock_id
        cls.gluten = cls.env.ref('incipient_mrp_recipe_substitution.allergen_cereals_containing_gluten')
        cls.milk = cls.env.ref('incipient_mrp_recipe_substitution.allergen_milk')
        cls.soy = cls.env.ref('incipient_mrp_recipe_substitution.allergen_soybeans')

        def product(name, cost, allergens=(), uom=None):
            return cls.env['product.product'].create({
                'name': name, 'is_storable': True, 'type': 'consu', 'standard_price': cost,
                'uom_id': (uom or cls.kg).id, 'allergen_ids': [Command.set([a.id for a in allergens])],
            })

        cls.bread = product('Bread Mix', 0.0, uom=cls.unit)
        cls.flour = product('Imported Flour', 2.0, [cls.gluten])
        cls.flour_alt1 = product('In-house Flour', 2.2, [cls.gluten])
        cls.flour_alt2 = product('Regional Flour', 1.8, [cls.gluten])
        cls.flour_soy = product('Soy-blend Flour', 1.5, [cls.gluten, cls.soy])
        cls.butter = product('Butter', 8.0, [cls.milk])
        cls.other = product('Random Starch', 1.0)

        cls.bom = cls.env['mrp.bom'].create({
            'product_tmpl_id': cls.bread.product_tmpl_id.id,
            'product_qty': 1.0,
            'product_uom_id': cls.unit.id,
            'bom_line_ids': [
                Command.create({'product_id': cls.flour.id, 'product_qty': 1.0, 'product_uom_id': cls.kg.id}),
                Command.create({'product_id': cls.butter.id, 'product_qty': 0.1, 'product_uom_id': cls.kg.id}),
            ],
        })
        cls.flour_line = cls.bom.bom_line_ids.filtered(lambda line: line.product_id == cls.flour)
        Alt = cls.env['mrp.bom.line.alternate']
        cls.alt1 = Alt.create({'bom_line_id': cls.flour_line.id, 'product_id': cls.flour_alt1.id,
                               'priority': 1, 'conversion_ratio': 1.05, 'quality_notes': 'Check moisture'})
        cls.alt2 = Alt.create({'bom_line_id': cls.flour_line.id, 'product_id': cls.flour_alt2.id,
                               'priority': 2, 'conversion_ratio': 1.10})
        cls.alt_soy = Alt.create({'bom_line_id': cls.flour_line.id, 'product_id': cls.flour_soy.id,
                                  'priority': 0, 'conversion_ratio': 1.0})

        cls.operator = new_test_user(cls.env, 'rs_operator', groups='mrp.group_mrp_user,stock.group_stock_user')
        cls.manager = new_test_user(cls.env, 'rs_manager', groups='mrp.group_mrp_manager,stock.group_stock_manager')

    def _stock(self, product, qty):
        self.env['stock.quant']._update_available_quantity(product, self.stock, qty)

    def _mo(self, qty=100):
        mo_form = Form(self.env['mrp.production'])
        mo_form.product_id = self.bread
        mo_form.bom_id = self.bom
        mo_form.product_qty = qty
        mo = mo_form.save()
        mo.action_confirm()
        return mo

    def _flour_move(self, mo):
        return mo.move_raw_ids.filtered(lambda m: m.bom_line_id == self.flour_line)

    def _wizard(self, mo, user=None, move=None):
        env = self.env(user=user) if user else self.env
        ctx = {'default_production_id': mo.id}
        if move:
            ctx['default_move_id'] = move.id
        return Form(env['mrp.substitution.wizard'].with_context(**ctx))

    # FR-01..03 -----------------------------------------------------------
    def test_alternate_constraints(self):
        with self.assertRaises(ValidationError):
            self.env['mrp.bom.line.alternate'].create({
                'bom_line_id': self.flour_line.id, 'product_id': self.flour.id})
        with self.assertRaises(Exception), mute_logger('odoo.sql_db'):
            with self.env.cr.savepoint():
                self.env['mrp.bom.line.alternate'].create({
                    'bom_line_id': self.flour_line.id, 'product_id': self.other.id, 'conversion_ratio': 0})
        self.assertEqual(self.flour_line.alternate_count, 3)
        self.assertAlmostEqual(self.alt1.cost_impact_per_unit, 2.2 * 1.05 - 2.0)

    # AC-01 ---------------------------------------------------------------
    def test_suggest_highest_priority_available(self):
        self._stock(self.flour_alt1, 200)
        self._stock(self.flour_alt2, 200)
        self._stock(self.flour_soy, 500)
        self._stock(self.butter, 50)
        mo = self._mo(100)
        move = self._flour_move(mo)
        self.assertEqual(move.substitution_shortage_qty, 100)
        # the soy blend has priority 0 but brings soy: it is skipped, alt1 is next
        self.assertEqual(move.substitution_suggested_alternate_id, self.alt1)
        self.assertIn('In-house Flour', mo.substitution_alert)
        self.assertTrue(any('Component shortage' in (m.body or '') for m in mo.message_ids))

    def test_suggest_skips_alternate_without_stock(self):
        self._stock(self.flour_alt2, 200)
        mo = self._mo(100)
        self.assertEqual(self._flour_move(mo).substitution_suggested_alternate_id, self.alt2)

    def test_boundary_exact_stock(self):
        """Alternate with exactly enough stock for the converted quantity is suggested and usable."""
        self._stock(self.flour_alt1, 105)
        mo = self._mo(100)
        move = self._flour_move(mo)
        self.assertEqual(move.substitution_suggested_alternate_id, self.alt1)
        wiz = self._wizard(mo, move=move)
        self.assertEqual(wiz.alternate_id, self.alt1)
        self.assertTrue(wiz.substitute_stock_ok)
        wiz.save().action_confirm()
        sub_move = mo.move_raw_ids.filtered(lambda m: m.product_id == self.flour_alt1)
        self.assertEqual(sub_move.product_uom_qty, 105)
        self.assertEqual(sub_move.state, 'assigned')

    # AC-02 / AC-05 / AC-06 -----------------------------------------------------
    def test_full_substitution_ratio_cost_and_trace(self):
        self._stock(self.flour_alt1, 300)
        mo = self._mo(100)
        move = self._flour_move(mo)
        wiz = self._wizard(mo, user=self.operator, move=move)
        wiz.alternate_id = self.alt1
        self.assertEqual(wiz.qty, 100)
        self.assertEqual(wiz.substitute_qty, 105)
        self.assertAlmostEqual(wiz.original_cost, 200.0)
        self.assertAlmostEqual(wiz.substitute_cost, 231.0)
        self.assertAlmostEqual(wiz.cost_difference, 31.0)
        self.assertEqual(wiz.quality_notes, 'Check moisture')
        wiz.save().action_confirm()
        self.assertEqual(move.state, 'cancel')
        sub = mo.substitution_ids
        self.assertEqual(sub.state, 'done')
        self.assertEqual(sub.original_product_id, self.flour)
        self.assertEqual(sub.substitute_product_id, self.flour_alt1)
        self.assertEqual(sub.conversion_ratio, 1.05)
        self.assertEqual(sub.original_qty, 100)
        self.assertEqual(sub.substitute_qty, 105)
        self.assertEqual(sub.user_id, self.operator)
        self.assertTrue(sub.date)
        self.assertFalse(sub.is_partial)
        self.assertEqual(sub.substitute_move_id.product_uom_qty, 105)
        self.assertEqual(sub.substitute_move_id.substituted_product_id, self.flour)
        self.assertEqual(mo.substitution_count, 1)
        self.assertAlmostEqual(mo.substitution_cost_difference, 31.0)
        self.assertFalse(mo.substitution_alert)

    def test_partial_substitution_and_produce(self):
        self._stock(self.flour, 60)
        self._stock(self.flour_alt2, 100)
        self._stock(self.butter, 20)
        mo = self._mo(100)
        move = self._flour_move(mo)
        self.assertEqual(move.substitution_shortage_qty, 40)
        wiz = self._wizard(mo, move=move)
        wiz.alternate_id = self.alt2
        self.assertEqual(wiz.qty, 40)
        self.assertEqual(wiz.substitute_qty, 44)
        wiz.save().action_confirm()
        self.assertEqual(move.product_uom_qty, 60)
        self.assertTrue(mo.substitution_ids.is_partial)
        self.assertEqual(move.substitution_shortage_qty, 0)
        mo.action_assign()
        mo.qty_producing = 100
        mo.move_raw_ids.picked = True
        mo.button_mark_done()
        self.assertEqual(mo.state, 'done')
        self.assertEqual(mo.move_raw_ids.filtered(lambda m: m.product_id == self.flour_alt2).quantity, 44)
        self.assertEqual(self.flour_alt2.qty_available, 56)

    # AC-03 ---------------------------------------------------------------
    def test_unapproved_product_blocked(self):
        mo = self._mo(10)
        move = self._flour_move(mo)
        alt_butter = self.env['mrp.bom.line.alternate'].create({
            'bom_line_id': mo.move_raw_ids.filtered(lambda m: m.product_id == self.butter).bom_line_id.id,
            'product_id': self.other.id})
        with self.assertRaises(UserError):
            self.env['mrp.substitution']._request_substitution(move, alt_butter, 5)
        with self.assertRaises(UserError):
            move.write({'product_id': self.other.id})
        with self.assertRaises(ValidationError):
            self.env['mrp.substitution'].create({
                'production_id': mo.id, 'original_product_id': self.flour.id, 'bom_line_id': self.flour_line.id,
                'substitute_product_id': self.other.id, 'alternate_id': self.alt1.id})
        wiz = self._wizard(mo, move=move).save()
        allowed = self.env['mrp.bom.line.alternate'].search(
            [('bom_line_id', '=', wiz.bom_line_id.id)])
        self.assertNotIn(alt_butter, allowed)

    # AC-04 ---------------------------------------------------------------
    def test_new_allergen_blocked(self):
        self._stock(self.flour_soy, 500)
        mo = self._mo(10)
        move = self._flour_move(mo)
        wiz = self._wizard(mo, move=move)
        wiz.alternate_id = self.alt_soy
        self.assertIn('Soybeans', wiz.allergen_message)
        with self.assertRaisesRegex(UserError, 'Soybeans'):
            wiz.save().action_confirm()
        self.assertFalse(mo.substitution_ids)
        # declared on the finished product: allowed
        self.bread.allergen_ids = [Command.link(self.soy.id)]
        self.env['mrp.substitution']._request_substitution(move, self.alt_soy, 10)
        self.assertEqual(mo.substitution_ids.state, 'done')

    def test_allergen_from_other_component_allowed(self):
        """An allergen already brought by another original component is not new."""
        butter_line = self.bom.bom_line_ids.filtered(lambda line: line.product_id == self.butter)
        milky_flour = self.env['product.product'].create({
            'name': 'Milk Flour', 'is_storable': True, 'uom_id': self.kg.id,
            'allergen_ids': [Command.set([self.gluten.id, self.milk.id])]})
        alt = self.env['mrp.bom.line.alternate'].create({
            'bom_line_id': self.flour_line.id, 'product_id': milky_flour.id})
        mo = self._mo(10)
        self.assertFalse(self.env['mrp.substitution']._get_new_allergens(mo, milky_flour))
        self.env['mrp.substitution']._request_substitution(self._flour_move(mo), alt, 3)
        self.assertTrue(butter_line)

    # Quality rules -------------------------------------------------------
    def test_max_substitution_pct(self):
        self.alt2.max_substitution_pct = 30
        mo = self._mo(100)
        move = self._flour_move(mo)
        with self.assertRaisesRegex(UserError, '30'):
            self.env['mrp.substitution']._request_substitution(move, self.alt2, 31)
        self.env['mrp.substitution']._request_substitution(move, self.alt2, 20)
        self.env['mrp.substitution']._request_substitution(move, self.alt2, 10)
        with self.assertRaises(UserError):
            self.env['mrp.substitution']._request_substitution(move, self.alt2, 1)
        self.assertEqual(move.product_uom_qty, 70)

    def test_quantity_limits(self):
        mo = self._mo(10)
        move = self._flour_move(mo)
        with self.assertRaises(UserError):
            self.env['mrp.substitution']._request_substitution(move, self.alt1, 11)
        with self.assertRaises(UserError):
            self.env['mrp.substitution']._request_substitution(move, self.alt1, 0)

    def test_approval_flow(self):
        self.alt1.requires_approval = True
        self._stock(self.flour_alt1, 300)
        mo = self._mo(100)
        move = self._flour_move(mo)
        wiz = self._wizard(mo, user=self.operator, move=move)
        wiz.alternate_id = self.alt1
        self.assertTrue(wiz.needs_approval)
        wiz.qty = 50
        wiz.save().action_confirm()
        sub = mo.substitution_ids
        self.assertEqual(sub.state, 'to_approve')
        self.assertEqual(move.product_uom_qty, 100)
        self.assertTrue(sub.activity_ids)
        # pending quantity is reserved against further requests and no longer counted as short
        self.assertEqual(self.env['mrp.substitution']._get_substitutable_qty(move), 50)
        self.assertEqual(move._get_substitution_shortage(), 50)
        with self.assertRaises(AccessError):
            sub.with_user(self.operator).action_approve()
        with self.assertRaises(UserError):
            mo.button_mark_done()
        sub.with_user(self.manager).action_approve()
        self.assertEqual(sub.state, 'done')
        self.assertEqual(sub.approved_by_id, self.manager)
        self.assertEqual(move.product_uom_qty, 50)
        self.assertEqual(sub.substitute_move_id.product_uom_qty, 52.5)
        self.assertFalse(sub.activity_ids)

    def test_reject_and_cancel(self):
        self.alt1.requires_approval = True
        mo = self._mo(100)
        move = self._flour_move(mo)
        Sub = self.env['mrp.substitution'].with_user(self.operator)
        sub = Sub._request_substitution(move.with_user(self.operator), self.alt1.with_user(self.operator), 10)
        wiz = self.env['mrp.substitution.reject.wizard'].with_user(self.manager).create({
            'substitution_ids': [Command.set(sub.ids)], 'reason': 'Lot not released by QC'})
        wiz.action_reject()
        self.assertEqual(sub.state, 'rejected')
        self.assertEqual(sub.reject_reason, 'Lot not released by QC')
        self.assertEqual(move.product_uom_qty, 100)
        sub2 = Sub._request_substitution(move.with_user(self.operator), self.alt1.with_user(self.operator), 10)
        sub2.with_user(self.operator).action_cancel()
        self.assertEqual(sub2.state, 'cancel')
        with self.assertRaises(UserError):
            sub2.with_user(self.operator).action_cancel()
        sub2.with_user(self.manager).unlink()

    def test_manager_self_approves(self):
        self.alt1.requires_approval = True
        mo = self._mo(10)
        sub = self.env['mrp.substitution'].with_user(self.manager)._request_substitution(
            self._flour_move(mo).with_user(self.manager), self.alt1.with_user(self.manager), 10)
        self.assertEqual(sub.state, 'done')
        self.assertEqual(sub.approved_by_id, self.manager)

    def test_done_substitution_cannot_be_deleted(self):
        mo = self._mo(10)
        sub = self.env['mrp.substitution']._request_substitution(self._flour_move(mo), self.alt1, 5)
        with self.assertRaises(UserError):
            sub.unlink()

    def test_cancel_mo_cancels_pending(self):
        self.alt1.requires_approval = True
        mo = self._mo(10)
        sub = self.env['mrp.substitution'].with_user(self.operator)._request_substitution(
            self._flour_move(mo).with_user(self.operator), self.alt1, 5)
        mo.action_cancel()
        self.assertEqual(sub.state, 'cancel')

    def test_draft_mo_not_substitutable(self):
        mo_form = Form(self.env['mrp.production'])
        mo_form.product_id = self.bread
        mo = mo_form.save()
        self.assertFalse(mo.substitution_can_substitute)
        with self.assertRaises(UserError):
            mo.action_open_substitution_wizard()

    def test_change_production_qty_scales_substitute(self):
        mo = self._mo(10)
        self.env['mrp.substitution']._request_substitution(self._flour_move(mo), self.alt1, 10)
        self.env['change.production.qty'].create({'mo_id': mo.id, 'product_qty': 20}).change_prod_qty()
        sub_move = mo.move_raw_ids.filtered(lambda m: m.product_id == self.flour_alt1)
        self.assertEqual(sub_move.product_uom_qty, 21)

    def test_wizard_options(self):
        self._stock(self.flour_alt2, 500)
        mo = self._mo(10)
        wiz = self._wizard(mo, move=self._flour_move(mo)).save()
        self.assertEqual(len(wiz.option_ids), 3)
        soy_option = wiz.option_ids.filtered(lambda o: o.alternate_id == self.alt_soy)
        self.assertIn('Soybeans', soy_option.new_allergens)
        option = wiz.option_ids.filtered(lambda o: o.alternate_id == self.alt2)
        self.assertTrue(option.is_suggested)
        self.assertTrue(option.stock_ok)
        self.assertEqual(wiz.alternate_id, self.alt2)

    def test_report_renders(self):
        mo = self._mo(10)
        sub = self.env['mrp.substitution']._request_substitution(self._flour_move(mo), self.alt1, 4)
        html = self.env['ir.actions.report']._render_qweb_html(
            'incipient_mrp_recipe_substitution.action_report_mrp_substitution', sub.ids)[0]
        self.assertIn(b'In-house Flour', html)
        html = self.env['ir.actions.report']._render_qweb_html('mrp.action_report_production_order', mo.ids)[0]
        self.assertIn(sub.name.encode(), html)

    def test_strict_consumption_accepts_substitute(self):
        """Integration: the BoM consumption check expects the substitute, so a strict BoM still produces."""
        self.bom.consumption = 'strict'
        self._stock(self.flour, 30)
        self._stock(self.flour_alt1, 100)
        self._stock(self.butter, 10)
        mo = self._mo(50)
        self.env['mrp.substitution']._request_substitution(self._flour_move(mo), self.alt1, 20)
        mo.action_assign()
        mo.qty_producing = 50
        mo.move_raw_ids.picked = True
        self.assertFalse(mo._get_consumption_issues())
        self.assertIs(mo.button_mark_done(), True)
        self.assertEqual(mo.state, 'done')
        # a component swapped outside the substitution flow is still reported
        mo2 = self._mo(10)
        self._stock(self.flour, 10)
        mo2.action_assign()
        mo2.qty_producing = 10
        flour_move = self._flour_move(mo2)
        flour_move.quantity = 8
        mo2.move_raw_ids.picked = True
        self.assertTrue(mo2._get_consumption_issues())
