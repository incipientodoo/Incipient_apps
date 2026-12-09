from datetime import date, datetime

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, freeze_time, tagged
from odoo.tests.common import new_test_user

from odoo.addons.stock_landed_costs.tests.common import TestStockLandedCostsCommon


@tagged('post_install', '-at_install')
class TestProductCostHistory(TestStockLandedCostsCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.cost_history_threshold = 10.0
        cls.History = cls.env['product.cost.history']
        cls.stock_location = cls.warehouse.lot_stock_id
        cls.product = cls.Product.create({
            'name': 'Steel Rod', 'is_storable': True, 'categ_id': cls.categ_real_time.id, 'standard_price': 10.0})
        cls.cost_manager = new_test_user(
            cls.env, 'cost_manager', groups='stock.group_stock_user,product.group_product_manager,'
                   'incipient_product_cost_history.group_product_cost_manager')
        cls.stock_user = new_test_user(
            cls.env, 'cost_stock_user', groups='stock.group_stock_user,product.group_product_manager')

    # ------------------------------------------------------------------ helpers
    def _receive(self, product, qty, price, user=None):
        """Buy ``qty`` at ``price`` and validate the receipt (as ``user``)."""
        order = self.env['purchase.order'].create({
            'partner_id': self.supplier_id,
            'order_line': [Command.create({'product_id': product.id, 'product_qty': qty, 'price_unit': price})],
        })
        order.button_confirm()
        picking = order.picking_ids
        if user:
            picking = picking.with_user(user)
        picking.move_ids.quantity = qty
        picking.move_ids.picked = True
        picking.button_validate()
        self.assertEqual(picking.state, 'done')
        return picking.with_env(self.env)

    def _lines(self, product=None):
        return self.History.search([('product_id', '=', (product or self.product).id)], order='date asc, id asc')

    # ------------------------------------------------------------------ AC-01 / boundary
    def test_ac01_receipt_changes_average_cost(self):
        self._receive(self.product, 100, 10.0)
        self.assertEqual(self.product.standard_price, 10.0)
        before = self._lines()
        receipt = self._receive(self.product, 100, 12.0)
        self.assertAlmostEqual(self.product.standard_price, 11.0)
        line = self._lines() - before
        self.assertEqual(len(line), 1)
        self.assertRecordValues(line, [{
            'old_cost': 10.0, 'new_cost': 11.0, 'change_amount': 1.0, 'change_percent': 10.0,
            'cause': 'receipt', 'source_name': receipt.name, 'company_id': self.company.id,
            'uom_id': self.product.uom_id.id, 'is_flagged': False,
        }])
        self.assertEqual(line.source_ref, receipt)
        action = line.action_open_source()
        self.assertEqual((action['res_model'], action['res_id']), ('stock.picking', receipt.id))

    def test_receipt_same_price_creates_no_line(self):
        self._receive(self.product, 100, 10.0)
        before = self._lines()
        self._receive(self.product, 50, 10.0)
        self.assertEqual(self._lines(), before, 'BR-01: no line when the cost does not change')

    def test_initial_cost_recorded(self):
        line = self._lines()
        self.assertRecordValues(line, [{'old_cost': 0.0, 'new_cost': 10.0, 'cause': 'other', 'note': 'Initial cost'}])

    # ------------------------------------------------------------------ AC-02 / rights
    def test_ac02_manual_change_requires_reason(self):
        self.company.cost_history_reason_required = True
        product = self.Product.create({'name': 'Gasket', 'standard_price': 20.0, 'categ_id': self.categ_real_time.id})
        product_as_manager = product.with_user(self.cost_manager)
        with self.assertRaises(UserError):
            product_as_manager.write({'standard_price': 22.0})
        self.assertEqual(product.standard_price, 20.0)
        product_as_manager.write({'standard_price': 22.0, 'cost_change_reason': 'Supplier price list 2027'})
        line = self._lines(product)[-1]
        self.assertRecordValues(line, [{
            'old_cost': 20.0, 'new_cost': 22.0, 'cause': 'manual', 'reason': 'Supplier price list 2027',
            'user_id': self.cost_manager.id,
        }])
        self.assertTrue(line.date)

    def test_manual_change_through_template_form(self):
        self.company.cost_history_reason_required = True
        template = self.product.product_tmpl_id.with_user(self.cost_manager)
        with Form(template) as form:
            form.standard_price = 13.0
            form.cost_change_reason = 'Quarterly cost review'
        line = self._lines()[-1]
        self.assertRecordValues(line, [{'old_cost': 10.0, 'new_cost': 13.0, 'cause': 'manual',
                                        'reason': 'Quarterly cost review', 'is_flagged': True}])
        self.assertFalse(template.cost_change_reason, 'the reason field is emptied after saving')
        self.assertEqual(template.cost_history_count, 2)

    def test_reason_not_needed_when_disabled_or_unchanged(self):
        self.product.with_user(self.cost_manager).write({'standard_price': 10.5})
        self.assertEqual(self._lines()[-1].cause, 'manual')
        self.company.cost_history_reason_required = True
        count = len(self._lines())
        self.product.with_user(self.cost_manager).write({'standard_price': 10.5})  # same value: no check, no line
        self.assertEqual(len(self._lines()), count)

    def test_user_without_rights_cannot_change_cost(self):
        with self.assertRaises(AccessError):
            self.product.with_user(self.stock_user).write({'standard_price': 15.0})
        self.assertEqual(self.product.standard_price, 10.0)
        self.assertFalse(self.product.with_user(self.stock_user).can_edit_cost)
        self.assertTrue(self.product.with_user(self.cost_manager).can_edit_cost)
        # automatic changes keep working for users outside the group
        self._receive(self.product, 10, 10.0)
        self._receive(self.product, 10, 20.0, user=self.stock_user)
        self.assertAlmostEqual(self.product.standard_price, 15.0)
        self.assertEqual(self._lines()[-1].cause, 'receipt')
        self.assertEqual(self._lines()[-1].user_id, self.stock_user)

    def test_inventory_admin_is_cost_manager(self):
        admin = new_test_user(self.env, 'inv_admin', groups='stock.group_stock_manager')
        self.assertTrue(admin.has_group('incipient_product_cost_history.group_product_cost_manager'))

    # ------------------------------------------------------------------ AC-03 / scenario 4
    def test_ac03_landed_cost(self):
        receipt = self._receive(self.product, 100, 10.0)
        landed_cost = self.LandedCost.create({
            'picking_ids': [Command.set(receipt.ids)],
            'account_journal_id': self.expenses_journal.id,
            'cost_lines': [Command.create({
                'name': 'Freight', 'split_method': 'by_quantity', 'price_unit': 100.0,
                'product_id': self.brokerage_quantity.id})],
        })
        landed_cost.compute_landed_cost()
        landed_cost.button_validate()
        self.assertAlmostEqual(self.product.standard_price, 11.0)
        line = self._lines()[-1]
        self.assertRecordValues(line, [{'old_cost': 10.0, 'new_cost': 11.0, 'cause': 'landed_cost',
                                        'source_name': landed_cost.name}])
        self.assertEqual(line.source_ref, landed_cost)
        self.assertTrue(line.source_accessible)
        # landed costs are restricted to inventory administrators: no drill-down link for a stock user
        line_as_user = line.with_user(self.stock_user)
        self.assertFalse(line_as_user.source_accessible)
        with self.assertRaises(UserError):
            line_as_user.action_open_source()

    def test_scenario4_landed_cost_and_manual_same_day(self):
        receipt = self._receive(self.product, 100, 10.0)
        landed_cost = self.LandedCost.create({
            'picking_ids': [Command.set(receipt.ids)],
            'account_journal_id': self.expenses_journal.id,
            'cost_lines': [Command.create({
                'name': 'Freight', 'split_method': 'by_quantity', 'price_unit': 100.0,
                'product_id': self.brokerage_quantity.id})],
        })
        landed_cost.button_validate()
        self.product.with_user(self.cost_manager).write({'standard_price': 11.5})
        lines = self._lines()[-2:]
        self.assertRecordValues(lines, [
            {'cause': 'landed_cost', 'old_cost': 10.0, 'new_cost': 11.0},
            {'cause': 'manual', 'old_cost': 11.0, 'new_cost': 11.5},
        ])
        self.assertLess(lines[0].id, lines[1].id)

    # ------------------------------------------------------------------ AC-04
    def test_ac04_cost_at_date(self):
        product = self.Product.create({'name': 'Copper Wire', 'categ_id': self.categ_real_time.id})
        with freeze_time('2027-01-10 09:00:00'):
            product.write({'standard_price': 10.0})
        with freeze_time('2027-02-01 09:00:00'):
            product.write({'standard_price': 11.0})
        with freeze_time('2027-03-01 09:00:00'):
            product.write({'standard_price': 12.0})
        self.assertEqual(product.get_cost_at_date(datetime(2027, 2, 15, 12)), 11.0)
        self.assertEqual(product.get_cost_at_date(datetime(2027, 3, 15)), 12.0)
        self.assertEqual(product.get_cost_at_date(datetime(2027, 1, 20)), 10.0)
        self.assertEqual(product.get_cost_at_date(datetime(2026, 12, 20)), 0.0, 'before the first change: its old cost')
        wizard = self.env['product.cost.at.date'].create({'product_id': product.id, 'date': date(2027, 2, 15)})
        self.assertEqual(wizard.cost, 11.0)
        self.assertEqual(wizard.history_id.new_cost, 11.0)
        self.assertEqual(wizard.current_cost, 12.0)
        self.assertEqual(len(wizard.history_ids), 2)
        # the change of 1 March counts on 1 March itself
        wizard.date = date(2027, 3, 1)
        self.assertEqual(wizard.cost, 12.0)
        # products without any history: current cost
        other = self.Product.create({'name': 'No history'})
        self.assertEqual(other.get_cost_at_date(datetime(2027, 1, 1)), 0.0)

    # ------------------------------------------------------------------ AC-05
    def test_ac05_threshold_flag(self):
        product = self.Product.create({'name': 'Bolt', 'standard_price': 10.0, 'categ_id': self.categ_real_time.id})
        product.write({'standard_price': 12.0})
        self.assertRecordValues(self._lines(product)[-1], [{
            'change_percent': 20.0, 'is_flagged': True, 'flag_threshold': 10.0}])
        product.write({'standard_price': 12.5})
        self.assertFalse(self._lines(product)[-1].is_flagged)
        product.write({'standard_price': 10.0})  # -20%
        self.assertTrue(self._lines(product)[-1].is_flagged)
        self.company.cost_history_threshold = 0.0
        product.write({'standard_price': 20.0})
        self.assertFalse(self._lines(product)[-1].is_flagged, 'threshold 0 disables flagging')

    # ------------------------------------------------------------------ AC-06
    def test_ac06_report_group_by_cause(self):
        with freeze_time('2027-03-10'):
            products = self.Product.create([
                {'name': 'P%s' % i, 'is_storable': True, 'categ_id': self.categ_real_time.id, 'standard_price': 5.0}
                for i in range(5)])
            for i, product in enumerate(products):
                for step in range(1, 6):
                    product.write({'standard_price': 5.0 + step + i})
            self._receive(products[0], 10, 50.0)
        domain = [('product_id', 'in', products.ids), ('date', '>=', '2027-03-01'), ('date', '<', '2027-04-01')]
        lines = self.History.search(domain)
        groups = self.History.formatted_read_group(domain, ['cause'], ['__count', 'change_amount:sum'])
        self.assertEqual(sum(g['__count'] for g in groups), len(lines))
        for group in groups:
            cause_lines = lines.filtered(lambda l: l.cause == group['cause'])
            self.assertEqual(group['__count'], len(cause_lines))
            self.assertAlmostEqual(group['change_amount:sum'], sum(cause_lines.mapped('change_amount')))
        self.assertEqual({g['cause'] for g in groups}, {'other', 'manual', 'receipt'})

    # ------------------------------------------------------------------ BR-03
    def test_lines_are_read_only(self):
        line = self._lines()
        with self.assertRaises(UserError):
            line.write({'new_cost': 99.0})
        with self.assertRaises(UserError):
            line.unlink()
        with self.assertRaises(AccessError):
            line.with_user(self.cost_manager).check_access('write')
        with self.assertRaises(AccessError):
            self.History.with_user(self.cost_manager).create({
                'product_id': self.product.id, 'company_id': self.company.id, 'cause': 'manual'})

    # ------------------------------------------------------------------ other causes
    def test_bom_cost_computation(self):
        component = self.Product.create({'name': 'Component', 'standard_price': 4.0, 'categ_id': self.categ_real_time.id})
        finished = self.Product.create({'name': 'Assembly', 'standard_price': 1.0, 'categ_id': self.categ_real_time.id})
        bom = self.env['mrp.bom'].create({
            'product_tmpl_id': finished.product_tmpl_id.id, 'product_qty': 1.0,
            'bom_line_ids': [Command.create({'product_id': component.id, 'product_qty': 3.0})],
        })
        finished.button_bom_cost()
        self.assertEqual(finished.standard_price, 12.0)
        line = self._lines(finished)[-1]
        self.assertRecordValues(line, [{'old_cost': 1.0, 'new_cost': 12.0, 'cause': 'bom'}])
        self.assertEqual(line.source_ref, bom)

    def test_revaluation(self):
        receipt = self._receive(self.product, 10, 10.0)
        self.env['product.value'].create({
            'move_id': receipt.move_ids.id, 'value': 150.0, 'description': 'Supplier credit note correction'})
        self.assertAlmostEqual(self.product.standard_price, 15.0)
        line = self._lines()[-1]
        self.assertRecordValues(line, [{'old_cost': 10.0, 'new_cost': 15.0, 'cause': 'revaluation',
                                        'reason': 'Supplier credit note correction'}])
        self.assertEqual(line.source_ref._name, 'product.value')

    def test_import(self):
        self.company.cost_history_reason_required = True
        self.product.with_user(self.cost_manager).with_context(import_file=True).write({'standard_price': 14.0})
        self.assertEqual(self._lines()[-1].cause, 'import')
        with self.assertRaises(AccessError):
            self.product.with_user(self.stock_user).with_context(import_file=True).write({'standard_price': 16.0})

    def test_costing_method_change(self):
        categ = self.categ_real_time.copy({'property_cost_method': 'standard'})
        product = self.Product.create({'name': 'Valve', 'is_storable': True, 'categ_id': categ.id, 'standard_price': 8.0})
        self._receive(product, 10, 12.0)
        self.assertEqual(product.standard_price, 8.0)
        categ.property_cost_method = 'average'
        self.assertAlmostEqual(product.standard_price, 12.0)
        line = self._lines(product)[-1]
        self.assertRecordValues(line, [{'cause': 'other', 'old_cost': 8.0, 'new_cost': 12.0}])
        self.assertIn('Costing method changed', line.note)

    def test_manufacturing_output_is_receipt(self):
        component = self.Product.create({
            'name': 'Comp', 'is_storable': True, 'standard_price': 5.0, 'categ_id': self.categ_real_time.id})
        finished = self.Product.create({
            'name': 'Kit Box', 'is_storable': True, 'standard_price': 1.0, 'categ_id': self.categ_real_time.id})
        self.env['mrp.bom'].create({
            'product_tmpl_id': finished.product_tmpl_id.id, 'product_qty': 1.0,
            'bom_line_ids': [Command.create({'product_id': component.id, 'product_qty': 2.0})]})
        self.env['stock.quant']._update_available_quantity(component, self.stock_location, 10)
        production_form = Form(self.env['mrp.production'])
        production_form.product_id = finished
        production_form.product_qty = 2
        production = production_form.save()
        production.action_confirm()
        production.qty_producing = 2
        production.move_raw_ids.picked = True
        production.button_mark_done()
        self.assertEqual(production.state, 'done')
        line = self._lines(finished)[-1]
        self.assertRecordValues(line, [{'cause': 'receipt', 'new_cost': 10.0, 'note': 'Manufacturing output'}])
        self.assertEqual(line.source_ref, production)

    # ------------------------------------------------------------------ FR-09 multi-company
    def test_multi_company(self):
        company_b = self.env['res.company'].create({'name': 'Second Company', 'cost_history_threshold': 50.0})
        self.env.user.company_ids |= company_b
        self.product.with_company(company_b).write({'standard_price': 30.0})
        line_b = self.History.search([('product_id', '=', self.product.id), ('company_id', '=', company_b.id)])
        self.assertRecordValues(line_b, [{'old_cost': 0.0, 'new_cost': 30.0, 'flag_threshold': 50.0}])
        self.assertEqual(self.product.standard_price, 10.0)
        self.assertNotIn(line_b, self.product.cost_history_ids)
        self.assertIn(line_b, self.product.with_company(company_b).cost_history_ids)
        self.assertEqual(self.product.with_company(company_b).get_cost_at_date(fields.Datetime.now()), 30.0)
        user_a = new_test_user(self.env, 'user_a_only', groups='stock.group_stock_user', company_id=self.company.id)
        self.assertFalse(self.History.with_user(user_a).search([('id', '=', line_b.id)]))

    def test_chart_data(self):
        self.product.write({'standard_price': 11.0})
        data = self.product.product_tmpl_id.get_cost_history_chart_data()
        self.assertEqual([d['new_cost'] for d in data], [10.0, 11.0])

    def test_vendor_bill_price_correction(self):
        receipt = self._receive(self.product, 10, 10.0)
        order = receipt.purchase_id
        order.action_create_invoice()
        bill = order.invoice_ids
        bill.invoice_date = fields.Date.today()
        bill.invoice_line_ids.price_unit = 12.0
        bill.action_post()
        self.assertAlmostEqual(self.product.standard_price, 12.0)
        line = self._lines()[-1]
        self.assertRecordValues(line, [{'cause': 'receipt', 'old_cost': 10.0, 'new_cost': 12.0,
                                        'note': 'Vendor bill price'}])
        self.assertEqual(line.source_ref, bill)

    def test_purchase_price_update_after_receipt(self):
        receipt = self._receive(self.product, 10, 10.0)
        receipt.purchase_id.order_line.price_unit = 14.0
        self.assertAlmostEqual(self.product.standard_price, 14.0)
        line = self._lines()[-1]
        self.assertRecordValues(line, [{'cause': 'receipt', 'new_cost': 14.0, 'note': 'Purchase price updated'}])
        self.assertEqual(line.source_ref, receipt.purchase_id)
