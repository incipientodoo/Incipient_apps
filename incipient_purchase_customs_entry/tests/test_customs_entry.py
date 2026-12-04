import base64
import io

from psycopg2 import IntegrityError

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged
from odoo.tests.common import new_test_user
from odoo.tools import mute_logger

from odoo.addons.stock_landed_costs.tests.common import TestStockLandedCostsCommon


@tagged('post_install', '-at_install')
class TestCustomsEntry(TestStockLandedCostsCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.usd = cls.env.company.currency_id
        cls.vendor = cls.env['res.partner'].create({'name': 'Shenzhen Electronics Co.'})
        cls.broker = cls.env['res.partner'].create({'name': 'Pacific Customs Brokers'})
        cls.china = cls.env.ref('base.cn')
        cls.vietnam = cls.env.ref('base.vn')
        cls.layer_base = cls.env.ref('incipient_purchase_customs_entry.duty_layer_base')
        cls.layer_301 = cls.env.ref('incipient_purchase_customs_entry.duty_layer_s301')
        cls.layer_232 = cls.env.ref('incipient_purchase_customs_entry.duty_layer_s232')
        cls.layer_ieepa = cls.env.ref('incipient_purchase_customs_entry.duty_layer_ieepa')
        cls.layer_ieepa.refund_eligible = True
        cls.fee_mpf = cls.env.ref('incipient_purchase_customs_entry.fee_type_mpf')
        cls.fee_hmf = cls.env.ref('incipient_purchase_customs_entry.fee_type_hmf')
        duty_products = (cls.layer_base | cls.layer_301 | cls.layer_232 | cls.layer_ieepa).product_id | \
            (cls.fee_mpf | cls.fee_hmf).product_id
        duty_products.write({'categ_id': cls.categ_all.id})
        cls.port = cls.env['incipient.customs.port'].create({'code': '2704', 'name': 'Los Angeles, CA'})
        cls.product_a = cls.Product.create({
            'name': 'Wireless Router', 'default_code': 'RT-100', 'is_storable': True,
            'categ_id': cls.categ_real_time.id, 'hts_code': '8517.62.0090', 'customs_origin_country_id': cls.china.id,
            'list_price': 120.0})
        cls.product_b = cls.Product.create({
            'name': 'Steel Bracket', 'default_code': 'BR-200', 'is_storable': True,
            'categ_id': cls.categ_real_time.id, 'hts_code': '7326.90.8688', 'customs_origin_country_id': cls.china.id,
            'list_price': 15.0})
        cls.product_lot = cls.Product.create({
            'name': 'Lithium Battery Pack', 'default_code': 'BAT-300', 'is_storable': True, 'tracking': 'lot',
            'categ_id': cls.categ_real_time.id, 'hts_code': '8507.60.0020', 'customs_origin_country_id': cls.china.id,
            'list_price': 60.0})
        cls.buyer = new_test_user(cls.env, 'customs_buyer', groups='purchase.group_purchase_user,stock.group_stock_user')
        cls.warehouse_user = new_test_user(cls.env, 'customs_stock', groups='stock.group_stock_user')

    # ------------------------------------------------------------------ helpers
    def _receive(self, lines, lots=None):
        """Purchase and receive ``lines`` [(product, qty, price)]; ``lots`` {product: [(lot name, qty)]}."""
        order = self.env['purchase.order'].create({
            'partner_id': self.vendor.id,
            'order_line': [Command.create({'product_id': product.id, 'product_qty': qty, 'price_unit': price})
                           for product, qty, price in lines],
        })
        order.button_confirm()
        picking = order.picking_ids
        for move in picking.move_ids:
            if lots and move.product_id in lots:
                move.move_line_ids.unlink()
                for lot_name, qty in lots[move.product_id]:
                    self.env['stock.move.line'].create({
                        'move_id': move.id, 'picking_id': picking.id, 'product_id': move.product_id.id,
                        'lot_name': lot_name, 'quantity': qty, 'location_id': move.location_id.id,
                        'location_dest_id': move.location_dest_id.id,
                    })
            else:
                move.quantity = move.product_uom_qty
            move.picked = True
        picking.button_validate()
        self.assertEqual(picking.state, 'done')
        return order, picking

    def _entry(self, picking, number='ABC-1234567-8', date=None, **vals):
        return self.env['incipient.customs.entry'].create(dict({
            'name': number,
            'entry_date': date or fields.Date.today(),
            'port_id': self.port.id,
            'broker_id': self.broker.id,
            'picking_ids': [Command.set(picking.ids)],
        }, **vals))

    def _line(self, entry, product, qty, value, duties, lot=None, **vals):
        return self.env['incipient.customs.entry.line'].create(dict({
            'entry_id': entry.id,
            'product_id': product.id,
            'lot_id': lot.id if lot else False,
            'quantity': qty,
            'entered_value': value,
            'duty_ids': [Command.create({'layer_id': layer.id, 'amount': amount}) for layer, amount in duties],
        }, **vals))

    def _bill(self, amount):
        bill = self.env['account.move'].create({
            'move_type': 'in_invoice', 'partner_id': self.broker.id, 'invoice_date': fields.Date.today(),
            'invoice_line_ids': [Command.create({
                'product_id': self.layer_base.product_id.id, 'quantity': 1, 'price_unit': amount, 'tax_ids': False})],
        })
        return bill

    def _two_product_entry(self, **entry_vals):
        __, picking = self._receive([(self.product_a, 100, 40.0), (self.product_b, 500, 6.0)])
        entry = self._entry(picking, **entry_vals)
        line_a = self._line(entry, self.product_a, 100, 4000.0, [
            (self.layer_base, 500.0), (self.layer_301, 1250.0), (self.layer_ieepa, 1000.0)])
        line_b = self._line(entry, self.product_b, 500, 3000.0, [
            (self.layer_base, 350.0), (self.layer_232, 1500.0), (self.layer_ieepa, 400.0)])
        return picking, entry, line_a, line_b

    # ------------------------------------------------------------------ acceptance criteria
    def test_ac01_entry_recorded_and_linked(self):
        order, picking, = self._receive([(self.product_a, 10, 40.0), (self.product_b, 20, 6.0)])
        entry = self._entry(picking.with_user(self.buyer), number='AC1-0000001-1')
        entry = entry.with_user(self.buyer)
        entry.action_load_from_receipts()
        self.assertEqual(len(entry.line_ids), 2)
        line_a = entry.line_ids.filtered(lambda l: l.product_id == self.product_a)
        self.assertEqual(line_a.hts_code, '8517.62.0090')
        self.assertEqual(line_a.country_id, self.china)
        self.assertEqual(line_a.quantity, 10)
        self.assertAlmostEqual(line_a.entered_value, 400.0)
        self.assertEqual(line_a.move_id.picking_id, picking)
        self.assertEqual(entry.purchase_ids, order)
        self.assertEqual(picking.customs_entry_ids, entry)
        self.assertEqual(picking.customs_entry_count, 1)
        self.assertEqual(order.customs_entry_count, 1)
        self.assertEqual(entry.state, 'draft')

    def test_ac02_layers_stored_separately(self):
        __, entry, line_a, __ = self._two_product_entry()
        amounts = {duty.layer_id: duty.amount for duty in line_a.duty_ids}
        self.assertEqual(amounts, {self.layer_base: 500.0, self.layer_301: 1250.0, self.layer_ieepa: 1000.0})
        self.assertAlmostEqual(line_a.duty_total, 2750.0)
        self.assertIn('S301', line_a.duty_breakdown)
        self.assertAlmostEqual(entry.amount_duty, 2750.0 + 2250.0)
        self.assertAlmostEqual(entry.amount_refund_eligible, 1400.0)
        with self.assertRaises(IntegrityError), mute_logger('odoo.sql_db'):
            self.env['incipient.customs.entry.duty'].create(
                {'line_id': line_a.id, 'layer_id': self.layer_base.id, 'amount': 1.0})
            self.env.flush_all()

    def test_ac03_landed_cost_exact_per_product(self):
        __, entry, line_a, line_b = self._two_product_entry()
        entry.fee_ids = [Command.create({'fee_type_id': self.fee_mpf.id, 'amount': 70.0}),
                         Command.create({'fee_type_id': self.fee_hmf.id, 'amount': 35.0})]
        # Fees allocated by entered value: 4000 / 7000 and 3000 / 7000.
        self.assertAlmostEqual(line_a.fee_total, 60.0)
        self.assertAlmostEqual(line_b.fee_total, 45.0)
        value_a, value_b = line_a.move_id.value, line_b.move_id.value
        cost_a = self.product_a.standard_price
        self.assertTrue(entry.action_confirm())
        self.assertEqual(entry.state, 'confirmed')
        landed_cost = entry.landed_cost_id
        self.assertEqual(landed_cost.state, 'draft')
        self.assertAlmostEqual(landed_cost.amount_total, entry.amount_total)
        # Recomputing keeps the exact allocation instead of the split method.
        landed_cost.compute_landed_cost()
        landed_cost.button_validate()
        self.assertEqual(landed_cost.state, 'done')
        adjustments = landed_cost.valuation_adjustment_lines
        self.assertAlmostEqual(sum(adjustments.filtered(lambda l: l.move_id == line_a.move_id)
                                   .mapped('additional_landed_cost')), 2750.0 + 60.0)
        self.assertAlmostEqual(sum(adjustments.filtered(lambda l: l.move_id == line_b.move_id)
                                   .mapped('additional_landed_cost')), 2250.0 + 45.0)
        self.assertAlmostEqual(line_a.move_id.value - value_a, 2810.0)
        self.assertAlmostEqual(line_b.move_id.value - value_b, 2295.0)
        self.assertAlmostEqual(self.product_a.standard_price, cost_a + 28.10)

    def test_ac03_auto_validate_setting(self):
        self.env.company.customs_auto_validate_landed_cost = True
        __, entry, __, __ = self._two_product_entry()
        entry.action_confirm()
        self.assertEqual(entry.landed_cost_id.state, 'done')

    def test_ac04_bill_mismatch_warns(self):
        __, entry, __, __ = self._two_product_entry()
        self.assertAlmostEqual(entry.amount_total, 5000.0)
        entry.broker_bill_id = self._bill(5200.0)
        self.assertTrue(entry.bill_mismatch)
        self.assertAlmostEqual(entry.bill_difference, -200.0)
        action = entry.action_confirm()
        self.assertEqual(action['res_model'], 'incipient.customs.confirm.wizard')
        self.assertEqual(entry.state, 'draft')
        wizard = self.env['incipient.customs.confirm.wizard'].with_context(action['context']).create({})
        self.assertIn('200.00', wizard.message)
        wizard.action_confirm_anyway()
        self.assertEqual(entry.state, 'confirmed')
        self.assertEqual(entry.landed_cost_id.vendor_bill_id, entry.broker_bill_id)

    def test_ac04_boundary_equal_bill_no_warning(self):
        __, entry, __, __ = self._two_product_entry()
        entry.broker_bill_id = self._bill(5000.0)
        self.assertFalse(entry.bill_mismatch)
        self.assertIs(entry.action_confirm(), True)
        self.assertEqual(entry.state, 'confirmed')

    def test_ac04_tolerance(self):
        self.env.company.customs_bill_tolerance = 250.0
        __, entry, __, __ = self._two_product_entry()
        entry.broker_bill_id = self._bill(5200.0)
        self.assertFalse(entry.bill_mismatch)

    def test_ac05_missing_data_blocks(self):
        __, entry, line_a, line_b = self._two_product_entry()
        line_b.country_id = False
        with self.assertRaisesRegex(UserError, 'country of origin'):
            entry.action_confirm()
        line_b.country_id = self.china
        line_a.hts_code = False
        with self.assertRaisesRegex(UserError, 'HTS code'):
            entry.action_confirm()
        line_a.hts_code = '8517.62.0090'
        line_a.entered_value = 0.0
        with self.assertRaisesRegex(UserError, 'entered value'):
            entry.action_confirm()
        self.assertEqual(entry.state, 'draft')
        with self.assertRaises(ValidationError):
            line_a.hts_code = 'ABC'

    def test_ac06_refund_report(self):
        today = fields.Date.today()
        __, entry1, __, __ = self._two_product_entry(number='R-1', date=today)
        entry1.action_confirm()
        __, entry2, __, __ = self._two_product_entry(number='R-2', date=today.replace(day=1))
        entry2.action_confirm()
        __, old, __, __ = self._two_product_entry(number='R-OLD', date=today.replace(year=today.year - 3))
        old.action_confirm()
        __, draft, __, __ = self._two_product_entry(number='R-DRAFT', date=today)
        report = self.env['incipient.customs.refund.report'].create({
            'date_from': today.replace(day=1), 'date_to': today})
        self.assertEqual(report.layer_ids, self.layer_ieepa)
        duties = report._get_duties()
        self.assertEqual(duties.entry_id, entry1 | entry2)
        self.assertEqual(duties.layer_id, self.layer_ieepa)
        self.assertEqual(len(duties), 4)
        self.assertAlmostEqual(report.amount_total, entry1.amount_refund_eligible + entry2.amount_refund_eligible)
        self.assertEqual(set(duties.mapped('hts_code')), {'8517.62.0090', '7326.90.8688'})
        action = report.action_view()
        self.assertEqual(self.env['incipient.customs.entry.duty'].search(action['domain']), duties)
        export = report.action_export_xlsx()
        self.assertIn('/web/content/', export['url'])
        import openpyxl
        workbook = openpyxl.load_workbook(io.BytesIO(base64.b64decode(report.export_file)))
        rows = list(workbook['Refund-Eligible Duty'].iter_rows(min_row=4, values_only=True))
        self.assertEqual(len([row for row in rows if row[0]]), 4)
        self.assertAlmostEqual(rows[-1][13], report.amount_total)
        # Refund claim status per entry
        entry1.action_mark_refund_claimed()
        self.assertEqual(entry1.refund_status, 'claimed')
        entry1.action_mark_refund_received()
        self.assertEqual(entry1.refund_status, 'received')
        self.assertAlmostEqual(entry1.refund_received_amount, 1400.0)
        report.refund_status = 'not_claimed'
        self.assertEqual(report._get_duties().entry_id, entry2)
        with self.assertRaises(UserError):
            draft.action_mark_refund_claimed()

    def test_ac07_import_xlsx(self):
        import openpyxl
        __, picking = self._receive([(self.product_a, 100, 40.0), (self.product_b, 500, 6.0)])
        entry = self._entry(picking, number='IMP-0000001-7')
        wizard = self.env['incipient.customs.entry.import'].create({'entry_id': entry.id})
        template = wizard.action_download_template()
        self.assertIn('template_file', template['url'])
        headers = wizard._get_template_headers()
        self.assertIn('S301 Amount', headers)
        self.assertIn('MPF Fee', headers)
        workbook = openpyxl.Workbook()
        sheet = workbook.active
        sheet.title = 'Entry Lines'
        sheet.append(headers)
        row_a = dict.fromkeys(headers)
        row_a.update({'Entry Number': 'IMP-0000001-7', 'Line Number': '001', 'Product Code': 'RT-100',
                      'HTS Number': '8517.62.0090', 'Country of Origin': 'CN', 'Quantity': 100,
                      'Entered Value': 4000, 'BASE Amount': 500, 'BASE Rate': '12.5%', 'S301 Amount': '$1,250.00',
                      'S301 HTS': '9903.88.03', 'IEEPA Amount': 1000, 'IEEPA HTS': '9903.01.24', 'MPF Fee': 40})
        row_b = dict.fromkeys(headers)
        row_b.update({'Line Number': '002', 'Product Code': 'BR-200', 'Country of Origin': 'Vietnam', 'Quantity': 500,
                      'Entered Value': 3000, 'BASE Amount': 100, 'S232 Amount': 750, 'S232 Rate': 25,
                      'MPF Fee': 30, 'HMF Fee': 35})
        sheet.append([row_a[h] for h in headers])
        sheet.append([row_b[h] for h in headers])
        output = io.BytesIO()
        workbook.save(output)
        wizard.write({'file': base64.b64encode(output.getvalue()), 'filename': 'broker.xlsx'})
        wizard.action_import()
        self.assertEqual(len(entry.line_ids), 2)
        line_a = entry.line_ids.filtered(lambda l: l.product_id == self.product_a)
        line_b = entry.line_ids.filtered(lambda l: l.product_id == self.product_b)
        self.assertEqual(line_a.line_number, '001')
        self.assertAlmostEqual(line_a.duty_total, 2750.0)
        duty_301 = line_a.duty_ids.filtered(lambda d: d.layer_id == self.layer_301)
        self.assertEqual(duty_301.hts_reference, '9903.88.03')
        self.assertAlmostEqual(line_a.duty_ids.filtered(lambda d: d.layer_id == self.layer_base).rate, 12.5)
        self.assertEqual(line_b.country_id, self.vietnam)
        self.assertEqual(line_b.hts_code, '7326.90.8688')  # taken from the product
        self.assertAlmostEqual(line_b.duty_total, 850.0)
        self.assertEqual(line_a.move_id.product_id, self.product_a)
        fees = {fee.fee_type_id: fee.amount for fee in entry.fee_ids}
        self.assertEqual(fees, {self.fee_mpf: 70.0, self.fee_hmf: 35.0})

    def test_ac07_import_csv_errors_and_success(self):
        __, picking = self._receive([(self.product_a, 10, 40.0)])
        entry = self._entry(picking, number='CSV-1')
        bad = 'Product Code,Quantity,Entered Value,BASE Amount\nNOPE,1,10,1\n'
        wizard = self.env['incipient.customs.entry.import'].create({
            'entry_id': entry.id, 'file': base64.b64encode(bad.encode()), 'filename': 'b.csv'})
        with self.assertRaisesRegex(UserError, "product 'NOPE' not found"):
            wizard.action_import()
        good = 'Product Code;Quantity;Entered Value;BASE Amount;IEEPA Amount\nRT-100;10;400;50;100\n'
        wizard.write({'file': base64.b64encode(good.encode()), 'filename': 'b.csv'})
        wizard.action_import()
        self.assertAlmostEqual(entry.amount_duty, 150.0)
        self.assertEqual(entry.line_ids.country_id, self.china)

    # ------------------------------------------------------------------ scenarios / business rules
    def test_lot_two_origins(self):
        __, picking = self._receive([(self.product_lot, 30, 20.0)],
                                    lots={self.product_lot: [('LOT-CN-01', 10), ('LOT-VN-01', 20)]})
        lot_cn = self.env['stock.lot'].search([('name', '=', 'LOT-CN-01')])
        lot_vn = self.env['stock.lot'].search([('name', '=', 'LOT-VN-01')])
        lot_vn.customs_origin_country_id = self.vietnam
        entry = self._entry(picking, number='LOT-1')
        entry.action_load_from_receipts()
        self.assertEqual(len(entry.line_ids), 2)
        line_cn = entry.line_ids.filtered(lambda l: l.lot_id == lot_cn)
        line_vn = entry.line_ids.filtered(lambda l: l.lot_id == lot_vn)
        self.assertEqual(line_cn.country_id, self.china)
        self.assertEqual(line_vn.country_id, self.vietnam)
        line_cn.duty_ids = [Command.create({'layer_id': self.layer_base.id, 'amount': 20.0}),
                            Command.create({'layer_id': self.layer_ieepa.id, 'amount': 40.0})]
        line_vn.duty_ids = [Command.create({'layer_id': self.layer_base.id, 'amount': 40.0})]
        self.assertAlmostEqual(line_cn.duty_per_unit, 6.0)
        self.assertAlmostEqual(line_vn.duty_per_unit, 2.0)
        entry.action_confirm()
        entry.landed_cost_id.button_validate()
        self.assertAlmostEqual(sum(entry.landed_cost_id.valuation_adjustment_lines.mapped('additional_landed_cost')),
                               100.0)
        ieepa = self.env['incipient.customs.entry.duty'].search(
            [('entry_id', '=', entry.id), ('layer_id', '=', self.layer_ieepa.id)])
        self.assertEqual(ieepa.lot_id, lot_cn)

    def test_br04_locked_cancel_recreate(self):
        __, entry, line_a, __ = self._two_product_entry()
        entry.action_confirm()
        with self.assertRaises(UserError):
            line_a.entered_value = 1.0
        with self.assertRaises(UserError):
            line_a.duty_ids[0].amount = 1.0
        with self.assertRaises(UserError):
            entry.port_id = False
        entry.refund_claim_reference = 'PSC-42'  # refund follow-up stays editable
        with self.assertRaises(UserError):
            entry.landed_cost_id.button_cancel()
        entry.action_cancel()
        self.assertEqual(entry.state, 'cancel')
        self.assertEqual(entry.landed_cost_id.state, 'cancel')
        action = entry.action_recreate()
        new_entry = self.env['incipient.customs.entry'].browse(action['res_id'])
        self.assertEqual(new_entry.name, entry.name)
        self.assertEqual(new_entry.state, 'draft')
        self.assertEqual(new_entry.replaced_entry_id, entry)
        self.assertAlmostEqual(new_entry.amount_total, entry.amount_total)
        self.assertEqual(new_entry.picking_ids, entry.picking_ids)
        new_entry.action_confirm()
        new_entry.landed_cost_id.button_validate()
        with self.assertRaisesRegex(UserError, 'already validated'):
            new_entry.action_cancel()

    def test_unique_entry_number(self):
        __, entry, __, __ = self._two_product_entry()
        with self.assertRaises(ValidationError):
            self._entry(entry.picking_ids)

    def test_margin_analysis(self):
        __, entry, line_a, __ = self._two_product_entry()
        entry.action_confirm()
        customer = self.env['res.partner'].create({'name': 'Retail Customer'})
        invoice = self.env['account.move'].create({
            'move_type': 'out_invoice', 'partner_id': customer.id, 'invoice_date': fields.Date.today(),
            'invoice_line_ids': [Command.create({'product_id': self.product_a.id, 'quantity': 10,
                                                 'price_unit': 100.0, 'tax_ids': False})],
        })
        invoice.action_post()
        wizard = self.env['incipient.customs.margin.analysis'].create({
            'date_from': fields.Date.today().replace(day=1), 'date_to': fields.Date.today(), 'group_by': 'product'})
        wizard.action_compute()
        result_a = wizard.line_ids.filtered(lambda l: l.product_id == self.product_a)
        self.assertEqual(result_a.price_source, 'invoice')
        self.assertAlmostEqual(result_a.revenue, 100 * 100.0)
        self.assertAlmostEqual(result_a.duty_per_unit, 27.5)
        self.assertAlmostEqual(result_a.duty_percent, 68.75)
        self.assertAlmostEqual(result_a.margin_before, 60.0)
        self.assertAlmostEqual(result_a.margin_after, 32.5)
        self.assertAlmostEqual(result_a.margin_impact, -27.5)
        result_b = wizard.line_ids.filtered(lambda l: l.product_id == self.product_b)
        self.assertEqual(result_b.price_source, 'list')
        for group_by in ('vendor', 'country', 'hts', 'month', 'quarter'):
            wizard.group_by = group_by
            wizard.action_compute()
            self.assertAlmostEqual(sum(wizard.line_ids.mapped('landed_amount')), entry.amount_total)

    def test_access_rights(self):
        __, picking = self._receive([(self.product_a, 5, 40.0)])
        with self.assertRaises(AccessError):
            self.env['incipient.customs.entry'].with_user(self.warehouse_user).create({
                'name': 'X', 'picking_ids': [Command.set(picking.ids)]})
        entry = self.env['incipient.customs.entry'].with_user(self.buyer).create({
            'name': 'BUY-1', 'picking_ids': [Command.set(picking.ids)]})
        entry.action_load_from_receipts()
        entry.line_ids.duty_ids = [Command.create({'layer_id': self.layer_base.id, 'amount': 10.0})]
        entry.action_confirm()
        self.assertEqual(entry.landed_cost_id.sudo().state, 'draft')
        self.assertEqual(entry.with_user(self.warehouse_user).name, 'BUY-1')
        # the buyer (no landed cost access) cancels and re-creates the entry
        entry.action_cancel()
        self.assertEqual(entry.state, 'cancel')
        self.assertEqual(entry.landed_cost_state, 'cancel')
        entry.action_recreate()
        self.assertEqual(entry.replacement_ids.state, 'draft')
        with self.assertRaises(AccessError):
            self.env['incipient.customs.duty.layer'].with_user(self.buyer).create({'name': 'X', 'code': 'X'})
