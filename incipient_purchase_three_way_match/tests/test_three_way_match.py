from odoo import Command, fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, new_test_user, tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install')
class TestThreeWayMatch(TransactionCase):

    @classmethod
    def setUpClass(cls):
        """Company tolerances 2% price / 0% quantity, a buyer, an AP clerk, an approver and a storable product."""
        super().setUpClass()
        cls.company = cls.env.company
        cls.ap_user = new_test_user(cls.env, login='twm_ap', groups='account.group_account_invoice')
        cls.buyer = new_test_user(cls.env, login='twm_buyer', groups='purchase.group_purchase_user')
        cls.approver = new_test_user(
            cls.env, login='twm_approver',
            groups='purchase.group_purchase_user,account.group_account_invoice,'
                   'incipient_purchase_three_way_match.group_match_approver')
        cls.company.write({
            'match_price_tolerance_type': 'percent',
            'match_price_tolerance_pct': 2.0,
            'match_price_tolerance_amount': 0.0,
            'match_qty_tolerance_type': 'percent',
            'match_qty_tolerance_pct': 0.0,
            'match_qty_tolerance_qty': 0.0,
            'match_block_mode': 'payment',
            'match_ap_user_id': cls.ap_user.id,
            'match_approver_id': cls.approver.id,
        })
        cls.vendor = cls.env['res.partner'].create({'name': 'TWM Steel Supplies'})
        cls.product = cls.env['product.product'].create({
            'name': 'TWM Steel Bracket', 'type': 'consu', 'is_storable': True, 'purchase_ok': True,
            'purchase_method': 'receive', 'standard_price': 10.0,
        })
        cls.service = cls.env['product.product'].create({'name': 'TWM Electricity', 'type': 'service'})
        cls.today = fields.Date.context_today(cls.env.user)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _po(self, qty=100, price=10.0, partner=None):
        po = self.env['purchase.order'].create({
            'partner_id': (partner or self.vendor).id,
            'user_id': self.buyer.id,
            'order_line': [Command.create({'product_id': self.product.id, 'product_qty': qty, 'price_unit': price})],
        })
        po.button_confirm()
        return po

    def _receive(self, po, qty):
        picking = po.picking_ids.filtered(lambda p: p.state not in ('done', 'cancel'))
        picking.move_ids.write({'quantity': qty, 'picked': True})
        picking._action_done()
        return picking

    def _bill(self, po, qty=100, price=10.0, post=False):
        line = po.order_line[0]
        bill = self.env['account.move'].create({
            'move_type': 'in_invoice',
            'partner_id': po.partner_id.id,
            'invoice_date': self.today,
            'invoice_line_ids': [Command.create({
                'product_id': line.product_id.id,
                'purchase_line_id': line.id,
                'quantity': qty,
                'product_uom_id': line.product_uom_id.id,
                'price_unit': price,
            })],
        })
        if post:
            bill.action_post()
        return bill

    def _open(self, bill, etype=None):
        exc = bill.match_exception_ids.filtered(lambda e: e.is_open)
        return exc.filtered(lambda e: e.exception_type == etype) if etype else exc

    # ------------------------------------------------------------------
    # Acceptance criteria
    # ------------------------------------------------------------------

    def test_ac01_matched_bill(self):
        """PO 100 @ 10, 100 received, bill 100 @ 10: all lines Matched and the bill can be posted and paid."""
        self.company.match_block_mode = 'both'
        po = self._po()
        self._receive(po, 100)
        bill = self._bill(po)
        line = bill.invoice_line_ids
        self.assertEqual(line.match_state, 'matched')
        self.assertEqual(bill.match_state, 'matched')
        self.assertAlmostEqual(line.match_ordered_qty, 100)
        self.assertAlmostEqual(line.match_received_qty, 100)
        self.assertAlmostEqual(line.match_prev_billed_qty, 0)
        self.assertAlmostEqual(line.match_bill_qty, 100)
        self.assertAlmostEqual(line.match_po_price, 10.0)
        self.assertAlmostEqual(line.match_bill_price, 10.0)
        bill.action_post()
        self.assertEqual(bill.state, 'posted')
        self.assertFalse(bill.match_exception_ids)
        bill.action_register_payment()  # no error
        panel = bill.match_panel_data
        self.assertTrue(panel['applicable'])
        self.assertEqual(panel['state'], 'matched')
        self.assertEqual(len(panel['lines']), 1)

    def test_ac02_not_received(self):
        """90 received, bill of 100: the line shows '10 not received' and the bill is in Exception, owned by AP."""
        po = self._po()
        self._receive(po, 90)
        bill = self._bill(po)
        line = bill.invoice_line_ids
        self.assertEqual(line.match_state, 'exception')
        self.assertAlmostEqual(line.match_not_received_qty, 10)
        self.assertAlmostEqual(line.match_over_billed_qty, 0)
        self.assertAlmostEqual(line.match_qty_variance, 10)
        self.assertIn('10', line.match_label)
        self.assertIn('not received', line.match_label)
        self.assertEqual(bill.match_state, 'exception')
        exc = self._open(bill)
        self.assertEqual(exc.exception_type, 'not_received')
        self.assertEqual(exc.user_id, self.ap_user)
        self.assertAlmostEqual(exc.amount_at_risk, 100.0)
        self.assertEqual(exc.log_ids.event, 'opened')
        self.assertTrue(exc.activity_id, 'the owner gets an activity on the bill')

    def test_ac03_price_over_tolerance(self):
        """2% tolerance, bill at 10.50 (5% above): price exception of 0.50 per unit, routed to the buyer."""
        po = self._po()
        self._receive(po, 100)
        bill = self._bill(po, price=10.50)
        line = bill.invoice_line_ids
        self.assertEqual(line.match_state, 'exception')
        self.assertAlmostEqual(line.match_price_variance, 0.50)
        self.assertAlmostEqual(line.match_price_variance_pct, 5.0)
        exc = self._open(bill)
        self.assertEqual(exc.exception_type, 'price')
        self.assertEqual(exc.user_id, self.buyer)
        self.assertAlmostEqual(exc.amount_at_risk, 50.0)

    def test_ac04_within_tolerance(self):
        """2% tolerance, bill at 10.15 (1.5% above): the line is Matched."""
        po = self._po()
        self._receive(po, 100)
        bill = self._bill(po, price=10.15)
        self.assertEqual(bill.invoice_line_ids.match_state, 'matched')
        self.assertAlmostEqual(bill.invoice_line_ids.match_price_variance_pct, 1.5)
        self.assertEqual(bill.match_state, 'matched')

    def test_ac05_blocked_payment(self):
        """A posted bill in Exception with payment blocking cannot be paid; posting stays possible."""
        po = self._po()
        self._receive(po, 90)
        bill = self._bill(po, post=True)
        self.assertEqual(bill.state, 'posted')
        self.assertTrue(bill.match_payment_blocked)
        with self.assertRaises(UserError):
            bill.action_register_payment()
        with self.assertRaises(UserError):
            self.env['account.payment.register'].with_context(
                active_model='account.move', active_ids=bill.ids).create({})
        # Without blocking, the payment wizard opens.
        self.company.match_block_mode = 'none'
        self.assertFalse(bill.match_payment_blocked)
        wizard = self.env['account.payment.register'].with_context(
            active_model='account.move', active_ids=bill.ids).create({})
        self.assertTrue(wizard)

    def test_ac05_blocked_posting(self):
        """With posting blocked, a bill in Exception cannot be posted."""
        self.company.match_block_mode = 'posting'
        po = self._po()
        self._receive(po, 90)
        bill = self._bill(po)
        with self.assertRaises(UserError):
            bill.action_post()
        self.assertEqual(bill.state, 'draft')

    def test_ac06_resolution_by_receipt(self):
        """When the last 10 units of AC-02 are received, the line and the bill become Matched automatically."""
        po = self._po()
        self._receive(po, 90)
        bill = self._bill(po, post=True)
        exc = self._open(bill)
        self.assertEqual(bill.match_state, 'exception')
        self._receive(po, 10)
        self.assertEqual(bill.invoice_line_ids.match_state, 'matched')
        self.assertEqual(bill.match_state, 'matched')
        self.assertEqual(exc.state, 'resolved')
        self.assertEqual(exc.resolution, 'received')
        self.assertFalse(bill.match_payment_blocked)
        self.assertIn('resolved', exc.log_ids.mapped('event'))

    def test_ac07_accepted_variance_with_approval(self):
        """The buyer asks to accept the price variance; the approver approves; the bill is Matched and it is logged."""
        po = self._po()
        self._receive(po, 100)
        bill = self._bill(po, price=10.50, post=True)
        exc = self._open(bill)
        # The buyer has no approval rights: the acceptance waits for the approver.
        wizard = Form(self.env['purchase.match.resolve.wizard'].with_user(self.buyer).with_context(
            default_bill_id=bill.id, default_exception_ids=exc.ids))
        wizard.action = 'accept'
        wizard.reason = 'Steel surcharge agreed by phone'
        wizard.save().action_confirm()
        self.assertEqual(exc.state, 'to_approve')
        self.assertEqual(exc.requested_by_id, self.buyer)
        approval_type = self.env.ref('incipient_purchase_three_way_match.mail_activity_type_match_approval')
        approval = bill.activity_ids.filtered(lambda a: a.activity_type_id == approval_type)
        self.assertEqual(approval.user_id, self.approver, 'the configured approver gets an activity')
        self.assertEqual(bill.match_state, 'exception')
        with self.assertRaises(AccessError):
            exc.with_user(self.buyer).action_approve()
        exc.with_user(self.approver).action_approve()
        self.assertEqual(exc.state, 'resolved')
        self.assertEqual(exc.resolution, 'accepted')
        self.assertEqual(exc.approved_by_id, self.approver)
        self.assertEqual(exc.reason, 'Steel surcharge agreed by phone')
        self.assertEqual(bill.invoice_line_ids.match_state, 'matched')
        self.assertEqual(bill.match_state, 'matched')
        self.assertEqual(set(exc.log_ids.mapped('event')), {'opened', 'acceptance_requested', 'resolved'})
        self.assertFalse(bill.activity_ids.filtered(lambda a: a.activity_type_id == approval_type),
                         'the approval activity is done once approved')
        self.assertIn('Matched (variance accepted)', bill.invoice_line_ids.match_label)

    def test_ac07_approver_accepts_directly(self):
        """A user with approval rights accepts the variance in one step; a reason is mandatory."""
        po = self._po()
        self._receive(po, 100)
        bill = self._bill(po, price=10.50, post=True)
        exc = self._open(bill)
        wizard = self.env['purchase.match.resolve.wizard'].with_user(self.approver).create({
            'bill_id': bill.id, 'exception_ids': [Command.set(exc.ids)], 'action': 'accept'})
        with self.assertRaises(UserError):
            wizard.action_confirm()
        wizard.reason = 'Within contract index'
        wizard.action_confirm()
        self.assertEqual(exc.resolution, 'accepted')
        self.assertEqual(bill.match_state, 'matched')
        # A larger variance afterwards raises a new exception.
        bill.button_draft()
        bill.invoice_line_ids.price_unit = 11.0
        self.assertEqual(bill.match_state, 'exception')
        self.assertEqual(len(self._open(bill, 'price')), 1)

    # ------------------------------------------------------------------
    # Test scenarios
    # ------------------------------------------------------------------

    def test_boundary_price_at_tolerance(self):
        """Price exactly at the 2% limit (10.20) is Matched."""
        po = self._po()
        self._receive(po, 100)
        bill = self._bill(po, price=10.20)
        self.assertEqual(bill.match_state, 'matched')

    def test_over_billed_and_price_on_same_line(self):
        """Over-billed quantity and price variance on the same line: both exceptions shown; payment blocked."""
        po = self._po()
        self._receive(po, 100)
        bill = self._bill(po, qty=110, price=10.50, post=True)
        line = bill.invoice_line_ids
        self.assertAlmostEqual(line.match_over_billed_qty, 10)
        self.assertAlmostEqual(line.match_not_received_qty, 0)
        self.assertIn('over-billed', line.match_label)
        self.assertIn('Price', line.match_label)
        self.assertEqual(set(self._open(bill).mapped('exception_type')), {'over_billed', 'price'})
        self.assertEqual(self._open(bill, 'over_billed').user_id, self.ap_user)
        self.assertEqual(self._open(bill, 'price').user_id, self.buyer)
        with self.assertRaises(UserError):
            bill.action_register_payment()

    def test_partial_receipts_and_bills(self):
        """Partial receipt + bill, then remaining receipt + second bill: both match using previously billed."""
        po = self._po()
        self._receive(po, 60)
        bill1 = self._bill(po, qty=60, post=True)
        self.assertEqual(bill1.match_state, 'matched')
        self._receive(po, 40)
        bill2 = self._bill(po, qty=40, post=True)
        self.assertAlmostEqual(bill2.invoice_line_ids.match_prev_billed_qty, 60)
        self.assertEqual(bill2.match_state, 'matched')
        self.assertEqual(bill1.match_state, 'matched')
        self.assertFalse(bill1.match_exception_ids | bill2.match_exception_ids)
        # A third bill for the same goods is over-billed and not received.
        bill3 = self._bill(po, qty=10)
        self.assertAlmostEqual(bill3.invoice_line_ids.match_prev_billed_qty, 100)
        self.assertEqual(bill3.match_state, 'exception')
        self.assertEqual(self._open(bill3).exception_type, 'over_billed')

    def test_bill_without_purchase_order_excluded(self):
        """Bills without a purchase order (services, utilities) are excluded from matching and never blocked."""
        self.company.match_block_mode = 'both'
        bill = self.env['account.move'].create({
            'move_type': 'in_invoice', 'partner_id': self.vendor.id, 'invoice_date': self.today,
            'invoice_line_ids': [Command.create({'product_id': self.service.id, 'quantity': 1, 'price_unit': 250})],
        })
        self.assertEqual(bill.match_state, 'none')
        self.assertFalse(bill.match_panel_data['applicable'])
        bill.action_post()
        bill.action_register_payment()
        self.assertFalse(bill.match_exception_ids)

    def test_vendor_tolerance_override(self):
        """A vendor tolerance of 6% overrides the company 2%: a 5% price variance is Matched."""
        po = self._po()
        self._receive(po, 100)
        bill = self._bill(po, price=10.50, post=True)
        exc = self._open(bill)
        self.assertEqual(bill.match_state, 'exception')
        self.vendor.write({'match_tolerance_override': True, 'match_price_tolerance_type': 'percent',
                           'match_price_tolerance_pct': 6.0})
        self.assertEqual(bill.match_state, 'matched')
        self.assertEqual(exc.state, 'resolved')
        self.assertEqual(exc.resolution, 'recheck')

    def test_amount_tolerance(self):
        """Amount tolerance 0.25 per unit: 0.20 above is matched, 0.30 above is not; 'both' needs both limits."""
        self.company.write({'match_price_tolerance_type': 'amount', 'match_price_tolerance_amount': 0.25})
        po = self._po()
        self._receive(po, 100)
        self.assertEqual(self._bill(po, price=10.20).match_state, 'matched')
        self.assertEqual(self._bill(po, price=10.30).match_state, 'exception')
        self.company.write({'match_price_tolerance_type': 'both', 'match_price_tolerance_pct': 1.0})
        self.assertEqual(self._bill(po, price=10.20).match_state, 'exception')
        self.assertEqual(self._bill(po, price=10.08).match_state, 'matched')

    def test_quantity_tolerance(self):
        """A 5% quantity tolerance accepts billing 5 units more than received on an order of 100."""
        self.company.match_qty_tolerance_pct = 5.0
        po = self._po()
        self._receive(po, 95)
        self.assertEqual(self._bill(po, qty=100).match_state, 'matched')
        self.company.match_qty_tolerance_pct = 4.0
        self.assertEqual(self._bill(po, qty=100).match_state, 'exception')

    def test_credit_note_resolution(self):
        """A requested credit note resolves the exception once a credit note covering the amount is posted."""
        po = self._po()
        self._receive(po, 100)
        bill = self._bill(po, price=10.50, post=True)
        exc = self._open(bill)
        self.env['purchase.match.resolve.wizard'].with_user(self.buyer).create({
            'bill_id': bill.id, 'exception_ids': [Command.set(exc.ids)], 'action': 'credit_note',
            'reason': 'Vendor agreed to credit the surcharge'}).action_confirm()
        self.assertEqual(exc.state, 'credit_note_requested')
        refund = self.env['account.move'].create({
            'move_type': 'in_refund', 'partner_id': self.vendor.id, 'invoice_date': self.today,
            'reversed_entry_id': bill.id,
            'invoice_line_ids': [Command.create({'name': 'Price difference', 'quantity': 1, 'price_unit': 20.0,
                                                 'tax_ids': [Command.clear()]})],
        })
        refund.action_post()
        self.assertEqual(exc.state, 'credit_note_requested', 'a credit note below the amount at risk is not enough')
        self.assertIn('credit_note_short', exc.log_ids.mapped('event'))
        refund2 = refund.copy({'reversed_entry_id': bill.id, 'invoice_date': self.today})
        refund2.invoice_line_ids.price_unit = 30.0
        refund2.action_post()
        self.assertEqual(exc.state, 'resolved')
        self.assertEqual(exc.resolution, 'credit_note')
        self.assertEqual(exc.credit_note_id, refund2)
        self.assertEqual(bill.match_state, 'matched')

    def test_wait_for_receipt(self):
        """Waiting for the goods keeps the exception open until the receipt resolves it."""
        po = self._po()
        self._receive(po, 90)
        bill = self._bill(po, post=True)
        exc = self._open(bill)
        self.env['purchase.match.resolve.wizard'].with_user(self.ap_user).create({
            'bill_id': bill.id, 'exception_ids': [Command.set(exc.ids)], 'action': 'wait_receipt'}).action_confirm()
        self.assertEqual(exc.state, 'waiting_receipt')
        self.assertEqual(bill.match_state, 'exception')
        self._receive(po, 10)
        self.assertEqual(exc.resolution, 'received')

    def test_wait_for_receipt_only_for_not_received(self):
        po = self._po()
        self._receive(po, 100)
        bill = self._bill(po, price=10.50)
        exc = self._open(bill)
        wizard = self.env['purchase.match.resolve.wizard'].with_user(self.buyer).create({
            'bill_id': bill.id, 'exception_ids': [Command.set(exc.ids)], 'action': 'wait_receipt'})
        with self.assertRaises(UserError):
            wizard.action_confirm()

    def test_correct_the_bill(self):
        """Correcting the bill resets it to draft; fixing the price resolves the exception as corrected."""
        po = self._po()
        self._receive(po, 100)
        bill = self._bill(po, price=10.50, post=True)
        exc = self._open(bill)
        self.env['purchase.match.resolve.wizard'].with_user(self.ap_user).create({
            'bill_id': bill.id, 'exception_ids': [Command.set(exc.ids)], 'action': 'correct'}).action_confirm()
        self.assertEqual(bill.state, 'draft')
        bill.write({'invoice_line_ids': [Command.update(bill.invoice_line_ids.id, {'price_unit': 10.0})]})
        self.assertEqual(bill.match_state, 'matched')
        self.assertEqual(exc.state, 'resolved')
        self.assertEqual(exc.resolution, 'corrected')
        self.assertIn('correction', exc.log_ids.mapped('event'))

    def test_only_approvers_accept(self):
        """BR-04: only users with approval rights can accept a variance."""
        po = self._po()
        self._receive(po, 90)
        bill = self._bill(po)
        exc = self._open(bill)
        with self.assertRaises(AccessError):
            bill.with_user(self.ap_user)._match_accept_exceptions(exc, 'no rights')
        self.assertEqual(exc.state, 'open')

    def test_cancelled_bill_cancels_exception(self):
        po = self._po()
        self._receive(po, 90)
        bill = self._bill(po)
        exc = self._open(bill)
        bill.button_cancel()
        self.assertEqual(bill.match_state, 'none')
        self.assertEqual(exc.state, 'cancelled')
        self.assertFalse(exc.activity_id.exists() and exc.activity_id.active)

    def test_po_price_change_rechecks(self):
        """Updating the PO price to the billed price matches the bill (FR-08)."""
        po = self._po()
        self._receive(po, 100)
        bill = self._bill(po, price=10.50)
        exc = self._open(bill)
        po.order_line.price_unit = 10.50
        self.assertEqual(bill.match_state, 'matched')
        self.assertEqual(exc.resolution, 'po_updated')

    def test_bill_on_ordered_quantities(self):
        """Bill control 'On ordered quantities': billing before receipt is matched; only billing beyond the
        ordered quantity is an exception. Switching the product back to received quantities re-checks the bill."""
        self.product.purchase_method = 'purchase'
        po = self._po()
        bill = self._bill(po, post=True)  # nothing received yet
        line = bill.invoice_line_ids
        self.assertEqual(line.match_state, 'matched')
        self.assertAlmostEqual(line.match_not_received_qty, 0)
        self.assertAlmostEqual(line.match_qty_variance, 0)
        self.assertFalse(bill.match_exception_ids)
        self.assertTrue(bill.match_panel_data['lines'][0]['bill_on_ordered'])
        # a second bill beyond the ordered quantity is over-billed
        bill2 = self._bill(po, qty=10)
        self.assertEqual(bill2.invoice_line_ids.match_state, 'exception')
        self.assertAlmostEqual(bill2.invoice_line_ids.match_over_billed_qty, 10)
        self.assertEqual(self._open(bill2).exception_type, 'over_billed')
        bill2.button_cancel()
        # policy changed to received quantities: the posted bill is now 100 not received
        self.product.purchase_method = 'receive'
        self.assertEqual(bill.match_state, 'exception')
        self.assertEqual(self._open(bill).exception_type, 'not_received')
        self.assertFalse(bill.match_panel_data['lines'][0]['bill_on_ordered'])

    def test_draft_bill_onchange_panel(self):
        """The panel follows unsaved edits on the bill form."""
        po = self._po()
        self._receive(po, 100)
        bill = self._bill(po)
        with Form(bill) as form:
            with form.invoice_line_ids.edit(0) as line:
                line.price_unit = 10.50
            self.assertEqual(form.match_panel_data['state'], 'exception')
        self.assertEqual(bill.match_state, 'exception')
