from odoo import Command, fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, new_test_user, tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install')
class TestSaleMarginFloor(TransactionCase):

    @classmethod
    def setUpClass(cls):
        """Create the category floors, products, customers, pricelist, users and reason shared by the tests."""
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.margin_floor_enabled = True
        cls.Rule = cls.env['sale.margin.floor.rule']

        cls.categ_parent = cls.env['product.category'].create({
            'name': 'MF Industrial', 'margin_floor_set': True, 'margin_floor': 20.0})
        cls.categ_valves = cls.env['product.category'].create({
            'name': 'MF Valves', 'parent_id': cls.categ_parent.id})
        cls.categ_free = cls.env['product.category'].create({'name': 'MF No Floor'})

        def product(name, cost, categ=cls.categ_valves, **vals):
            """Create a test product with the given cost, in the valves category unless told otherwise."""
            return cls.env['product.product'].create(dict({
                'name': name, 'type': 'consu', 'list_price': 100.0, 'standard_price': cost,
                'categ_id': categ.id,
            }, **vals))

        cls.valve = product('MF Valve', 80.0)
        cls.no_cost = product('MF Gasket', 0.0)
        cls.unpoliced = product('MF Brochure', 10.0, categ=cls.categ_free)
        cls.service = product('MF Installation', 0.0, type='service')

        cls.customer = cls.env['res.partner'].create({'name': 'MF Customer', 'is_company': True})
        cls.customer_contact = cls.env['res.partner'].create({
            'name': 'MF Buyer', 'parent_id': cls.customer.id})
        cls.key_account = cls.env['res.partner'].create({'name': 'MF Key Account', 'is_company': True})
        cls.pricelist = cls.env['product.pricelist'].create({'name': 'MF Wholesale'})

        cls.salesman = new_test_user(cls.env, login='mf_salesman', groups='sales_team.group_sale_salesman')
        cls.manager = new_test_user(cls.env, login='mf_manager', groups='sales_team.group_sale_manager')
        cls.reason = cls.env.ref('incipient_sale_margin_floor.reason_competitor_match')

    def _quote(self, lines, partner=None, user=None, **vals):
        """Create a quotation from (product, quantity, price) tuples as the salesperson."""
        env = self.env(user=user or self.salesman)
        return env['sale.order'].create(dict({
            'partner_id': (partner or self.customer).id,
            'user_id': (user or self.salesman).id,
            'order_line': [Command.create({
                'product_id': product.id, 'product_uom_qty': qty, 'price_unit': price,
            }) for product, qty, price in lines],
        }, **vals))

    def _approve(self, order, comment='Matched competitor offer', reason=None):
        """Approve the quotation's margin exception as the sales manager."""
        order.with_user(self.manager)._margin_floor_decide(True, comment, reason)

    # ------------------------------------------------------------------
    # Acceptance criteria
    # ------------------------------------------------------------------

    def test_ac01_below_floor_flagged(self):
        """A line priced below the category floor is flagged and the quotation needs approval."""
        order = self._quote([(self.valve, 1, 95.0)])
        line = order.order_line
        # The check uses Odoo's Margin (%) of the line (sale_margin), stored as a fraction.
        self.assertAlmostEqual(line.margin_percent, 0.15789, places=4)
        self.assertAlmostEqual(line._margin_floor_margin(), 15.789, places=2)
        self.assertEqual(line.margin_floor, 20.0)
        self.assertEqual(line.margin_floor_source, 'category')
        self.assertEqual(line.margin_floor_status, 'below')
        self.assertEqual(order.margin_approval_state, 'required')
        self.assertEqual(order.margin_floor_flagged_count, 1)

    def test_ac02_confirmation_blocked(self):
        """Neither a salesperson nor a manager can confirm a quotation needing a margin approval."""
        order = self._quote([(self.valve, 1, 95.0)])
        with self.assertRaisesRegex(UserError, 'Margin approval required'):
            order.with_user(self.salesman).action_confirm()
        # A sales manager is blocked too until the exception is approved.
        with self.assertRaises(UserError):
            order.with_user(self.manager).action_confirm()
        self.assertEqual(order.state, 'draft')

    def test_ac03_at_floor_not_flagged(self):
        """A line exactly at the floor is not flagged and the quotation confirms normally."""
        order = self._quote([(self.valve, 1, 100.0)])
        self.assertAlmostEqual(order.order_line._margin_floor_margin(), 20.0)
        self.assertEqual(order.order_line.margin_floor_status, 'ok')
        self.assertEqual(order.margin_approval_state, 'not_required')
        order.with_user(self.salesman).action_confirm()
        self.assertEqual(order.state, 'sale')

    def test_ac04_approval_allows_confirmation_and_is_logged(self):
        """Request, approval, activities and analysis report are recorded, and the approval allows confirmation."""
        order = self._quote([(self.valve, 2, 95.0)])
        order.with_user(self.salesman)._margin_floor_request(self.reason, 'Rival Co quoted 94')
        self.assertEqual(order.margin_approval_state, 'pending')
        approval = order.margin_approval_id
        self.assertEqual(approval.state, 'pending')
        self.assertEqual(approval.requested_by_id, self.salesman)
        self.assertEqual(approval.line_count, 1)
        activity = order.activity_ids.filtered(lambda a: a.user_id == self.manager)
        self.assertTrue(activity, 'The sales manager is notified with an activity.')
        with self.assertRaisesRegex(UserError, 'waiting for a sales manager'):
            order.with_user(self.salesman).action_confirm()

        self._approve(order, 'OK for this tender')
        self.assertEqual(order.margin_approval_state, 'approved')
        self.assertEqual(approval.state, 'approved')
        self.assertEqual(approval.approver_id, self.manager)
        self.assertTrue(approval.decision_date)
        self.assertEqual(approval.decision_comment, 'OK for this tender')
        self.assertFalse(order.activity_ids, 'All approvers\' activities are closed once one of them decides.')
        done = self.env['mail.message'].search([('model', '=', 'sale.order'), ('res_id', '=', order.id),
                                                ('mail_activity_type_id', '!=', False)])
        self.assertEqual(len(done), 1, 'Only the deciding manager\'s activity is logged as done.')
        self.assertAlmostEqual(approval.shortfall_amount, 2 * (95.0 * 0.20 - 15.0))
        order.with_user(self.salesman).action_confirm()
        self.assertEqual(order.state, 'sale')

        report = self.env['sale.margin.exception.report'].search([('order_id', '=', order.id)])
        self.assertEqual(len(report), 1)
        self.assertEqual(report.state, 'approved')
        self.assertEqual(report.salesperson_id, self.salesman)
        self.assertEqual(report.partner_id, self.customer)
        self.assertEqual(report.categ_id, self.categ_valves)
        self.assertEqual(report.reason_id, self.reason)

    def test_ac05_price_lowered_after_approval_clears(self):
        """Lowering the price after approval clears the approval and blocks confirmation again."""
        order = self._quote([(self.valve, 1, 95.0)])
        order.with_user(self.salesman)._margin_floor_request(self.reason)
        self._approve(order)
        approval = order.margin_approval_id
        order.order_line.with_user(self.salesman).price_unit = 90.0
        self.assertEqual(approval.state, 'cleared')
        self.assertEqual(order.margin_approval_state, 'required')
        self.assertFalse(order.order_line.margin_floor_approved)
        with self.assertRaises(UserError):
            order.with_user(self.salesman).action_confirm()

    def test_ac06_customer_override(self):
        """A customer override applies to its contacts and replaces the category floor."""
        self.Rule.create({'applies_to': 'customer', 'partner_id': self.customer.id, 'min_margin': 12.0})
        order = self._quote([(self.valve, 1, 95.0)], partner=self.customer_contact)
        self.assertEqual(order.order_line.margin_floor, 12.0)
        self.assertEqual(order.order_line.margin_floor_source, 'customer')
        self.assertEqual(order.order_line.margin_floor_status, 'ok')
        self.assertEqual(order.margin_approval_state, 'not_required')

    # ------------------------------------------------------------------
    # Test scenarios and business rules
    # ------------------------------------------------------------------

    def test_scenario1_all_lines_above_floor(self):
        """A quotation with lines above floor, without floor and services confirms without approval."""
        order = self._quote([(self.valve, 3, 120.0), (self.unpoliced, 1, 12.0), (self.service, 1, 50.0)])
        self.assertEqual(order.order_line.mapped('margin_floor_status'), ['ok', 'na', 'na'])
        order.with_user(self.salesman).action_confirm()
        self.assertEqual(order.state, 'sale')

    def test_scenario3_non_manager_cannot_approve(self):
        """A salesperson can neither approve nor forge the approval fields of a quotation."""
        order = self._quote([(self.valve, 1, 95.0)])
        order.with_user(self.salesman)._margin_floor_request(self.reason)
        with self.assertRaises(AccessError):
            order.with_user(self.salesman)._margin_floor_decide(True, 'self approval')
        with self.assertRaises(AccessError):
            order.with_user(self.salesman).action_margin_open_review()
        with self.assertRaises(AccessError):
            self.env['sale.margin.review.wizard'].with_user(self.salesman).create({
                'order_id': order.id, 'comment': 'x'})
        # Salespeople cannot forge the approval snapshot or the approval link.
        with self.assertRaises(AccessError):
            order.order_line.with_user(self.salesman).write({'margin_floor_approved': True})
        with self.assertRaises(AccessError):
            order.with_user(self.salesman).write({'margin_approval_id': order.margin_approval_id.id})
        with self.assertRaises(AccessError):
            order.margin_approval_id.with_user(self.salesman).write({'state': 'approved'})
        self.assertEqual(order.margin_approval_state, 'pending')

    def test_scenario4_cost_update_after_approval(self):
        """A product cost change keeps the approval while the margin holds and clears it when the margin falls."""
        order = self._quote([(self.valve, 1, 95.0)])
        order.with_user(self.salesman)._margin_floor_request(self.reason)
        self._approve(order)
        # Cost goes down: the margin improves, the approval stays.
        self.valve.standard_price = 78.0
        self.assertAlmostEqual(order.order_line.purchase_price, 78.0)
        self.assertEqual(order.margin_approval_state, 'approved')
        self.assertEqual(order.margin_approval_id.state, 'approved')
        # Back to the approved cost: margin equals the approved one, still covered.
        self.valve.standard_price = 80.0
        self.assertEqual(order.margin_approval_state, 'approved')
        # Cost goes up: margin falls below the approved margin, approval cleared.
        self.valve.standard_price = 85.0
        self.assertAlmostEqual(order.order_line._margin_floor_margin(), 10.526, places=2)
        self.assertEqual(order.margin_approval_id.state, 'cleared')
        self.assertEqual(order.margin_approval_state, 'required')

    def test_cost_update_does_not_touch_confirmed_orders(self):
        """A product cost change does not alter the cost or check of confirmed order lines."""
        order = self._quote([(self.valve, 1, 100.0)])
        order.action_confirm()
        self.env.flush_all()
        self.valve.standard_price = 90.0
        self.assertAlmostEqual(order.order_line.purchase_price, 80.0)
        self.assertEqual(order.order_line.margin_floor_status, 'ok')

    def test_cost_edited_on_line_is_kept_and_used(self):
        """A cost edited on the line drives the check and survives product cost changes."""
        # Odoo's line Cost stays editable; the check uses the margin computed from it, as Odoo does.
        order = self._quote([(self.valve, 1, 95.0)])
        self.assertEqual(order.order_line.margin_floor_status, 'below')
        order.order_line.purchase_price = 70.0
        self.assertEqual(order.order_line.margin_floor_status, 'ok')
        # A product cost change does not overwrite a cost edited on the line...
        self.valve.standard_price = 82.0
        self.assertAlmostEqual(order.order_line.purchase_price, 70.0)
        # ...but lines still on the product cost follow it.
        other = self._quote([(self.valve, 1, 100.0)])
        self.assertAlmostEqual(other.order_line.purchase_price, 82.0)
        self.valve.standard_price = 85.0
        self.assertAlmostEqual(other.order_line.purchase_price, 85.0)
        self.assertEqual(other.order_line.margin_floor_status, 'below')

    def test_quantity_change_keeps_approval_when_margin_unchanged(self):
        """Changing the quantity or raising the price keeps the approval valid."""
        order = self._quote([(self.valve, 1, 95.0)])
        order.with_user(self.salesman)._margin_floor_request(self.reason)
        self._approve(order)
        # Odoo reprices from the pricelist on a quantity change; keep the negotiated price.
        order.order_line.with_user(self.salesman).write({'product_uom_qty': 5, 'price_unit': 95.0})
        self.assertEqual(order.margin_approval_state, 'approved')
        order.order_line.with_user(self.salesman).price_unit = 97.0
        self.assertEqual(order.margin_approval_state, 'approved')

    def test_new_line_below_floor_after_approval_clears(self):
        """Adding a new below-floor line after approval clears the approval."""
        order = self._quote([(self.valve, 1, 95.0)])
        order.with_user(self.salesman)._margin_floor_request(self.reason)
        self._approve(order)
        order.with_user(self.salesman).write({'order_line': [Command.create({
            'product_id': self.valve.id, 'product_uom_qty': 1, 'price_unit': 98.0})]})
        self.assertEqual(order.margin_approval_id.state, 'cleared')
        self.assertEqual(order.margin_approval_state, 'required')

    def test_discount_counts_in_margin(self):
        """A line discount lowers the margin and can push the line below its floor."""
        order = self._quote([(self.valve, 1, 100.0)])
        self.assertEqual(order.margin_approval_state, 'not_required')
        order.order_line.discount = 5.0
        self.assertAlmostEqual(order.order_line.price_reduce_taxexcl, 95.0)
        self.assertEqual(order.order_line.margin_floor_status, 'below')
        self.assertEqual(order.margin_approval_state, 'required')

    def test_br04_cost_missing_requires_approval(self):
        """A line without cost needs approval until a healthy cost is recorded."""
        order = self._quote([(self.no_cost, 1, 50.0)])
        self.assertEqual(order.order_line.margin_floor_status, 'cost_missing')
        self.assertEqual(order.margin_floor_cost_missing_count, 1)
        self.assertEqual(order.margin_approval_state, 'required')
        with self.assertRaises(UserError):
            order.action_confirm()
        order.with_user(self.salesman)._margin_floor_request(self.reason)
        self._approve(order)
        self.assertEqual(order.margin_approval_state, 'approved')
        # Cost recorded afterwards at a healthy margin: no approval needed anymore, nothing cleared.
        self.no_cost.standard_price = 30.0
        self.assertEqual(order.order_line.margin_floor_status, 'ok')
        self.assertEqual(order.margin_approval_state, 'not_required')
        order.action_confirm()
        self.assertEqual(order.state, 'sale')

    def test_br02_precedence_customer_pricelist_category(self):
        """A customer override wins over a pricelist override, which wins over the category floor."""
        self.Rule.create({'applies_to': 'pricelist', 'pricelist_id': self.pricelist.id, 'min_margin': 10.0})
        order = self._quote([(self.valve, 1, 95.0)], partner=self.key_account, pricelist_id=self.pricelist.id)
        self.assertEqual(order.order_line.margin_floor_source, 'pricelist')
        self.assertEqual(order.order_line.margin_floor, 10.0)
        self.assertEqual(order.order_line.margin_floor_status, 'ok')
        # A customer override wins over the pricelist override and re-checks the open quotation.
        self.Rule.create({'applies_to': 'customer', 'partner_id': self.key_account.id, 'min_margin': 18.0})
        self.assertEqual(order.order_line.margin_floor_source, 'customer')
        self.assertEqual(order.order_line.margin_floor, 18.0)
        self.assertEqual(order.margin_approval_state, 'required')

    def test_override_limited_to_category_most_specific_wins(self):
        """A category-limited override beats a general one for its category; other products use the general one."""
        self.Rule.create({'applies_to': 'customer', 'partner_id': self.customer.id, 'min_margin': 25.0})
        self.Rule.create({'applies_to': 'customer', 'partner_id': self.customer.id, 'min_margin': 12.0,
                          'categ_id': self.categ_parent.id})
        order = self._quote([(self.valve, 1, 95.0), (self.unpoliced, 1, 12.0)])
        valve_line, brochure_line = order.order_line
        self.assertEqual(valve_line.margin_floor, 12.0, 'The category override is more specific.')
        self.assertEqual(brochure_line.margin_floor, 25.0)
        self.assertEqual(brochure_line.margin_floor_status, 'below')

    def test_override_for_other_category_does_not_apply(self):
        """An override limited to another category leaves the category floor in place."""
        self.Rule.create({'applies_to': 'customer', 'partner_id': self.customer.id, 'min_margin': 5.0,
                          'categ_id': self.categ_free.id})
        order = self._quote([(self.valve, 1, 95.0)])
        self.assertEqual(order.order_line.margin_floor_source, 'category')
        self.assertEqual(order.order_line.margin_floor, 20.0)
        self.assertEqual(order.order_line.margin_floor_status, 'below')

    def test_category_inheritance_and_policy_change(self):
        """Sub-categories inherit the parent floor and a floor change re-checks open quotations."""
        self.assertEqual(self.categ_valves.margin_floor_effective, 20.0)
        self.assertEqual(self.categ_valves.margin_floor_effective_categ_id, self.categ_parent)
        order = self._quote([(self.valve, 1, 100.0)])
        self.assertEqual(order.margin_approval_state, 'not_required')
        self.categ_valves.write({'margin_floor_set': True, 'margin_floor': 25.0})
        self.assertEqual(order.order_line.margin_floor, 25.0)
        self.assertEqual(order.margin_approval_state, 'required')

    def test_reject_then_request_again(self):
        """A rejected exception blocks confirmation, can be requested again and is dropped once the price improves."""
        order = self._quote([(self.valve, 1, 95.0)])
        order.with_user(self.salesman)._margin_floor_request(self.reason)
        order.with_user(self.manager)._margin_floor_decide(False, 'Too low for this customer')
        self.assertEqual(order.margin_approval_state, 'rejected')
        self.assertEqual(order.margin_approval_id.state, 'rejected')
        with self.assertRaisesRegex(UserError, 'rejected'):
            order.action_confirm()
        order.with_user(self.salesman)._margin_floor_request(self.reason, 'Customer committed to 500 units')
        self.assertEqual(order.margin_approval_state, 'pending')
        self.assertEqual(len(order.margin_approval_ids), 2)
        # Improving the price above the floor removes the need for approval.
        order.order_line.price_unit = 101.0
        self.assertEqual(order.margin_approval_state, 'not_required')
        order.action_confirm()

    def test_pending_request_withdrawn_when_no_longer_needed(self):
        """A pending request is withdrawn with its activities when a new override makes it unnecessary."""
        order = self._quote([(self.valve, 1, 95.0)])
        order.with_user(self.salesman)._margin_floor_request(self.reason)
        approval = order.margin_approval_id
        self.assertTrue(order.activity_ids)
        self.Rule.create({'applies_to': 'customer', 'partner_id': self.customer.id, 'min_margin': 10.0})
        self.assertEqual(order.margin_approval_state, 'not_required')
        self.assertEqual(approval.state, 'cancelled')
        self.assertFalse(order.activity_ids)
        order.action_confirm()

    def test_covered_line_flag(self):
        """A below-floor line is shown as covered once the quotation is approved."""
        order = self._quote([(self.valve, 1, 95.0)])
        self.assertFalse(order.order_line.margin_floor_covered)
        self._approve(order, 'ok', self.reason)
        self.assertTrue(order.order_line.margin_floor_covered)

    def test_history_logged_on_approval_record(self):
        """Request, rejection, approval and clearing are logged on each approval record and on the quotation."""
        def notes(record):
            """Return the plain text of all messages of `record`, joined."""
            return ' | '.join(record.message_ids.mapped(lambda m: m.body.striptags() if m.body else ''))

        order = self._quote([(self.valve, 1, 95.0)])
        order.with_user(self.salesman)._margin_floor_request(self.reason, 'Rival Co quoted 94')
        first = order.margin_approval_id
        self.assertIn('Margin approval requested', notes(first))
        self.assertIn(self.reason.name, notes(first))
        self.assertIn('Rival Co quoted 94', notes(first))
        self.assertEqual(first.message_ids.author_id, self.salesman.partner_id)
        order.with_user(self.manager)._margin_floor_decide(False, 'Too low for this customer')
        self.assertIn('Margin exception rejected', notes(first))
        self.assertIn('Too low for this customer', notes(first))

        order.with_user(self.salesman)._margin_floor_request(self.reason, 'Customer committed to 500 units')
        second = order.margin_approval_id
        self.assertNotEqual(first, second)
        order.with_user(self.manager)._margin_floor_decide(True, 'OK for 500 units')
        self.assertIn('Margin exception approved', notes(second))
        self.assertIn('OK for 500 units', notes(second))
        self.assertIn(self.reason.name, notes(second))
        self.assertNotIn('OK for 500 units', notes(first), 'Each approval keeps its own history.')
        order.order_line.price_unit = 90.0
        self.assertIn('Margin approval cleared', notes(second))
        # The quotation keeps the same messages.
        self.assertIn('Margin approval cleared', notes(order))
        self.assertIn('Too low for this customer', notes(order))

    def test_decision_requires_comment(self):
        """A manager decision without a comment is refused."""
        order = self._quote([(self.valve, 1, 95.0)])
        order.with_user(self.salesman)._margin_floor_request(self.reason)
        with self.assertRaises(UserError):
            order.with_user(self.manager)._margin_floor_decide(True, '  ')

    def test_manager_direct_approval_needs_reason(self):
        """A manager approving without a prior request must give a reason and becomes the requester."""
        order = self._quote([(self.valve, 1, 95.0)])
        with self.assertRaises(UserError):
            order.with_user(self.manager)._margin_floor_decide(True, 'fine')
        self._approve(order, 'fine', self.reason)
        self.assertEqual(order.margin_approval_state, 'approved')
        self.assertEqual(order.margin_approval_id.requested_by_id, self.manager)

    def test_wizards(self):
        """The request and review wizards submit and approve the margin exception."""
        order = self._quote([(self.valve, 1, 95.0)])
        action = order.with_user(self.salesman).action_margin_open_request()
        wizard_form = Form(self.env[action['res_model']].with_user(self.salesman).with_context(**action['context']))
        wizard_form.reason_id = self.reason
        wizard_form.note = 'Tender'
        wizard = wizard_form.save()
        self.assertEqual(wizard.line_ids, order.order_line)
        wizard.action_request()
        self.assertEqual(order.margin_approval_state, 'pending')

        action = order.with_user(self.manager).action_margin_open_review()
        review_form = Form(self.env[action['res_model']].with_user(self.manager).with_context(**action['context']))
        self.assertEqual(review_form.reason_id, self.reason)
        review_form.comment = 'Approved for the tender'
        review_form.save().action_approve()
        self.assertEqual(order.margin_approval_state, 'approved')

    def test_quotation_form_flags_line_live(self):
        """The quotation form updates the approval status live while editing line prices."""
        order_form = Form(self.env['sale.order'].with_user(self.salesman))
        order_form.partner_id = self.customer
        with order_form.order_line.new() as line:
            line.product_id = self.valve
            line.price_unit = 95.0
        self.assertEqual(order_form.margin_approval_state, 'required')
        with order_form.order_line.edit(0) as line:
            line.price_unit = 100.0
        self.assertEqual(order_form.margin_approval_state, 'not_required')

    def test_copy_requires_new_approval(self):
        """A duplicated quotation does not inherit the approval and needs a new one."""
        order = self._quote([(self.valve, 1, 95.0)])
        order.with_user(self.salesman)._margin_floor_request(self.reason)
        self._approve(order)
        copy = order.copy()
        self.assertFalse(copy.margin_approval_id)
        self.assertEqual(copy.margin_approval_state, 'required')

    def test_cancel_pending_request(self):
        """Cancelling a quotation cancels its pending request and closes the activities."""
        order = self._quote([(self.valve, 1, 95.0)])
        order.with_user(self.salesman)._margin_floor_request(self.reason)
        approval = order.margin_approval_id
        order.action_cancel()
        self.assertEqual(approval.state, 'cancelled')
        self.assertFalse(order.activity_ids)

    def test_portal_acceptance_blocked_until_approved(self):
        """The portal signature is offered only once the margin exception is approved."""
        order = self._quote([(self.valve, 1, 95.0)], require_signature=True)
        self.assertFalse(order._has_to_be_signed())
        self._approve(order, 'ok', self.reason)
        self.assertTrue(order._has_to_be_signed())

    def test_disabled_company_skips_check(self):
        """With the feature disabled on the company, lines are not checked and quotations confirm."""
        self.company.margin_floor_enabled = False
        order = self._quote([(self.valve, 1, 95.0)])
        self.assertEqual(order.order_line.margin_floor_status, 'na')
        order.action_confirm()
        self.assertEqual(order.state, 'sale')

    def test_settings_toggle_rechecks_open_quotations(self):
        """Toggling the setting re-checks the open quotations."""
        order = self._quote([(self.valve, 1, 95.0)])
        self.assertEqual(order.margin_approval_state, 'required')
        self.env['res.config.settings'].create({'margin_floor_enabled': False}).execute()
        self.assertEqual(order.order_line.margin_floor_status, 'na')
        self.assertEqual(order.margin_approval_state, 'not_required')
        self.env['res.config.settings'].create({'margin_floor_enabled': True}).execute()
        self.assertEqual(order.margin_approval_state, 'required')

    def test_rule_validation(self):
        """Overrides without target or duplicated, and out-of-range category floors, are refused."""
        with self.assertRaises(ValidationError):
            self.Rule.create({'applies_to': 'customer', 'min_margin': 10.0})
        self.Rule.create({'applies_to': 'customer', 'partner_id': self.customer.id, 'min_margin': 10.0})
        with self.assertRaises(ValidationError):
            self.Rule.create({'applies_to': 'customer', 'partner_id': self.customer.id, 'min_margin': 11.0})
        with self.assertRaises(ValidationError):
            self.categ_free.write({'margin_floor_set': True, 'margin_floor': 120.0})

    def test_foreign_currency_margin_in_company_currency(self):
        """A foreign-currency quotation is checked correctly and its approval snapshot is in company currency."""
        eur = self.env.ref('base.EUR')
        eur.active = True
        self.env['res.currency.rate'].create({'currency_id': eur.id, 'company_id': self.company.id,
                                              'name': fields.Date.today(), 'rate': 2.0})
        if self.company.currency_id == eur:
            self.skipTest('Company currency is EUR')
        pricelist = self.env['product.pricelist'].create({'name': 'MF EUR', 'currency_id': eur.id})
        order = self._quote([(self.valve, 1, 190.0)], pricelist_id=pricelist.id)
        self.assertEqual(order.currency_id, eur)
        self.assertAlmostEqual(order.order_line.purchase_price, 160.0)
        self.assertAlmostEqual(order.order_line._margin_floor_margin(), 15.789, places=2)
        self.assertEqual(order.order_line.margin_floor_status, 'below')
        # The approval snapshot is kept in company currency.
        self._approve(order, 'ok', self.reason)
        snapshot = order.margin_approval_id.line_ids
        self.assertAlmostEqual(snapshot.unit_price, 95.0)
        self.assertAlmostEqual(snapshot.unit_cost, 80.0)
