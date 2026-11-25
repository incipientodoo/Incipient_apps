from datetime import date, datetime, timedelta

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, new_test_user, tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install')
class TestPurchaseOtif(TransactionCase):

    @classmethod
    def setUpClass(cls):
        """Create products, a vendor, a buyer and a purchasing manager, with zero OTIF tolerances."""
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.write({'otif_on_time_tolerance': 0, 'otif_qty_tolerance': 0.0, 'otif_early_limit': 0,
                           'otif_expedite_horizon': 3})
        cls.env.user.tz = 'UTC'
        cls.product = cls.env['product.product'].create({
            'name': 'OTIF Bearing', 'type': 'consu', 'is_storable': True, 'purchase_ok': True})
        cls.product_2 = cls.env['product.product'].create({
            'name': 'OTIF Seal', 'type': 'consu', 'is_storable': True, 'purchase_ok': True})
        cls.vendor = cls.env['res.partner'].create({'name': 'OTIF Steel Works', 'is_company': True, 'tz': 'UTC'})
        cls.buyer = new_test_user(cls.env, login='otif_buyer',
                                  groups='purchase.group_purchase_user,stock.group_stock_user', tz='UTC')
        cls.manager = new_test_user(cls.env, login='otif_manager',
                                    groups='purchase.group_purchase_manager,stock.group_stock_user', tz='UTC')
        cls.reason = cls.env.ref('incipient_purchase_otif.reason_supplier_capacity')

    def _po(self, planned, qty=1000.0, product=None, vendor=None):
        """Confirmed purchase order created by the buyer, expected on ``planned``."""
        order = self.env['purchase.order'].with_user(self.buyer).create({
            'partner_id': (vendor or self.vendor).id,
            'user_id': self.buyer.id,
            'order_line': [Command.create({
                'product_id': (product or self.product).id, 'product_qty': qty,
                'date_planned': datetime.combine(planned, datetime.min.time()).replace(hour=10),
            })],
        })
        order.button_confirm()
        return order

    def _receive(self, order, qty, on, backorder=None):
        """Receive ``qty`` of the first open receipt on day ``on``; backorder: True keep, False cancel."""
        picking = order.picking_ids.filtered(lambda p: p.state not in ('done', 'cancel'))[:1]
        picking.move_ids.quantity = qty
        res = picking.button_validate()
        if isinstance(res, dict) and res.get('res_model') == 'stock.backorder.confirmation':
            wizard = Form.from_action(self.env, res).save()
            wizard.process() if backorder else wizard.process_cancel_backorder()
        picking.move_ids.filtered(lambda m: m.state == 'done').write(
            {'date': datetime.combine(on, datetime.min.time()).replace(hour=12)})
        return picking

    def _reschedule(self, line, new_date, user=None):
        """Move the expected date of ``line`` to ``new_date`` through the reschedule wizard."""
        action = line.with_user(user or self.buyer).action_otif_reschedule()
        wizard = self.env['purchase.otif.reschedule.wizard'].with_user(user or self.buyer).with_context(
            **action['context']).create({'reason_id': self.reason.id, 'note': 'Furnace breakdown'})
        wizard.line_ids.new_date_planned = datetime.combine(new_date, datetime.min.time()).replace(hour=10)
        wizard.action_apply()

    def test_dates_captured_on_confirmation(self):
        """Confirming the order captures the requested and confirmed dates and opens the line for scoring."""
        order = self._po(date(2026, 3, 10))
        line = order.order_line
        self.assertEqual(line.otif_requested_date, date(2026, 3, 10))
        self.assertEqual(line.otif_confirmed_date, date(2026, 3, 10))
        self.assertFalse(line.otif_unconfirmed)
        self.assertEqual(line.otif_state, 'open')

    def test_ac01_original_promise_kept_and_logged(self):
        """Rescheduling keeps the confirmed and requested dates and logs the change with its reason."""
        line = self._po(date(2026, 3, 10)).order_line
        self._reschedule(line, date(2026, 3, 15))
        self.assertEqual(line.otif_confirmed_date, date(2026, 3, 10))
        self.assertEqual(line.date_planned.date(), date(2026, 3, 15))
        log = line.otif_date_log_ids
        self.assertEqual(len(log), 1)
        self.assertRecordValues(log, [{
            'date_type': 'expected', 'old_date': date(2026, 3, 10), 'new_date': date(2026, 3, 15),
            'shift_days': 5, 'user_id': self.buyer.id, 'reason_id': self.reason.id,
            'confirmed_date': date(2026, 3, 10)}])
        self.assertIn('Furnace breakdown', log.reason)
        self.assertEqual(line.otif_requested_date, date(2026, 3, 10), 'Requested date is kept after confirmation')
        self.assertTrue(line.otif_expected_slipped)

    def test_direct_expected_date_change_is_logged(self):
        """Changing the expected date outside the wizard is still logged with a reason."""
        line = self._po(date(2026, 3, 10)).order_line
        line.date_planned = datetime(2026, 3, 18, 10)
        self.assertEqual(line.otif_date_log_ids.new_date, date(2026, 3, 18))
        self.assertTrue(line.otif_date_log_ids.reason)

    def test_ac02_on_time(self):
        """A full receipt on the confirmed date is on time, in full and OTIF."""
        order = self._po(date(2026, 3, 10))
        self._receive(order, 1000, date(2026, 3, 10))
        line = order.order_line
        self.assertRecordValues(line, [{'otif_state': 'scored', 'otif_receipt_date': date(2026, 3, 10),
                                        'otif_on_time': True, 'otif_in_full': True, 'otif_ok': True,
                                        'otif_delay_days': 0}])

    def test_ac03_late_despite_moved_expected_date(self):
        """A receipt after the confirmed date is late even when the expected date was moved later."""
        order = self._po(date(2026, 3, 10))
        self._reschedule(order.order_line, date(2026, 3, 15))
        self._receive(order, 1000, date(2026, 3, 12))
        self.assertRecordValues(order.order_line, [{'otif_on_time': False, 'otif_ok': False, 'otif_delay_days': 2}])

    def test_boundary_end_of_tolerance_window(self):
        """A receipt on the last day of the on-time tolerance is on time, the day after is late."""
        self.company.otif_on_time_tolerance = 2
        order = self._po(date(2026, 3, 10))
        self._receive(order, 1000, date(2026, 3, 12))
        self.assertTrue(order.order_line.otif_on_time)
        order_late = self._po(date(2026, 3, 10))
        self._receive(order_late, 1000, date(2026, 3, 13))
        self.assertFalse(order_late.order_line.otif_on_time)

    def test_early_delivery_limit(self):
        """Early receipts are on time without a limit, and late beyond the early delivery limit."""
        order = self._po(date(2026, 3, 10))
        self._receive(order, 1000, date(2026, 3, 1))
        self.assertTrue(order.order_line.otif_on_time, 'Early deliveries count as on time without a limit')
        self.company.otif_early_limit = 3
        order_early = self._po(date(2026, 3, 10))
        self._receive(order_early, 1000, date(2026, 3, 6))
        self.assertFalse(order_early.order_line.otif_on_time)
        order_ok = self._po(date(2026, 3, 10))
        self._receive(order_ok, 1000, date(2026, 3, 7))
        self.assertTrue(order_ok.order_line.otif_on_time)

    def test_ac04_in_full_with_cancelled_remainder(self):
        """A short receipt with the remainder cancelled is in full only within the quantity tolerance."""
        self.company.otif_qty_tolerance = 2.0
        order = self._po(date(2026, 3, 10))
        self._receive(order, 985, date(2026, 3, 10), backorder=False)
        self.assertRecordValues(order.order_line, [{'otif_state': 'scored', 'otif_in_full': True, 'otif_ok': True}])
        order_short = self._po(date(2026, 3, 10))
        self._receive(order_short, 950, date(2026, 3, 10), backorder=False)
        self.assertRecordValues(order_short.order_line, [{'otif_state': 'scored', 'otif_in_full': False,
                                                          'otif_ok': False}])

    def test_split_receipt_scored_on_last_receipt(self):
        """Integration: partial receipt with backorder, backorder later cancelled (BR-03, BR-05)."""
        self.company.otif_qty_tolerance = 2.0
        order = self._po(date(2026, 3, 10))
        self._receive(order, 600, date(2026, 3, 9), backorder=True)
        line = order.order_line
        self.assertEqual(line.otif_state, 'open', 'Not scored while a backorder is open')
        self._receive(order, 385, date(2026, 3, 11), backorder=False)
        self.assertRecordValues(line, [{'otif_state': 'scored', 'otif_receipt_date': date(2026, 3, 11),
                                        'otif_on_time': False, 'otif_in_full': True}])
        order_bo = self._po(date(2026, 3, 10))
        self._receive(order_bo, 600, date(2026, 3, 9), backorder=True)
        order_bo.picking_ids.filtered(lambda p: p.state not in ('done', 'cancel')).action_cancel()
        self.assertRecordValues(order_bo.order_line, [{'otif_state': 'scored', 'otif_in_full': False,
                                                       'otif_on_time': True, 'otif_receipt_date': date(2026, 3, 9)}])

    def test_vendor_tolerance_override(self):
        """The vendor's own tolerances replace the company defaults when scoring."""
        self.vendor.write({'otif_tolerance_override': True, 'otif_on_time_tolerance': 5, 'otif_qty_tolerance': 10})
        order = self._po(date(2026, 3, 10))
        self._receive(order, 920, date(2026, 3, 14), backorder=False)
        self.assertRecordValues(order.order_line, [{'otif_ok': True, 'otif_on_time_tolerance': 5,
                                                    'otif_qty_tolerance': 10}])

    def test_unconfirmed_uses_requested_date(self):
        """A line without confirmed date is flagged unconfirmed and measured against the requested date."""
        order = self._po(date(2026, 3, 10))
        line = order.order_line
        line.sudo().otif_confirmed_date = False  # superuser bypasses the confirmed-date lock to clear it
        self.assertTrue(line.otif_unconfirmed)
        self.assertEqual(line.otif_reference_date, date(2026, 3, 10))

    def test_ac05_otif_report(self):
        """The OTIF analysis and the vendor rate show 80% for 8 on-time receipts out of 10."""
        vendor = self.env['res.partner'].create({'name': 'OTIF Report Vendor', 'is_company': True})
        today = fields.Date.today()
        for index in range(10):
            order = self._po(today - timedelta(days=20), qty=100, vendor=vendor)
            self._receive(order, 100, today - timedelta(days=20 if index < 8 else 15))
        groups = self.env['purchase.order.line']._read_group(
            [('otif_vendor_id', '=', vendor.id), ('otif_state', '=', 'scored')], [],
            ['__count', 'otif_score:avg', 'otif_on_time_score:avg', 'otif_in_full_score:avg'])
        self.assertEqual(groups[0], (10, 80.0, 80.0, 100.0))
        vendor.invalidate_recordset()
        self.assertEqual(vendor.otif_rate, 80.0)
        self.assertEqual(vendor.otif_scored_count, 10)
        new_order = self.env['purchase.order'].create({'partner_id': vendor.id})
        self.assertEqual(new_order.otif_vendor_rate, 80.0)

    def test_ac06_confirmed_date_locked(self):
        """Only purchasing managers can change a confirmed date, and the change is logged."""
        line = self._po(date(2026, 3, 10)).order_line
        self.assertTrue(line.with_user(self.buyer).otif_confirmed_locked)
        with self.assertRaises(AccessError):
            line.with_user(self.buyer).write({'otif_confirmed_date': date(2026, 3, 20)})
        self.assertFalse(line.with_user(self.manager).otif_confirmed_locked)
        line.with_user(self.manager).write({'otif_confirmed_date': date(2026, 3, 20)})
        self.assertEqual(line.otif_confirmed_date, date(2026, 3, 20))
        self.assertEqual(line.otif_date_log_ids.date_type, 'confirmed')
        self.assertEqual(line.otif_date_log_ids.user_id, self.manager)

    def test_buyer_sets_confirmed_date_before_confirmation(self):
        """Dates set by the buyer on the RFQ are kept when the order is confirmed."""
        order = self.env['purchase.order'].with_user(self.buyer).create({
            'partner_id': self.vendor.id,
            'order_line': [Command.create({'product_id': self.product.id, 'product_qty': 5,
                                           'date_planned': datetime(2026, 3, 10, 10)})],
        })
        order.order_line.date_planned = datetime(2026, 3, 11, 10)
        self.assertEqual(order.order_line.otif_requested_date, date(2026, 3, 11), 'Follows the RFQ expected date')
        order.order_line.otif_requested_date = date(2026, 3, 10)
        order.order_line.otif_confirmed_date = date(2026, 3, 12)
        order.button_confirm()
        self.assertEqual(order.order_line.otif_confirmed_date, date(2026, 3, 12))
        self.assertEqual(order.order_line.otif_requested_date, date(2026, 3, 10))

    def test_ac07_expediting_list(self):
        """Open lines get the right expediting status, are searchable by it and leave the list once received."""
        today = fields.Date.today()
        late = self._po(today - timedelta(days=2)).order_line
        due = self._po(today + timedelta(days=2)).order_line
        far = self._po(today + timedelta(days=30)).order_line
        slipped = self._po(today + timedelta(days=20)).order_line
        self._reschedule(slipped, today + timedelta(days=25))
        lines = late | due | far | slipped
        self.assertEqual(late.otif_expedite_status, 'late')
        self.assertEqual(late.otif_days_to_promise, -2)
        self.assertEqual(due.otif_expedite_status, 'due')
        self.assertEqual(far.otif_expedite_status, 'on_track')
        self.assertEqual(slipped.otif_expedite_status, 'slipped')
        Line = self.env['purchase.order.line'].with_user(self.buyer)
        self.assertEqual(Line.search([('id', 'in', lines.ids), ('otif_expedite_status', 'in', ['late'])]), late)
        self.assertEqual(Line.search([('id', 'in', lines.ids),
                                      ('otif_expedite_status', 'in', ['late', 'due', 'slipped'])]),
                         late | due | slipped)
        self.assertEqual(late.order_id.otif_late_line_count, 1)
        # Fully received lines leave the list.
        self._receive(late.order_id, 1000, today)
        self.assertFalse(Line.search([('id', '=', late.id), ('otif_expedite_status', 'in', ['late'])]))

    def test_reschedule_requires_a_change(self):
        """The reschedule wizard refuses to apply when no line gets a new date."""
        line = self._po(date(2026, 3, 10)).order_line
        action = line.action_otif_reschedule()
        wizard = self.env['purchase.otif.reschedule.wizard'].with_context(**action['context']).create(
            {'reason_id': self.reason.id})
        with self.assertRaises(UserError):
            wizard.action_apply()

    def test_rescore_with_new_tolerance(self):
        """Rescoring from the settings applies a new on-time tolerance to already scored lines."""
        order = self._po(date(2026, 3, 10))
        self._receive(order, 1000, date(2026, 3, 11))
        self.assertFalse(order.order_line.otif_on_time)
        self.company.otif_on_time_tolerance = 1
        settings = self.env['res.config.settings'].create({})
        settings.action_otif_rescore()
        self.assertTrue(order.order_line.otif_on_time)

    def test_service_lines_not_scored(self):
        """Service lines are not applicable for OTIF scoring."""
        service = self.env['product.product'].create({'name': 'OTIF Freight', 'type': 'service', 'purchase_ok': True})
        order = self._po(date(2026, 3, 10), qty=1, product=service)
        self.assertEqual(order.order_line.otif_state, 'na')

    def test_line_badge_keeps_result_after_receipt(self):
        """Once received, the line leaves the expediting list but its badge shows the OTIF result."""
        today = fields.Date.today()
        order = self._po(today - timedelta(days=5), qty=1000)
        line = order.order_line
        self.assertEqual((line.otif_status_label, line.otif_status_tone), ('Late', 'danger'))
        self.assertEqual(order.otif_late_line_count, 1)
        self._receive(order, 1000, today)
        self.assertEqual(line.otif_state, 'scored')
        self.assertFalse(line.otif_expedite_status)
        self.assertEqual(order.otif_late_line_count, 1, 'Received late still counts as a late line')
        self.assertEqual((line.otif_status_label, line.otif_status_tone), ('Late +5d', 'danger'))
        self.assertRecordValues(order, [{'otif_order_scored_count': 1, 'otif_order_ok_count': 0,
                                         'otif_order_rate': 0.0}])

    def test_line_badge_results(self):
        self.company.otif_qty_tolerance = 2.0
        ok = self._po(date(2026, 3, 10))
        self._receive(ok, 1000, date(2026, 3, 10))
        self.assertEqual((ok.order_line.otif_status_label, ok.order_line.otif_status_tone), ('OTIF', 'success'))
        short = self._po(date(2026, 3, 10))
        self._receive(short, 950, date(2026, 3, 12), backorder=False)
        self.assertEqual(short.order_line.otif_status_label, 'Late +2d · Short -5%')
        self.company.otif_early_limit = 3
        early = self._po(date(2026, 3, 10))
        self._receive(early, 1000, date(2026, 3, 1))
        self.assertEqual(early.order_line.otif_status_label, 'Early 9d')
        self.assertEqual((ok | short | early).mapped('otif_late_line_count'), [0, 1, 0],
                         'Only lines received after the promise date count as late')
        due = self._po(fields.Date.today() + timedelta(days=1))
        self.assertEqual((due.order_line.otif_status_label, due.order_line.otif_status_tone), ('Due Soon', 'warning'))

    def test_order_otif_result(self):
        order = self.env['purchase.order'].with_user(self.buyer).create({
            'partner_id': self.vendor.id,
            'order_line': [
                Command.create({'product_id': p.id, 'product_qty': 10, 'date_planned': datetime(2026, 3, 10, 10)})
                for p in (self.product, self.product_2)],
        })
        order.button_confirm()
        self._receive(order, 10, date(2026, 3, 10))
        order.order_line.filtered(lambda line: line.product_id == self.product_2).move_ids.write(
            {'date': datetime(2026, 3, 14, 12)})
        self.assertRecordValues(order, [{'otif_order_scored_count': 2, 'otif_order_ok_count': 1,
                                         'otif_order_rate': 50.0}])
        action = order.action_otif_view_order_analysis()
        self.assertEqual(self.env['purchase.order.line'].search(action['domain']), order.order_line)

    def test_line_added_to_confirmed_order_is_confirmed(self):
        """A line added after confirmation gets its expected date as confirmed date, like at confirmation."""
        order = self._po(date(2026, 3, 10))
        order.write({'order_line': [Command.create({
            'product_id': self.product_2.id, 'product_qty': 50, 'date_planned': datetime(2026, 3, 15, 10)})]})
        added = order.order_line.filtered(lambda line: line.product_id == self.product_2)
        self.assertRecordValues(added, [{'otif_confirmed_date': date(2026, 3, 15), 'otif_unconfirmed': False}])
        self.assertEqual(order.order_line[:1].otif_confirmed_date, date(2026, 3, 10), 'Existing line unchanged')

    def test_not_delivered_counts_in_vendor_score(self):
        """A line whose receipt is cancelled without delivery is scored on its promise date and lowers the
        vendor score, consistently with the OTIF analysis."""
        today = fields.Date.today()
        ok = self._po(today - timedelta(days=2))
        self._receive(ok, 1000, today - timedelta(days=2))
        missed = self._po(today - timedelta(days=4))
        missed.picking_ids.action_cancel()
        line = missed.order_line
        self.assertRecordValues(line, [{'otif_state': 'scored', 'otif_receipt_date': False, 'otif_ok': False,
                                        'otif_score_date': today - timedelta(days=4)}])
        self.assertEqual(line.otif_status_label, 'Not Delivered')
        self.vendor.invalidate_recordset()
        self.assertRecordValues(self.vendor, [{'otif_scored_count': 2, 'otif_rate': 50.0}])
        action = self.vendor.action_view_otif_analysis()
        self.assertEqual(self.env['purchase.order.line'].search(action['domain']), ok.order_line | line)
