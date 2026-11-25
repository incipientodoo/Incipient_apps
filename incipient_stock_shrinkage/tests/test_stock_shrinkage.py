from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tools import date_utils

from odoo.addons.stock_account.tests.common import TestStockValuationCommon


@tagged('post_install', '-at_install')
class TestStockShrinkage(TestStockValuationCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.write({
            'stock_adjustment_approval': True,
            'stock_adjustment_threshold': 500.0,
            'stock_adjustment_manager_bypass': True,
        })
        cls.stock_manager = cls._create_new_internal_user(
            name='Inventory Manager', login='shrink_manager', groups='stock.group_stock_manager')
        cls.counter = cls.inventory_user  # stock.group_stock_user only

        cls.damage = cls.env.ref('incipient_stock_shrinkage.reason_damage')
        cls.theft = cls.env.ref('incipient_stock_shrinkage.reason_theft')
        cls.found = cls.env.ref('incipient_stock_shrinkage.reason_found_stock')
        cls.count_error = cls.env.ref('incipient_stock_shrinkage.reason_count_error')

        # Damage posts to its own loss location and loss account.
        cls.damage_account = cls.env['account.account'].create({
            'name': 'Inventory Loss - Damage', 'code': '610010', 'account_type': 'expense'})
        cls.damage.with_company(cls.company).action_create_loss_location()
        cls.damage_location = cls.damage.with_company(cls.company).loss_location_id
        cls.damage_location.valuation_account_id = cls.damage_account
        cls.default_loss = cls.env['stock.quant']._adjustment_default_loss_location(cls.company)

        cls.item = cls.env['product.product'].create({
            'name': 'Shrink Item', 'is_storable': True, 'standard_price': 20.0,
            'categ_id': cls.category_standard_auto.id,
        })

    def setUp(self):
        super().setUp()
        self._make_in_move(self.item, 100, unit_cost=20.0)
        self.assertEqual(self.item.qty_available, 100)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _quant(self, user=None, product=None):
        return self.env['stock.quant'].with_user(user or self.counter).with_context(inventory_mode=True).search([
            ('product_id', '=', (product or self.item).id), ('location_id', '=', self.stock_location.id)])

    def _count(self, quantity, reason=None, note=None, user=None, product=None):
        quant = self._quant(user, product)
        vals = {'inventory_quantity': quantity}
        if reason:
            vals['adjustment_reason_id'] = reason.id
        if note:
            vals['adjustment_note'] = note
        quant.write(vals)
        return quant

    def _adjustment_moves(self, product=None):
        return self.env['stock.move'].search([
            ('product_id', '=', (product or self.item).id), ('is_inventory', '=', True), ('state', '=', 'done')])

    def _report(self, **domain):
        return self.env['stock.shrinkage.report'].search(
            [('product_id', '=', self.item.id)] + [(k, '=', v) for k, v in domain.items()])

    # ------------------------------------------------------------------
    # Acceptance criteria
    # ------------------------------------------------------------------

    def test_ac01_reason_required(self):
        quant = self._count(95)
        action = quant.action_apply_inventory()
        self.assertEqual(action['res_model'], 'stock.adjustment.reason.wizard')
        self.assertFalse(self._adjustment_moves())
        self.assertEqual(self.item.qty_available, 100)
        wizard = self.env['stock.adjustment.reason.wizard'].browse(action['res_id'])
        self.assertEqual(wizard.line_ids.difference, -5)
        self.assertEqual(wizard.line_ids.value, -100)
        with self.assertRaises(UserError):
            wizard.with_user(self.counter).action_apply()

    def test_ac02_applied_with_reason_moves_to_reason_location(self):
        quant = self._count(95, self.damage, note='Pallet dropped')
        self.assertFalse(quant.action_apply_inventory())
        self.assertEqual(self.item.qty_available, 95)
        move = self._adjustment_moves()
        self.assertEqual(move.location_dest_id, self.damage_location)
        self.assertEqual(move.product_uom_qty, 5)
        self.assertAlmostEqual(move.value, 100.0)
        self.assertEqual(move.adjustment_reason_id, self.damage)
        self.assertEqual(move.adjustment_note, 'Pallet dropped')
        self.assertEqual(move.adjustment_direction, 'loss')
        self.assertEqual(move.adjustment_counted_by_id, self.counter)
        self.assertEqual(move.adjustment_applied_by_id, self.counter)
        self.assertFalse(move.adjustment_approved_by_id)
        self.assertIn('Damage', move.reference)
        # Dashboard / analysis under Damage.
        row = self._report(reason_id=self.damage.id)
        self.assertEqual(len(row), 1)
        self.assertAlmostEqual(row.loss_value, 100.0)
        self.assertAlmostEqual(row.gain_value, 0.0)
        self.assertEqual(row.loss_location_id, self.damage_location)
        self.assertEqual(row.location_id, self.stock_location)
        # The reason's counts are cleared on the quant after applying.
        self.assertFalse(quant.adjustment_reason_id)
        self.assertFalse(quant.adjustment_note)

    def test_ac03_above_threshold_waits_for_manager(self):
        quant = self._count(60, self.damage)
        action = quant.action_apply_inventory()
        self.assertEqual(action['tag'], 'display_notification')
        self.assertEqual(self.item.qty_available, 100, 'held adjustment must not move stock')
        approval = quant.adjustment_approval_id
        self.assertEqual(approval.state, 'to_approve')
        self.assertAlmostEqual(approval.total_value, 800.0)
        self.assertAlmostEqual(approval.loss_value, 800.0)
        self.assertEqual(approval.requested_by_id, self.counter)
        self.assertTrue(approval.activity_ids.filtered(lambda a: a.user_id == self.stock_manager))
        # Applying again while pending is refused; a non-manager cannot approve (BR-03).
        with self.assertRaises(UserError):
            quant.action_apply_inventory()
        with self.assertRaises(AccessError):
            approval.with_user(self.counter).action_approve()
        approval.with_user(self.stock_manager).action_approve()
        self.assertEqual(approval.state, 'approved')
        self.assertEqual(self.item.qty_available, 60)
        move = approval.move_ids
        self.assertEqual(len(move), 1)
        self.assertEqual(approval.line_ids.move_id, move)
        self.assertEqual(move.location_dest_id, self.damage_location)
        self.assertEqual(move.adjustment_counted_by_id, self.counter)
        self.assertEqual(move.adjustment_applied_by_id, self.counter)
        self.assertEqual(move.adjustment_approved_by_id, self.stock_manager)
        self.assertFalse(quant.adjustment_approval_id)
        self.assertFalse(approval.activity_ids)

    def test_ac04_below_threshold_no_approval(self):
        quant = self._count(95, self.damage)
        quant.action_apply_inventory()
        self.assertFalse(self.env['stock.adjustment.approval'].search([('line_ids.product_id', '=', self.item.id)]))
        self.assertEqual(self.item.qty_available, 95)

    def test_boundary_exactly_at_threshold(self):
        quant = self._count(75, self.damage)  # 25 x 20 = 500
        self.assertFalse(quant.adjustment_needs_approval)
        quant.action_apply_inventory()
        self.assertEqual(self.item.qty_available, 75)
        self.assertFalse(quant.adjustment_approval_id)

    def test_ac05_gain_reported_as_gain(self):
        quant = self._count(105, self.found)
        quant.action_apply_inventory()
        self.assertEqual(self.item.qty_available, 105)
        move = self._adjustment_moves()
        self.assertEqual(move.adjustment_direction, 'gain')
        self.assertEqual(move.location_id, self.default_loss, 'BR-04: no own location -> company default')
        row = self._report(reason_id=self.found.id)
        self.assertAlmostEqual(row.gain_value, 100.0)
        self.assertAlmostEqual(row.loss_value, 0.0)
        self.assertAlmostEqual(row.net_value, 100.0)
        self.assertEqual(row.direction, 'gain')

    def test_ac06_dashboard_shrinkage_rate(self):
        # Opening stock 50,500 (485 units at 100 + the 100 units at 20 of setUp) before the period and 10 units
        # at 100 lost in the period (1,000): closing 49,500, average 50,000, shrinkage 2 %.
        product = self.env['product.product'].create({
            'name': 'Dashboard Item', 'is_storable': True, 'standard_price': 100.0,
            'categ_id': self.category_standard_auto.id,
        })
        today = fields.Date.context_today(self.env['stock.move'])
        month_start = date_utils.start_of(today, 'month')
        before = fields.Datetime.to_datetime(month_start) - timedelta(days=5)
        receipt = self._make_in_move(product, 485, unit_cost=100.0)
        receipt.write({'date': before})
        receipt.move_line_ids.write({'date': before})
        incoming = self.env['stock.move'].search([('product_id', '=', self.item.id), ('is_inventory', '=', False)])
        incoming.write({'date': before})
        incoming.move_line_ids.write({'date': before})

        quant = self._count(475, self.damage, product=product, user=self.stock_manager)
        quant.action_apply_inventory()  # 1,000 > threshold, applied directly by a manager (bypass)
        data = self.env['stock.shrinkage.report'].get_dashboard_data(
            fields.Date.to_string(month_start), fields.Date.to_string(date_utils.end_of(today, 'month')))
        kpi = data['kpi']
        self.assertAlmostEqual(kpi['loss'], 1000.0)
        self.assertAlmostEqual(kpi['opening_value'], 50500.0)
        self.assertAlmostEqual(kpi['closing_value'], 49500.0)
        self.assertAlmostEqual(kpi['average_value'], 50000.0)
        self.assertAlmostEqual(kpi['shrinkage_rate'], 2.0)
        self.assertEqual(data['by_reason'][0]['name'], self.damage.display_name)
        self.assertEqual(data['by_location'][0]['id'], self.stock_location.id)
        self.assertEqual(data['by_product'][0]['id'], product.id)
        self.assertEqual(data['by_user'][0]['id'], self.stock_manager.id)
        # Longer periods average the opening value and every month end.
        prev_start = date_utils.start_of(month_start - timedelta(days=1), 'month')
        data = self.env['stock.shrinkage.report'].get_dashboard_data(
            fields.Date.to_string(prev_start), fields.Date.to_string(date_utils.end_of(today, 'month')))
        self.assertEqual(data['kpi']['value_points'], 3)
        # stock arrived 5 days before this month
        self.assertAlmostEqual(data['kpi']['average_value'], (0.0 + 50500.0 + 49500.0) / 3)

    # ------------------------------------------------------------------
    # Other business rules
    # ------------------------------------------------------------------

    def test_reason_wizard_sets_reasons_and_applies(self):
        quant = self._count(97)
        action = quant.with_context(inventory_name='Cycle count A').action_apply_inventory()
        wizard = self.env['stock.adjustment.reason.wizard'].with_user(self.counter).browse(action['res_id'])
        self.assertEqual(wizard.inventory_name, 'Cycle count A')
        wizard.reason_id = self.count_error
        wizard._onchange_reason_id()
        self.assertEqual(wizard.line_ids.reason_id, self.count_error)
        wizard.action_apply()
        move = self._adjustment_moves()
        self.assertEqual(move.adjustment_reason_id, self.count_error)
        self.assertEqual(move.reference, 'Cycle count A - Count Error')
        self.assertEqual(self.item.qty_available, 97)

    def test_note_required_reason(self):
        quant = self._count(98, self.theft)
        action = quant.action_apply_inventory()
        self.assertEqual(action['res_model'], 'stock.adjustment.reason.wizard')
        quant.adjustment_note = 'Seal broken on carton'
        quant.action_apply_inventory()
        self.assertEqual(self.item.qty_available, 98)

    def test_reason_direction(self):
        quant = self._count(95, self.found)
        with self.assertRaises(UserError):
            quant.action_apply_inventory()
        quant.adjustment_reason_id = self.count_error
        quant.action_apply_inventory()
        self.assertEqual(self.item.qty_available, 95)

    def test_loss_account_per_reason(self):
        """Test scenario 4: real-time valuation posts the loss to the reason's account."""
        quant = self._count(95, self.damage)
        quant.action_apply_inventory()
        move = self._adjustment_moves()
        lines = move.account_move_id.line_ids
        self.assertTrue(lines, 'real-time valuation must create a journal entry')
        damage_line = lines.filtered(lambda line: line.account_id == self.damage_account)
        self.assertAlmostEqual(damage_line.debit, 100.0)

    def test_count_change_cancels_pending_approval(self):
        quant = self._count(60, self.damage)
        quant.action_apply_inventory()
        approval = quant.adjustment_approval_id
        quant.inventory_quantity = 65
        self.assertEqual(approval.state, 'cancelled')
        self.assertFalse(quant.adjustment_approval_id)
        self.assertEqual(quant.adjustment_counted_by_id, self.counter)

    def test_reject_keeps_count_for_correction(self):
        quant = self._count(60, self.damage)
        quant.action_apply_inventory()
        approval = quant.adjustment_approval_id
        with self.assertRaises(UserError):
            approval.with_user(self.stock_manager)._reject('')
        approval.with_user(self.stock_manager)._reject('Recount aisle B')
        self.assertEqual(approval.state, 'rejected')
        self.assertEqual(approval.decision_note, 'Recount aisle B')
        self.assertFalse(quant.adjustment_approval_id)
        self.assertTrue(quant.inventory_quantity_set)
        self.assertEqual(quant.inventory_quantity, 60)
        self.assertEqual(self.item.qty_available, 100)
        quant.action_apply_inventory()
        self.assertNotEqual(quant.adjustment_approval_id, approval)
        self.assertEqual(quant.adjustment_approval_id.state, 'to_approve')

    def test_stock_moved_since_count_blocks_approval(self):
        quant = self._count(60, self.damage)
        quant.action_apply_inventory()
        approval = quant.adjustment_approval_id
        self._make_in_move(self.item, 10, unit_cost=20.0)
        with self.assertRaises(UserError):
            approval.with_user(self.stock_manager).action_approve()
        self.assertEqual(approval.state, 'to_approve')

    def test_manager_bypass_setting(self):
        quant = self._count(60, self.damage, user=self.stock_manager)
        quant.action_apply_inventory()
        move = self._adjustment_moves()
        self.assertEqual(self.item.qty_available, 60)
        self.assertEqual(move.adjustment_approved_by_id, self.stock_manager)

        self.company.stock_adjustment_manager_bypass = False
        quant = self._count(20, self.damage, user=self.stock_manager)
        quant.action_apply_inventory()
        self.assertEqual(self.item.qty_available, 60)
        self.assertEqual(quant.adjustment_approval_id.state, 'to_approve')

    def test_approval_disabled(self):
        self.company.stock_adjustment_approval = False
        quant = self._count(10, self.damage)
        quant.action_apply_inventory()
        self.assertEqual(self.item.qty_available, 10)

    def test_inline_quantity_edit_requires_reason(self):
        quant = self._quant(user=self.stock_manager)
        with self.assertRaises(UserError):
            quant.inventory_quantity_auto_apply = 90
        self.assertEqual(self.item.qty_available, 100)

    def test_product_form_quantity_edit_requires_reason(self):
        with self.assertRaises(UserError):
            self.item.qty_available = 90
        # Saving the form with an unchanged quantity is fine.
        self.item.qty_available = 100
        self.assertEqual(self.item.qty_available, 100)

    def test_reason_loss_location_must_be_inventory(self):
        with self.assertRaises(UserError):
            self.count_error.with_company(self.company).loss_location_id = self.stock_location

    # ------------------------------------------------------------------
    # Audit trail, rights and other apply paths
    # ------------------------------------------------------------------

    def _other_user(self):
        return self._create_new_internal_user(
            name='Second Counter', login='shrink_second', groups='stock.group_stock_user')

    def test_fr06_counter_applier_and_approver_are_recorded(self):
        applier = self._other_user()
        quant = self._count(60, self.damage)  # counted by self.counter
        quant.with_user(applier).action_apply_inventory()
        approval = quant.adjustment_approval_id
        self.assertEqual(approval.requested_by_id, applier)
        self.assertEqual(approval.line_ids.counted_by_id, self.counter)
        approval.with_user(self.stock_manager).action_approve()
        move = approval.move_ids
        self.assertEqual(move.adjustment_counted_by_id, self.counter)
        self.assertEqual(move.adjustment_applied_by_id, applier)
        self.assertEqual(move.adjustment_approved_by_id, self.stock_manager)
        row = self._report(move_id=move.id)
        self.assertEqual((row.counted_by_id, row.applied_by_id, row.approved_by_id),
                         (self.counter, applier, self.stock_manager))

    def test_counter_cannot_be_spoofed(self):
        quant = self._count(95, self.damage)
        quant.write({'adjustment_counted_by_id': self.stock_manager.id})
        self.assertEqual(quant.adjustment_counted_by_id, self.counter)
        quant.write({'inventory_quantity': 96, 'adjustment_counted_by_id': self.stock_manager.id})
        self.assertEqual(quant.adjustment_counted_by_id, self.counter)

    def test_mixed_apply_holds_only_large_lines(self):
        other = self.env['product.product'].create({
            'name': 'Shrink Other', 'is_storable': True, 'standard_price': 20.0,
            'categ_id': self.category_standard_auto.id})
        self._make_in_move(other, 100, unit_cost=20.0)
        small = self._count(95, self.damage)
        large = self._count(60, self.damage, product=other)
        res = (small | large).action_apply_inventory()
        self.assertEqual(res['tag'], 'display_notification')
        self.assertEqual(self.item.qty_available, 95, 'the $100 line is applied immediately')
        self.assertEqual(other.qty_available, 100, 'the $800 line is held')
        self.assertEqual(large.adjustment_approval_id.line_ids.product_id, other)
        self.assertFalse(small.adjustment_approval_id)

    def test_gain_above_threshold_needs_approval(self):
        quant = self._count(130, self.found)  # +30 x 20 = 600, absolute value counts (BR-02)
        quant.action_apply_inventory()
        self.assertEqual(quant.adjustment_approval_id.state, 'to_approve')
        self.assertAlmostEqual(quant.adjustment_approval_id.gain_value, 600.0)
        self.assertEqual(self.item.qty_available, 100)

    def test_apply_all_wizard_keeps_reference(self):
        quant = self._count(95, self.damage)
        wizard = self.env['stock.inventory.adjustment.name'].with_user(self.counter).create({
            'quant_ids': [fields.Command.set(quant.ids)], 'inventory_adjustment_name': 'Annual Count'})
        wizard.action_apply()
        self.assertEqual(self._adjustment_moves().reference, 'Annual Count - Damage')

        quant = self._count(50, self.damage)
        wizard = self.env['stock.inventory.adjustment.name'].with_user(self.counter).create({
            'quant_ids': [fields.Command.set(quant.ids)], 'inventory_adjustment_name': 'Annual Count'})
        wizard.action_apply()
        approval = quant.adjustment_approval_id
        self.assertEqual(approval.inventory_name, 'Annual Count')
        approval.with_user(self.stock_manager).action_approve()
        self.assertEqual(approval.move_ids.reference, 'Annual Count - Damage')

    def test_conflict_dialog_goes_through_control(self):
        quant = self._count(95, self.damage)
        self.assertEqual(quant.inventory_diff_quantity, -5)  # stored when the count is saved, as in the UI
        delivery = self.env['stock.move'].create({
            'product_id': self.item.id, 'product_uom_qty': 3, 'product_uom': self.item.uom_id.id,
            'location_id': self.stock_location.id, 'location_dest_id': self.customer_location.id})
        delivery._action_confirm()
        delivery._action_assign()
        delivery.move_line_ids.quantity = 3
        delivery.picked = True
        delivery._action_done()  # stock moved after the count: 97 on hand, counted 95
        res = quant.action_apply_inventory()
        self.assertEqual(res['res_model'], 'stock.inventory.conflict')
        conflict = self.env['stock.inventory.conflict'].with_user(self.stock_manager)  # Odoo: managers only
        conflict = conflict.with_context(**res['context']).create({})
        self.env.invalidate_all()  # the dialog button is a new request in the UI, with a fresh cache
        conflict.action_keep_counted_quantity()
        self.assertEqual(self.item.qty_available, 95)
        moves = self._adjustment_moves()
        self.assertEqual(moves.adjustment_reason_id, self.damage)
        self.assertEqual(moves.product_uom_qty, 2)
        self.assertEqual(moves.adjustment_counted_by_id, self.counter)

    def test_cancel_and_reject_rights(self):
        quant = self._count(60, self.damage)
        quant.action_apply_inventory()
        approval = quant.adjustment_approval_id
        with self.assertRaises(AccessError):
            approval.with_user(self._other_user()).action_cancel()
        with self.assertRaises(AccessError):
            approval.with_user(self.counter).action_open_reject_wizard()
        with self.assertRaises(AccessError):
            approval.with_user(self.counter)._reject('no')
        approval.with_user(self.counter).action_cancel()
        self.assertEqual(approval.state, 'cancelled')
        self.assertFalse(quant.adjustment_approval_id)
        with self.assertRaises(UserError):
            approval.with_user(self.stock_manager).action_approve()

    def test_reject_wizard(self):
        quant = self._count(60, self.damage)
        quant.action_apply_inventory()
        approval = quant.adjustment_approval_id
        action = approval.with_user(self.stock_manager).action_open_reject_wizard()
        wizard = self.env[action['res_model']].with_user(self.stock_manager).with_context(**action['context']).create({
            'comment': 'Recount'})
        wizard.action_reject()
        self.assertEqual(approval.state, 'rejected')
        self.assertEqual(approval.approved_by_id, self.stock_manager)

    def test_analysis_is_for_managers(self):
        self._count(95, self.damage).action_apply_inventory()
        with self.assertRaises(AccessError):
            self.env['stock.shrinkage.report'].with_user(self.counter).search([])
        with self.assertRaises(AccessError):
            self.env['stock.shrinkage.report'].with_user(self.counter).get_dashboard_data()
        self.assertTrue(self.env['stock.shrinkage.report'].with_user(self.stock_manager).search([]))

    def test_lot_tracked_approval_links_each_move(self):
        product = self.env['product.product'].create({
            'name': 'Shrink Lot Item', 'is_storable': True, 'tracking': 'lot', 'standard_price': 20.0,
            'categ_id': self.category_standard_auto.id})
        lots = self.env['stock.lot'].create([{'name': name, 'product_id': product.id} for name in ('L1', 'L2')])
        for lot in lots:
            self.env['stock.quant']._update_available_quantity(product, self.stock_location, 30, lot_id=lot)
        quants = self.env['stock.quant'].with_user(self.counter).with_context(inventory_mode=True).search([
            ('product_id', '=', product.id), ('lot_id', 'in', lots.ids)])
        self.assertEqual(len(quants), 2)
        quants.write({'inventory_quantity': 0, 'adjustment_reason_id': self.damage.id})
        quants.action_apply_inventory()
        approval = quants.adjustment_approval_id
        self.assertEqual(len(approval), 1)
        self.assertEqual(approval.line_count, 2)
        approval.with_user(self.stock_manager).action_approve()
        for line in approval.line_ids:
            self.assertEqual(line.move_id.move_line_ids.lot_id, line.lot_id)
        self.assertEqual(len(approval.line_ids.move_id), 2)

    def test_dashboard_counts_archived_products(self):
        report = self.env['stock.shrinkage.report']
        before = report.get_dashboard_data()['kpi']['closing_value']
        self.assertAlmostEqual(before, 2000.0)
        self.item.action_archive()
        self.assertAlmostEqual(report.get_dashboard_data()['kpi']['closing_value'], before)

