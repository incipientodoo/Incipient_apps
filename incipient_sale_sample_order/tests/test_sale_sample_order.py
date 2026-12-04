from datetime import datetime

from freezegun import freeze_time

from odoo import Command, fields
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged


@tagged('post_install', '-at_install')
class TestSaleSampleOrder(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        """Company settings (BR-02), accounts, products, customer, opportunity and users shared by the tests."""
        super().setUpClass()
        # The accounting test user also runs the sales, CRM and warehouse steps.
        cls.env.user.group_ids += (
            cls.env.ref('sales_team.group_sale_manager') + cls.env.ref('stock.group_stock_manager')
        )
        cls.company = cls.env.company
        cls.expense_account = cls.env['account.account'].create({
            'name': 'Sample & Marketing Expense', 'code': '619900', 'account_type': 'expense'})
        cls.shipping_account = cls.env['account.account'].create({
            'name': 'Accrued Sample Freight', 'code': '219900', 'account_type': 'liability_current'})
        cls.company.write({
            'sample_cost_limit': 75.0,
            'sample_followup_days': 10,
            'sample_conversion_days': 90,
            'sample_convert_by_category': False,
            'sample_post_expense': True,
            'sample_journal_id': cls.company_data['default_journal_misc'].id,
            'sample_expense_account_id': cls.expense_account.id,
            'sample_shipping_account_id': cls.shipping_account.id,
        })
        kg = cls.env.ref('uom.product_uom_kgm')

        def product(name, cost, **vals):
            """Consumable sold by the kg, in the test category (which has an expense account)."""
            return cls.env['product.product'].create(dict({
                'name': name, 'type': 'consu', 'list_price': 25.0, 'standard_price': cost,
                'uom_id': kg.id, 'categ_id': cls.product_category.id, 'taxes_id': [Command.clear()],
            }, **vals))

        cls.product_a = product('SMP Whey Protein Isolate', 12.0)
        cls.product_b = product('SMP Pea Protein', 30.0)
        cls.product_same_categ = product('SMP Soy Protein', 8.0)
        cls.other_categ = cls.env['product.category'].create({
            'name': 'SMP Packaging',
            'property_account_expense_categ_id': cls.company_data['default_account_expense'].id,
        })
        cls.product_other = product('SMP Pouch', 1.0, categ_id=cls.other_categ.id)

        cls.customer = cls.env['res.partner'].create({'name': 'SMP Fresh Foods Inc.', 'is_company': True})
        cls.contact = cls.env['res.partner'].create({'name': 'SMP Buyer', 'parent_id': cls.customer.id})
        cls.other_customer = cls.env['res.partner'].create({'name': 'SMP Other Bakery', 'is_company': True})

        cls.salesman = new_test_user(
            cls.env, login='smp_salesman', groups='sales_team.group_sale_salesman', company_id=cls.company.id)
        cls.manager = new_test_user(
            cls.env, login='smp_manager', groups='sales_team.group_sale_manager', company_id=cls.company.id)
        cls.opportunity = cls.env['crm.lead'].create({
            'name': 'SMP Protein bar reformulation', 'type': 'opportunity', 'partner_id': cls.customer.id,
            'user_id': cls.salesman.id})
        cls.reason = cls.env.ref('incipient_sale_sample_order.reason_failed_testing')

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _sample(self, lines, shipping=0.0, user=None, opportunity=True, partner=None, **vals):
        """Create a sample quotation from (product, quantity) tuples as the salesperson."""
        user = user or self.salesman
        return self.env['sale.order'].with_user(user).create(dict({
            'partner_id': (partner or self.customer).id,
            'user_id': user.id,
            'is_sample': True,
            'opportunity_id': self.opportunity.id if opportunity else False,
            'sample_shipping_cost': shipping,
            'order_line': [Command.create({'product_id': p.id, 'product_uom_qty': qty}) for p, qty in lines],
        }, **vals))

    def _deliver(self, order, when=None):
        """Validate the sample's delivery, optionally dated `when`."""
        for picking in order.picking_ids.filtered(lambda p: p.state not in ('done', 'cancel')):
            for move in picking.move_ids:
                move.quantity = move.product_uom_qty
                move.picked = True
            picking.button_validate()
            if when:
                picking.date_done = when
        return order

    def _paid_order(self, product, qty, price, partner=None):
        """Confirm a paid sales order as the salesperson."""
        order = self.env['sale.order'].with_user(self.salesman).create({
            'partner_id': (partner or self.customer).id,
            'order_line': [Command.create({'product_id': product.id, 'product_uom_qty': qty, 'price_unit': price})],
        })
        order.action_confirm()
        return order

    def _confirmed_delivered_sample(self, when, lines=None, shipping=40.0):
        """Return a confirmed (below the limit) sample delivered on `when`."""
        sample = self._sample(lines or [(self.product_a, 2.0)], shipping=shipping)
        sample.action_confirm()
        self.assertEqual(sample.state, 'sale')
        return self._deliver(sample, when)

    # ------------------------------------------------------------------
    # Acceptance criteria
    # ------------------------------------------------------------------

    def test_ac01_sample_cost(self):
        """5 kg at $12/kg + $40 shipping = sample cost $100; the lines are free for the customer."""
        sample = self._sample([(self.product_a, 5.0)], shipping=40.0)
        line = sample.order_line
        self.assertEqual(line.price_unit, 0.0)
        self.assertEqual(sample.amount_total, 0.0)
        self.assertEqual(line.sample_unit_cost, 12.0)
        self.assertEqual(line.sample_line_cost, 60.0)
        self.assertEqual(sample.sample_product_cost, 60.0)
        self.assertEqual(sample.sample_cost, 100.0)
        self.assertEqual(sample.sample_currency_id, self.company.currency_id)
        self.assertEqual(sample.sample_stage, 'draft')

    def test_ac02_approval_above_limit(self):
        """A $100 sample above the $75 limit waits for a sales manager, who approves it with a comment."""
        sample = self._sample([(self.product_a, 5.0)], shipping=40.0)
        sample.with_user(self.salesman).action_confirm()
        self.assertEqual(sample.state, 'draft')
        self.assertEqual(sample.sample_approval_state, 'to_approve')
        self.assertEqual(sample.sample_stage, 'to_approve')
        activity_type = self.env.ref('incipient_sale_sample_order.mail_activity_sample_approval')
        self.assertIn(self.manager, sample.activity_ids.filtered(
            lambda a: a.activity_type_id == activity_type).user_id)
        # BR-03: only sales managers approve.
        with self.assertRaises(AccessError):
            sample.with_user(self.salesman)._sample_decide(True, 'Looks fine')
        with self.assertRaises(UserError):
            sample.with_user(self.manager)._sample_decide(True, '  ')
        # Confirming again does not bypass the approval.
        sample.with_user(self.salesman).action_confirm()
        self.assertEqual(sample.state, 'draft')
        sample.with_user(self.manager)._sample_decide(True, 'Strategic account, approved')
        self.assertEqual(sample.state, 'sale')
        self.assertEqual(sample.sample_approval_state, 'approved')
        self.assertEqual(sample.sample_approver_id, self.manager)
        self.assertEqual(sample.sample_approval_comment, 'Strategic account, approved')
        self.assertEqual(sample.sample_approved_cost, 100.0)
        self.assertFalse(sample.activity_ids.filtered(lambda a: a.activity_type_id == activity_type))

    def test_ac02_rejection_and_new_request(self):
        """A rejected sample stays a quotation; confirming it again sends a new approval request."""
        sample = self._sample([(self.product_a, 5.0)], shipping=40.0)
        sample.with_user(self.salesman).action_confirm()
        sample.with_user(self.manager)._sample_decide(False, 'Too expensive, send 2 kg')
        self.assertEqual(sample.state, 'draft')
        self.assertEqual(sample.sample_approval_state, 'rejected')
        self.assertEqual(sample.sample_stage, 'rejected')
        sample.order_line.with_user(self.salesman).product_uom_qty = 2.0  # 24 + 40 = 64, below the limit
        sample.with_user(self.salesman).action_confirm()
        self.assertEqual(sample.state, 'sale')

    def test_ac03_followup_activity(self):
        """Delivered on 1 March with a 10-day delay: the follow-up activity is created by the job on 11 March."""
        with freeze_time('2026-03-01 10:00:00'):
            sample = self._confirmed_delivered_sample(datetime(2026, 3, 1, 10, 0))
        self.assertEqual(sample.sample_delivery_date, fields.Date.to_date('2026-03-01'))
        self.assertEqual(sample.sample_followup_date, fields.Date.to_date('2026-03-11'))
        followup = self.env.ref('incipient_sale_sample_order.mail_activity_sample_followup')
        with freeze_time('2026-03-10 08:00:00'):
            self.env['sale.order']._cron_sample_followup()
        self.assertFalse(sample.activity_ids.filtered(lambda a: a.activity_type_id == followup))
        with freeze_time('2026-03-11 08:00:00'):
            self.env['sale.order']._cron_sample_followup()
        activity = sample.activity_ids.filtered(lambda a: a.activity_type_id == followup)
        self.assertEqual(len(activity), 1)
        self.assertEqual(activity.user_id, self.salesman)
        self.assertTrue(sample.sample_followup_scheduled)
        with freeze_time('2026-03-12 08:00:00'):
            self.env['sale.order']._cron_sample_followup()  # not created twice
        self.assertEqual(len(sample.activity_ids.filtered(lambda a: a.activity_type_id == followup)), 1)

    def test_ac04_automatic_conversion(self):
        """A paid order for the sampled product on 20 April (within 90 days) converts and links the sample."""
        with freeze_time('2026-03-01 10:00:00'):
            sample = self._confirmed_delivered_sample(
                datetime(2026, 3, 1, 10, 0), lines=[(self.product_a, 2.0), (self.product_b, 1.0)], shipping=10.0)
        self.assertEqual(sample.sample_conversion_deadline, fields.Date.to_date('2026-05-30'))
        with freeze_time('2026-04-20 09:00:00'):
            other = self._paid_order(self.product_a, 50.0, 20.0, partner=self.other_customer)
            self.assertFalse(sample.order_line.filtered('sample_converted'), 'another customer does not convert')
            paid = self._paid_order(self.product_a, 100.0, 20.0, partner=self.contact)
        line_a = sample.order_line.filtered(lambda sol: sol.product_id == self.product_a)
        line_b = sample.order_line - line_a
        self.assertTrue(line_a.sample_converted)
        self.assertEqual(line_a.sample_converted_order_id, paid)
        self.assertEqual(line_a.sample_converted_revenue, 2000.0)
        self.assertEqual(line_a.sample_conversion_date, fields.Date.to_date('2026-04-20'))
        self.assertFalse(line_b.sample_converted)
        self.assertEqual(sample.sample_outcome, 'converted')
        self.assertEqual(sample.sample_stage, 'converted')
        self.assertEqual(sample.sample_converted_order_ids, paid)
        self.assertEqual(sample.sample_converted_revenue, 2000.0)
        self.assertEqual(paid.sample_source_count, 1)
        self.assertEqual(other.sample_source_count, 0)
        # Cancelling the paid order undoes the conversion.
        with freeze_time('2026-04-21 09:00:00'):
            paid.with_user(self.salesman).action_cancel()
        self.assertFalse(line_a.sample_converted)
        self.assertEqual(sample.sample_outcome, 'open')

    def test_ac04_no_conversion_outside_window_or_other_product(self):
        """Orders after the window, for another category or before delivery do not convert the sample."""
        with freeze_time('2026-03-01 10:00:00'):
            sample = self._confirmed_delivered_sample(datetime(2026, 3, 1, 10, 0))
        with freeze_time('2026-04-01 09:00:00'):
            self._paid_order(self.product_other, 10.0, 5.0)
            self._paid_order(self.product_same_categ, 10.0, 5.0)  # same category, option off
        self.assertFalse(sample.order_line.sample_converted)
        with freeze_time('2026-05-31 09:00:00'):
            self._paid_order(self.product_a, 10.0, 20.0)  # one day after the window
        self.assertFalse(sample.order_line.sample_converted)

    def test_br04_conversion_by_category(self):
        """With 'Convert on Same Product Category', another product of the category converts the sample."""
        self.company.sample_convert_by_category = True
        with freeze_time('2026-03-01 10:00:00'):
            sample = self._confirmed_delivered_sample(datetime(2026, 3, 1, 10, 0))
        with freeze_time('2026-03-20 09:00:00'):
            paid = self._paid_order(self.product_same_categ, 10.0, 5.0)
        self.assertTrue(sample.order_line.sample_converted)
        self.assertEqual(sample.order_line.sample_converted_order_id, paid)

    def test_ac05_outcome_needed(self):
        """No order within 90 days: the sample shows 'Outcome Needed' until the salesperson records it."""
        with freeze_time('2026-03-01 10:00:00'):
            sample = self._confirmed_delivered_sample(datetime(2026, 3, 1, 10, 0))
        with freeze_time('2026-05-30 08:00:00'):
            self.env['sale.order']._cron_sample_followup()
        self.assertEqual(sample.sample_outcome, 'open')
        with freeze_time('2026-05-31 08:00:00'):
            self.env['sale.order']._cron_sample_followup()
        self.assertEqual(sample.sample_outcome, 'outcome_needed')
        self.assertEqual(sample.sample_stage, 'outcome_needed')
        outcome_type = self.env.ref('incipient_sale_sample_order.mail_activity_sample_outcome')
        self.assertTrue(sample.activity_ids.filtered(lambda a: a.activity_type_id == outcome_type))
        with self.assertRaises(UserError):
            sample.with_user(self.salesman)._sample_record_outcome('not_converted')
        wizard = self.env['sale.sample.outcome.wizard'].with_user(self.salesman).create({
            'order_id': sample.id, 'outcome': 'not_converted', 'reason_id': self.reason.id,
            'note': 'Solubility not good enough'})
        wizard.action_record()
        self.assertEqual(sample.sample_outcome, 'not_converted')
        self.assertEqual(sample.sample_outcome_reason_id, self.reason)
        self.assertEqual(sample.sample_outcome_user_id, self.salesman)
        self.assertFalse(sample.activity_ids.filtered(lambda a: a.activity_type_id == outcome_type))

    def test_ac06_conversion_rate_report(self):
        """20 samples of Product A in a quarter, 6 converted: the report shows a 30% conversion rate."""
        with freeze_time('2026-01-05 10:00:00'):
            samples = self.env['sale.order']
            for _i in range(20):
                samples |= self._confirmed_delivered_sample(None, lines=[(self.product_a, 1.0)], shipping=5.0)
        with freeze_time('2026-02-10 10:00:00'):
            for _i in range(6):
                self._paid_order(self.product_a, 25.0, 20.0)
        self.assertEqual(len(samples.order_line.filtered('sample_converted')), 6)
        self.env.flush_all()
        report = self.env['sale.sample.report']
        groups = report._read_group(
            [('order_id', 'in', samples.ids)], ['product_id'],
            ['sample_count:sum', 'converted_count:sum', 'conversion_rate:avg', 'sample_cost:sum',
             'converted_revenue:sum'])
        self.assertEqual(len(groups), 1)
        product, count, converted, rate, cost, revenue = groups[0]
        self.assertEqual(product, self.product_a)
        self.assertEqual((count, converted), (20, 6))
        self.assertAlmostEqual(rate, 30.0)
        self.assertAlmostEqual(cost, 20 * (12.0 + 5.0))
        self.assertAlmostEqual(revenue, 6 * 500.0)
        # The salesperson sees the report rows of their own samples.
        self.assertEqual(report.with_user(self.salesman).search_count([('order_id', 'in', samples.ids)]), 20)

    # ------------------------------------------------------------------
    # Test scenarios and other rules
    # ------------------------------------------------------------------

    def test_scenario_boundary_at_limit(self):
        """A sample cost exactly at the limit ($60 + $15 = $75) needs no approval."""
        sample = self._sample([(self.product_a, 5.0)], shipping=15.0)
        self.assertEqual(sample.sample_cost, 75.0)
        sample.with_user(self.salesman).action_confirm()
        self.assertEqual(sample.state, 'sale')
        self.assertEqual(sample.sample_approval_state, 'not_required')

    def test_scenario_normal_flow_and_expense_entry(self):
        """Below the limit: confirmed, delivered, cost posted to the sample expense account, nothing invoiced."""
        sample = self._sample([(self.product_a, 2.0), (self.product_b, 1.0)], shipping=10.0)  # 24 + 30 + 10
        sample.with_user(self.salesman).action_confirm()
        self.assertEqual(sample.state, 'sale')
        self.assertEqual(sample.sample_stage, 'to_deliver')
        self.assertEqual(sample.invoice_status, 'no')
        self.assertTrue(sample.picking_ids)
        self._deliver(sample)
        self.assertTrue(sample.sample_delivery_date)
        self.assertEqual(sample.sample_stage, 'in_window')
        move = sample.sample_move_id
        self.assertEqual(move.state, 'posted')
        self.assertEqual(move.journal_id, self.company.sample_journal_id)
        debit = move.line_ids.filtered(lambda ml: ml.account_id == self.expense_account)
        self.assertAlmostEqual(sum(debit.mapped('debit')), 64.0)
        shipping = move.line_ids.filtered(lambda ml: ml.account_id == self.shipping_account)
        self.assertAlmostEqual(sum(shipping.mapped('credit')), 10.0)
        product_expense = self.product_a._get_product_accounts()['expense']
        self.assertAlmostEqual(
            sum(move.line_ids.filtered(lambda ml: ml.account_id == product_expense).mapped('credit')), 54.0)
        self.assertEqual(sample.invoice_status, 'no')
        with self.assertRaises(UserError):
            sample._create_invoices()

    def test_opportunity_or_reason_required(self):
        """FR-02: a sample without opportunity needs a reason to be confirmed."""
        sample = self._sample([(self.product_a, 1.0)], opportunity=False)
        with self.assertRaises(UserError):
            sample.with_user(self.salesman).action_confirm()
        sample.with_user(self.salesman).sample_no_opportunity_reason = 'Trade show request'
        sample.with_user(self.salesman).action_confirm()
        self.assertEqual(sample.state, 'sale')

    def test_sample_is_free(self):
        """FR-01: a sample with a paid line cannot be confirmed; turning a quotation into a sample zeroes prices."""
        quote = self.env['sale.order'].with_user(self.salesman).create({
            'partner_id': self.customer.id, 'opportunity_id': self.opportunity.id,
            'order_line': [Command.create({'product_id': self.product_a.id, 'product_uom_qty': 1.0})],
        })
        self.assertEqual(quote.order_line.price_unit, 25.0)
        quote.is_sample = True
        self.assertEqual(quote.order_line.price_unit, 0.0)
        quote.is_sample = False
        self.assertEqual(quote.order_line.price_unit, 25.0)
        quote.is_sample = True
        quote.order_line.price_unit = 50.0
        with self.assertRaises(UserError):
            quote.action_confirm()

    def test_protected_flow_fields(self):
        """Approval and outcome can only be set by the flow; a confirmed order cannot become a sample."""
        sample = self._sample([(self.product_a, 1.0)])
        with self.assertRaises(AccessError):
            sample.with_user(self.salesman).sample_approval_state = 'approved'
        with self.assertRaises(AccessError):
            sample.order_line.with_user(self.salesman).sample_converted = True
        paid = self._paid_order(self.product_a, 1.0, 20.0)
        with self.assertRaises(UserError):
            paid.with_user(self.salesman).is_sample = True

    def test_approval_cleared_when_cost_rises(self):
        """An approval covers the approved cost only: a higher cost needs a new approval."""
        sample = self._sample([(self.product_a, 5.0)], shipping=40.0)
        sample.with_user(self.salesman).action_confirm()
        sample.with_user(self.manager)._sample_decide(False, 'Reduce shipping')
        sample.with_user(self.salesman).write({'sample_shipping_cost': 20.0})
        sample.with_user(self.salesman).action_confirm()
        self.assertEqual(sample.sample_approval_state, 'to_approve')

    def test_history_on_opportunity_and_customer(self):
        """FR-09: samples are counted on the opportunity and the customer, not as opportunity quotations."""
        self._sample([(self.product_a, 1.0)], partner=self.contact)
        quote = self.env['sale.order'].create({
            'partner_id': self.customer.id, 'opportunity_id': self.opportunity.id,
            'order_line': [Command.create({'product_id': self.product_a.id, 'product_uom_qty': 1.0})],
        })
        self.assertTrue(quote)
        self.assertEqual(self.opportunity.sample_count, 1)
        self.assertEqual(self.opportunity.quotation_count, 1)
        self.assertEqual(self.customer.sample_order_count, 1)
        self.assertEqual(self.contact.sample_order_count, 1)
        action = self.opportunity.action_new_sample()
        self.assertTrue(action['context']['default_is_sample'])
        self.assertEqual(action['context']['default_opportunity_id'], self.opportunity.id)
        self.assertEqual(self.customer.action_view_samples()['res_model'], 'sale.order')

    def test_cancel_reverses_cost_entry(self):
        """Cancelling a delivered sample reverses its cost entry."""
        sample = self._sample([(self.product_a, 1.0)], shipping=5.0)
        sample.action_confirm()
        self._deliver(sample)
        move = sample.sample_move_id
        self.assertEqual(move.state, 'posted')
        sample.action_cancel()
        self.assertEqual(sample.state, 'cancel')
        self.assertTrue(move.reversal_move_ids)
