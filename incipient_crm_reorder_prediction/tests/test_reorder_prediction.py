import ast
from datetime import date

from freezegun import freeze_time

from odoo import Command
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import Form, new_test_user, tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install')
class TestReorderPrediction(TransactionCase):

    @classmethod
    def setUpClass(cls):
        """ Set up the reorder settings, salespeople, a sales team, a customer with a contact and two products. """
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.write({
            'reorder_min_orders': 3, 'reorder_history_months': 12, 'reorder_lead_days': 5,
            'reorder_tolerance_days': 7, 'reorder_followup_type': 'activity', 'reorder_default_user_id': False,
            'reorder_skip_low_confidence': False,
        })
        cls.salesman = new_test_user(cls.env, login='rp_salesman', groups='sales_team.group_sale_salesman',
                                     tz='UTC')
        cls.salesman_2 = new_test_user(cls.env, login='rp_salesman_2', groups='sales_team.group_sale_salesman',
                                       tz='UTC')
        cls.leader = new_test_user(cls.env, login='rp_leader', groups='sales_team.group_sale_salesman_all_leads',
                                   tz='UTC')
        cls.manager = new_test_user(cls.env, login='rp_manager', groups='sales_team.group_sale_manager', tz='UTC')
        cls.team = cls.env['crm.team'].create({
            'name': 'RP Team', 'user_id': cls.leader.id, 'member_ids': [Command.link(cls.salesman.id)]})
        cls.customer = cls.env['res.partner'].create({
            'name': 'Customer X', 'is_company': True, 'user_id': cls.salesman.id})
        cls.contact = cls.env['res.partner'].create({'name': 'Buyer at X', 'parent_id': cls.customer.id})
        cls.categ_parent = cls.env['product.category'].create({'name': 'RP Consumables'})
        cls.categ = cls.env['product.category'].create({'name': 'RP Packaging', 'parent_id': cls.categ_parent.id})
        cls.product_a = cls.env['product.product'].create({
            'name': 'Product A', 'type': 'consu', 'list_price': 10.0, 'categ_id': cls.categ.id})
        cls.product_b = cls.env['product.product'].create({
            'name': 'Product B', 'type': 'consu', 'list_price': 4.0, 'categ_id': cls.categ.id})
        cls.Prediction = cls.env['sale.reorder.prediction']
        cls.activity_type = cls.env.ref('incipient_crm_reorder_prediction.mail_activity_type_reorder')

    def _order(self, day, lines, partner=None, confirm=True, **vals):
        """ Confirmed order on the given day; lines are (product, quantity) pairs. """
        with freeze_time(f'{day} 10:00:00'):
            order = self.env['sale.order'].create({
                'partner_id': (partner or self.customer).id,
                'order_line': [Command.create({'product_id': p.id, 'product_uom_qty': q}) for p, q in lines],
                **vals,
            })
            if confirm:
                order.action_confirm()
        return order

    def _history(self, partner=None, **vals):
        """ AC-01: orders of Product A on 1 Jan, 31 Jan and 2 Mar. """
        for day, qty in (('2026-01-01', 100), ('2026-01-31', 120), ('2026-03-02', 140)):
            self._order(day, [(self.product_a, qty)], partner=partner, **vals)

    def _run(self, day):
        """ Run the scheduled reorder prediction action on ``day``. """
        with freeze_time(f'{day} 06:00:00'):
            self.Prediction._cron_reorder_prediction()

    def _prediction(self, product=None, partner=None):
        """ Return the prediction of ``partner`` (default customer) and ``product`` (default Product A). """
        return self.Prediction.search([('partner_id', '=', (partner or self.customer).id),
                                       ('product_id', '=', (product or self.product_a).id)])

    def _reorder_activities(self, records):
        """ Return the reorder activities scheduled on ``records``. """
        return self.env['mail.activity'].search([
            ('res_model', '=', records._name), ('res_id', 'in', records.ids),
            ('activity_type_id', '=', self.activity_type.id)])

    def test_ac01_prediction(self):
        """ Three monthly orders give the expected date, usual quantity, confidence, user and follow-up dates. """
        self._history()
        self._run('2026-03-10')
        prediction = self._prediction()
        self.assertEqual(len(prediction), 1)
        self.assertEqual(prediction.order_count, 3)
        self.assertEqual(prediction.avg_interval, 30)
        self.assertEqual(prediction.expected_date, date(2026, 4, 1))
        self.assertEqual(prediction.usual_qty, 120.0)
        self.assertEqual(prediction.last_order_date, date(2026, 3, 2))
        self.assertEqual(prediction.confidence, 'high')
        self.assertEqual(prediction.user_id, self.salesman)
        self.assertEqual(prediction.followup_date, date(2026, 3, 27))
        self.assertEqual(prediction.overdue_date, date(2026, 4, 8))
        self.assertEqual(prediction.state, 'waiting')
        self.assertEqual(len(prediction.order_line_ids), 3)

    def test_ac01_orders_of_contacts_and_same_day_count_once(self):
        """ Orders of a contact count for its company; two orders on the same day are one order. """
        self._order('2026-01-01', [(self.product_a, 60)])
        self._order('2026-01-01', [(self.product_a, 40)], partner=self.contact)
        self._order('2026-01-31', [(self.product_a, 70), (self.product_a, 50)], partner=self.contact)
        self._order('2026-03-02', [(self.product_a, 140)])
        self._run('2026-03-10')
        prediction = self._prediction()
        self.assertEqual(prediction.order_count, 3)
        self.assertEqual(prediction.usual_qty, 120.0)
        self.assertEqual(prediction.expected_date, date(2026, 4, 1))

    def test_usual_quantity_rounding(self):
        """ The usual quantity is rounded to whole units only when the customer always orders whole units. """
        for day, qty in (('2026-01-01', 10), ('2026-01-31', 11), ('2026-03-02', 11)):
            self._order(day, [(self.product_a, qty), (self.product_b, qty + 0.5)])
        self.assertEqual(self._prediction().usual_qty, 11.0)
        self.assertAlmostEqual(self._prediction(self.product_b).usual_qty, 11.17)

    def test_special_lines_ignored(self):
        """ Global discount lines are not learnt as products the customer reorders. """
        discount = self.env['product.product'].create({'name': 'RP Discount', 'type': 'service'})
        for day in ('2026-01-01', '2026-01-31', '2026-03-02'):
            order = self._order(day, [(self.product_a, 100)], confirm=False)
            order.order_line = [Command.create({
                'product_id': discount.id, 'product_uom_qty': 1, 'price_unit': -10,
                'extra_tax_data': {'computation_key': 'global_discount,10'}})]
            with freeze_time(f'{day} 10:00:00'):
                order.action_confirm()
        self.assertTrue(self._prediction())
        self.assertFalse(self._prediction(discount))

    def test_run_now_requires_manager(self):
        """ Only sales administrators can run the prediction update manually. """
        with self.assertRaises(AccessError):
            self.Prediction.with_user(self.salesman).action_run_now()
        self.Prediction.with_user(self.manager).action_run_now()

    def test_ac02_followup_timing(self):
        """ The follow-up activity is created on the follow-up date, once per cycle. """
        self._history()
        self._run('2026-03-26')
        prediction = self._prediction()
        self.assertEqual(prediction.state, 'waiting')
        self.assertFalse(self._reorder_activities(prediction))
        self._run('2026-03-27')
        activity = self._reorder_activities(prediction)
        self.assertEqual(len(activity), 1)
        self.assertEqual(activity.user_id, self.salesman)
        self.assertEqual(activity.date_deadline, date(2026, 3, 27))
        self.assertIn('Product A', activity.summary)
        self.assertIn('120', activity.summary)
        self.assertIn('Customer X', str(activity.note))
        self.assertEqual(prediction.state, 'followup')
        self.assertEqual(prediction.followup_type, 'activity')
        # The next run does not create a second follow-up for the same cycle.
        self._run('2026-03-28')
        self.assertEqual(len(self._reorder_activities(prediction)), 1)

    def test_ac03_already_ordered(self):
        """ An order placed before the follow-up date updates the prediction and no follow-up is created. """
        self._history()
        self._order('2026-03-25', [(self.product_a, 120)])
        # The prediction updates as soon as the order is confirmed (step 5).
        prediction = self._prediction()
        self.assertEqual(prediction.last_order_date, date(2026, 3, 25))
        self.assertEqual(prediction.order_count, 4)
        self._run('2026-03-27')
        self.assertFalse(self._reorder_activities(prediction))
        self.assertEqual(prediction.state, 'waiting')
        # Intervals 30, 30, 23: average 27.7 days, next order 28 days after 25 Mar.
        self.assertEqual(prediction.expected_date, date(2026, 4, 22))
        self.assertEqual(prediction.avg_interval, 28)

    def test_ac03_new_order_closes_open_followup(self):
        """ A new order closes the open follow-up and starts a new cycle. """
        self._history()
        self._run('2026-03-27')
        prediction = self._prediction()
        self.assertEqual(prediction.state, 'followup')
        self._order('2026-03-30', [(self.product_a, 120)])
        self.assertEqual(prediction.state, 'waiting')
        self.assertFalse(self._reorder_activities(prediction))
        self.assertEqual(prediction.last_order_date, date(2026, 3, 30))
        self.assertTrue(prediction.message_ids.filtered(lambda m: 'ordered again' in str(m.body)))

    def test_ac04_not_enough_history(self):
        """ Pairs with fewer than the minimum orders are not predicted. """
        self._order('2026-01-01', [(self.product_a, 100)])
        self._order('2026-01-31', [(self.product_a, 100)])
        self._run('2026-03-10')
        self.assertFalse(self._prediction())
        # Exactly three orders: predicted (boundary).
        self._order('2026-03-02', [(self.product_a, 100)])
        self.assertTrue(self._prediction())

    def test_ac04_history_window(self):
        """ Orders older than the history window are ignored. """
        self._order('2025-02-01', [(self.product_a, 100)])
        self._order('2026-01-31', [(self.product_a, 100)])
        self._order('2026-03-02', [(self.product_a, 100)])
        self._run('2026-03-10')
        self.assertFalse(self._prediction())
        with freeze_time('2026-03-10'):
            self.company.reorder_history_months = 24
        self.assertTrue(self._prediction())

    def test_ac05_overdue_list(self):
        """ A reorder is overdue only after the tolerance and no follow-up is created once overdue. """
        self._history()
        self._run('2026-03-27')
        overdue_action = self.env.ref('incipient_crm_reorder_prediction.action_sale_reorder_prediction_overdue')
        prediction = self._prediction()
        with freeze_time('2026-04-08'):
            prediction.invalidate_recordset(['is_overdue'])
            self.assertFalse(prediction.is_overdue)
            self.assertNotIn(prediction, self.Prediction.search([('is_overdue', '=', True)]))
        with freeze_time('2026-04-09'):
            prediction.invalidate_recordset(['is_overdue', 'days_overdue'])
            self.assertTrue(prediction.is_overdue)
            self.assertEqual(prediction.days_overdue, 8)
            self.assertIn(prediction, self.Prediction.search(ast.literal_eval(overdue_action.domain)))
            self.assertNotIn(prediction, self.Prediction.search([('is_overdue', '!=', True)]))
        # Too late for a follow-up once overdue: the reorder is for management, not a new prompt.
        self._prediction().write({'state': 'waiting'})
        self._reorder_activities(prediction).unlink()
        self._run('2026-04-09')
        self.assertFalse(self._reorder_activities(prediction))

    def test_ac06_draft_quotation(self):
        """ The quotation follow-up creates a draft quotation, and confirming it starts a new cycle. """
        self.company.reorder_followup_type = 'quotation'
        self._history()
        self._run('2026-03-27')
        prediction = self._prediction()
        order = prediction.sale_order_id
        self.assertTrue(order)
        self.assertEqual(order.state, 'draft')
        self.assertEqual(order.partner_id, self.customer)
        self.assertEqual(order.user_id, self.salesman)
        self.assertEqual(order.order_line.product_id, self.product_a)
        self.assertEqual(order.order_line.product_uom_qty, 120.0)
        self.assertEqual(len(self._reorder_activities(order)), 1)
        self.assertEqual(prediction.state, 'followup')
        # Scenario 4: the salesperson confirms the quotation, the prediction learns from the new order.
        with freeze_time('2026-03-30 10:00:00'):
            order.action_confirm()
        self.assertEqual(prediction.last_order_date, date(2026, 3, 30))
        self.assertEqual(prediction.order_count, 4)
        self.assertEqual(prediction.state, 'waiting')
        self.assertFalse(prediction.sale_order_id)
        self.assertFalse(self._reorder_activities(order))

    def test_quotation_grouped_per_customer(self):
        """ Due reorders of one customer are grouped in a single draft quotation. """
        self.company.reorder_followup_type = 'quotation'
        for day, qty in (('2026-01-01', 100), ('2026-01-31', 120), ('2026-03-02', 140)):
            self._order(day, [(self.product_a, qty), (self.product_b, 10)])
        self._run('2026-03-27')
        predictions = self._prediction() | self._prediction(self.product_b)
        order = predictions.sale_order_id
        self.assertEqual(len(order), 1)
        self.assertEqual(order.order_line.product_id, self.product_a | self.product_b)

    def test_opportunity_followup(self):
        """ The opportunity follow-up creates an opportunity whose quotation starts with the usual quantity. """
        self.customer.reorder_followup_type = 'opportunity'
        self._history()
        self._run('2026-03-27')
        prediction = self._prediction()
        lead = prediction.lead_id
        self.assertTrue(lead)
        self.assertEqual(lead.type, 'opportunity')
        self.assertEqual(lead.partner_id, self.customer)
        self.assertEqual(lead.user_id, self.salesman)
        self.assertEqual(lead.team_id, self.team)
        self.assertEqual(lead.date_deadline, date(2026, 4, 1))
        self.assertAlmostEqual(lead.expected_revenue, 1200.0)
        self.assertEqual(lead.reorder_prediction_ids, prediction)
        self.assertIn('Product A', lead.name)
        # A quotation made from the opportunity starts with the product at the usual quantity.
        context = lead.action_new_quotation()['context']
        with Form(self.env['sale.order'].with_context(**context)) as quotation:
            pass
        order = quotation.record
        self.assertEqual(order.opportunity_id, lead)
        self.assertEqual(order.order_line.product_id, self.product_a)
        self.assertEqual(order.order_line.product_uom_qty, 120.0)

    def test_open_quotation_covers_reorder(self):
        """ An open quotation since the last order covers the reorder and no follow-up is created. """
        self._history()
        quotation = self._order('2026-03-20', [(self.product_a, 120)], confirm=False)
        self._run('2026-03-27')
        prediction = self._prediction()
        self.assertFalse(self._reorder_activities(prediction))
        self.assertEqual(prediction.sale_order_id, quotation)
        self.assertEqual(prediction.state, 'followup')

    def test_br03_responsible_fallback(self):
        """ Follow-ups go to the team leader, else the company's default user, else are not created. """
        self.customer.user_id = False
        self._history(user_id=False, team_id=self.team.id)
        self._run('2026-03-27')
        prediction = self._prediction()
        self.assertEqual(prediction.user_id, self.leader)
        self.assertEqual(self._reorder_activities(prediction).user_id, self.leader)

        other = self.env['res.partner'].create({'name': 'Customer Y'})
        self._history(partner=other, user_id=False, team_id=False)
        prediction_y = self._prediction(partner=other)
        self.assertFalse(prediction_y.user_id)
        self._run('2026-03-27')
        self.assertEqual(prediction_y.state, 'waiting')
        self.assertFalse(self._reorder_activities(prediction_y))
        with freeze_time('2026-03-27'):
            self.company.reorder_default_user_id = self.manager
        self.assertEqual(prediction_y.user_id, self.manager)
        self._run('2026-03-27')
        self.assertEqual(self._reorder_activities(prediction_y).user_id, self.manager)

    def test_fr08_exclusions(self):
        """ Excluded customers, products and categories (and manual exclusion) get no follow-up nor overdue flag. """
        self._history()
        self._run('2026-03-10')
        prediction = self._prediction()
        for record in (self.customer, self.product_a.product_tmpl_id, self.categ_parent):
            record.reorder_excluded = True
            self.assertTrue(prediction.is_excluded, record._name)
            with freeze_time('2026-04-20'):
                prediction.invalidate_recordset(['is_overdue'])
                self.assertFalse(prediction.is_overdue)
            self._run('2026-03-27')
            self.assertFalse(self._reorder_activities(prediction))
            record.reorder_excluded = False
            self.assertFalse(prediction.is_excluded)
        prediction.action_exclude()
        self.assertTrue(prediction.is_excluded)
        self._run('2026-03-27')
        self.assertFalse(self._reorder_activities(prediction))
        prediction.action_include()
        self._run('2026-03-27')
        self.assertTrue(self._reorder_activities(prediction))

    def test_dismiss_with_reason(self):
        """ Dismissing with a reason closes the follow-up until the customer's next order. """
        self._history()
        self._run('2026-03-27')
        prediction = self._prediction()
        reason = self.env.ref('incipient_crm_reorder_prediction.dismiss_reason_stock')
        action = prediction.with_user(self.salesman).action_dismiss()
        wizard = self.env['sale.reorder.dismiss'].with_user(self.salesman).with_context(**action['context']).create({
            'reason_id': reason.id, 'note': 'Still has two pallets.'})
        wizard.action_apply()
        self.assertEqual(prediction.state, 'dismissed')
        self.assertEqual(prediction.dismiss_reason_id, reason)
        self.assertFalse(self._reorder_activities(prediction))
        with freeze_time('2026-04-20'):
            prediction.invalidate_recordset(['is_overdue'])
            self.assertFalse(prediction.is_overdue)
        # The next order starts a new cycle.
        self._order('2026-04-10', [(self.product_a, 120)])
        self.assertEqual(prediction.state, 'waiting')
        self.assertFalse(prediction.dismiss_reason_id)

    def test_salesperson_turns_activity_into_quotation(self):
        """ A salesperson turns the follow-up into a quotation, reused on a second click. """
        self._history()
        self._run('2026-03-27')
        prediction = self._prediction().with_user(self.salesman)
        action = prediction.action_create_quotation()
        order = self.env['sale.order'].browse(action['res_id'])
        self.assertEqual(order.order_line.product_id, self.product_a)
        self.assertEqual(order.order_line.product_uom_qty, 120.0)
        self.assertEqual(prediction.sale_order_id, order)
        self.assertEqual(prediction.with_user(self.salesman).action_create_quotation()['res_id'], order.id)

    def test_br04_irregular_buyer(self):
        """ Low-confidence predictions of irregular buyers are skipped only when the setting asks for it. """
        for day in ('2026-01-01', '2026-01-06', '2026-03-01', '2026-03-05'):
            self._order(day, [(self.product_a, 10)])
        prediction = self._prediction()
        self.assertEqual(prediction.confidence, 'low')
        self.company.reorder_skip_low_confidence = True
        self._run(str(prediction.followup_date))
        self.assertEqual(prediction.state, 'waiting')
        self.assertFalse(self._reorder_activities(prediction))
        self.company.reorder_skip_low_confidence = False
        self._run(str(prediction.followup_date))
        self.assertEqual(prediction.state, 'followup')

    def test_cancelled_order_updates_prediction(self):
        """ Cancelling a confirmed order removes it from the prediction. """
        self._history()
        order = self._order('2026-03-25', [(self.product_a, 120)])
        self.assertEqual(self._prediction().order_count, 4)
        order._action_cancel()
        prediction = self._prediction()
        self.assertEqual(prediction.order_count, 3)
        self.assertEqual(prediction.expected_date, date(2026, 4, 1))

    def test_settings_recompute_and_validation(self):
        """ Changing prediction settings recalculates the predictions; invalid values are refused. """
        self._history()
        prediction = self._prediction()
        with freeze_time('2026-03-10'):
            self.company.reorder_lead_days = 10
            self.assertEqual(prediction.followup_date, date(2026, 3, 22))
            self.company.reorder_min_orders = 4
        self.assertFalse(prediction.exists())
        with self.assertRaises(ValidationError):
            self.company.reorder_min_orders = 1

    def test_security(self):
        """ Salespeople see and dismiss only their customers' predictions and cannot delete or create any. """
        self._history()
        prediction = self._prediction()
        Prediction = self.Prediction
        self.assertEqual(Prediction.with_user(self.salesman).search([]), prediction)
        self.assertFalse(Prediction.with_user(self.salesman_2).search([]))
        self.assertIn(prediction, Prediction.with_user(self.leader).search([]))
        reason = self.env.ref('incipient_crm_reorder_prediction.dismiss_reason_other')
        with self.assertRaises(AccessError):
            self.env['sale.reorder.dismiss'].with_user(self.salesman_2).create({
                'prediction_ids': [Command.set(prediction.ids)], 'reason_id': reason.id}).action_apply()
        with self.assertRaises(AccessError):
            prediction.with_user(self.salesman).unlink()
        with self.assertRaises(AccessError):
            Prediction.with_user(self.manager).create({
                'partner_id': self.customer.id, 'product_id': self.product_b.id, 'company_id': self.company.id})
