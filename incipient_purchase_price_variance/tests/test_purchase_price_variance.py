from datetime import date

from dateutil.relativedelta import relativedelta

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, new_test_user, tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install')
class TestPurchasePriceVariance(TransactionCase):

    @classmethod
    def setUpClass(cls):
        """Create a 5% company threshold, products in lb/bag, kg and units, vendors, targets, a buyer and a manager."""
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.write({'ppv_approval_enabled': True, 'ppv_approval_threshold': 5.0})
        cls.usd = cls.company.currency_id
        cls.today = fields.Date.context_today(cls.env.user)
        cls.period_start = cls.today + relativedelta(day=1)
        cls.period_end = cls.today + relativedelta(day=31)

        cls.uom_lb = cls.env.ref('uom.product_uom_lb')
        cls.uom_lb.active = True
        cls.uom_bag = cls.env['uom.uom'].create({
            'name': 'Test Bag 50 lb', 'relative_factor': 50, 'relative_uom_id': cls.uom_lb.id})
        cls.uom_kg = cls.env.ref('uom.product_uom_kgm')
        cls.uom_unit = cls.env.ref('uom.product_uom_unit')

        cls.categ = cls.env['product.category'].create({'name': 'PPV Raw'})
        cls.categ_pack = cls.env['product.category'].create({
            'name': 'PPV Packaging', 'ppv_threshold_override': True, 'ppv_approval_threshold': 10.0})

        def product(name, uom, categ=cls.categ, **vals):
            """Create a purchasable test product in the given unit and category."""
            return cls.env['product.product'].create(dict({
                'name': name, 'type': 'consu', 'purchase_ok': True, 'uom_id': uom.id, 'categ_id': categ.id,
                'purchase_method': 'purchase',
            }, **vals))

        cls.flour = product('PPV Flour', cls.uom_lb, uom_ids=[Command.set(cls.uom_bag.ids)])
        cls.cocoa = product('PPV Cocoa', cls.uom_kg)
        cls.carton = product('PPV Carton', cls.uom_unit, categ=cls.categ_pack)
        cls.vanilla = product('PPV Vanilla', cls.uom_unit)

        cls.vendor = cls.env['res.partner'].create({'name': 'PPV Mill'})
        cls.vendor_contract = cls.env['res.partner'].create({'name': 'PPV Contract Mill'})

        cls.Target = cls.env['purchase.target.price']
        cls.target_flour = cls._target(cls.flour, 0.40, cls.uom_lb)
        cls.target_cocoa = cls._target(cls.cocoa, 7.00, cls.uom_kg)
        cls.target_carton = cls._target(cls.carton, 1.20, cls.uom_unit)

        cls.buyer = new_test_user(cls.env, login='ppv_buyer', groups='purchase.group_purchase_user')
        cls.manager = new_test_user(cls.env, login='ppv_manager', groups='purchase.group_purchase_manager')

    @classmethod
    def _target(cls, product, price, uom, **vals):
        """Create a target price for the product valid over the current month."""
        return cls.env['purchase.target.price'].create(dict({
            'product_id': product.id, 'price': price, 'uom_id': uom.id, 'currency_id': cls.usd.id,
            'date_from': cls.period_start, 'date_to': cls.period_end,
        }, **vals))

    def _po(self, lines, partner=None, user=None, **vals):
        """Create a purchase order from (product, qty, uom, price) tuples, optionally as another user."""
        env = self.env(user=user) if user else self.env
        return env['purchase.order'].create(dict({
            'partner_id': (partner or self.vendor).id,
            'order_line': [Command.create({
                'product_id': product.id, 'product_qty': qty, 'product_uom_id': uom.id, 'price_unit': price,
            }) for product, qty, uom, price in lines],
        }, **vals))

    def _bill(self, po, price_unit, quantity=None, uom=None):
        """Create and post a vendor bill for the first line of ``po`` at the given unit price."""
        line = po.order_line[0]
        bill = self.env['account.move'].create({
            'move_type': 'in_invoice',
            'partner_id': po.partner_id.id,
            'invoice_date': self.today,
            'invoice_line_ids': [Command.create({
                'product_id': line.product_id.id,
                'purchase_line_id': line.id,
                'quantity': quantity or line.product_qty,
                'product_uom_id': (uom or line.product_uom_id).id,
                'price_unit': price_unit,
            })],
        })
        bill.action_post()
        return bill

    # AC-01
    def test_variance_shown_on_po_line(self):
        """A PO line above target shows the target, unit/total/percent variance and unfavourable status."""
        po = self._po([(self.flour, 40000, self.uom_lb, 0.46)])
        line = po.order_line
        self.assertEqual(line.ppv_target_id, self.target_flour)
        self.assertAlmostEqual(line.ppv_target_price, 0.40)
        self.assertAlmostEqual(line.ppv_variance_unit, 0.06)
        self.assertAlmostEqual(line.ppv_variance_total, 2400.0)
        self.assertAlmostEqual(line.ppv_variance_percent, 15.0)
        self.assertEqual(line.ppv_status, 'unfavourable')
        self.assertTrue(line.ppv_above_threshold)
        self.assertAlmostEqual(po.ppv_unfavourable_total, 2400.0)

    # AC-02 / scenario 3
    def test_approval_required_above_threshold(self):
        """Above threshold, the PO waits for approval that only a manager can give, with a mandatory reason."""
        po = self._po([(self.flour, 40000, self.uom_lb, 0.46)], user=self.buyer)
        po.with_user(self.buyer).button_confirm()
        self.assertEqual(po.state, 'to approve')
        self.assertEqual(po.ppv_approval_state, 'pending')
        # The standard approve button cannot bypass the reason.
        with self.assertRaises(UserError):
            po.with_user(self.manager).button_approve()
        # A buyer cannot approve.
        with self.assertRaises(AccessError):
            po.with_user(self.buyer).action_ppv_open_approval()
        with self.assertRaises(AccessError):
            po.with_user(self.buyer)._ppv_approve('I need it')
        # A reason is mandatory.
        with self.assertRaises(UserError):
            po.with_user(self.manager)._ppv_approve('  ')
        self.assertEqual(po.state, 'to approve')

        action = po.with_user(self.manager).action_ppv_open_approval()
        wizard_form = Form(self.env[action['res_model']].with_user(self.manager).with_context(**action['context']))
        wizard_form.reason = 'Spot buy to avoid a line stop'
        wizard = wizard_form.save()
        self.assertEqual(wizard.line_ids, po.order_line)
        wizard.action_approve()
        self.assertEqual(po.state, 'purchase')
        self.assertEqual(po.ppv_approval_state, 'approved')
        self.assertEqual(po.ppv_approved_by_id, self.manager)
        self.assertEqual(po.ppv_approval_reason, 'Spot buy to avoid a line stop')

    def test_manager_also_needs_reason(self):
        """Even a purchasing manager's confirmation stops for a price variance approval."""
        po = self._po([(self.flour, 40000, self.uom_lb, 0.46)])
        po.with_user(self.manager).button_confirm()
        self.assertEqual(po.state, 'to approve')

    # AC-03
    def test_within_threshold_no_approval(self):
        """A variance within the threshold confirms the order without approval."""
        po = self._po([(self.flour, 40000, self.uom_lb, 0.412)], user=self.buyer)
        self.assertAlmostEqual(po.order_line.ppv_variance_percent, 3.0)
        po.with_user(self.buyer).button_confirm()
        self.assertEqual(po.state, 'purchase')
        self.assertEqual(po.ppv_approval_state, 'not_required')

    # Scenario 1
    def test_at_target_zero_variance(self):
        """A price exactly at target has zero variance and confirms directly."""
        po = self._po([(self.flour, 1000, self.uom_lb, 0.40)], user=self.buyer)
        self.assertEqual(po.order_line.ppv_status, 'on_target')
        self.assertAlmostEqual(po.order_line.ppv_variance_total, 0.0)
        po.with_user(self.buyer).button_confirm()
        self.assertEqual(po.state, 'purchase')

    # Scenario 2
    def test_exactly_at_threshold_no_approval(self):
        """A variance exactly equal to the threshold does not require approval."""
        po = self._po([(self.flour, 1000, self.uom_lb, 0.42)], user=self.buyer)
        self.assertAlmostEqual(po.order_line.ppv_variance_percent, 5.0)
        self.assertFalse(po.order_line.ppv_above_threshold)
        po.with_user(self.buyer).button_confirm()
        self.assertEqual(po.state, 'purchase')

    def test_category_threshold_override(self):
        """The category threshold override replaces the company threshold."""
        po = self._po([(self.carton, 100, self.uom_unit, 1.296)], user=self.buyer)  # 8% < 10%
        self.assertFalse(po.order_line.ppv_above_threshold)
        po.with_user(self.buyer).button_confirm()
        self.assertEqual(po.state, 'purchase')
        po2 = self._po([(self.carton, 100, self.uom_unit, 1.38)], user=self.buyer)  # 15% > 10%
        self.assertTrue(po2.order_line.ppv_above_threshold)

    def test_approval_disabled(self):
        """With approval disabled, orders above target confirm directly."""
        self.company.ppv_approval_enabled = False
        po = self._po([(self.flour, 1000, self.uom_lb, 0.46)], user=self.buyer)
        po.with_user(self.buyer).button_confirm()
        self.assertEqual(po.state, 'purchase')

    # AC-04
    def test_unit_conversion(self):
        """A price in bags is converted to the target unit (lb) before computing the variance."""
        po = self._po([(self.flour, 800, self.uom_bag, 23.0)])
        line = po.order_line
        self.assertEqual(line.ppv_uom_id, self.uom_lb)
        self.assertAlmostEqual(line.ppv_qty, 40000)
        self.assertAlmostEqual(line.ppv_actual_price, 0.46)
        self.assertAlmostEqual(line.ppv_variance_unit, 0.06)
        self.assertAlmostEqual(line.ppv_variance_total, 2400.0)
        self.assertAlmostEqual(line.ppv_variance_percent, 15.0)

    # AC-05
    def test_bill_variance(self):
        """A bill line records its variance against both the target and the PO price."""
        po = self._po([(self.flour, 40000, self.uom_lb, 0.46)])
        po.button_confirm()
        po._ppv_approve('Approved for test')
        bill = self._bill(po, 0.47)
        line = bill.invoice_line_ids
        self.assertAlmostEqual(line.ppv_billed_price, 0.47)
        self.assertAlmostEqual(line.ppv_variance_unit, 0.07)
        self.assertAlmostEqual(line.ppv_variance_total, 2800.0)
        self.assertAlmostEqual(line.ppv_po_price, 0.46)
        self.assertAlmostEqual(line.ppv_po_variance_unit, 0.01)
        self.assertAlmostEqual(line.ppv_po_variance_total, 400.0)

    def test_bill_variance_in_bags(self):
        """Bill variances are computed in the target unit when billing in bags."""
        po = self._po([(self.flour, 800, self.uom_bag, 23.0)])
        po.button_confirm()
        po._ppv_approve('Approved for test')
        line = self._bill(po, 23.5).invoice_line_ids
        self.assertAlmostEqual(line.ppv_variance_unit, 0.07)
        self.assertAlmostEqual(line.ppv_po_variance_unit, 0.01)
        self.assertAlmostEqual(line.ppv_variance_total, 2800.0)

    def test_posted_bill_keeps_recorded_variance(self):
        """Changing a target after posting does not alter the variance recorded on the bill."""
        po = self._po([(self.flour, 1000, self.uom_lb, 0.40)])
        po.button_confirm()
        line = self._bill(po, 0.40).invoice_line_ids
        self.target_flour.price = 0.30
        self.assertAlmostEqual(line.ppv_target_price, 0.40)

    # AC-06
    def test_missing_target(self):
        """A product without target gets the no-target status, no approval and is counted on the order."""
        po = self._po([(self.vanilla, 10, self.uom_unit, 50.0)], user=self.buyer)
        line = po.order_line
        self.assertEqual(line.ppv_status, 'no_target')
        self.assertFalse(line.ppv_target_id)
        self.assertFalse(line.ppv_above_threshold)
        self.assertEqual(po.ppv_no_target_count, 1)
        po.with_user(self.buyer).button_confirm()
        self.assertEqual(po.state, 'purchase')

    def test_expired_target_is_not_used(self):
        """A target whose validity period does not cover the order date is ignored."""
        po = self._po([(self.flour, 1000, self.uom_lb, 0.46)],
                      date_order=fields.Datetime.now() + relativedelta(months=2))
        self.assertEqual(po.order_line.ppv_status, 'no_target')

    # BR-02
    def test_vendor_specific_target_wins(self):
        """A vendor-specific target wins over the general target only for that vendor."""
        contract = self._target(self.flour, 0.38, self.uom_lb, partner_id=self.vendor_contract.id)
        po = self._po([(self.flour, 1000, self.uom_lb, 0.37)], partner=self.vendor_contract)
        self.assertEqual(po.order_line.ppv_target_id, contract)
        self.assertEqual(po.order_line.ppv_status, 'favourable')
        po_other = self._po([(self.flour, 1000, self.uom_lb, 0.37)])
        self.assertEqual(po_other.order_line.ppv_target_id, self.target_flour)

    def test_new_target_refreshes_open_rfq(self):
        """Creating a target recomputes the variance of an existing open RFQ."""
        po = self._po([(self.vanilla, 10, self.uom_unit, 50.0)])
        self.assertEqual(po.order_line.ppv_status, 'no_target')
        self._target(self.vanilla, 40.0, self.uom_unit)
        self.assertEqual(po.order_line.ppv_status, 'unfavourable')
        self.assertAlmostEqual(po.order_line.ppv_variance_percent, 25.0)

    # Scenario 4
    def test_foreign_currency(self):
        """Foreign-currency order and bill prices are converted to company currency before comparison."""
        eur = self.env.ref('base.EUR')
        eur.active = True
        self.env['res.currency.rate'].search([('currency_id', 'in', (eur | self.usd).ids)]).unlink()
        self.env['res.currency.rate'].create({
            'currency_id': eur.id, 'name': date(2000, 1, 1), 'rate': 0.5, 'company_id': self.company.id})
        if self.usd != self.company.currency_id:
            self.skipTest('Company currency is not USD')
        # EUR 4.00/kg at 0.5 EUR per USD = USD 8.00/kg vs USD 7.00/kg target
        po = self._po([(self.cocoa, 100, self.uom_kg, 4.0)], currency_id=eur.id)
        line = po.order_line
        self.assertAlmostEqual(line.ppv_actual_price, 8.0)
        self.assertAlmostEqual(line.ppv_variance_unit, 1.0)
        self.assertAlmostEqual(line.ppv_variance_total, 100.0)
        self.assertTrue(line.ppv_above_threshold)
        po.button_confirm()
        po._ppv_approve('Imported grade')
        bill = self.env['account.move'].create({
            'move_type': 'in_invoice', 'partner_id': self.vendor.id, 'invoice_date': self.today,
            'currency_id': eur.id,
            'invoice_line_ids': [Command.create({
                'product_id': self.cocoa.id, 'purchase_line_id': line.id, 'quantity': 100, 'price_unit': 4.1})],
        })
        bill.action_post()
        bill_line = bill.invoice_line_ids
        self.assertAlmostEqual(bill_line.ppv_billed_price, 8.2)
        self.assertAlmostEqual(bill_line.ppv_variance_unit, 1.2)
        self.assertAlmostEqual(bill_line.ppv_po_variance_unit, 0.2)

    # AC-07
    def test_report_matches_bill_lines(self):
        """The variance analysis report totals per vendor match the bill line variances."""
        Report = self.env['purchase.ppv.report']
        po1 = self._po([(self.flour, 40000, self.uom_lb, 0.46)])
        po1.button_confirm()
        po1._ppv_approve('ok')
        po2 = self._po([(self.flour, 10000, self.uom_lb, 0.38)], partner=self.vendor_contract)
        po2.button_confirm()
        bills = self._bill(po1, 0.47) | self._bill(po2, 0.38)
        domain = [
            ('product_id', '=', self.flour.id), ('date', '>=', self.period_start), ('date', '<=', self.period_end)]
        groups = dict((partner, (variance, unfav, fav)) for partner, variance, unfav, fav in Report._read_group(
            domain, ['partner_id'], ['variance:sum', 'unfavourable_variance:sum', 'favourable_variance:sum']))
        lines = bills.invoice_line_ids
        for partner in (self.vendor, self.vendor_contract):
            expected = sum(lines.filtered(lambda line: line.partner_id == partner).mapped('ppv_variance_total'))
            self.assertAlmostEqual(groups[partner][0], expected)
        self.assertAlmostEqual(groups[self.vendor][1], 2800.0)
        self.assertAlmostEqual(groups[self.vendor_contract][2], 200.0)
        total = Report._read_group(domain, [], ['variance:sum'])[0][0]
        self.assertAlmostEqual(total, sum(lines.mapped('ppv_variance_total')))

    # FR-08
    def test_price_history(self):
        """The price history lists the target, the confirmed PO and the posted bill prices."""
        po = self._po([(self.flour, 1000, self.uom_lb, 0.41)])
        po.button_confirm()
        self._bill(po, 0.42)
        history = self.env['purchase.price.history'].search([('product_id', '=', self.flour.id)])
        self.assertEqual(set(history.mapped('source')), {'target', 'po', 'bill'})
        self.assertAlmostEqual(history.filtered(lambda h: h.source == 'bill').price_unit, 0.42)

    def test_target_constraints(self):
        """Overlapping targets and non-convertible target units are rejected."""
        with self.assertRaises(ValidationError):
            self._target(self.flour, 0.39, self.uom_lb)  # overlaps the general flour target
        with self.assertRaises(ValidationError):
            self._target(self.flour, 0.39, self.uom_unit, partner_id=self.vendor.id)  # unit not convertible

    def test_reset_to_draft_clears_approval(self):
        """Resetting an order to draft clears the approval, so it must be approved again."""
        po = self._po([(self.flour, 1000, self.uom_lb, 0.46)])
        po.button_confirm()
        po._ppv_approve('ok')
        po.button_cancel()
        po.button_draft()
        self.assertEqual(po.ppv_approval_state, 'not_required')
        po.button_confirm()
        self.assertEqual(po.state, 'to approve')
