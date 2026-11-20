from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, HttpCase, new_test_user, tagged
from odoo.tools import mute_logger

from odoo.addons.payment.tests.common import PaymentCommon
from odoo.addons.sale.tests.common import SaleCommon

# 1x1 transparent PNG, a valid portal signature image.
SIGNATURE = ('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==')


class SaleOrderVersionCommon(SaleCommon):

    @classmethod
    def setUpClass(cls):
        """Enable discounts, set the version suffix and create the products and salespeople used by the tests."""
        super().setUpClass()
        cls._enable_discounts()
        cls.env.company.sale_version_suffix = '-R'
        cls.widget = cls.env['product.product'].create({
            'name': 'SV Control Panel', 'type': 'consu', 'list_price': 1000.0, 'taxes_id': [Command.clear()],
        })
        cls.cable = cls.env['product.product'].create({
            'name': 'SV Cable Kit', 'type': 'consu', 'list_price': 50.0, 'taxes_id': [Command.clear()],
        })
        cls.salesman = new_test_user(cls.env, login='sv_salesman', groups='sales_team.group_sale_salesman')
        cls.other_salesman = new_test_user(cls.env, login='sv_other', groups='sales_team.group_sale_salesman')

    def _quotation(self, **vals):
        """$10,000 quotation: 10 control panels at $1,000."""
        return self.env['sale.order'].create(dict({
            'partner_id': self.partner.id,
            'order_line': [Command.create({'product_id': self.widget.id, 'product_uom_qty': 10.0,
                                           'price_unit': 1000.0})],
        }, **vals))

    def _new_version(self, order, reason="Customer requested 5% discount", category=False):
        """Create a new version of `order` through the wizard and return it."""
        wizard = self.env['sale.order.version.wizard'].with_context(
            default_order_id=order.id, default_mode='version').create({
                'reason': reason, 'reason_category_id': category and category.id})
        wizard.action_confirm()
        return order.current_version_id

    def _amend(self, order, reason="Customer needs 2 more panels"):
        """Start an amendment of `order` through the wizard and return the amendment version."""
        self.env['sale.order.version.wizard'].with_context(
            default_order_id=order.id, default_mode='amendment').create({'reason': reason}).action_confirm()
        return order.current_version_id


@tagged('post_install', '-at_install')
class TestSaleOrderVersion(SaleOrderVersionCommon):

    def test_ac01_new_version_freezes_previous(self):
        """A new version renames the quotation, resets it to draft and freezes the previous version's snapshot."""
        order = self._quotation()
        base = order.name
        self.assertEqual(order.amount_total, 10000.0)
        order.action_quotation_sent()
        rev2 = self._new_version(order)

        rev1 = order.version_ids.filtered(lambda v: v.version_number == 1)
        self.assertEqual(order.name, base + '-R2')
        self.assertEqual(order.current_version_number, 2)
        self.assertEqual(order.state, 'draft', "The new version is a fresh quotation")
        self.assertEqual((rev2.version_number, rev2.name, rev2.reason, rev2.is_current),
                         (2, base + '-R2', "Customer requested 5% discount", True))
        self.assertFalse(rev1.is_current)
        self.assertEqual(rev1.name, base)
        self.assertEqual(rev1.reason, "Initial version")
        self.assertEqual(rev1.amount_total, 10000.0)
        self.assertEqual(len(rev1.line_ids), 1)
        self.assertEqual(rev1.line_ids.product_uom_qty, 10.0)
        self.assertEqual(rev1.line_ids.source_line_id, order.order_line.id)

    def test_ac02_compare_shows_discount_and_difference(self):
        """The comparison shows the changed discount and the total difference between two versions."""
        order = self._quotation()
        rev2 = self._new_version(order)
        order.order_line.discount = 5.0
        self.assertEqual(order.amount_total, 9500.0)
        rev1 = order.version_ids.filtered(lambda v: v.version_number == 1)

        values = self.env['sale.order.version']._compare(rev1, rev2)
        self.assertEqual(len(values['rows']), 1)
        row = values['rows'][0]
        self.assertEqual(row['status'], 'changed')
        self.assertIn('discount', row['changed'])
        self.assertNotIn('product_uom_qty', row['changed'])
        total = next(t for t in values['totals'] if t['a'] == 10000.0)
        self.assertEqual((total['b'], total['difference']), (9500.0, -500.0))

        wizard = Form(self.env['sale.order.version.compare'].with_context(
            **order.action_open_version_compare()['context']))
        self.assertEqual(wizard.version_a_id, rev1)
        self.assertEqual(wizard.version_b_id, rev2)
        self.assertRegex(str(wizard.comparison_html), r'-\$\s?500\.00')
        self.assertIn('Changed', wizard.comparison_html)

    def test_search_versions_by_rev_label(self):
        """Versions can be searched by "Rev N" label variants and by reference."""
        order = self._quotation()
        rev2 = self._new_version(order)
        rev1 = order.version_ids - rev2
        Version = self.env['sale.order.version']
        self.assertEqual(Version.search([('order_id', '=', order.id), ('display_name', 'ilike', "Rev 1")]), rev1)
        self.assertEqual(Version.search([('order_id', '=', order.id), ('display_name', 'ilike', "rev2")]), rev2)
        self.assertEqual(Version.search([('order_id', '=', order.id), ('display_name', 'ilike', "REV. 2")]), rev2)
        self.assertEqual(Version.search([('order_id', '=', order.id), ('display_name', 'ilike', '-R2')]), rev2)

    def test_compare_added_and_removed_lines(self):
        """The comparison reports removed and added lines."""
        order = self._quotation()
        self._new_version(order)
        order.write({'order_line': [
            Command.delete(order.order_line.id),
            Command.create({'product_id': self.cable.id, 'product_uom_qty': 4.0, 'price_unit': 50.0}),
        ]})
        rev1, rev2 = order.version_ids.sorted('version_number')
        statuses = {row['label']: row['status'] for row in self.env['sale.order.version']._compare(rev1, rev2)['rows']}
        self.assertEqual(statuses, {'SV Control Panel': 'removed', 'SV Cable Kit': 'added'})

    def test_compare_version_with_itself(self):
        """Comparing a version with itself shows no differences."""
        order = self._quotation()
        rev2 = self._new_version(order)
        rev1 = order.version_ids - rev2
        for version in (rev1, rev2):
            values = self.env['sale.order.version']._compare(version, version)
            self.assertFalse(values['rows'])
            self.assertFalse(values['has_changes'])
        self.assertIn('No differences', self.env['sale.order.version']._render_comparison(rev1, rev1))

    def test_ac06_old_versions_locked(self):
        """Frozen versions and their lines cannot be edited or deleted."""
        order = self._quotation()
        self._new_version(order)
        rev1 = order.version_ids.filtered(lambda v: v.version_number == 1)
        with self.assertRaises(UserError):
            rev1.reason = "Rewritten history"
        with self.assertRaises(UserError):
            rev1.line_ids.product_uom_qty = 99.0
        with self.assertRaises(UserError):
            rev1.unlink()
        with self.assertRaises(AccessError):
            rev1.with_user(self.salesman).check_access('write')

    def test_br02_numbers_increase_and_never_reused(self):
        """Version numbers increase without reuse and follow the configured suffix."""
        order = self._quotation()
        for _i in range(3):
            self._new_version(order, reason="Round %s" % _i)
        self.assertEqual(sorted(order.version_ids.mapped('version_number')), [1, 2, 3, 4])
        self.assertTrue(order.name.endswith('-R4'))
        self.assertEqual(order.version_ids.filtered('is_current').version_number, 4)
        # The suffix is configurable (BR-04).
        self.env.company.sale_version_suffix = '/V'
        self._new_version(order, reason="Round 5")
        self.assertEqual(order.name, order.version_base_name + '/V5')

    def test_br03_reason_is_mandatory(self):
        """A new version needs a reason, prefilled from the reason category in the wizard."""
        order = self._quotation()
        with self.assertRaises(UserError):
            order._create_new_version('   ')
        wizard = Form(self.env['sale.order.version.wizard'].with_context(
            default_order_id=order.id, default_mode='version'))
        reason_category = self.env.ref('incipient_sale_order_versioning.reason_price_change')
        wizard.reason_category_id = reason_category
        self.assertEqual(wizard.reason, reason_category.name, "The category prefills the reason")
        self.assertEqual(wizard.next_version_name, order.name + '-R2')

    def test_fr01_new_version_only_on_quotations(self):
        """A confirmed order cannot get a new version."""
        order = self._quotation()
        order.action_confirm()
        with self.assertRaises(UserError):
            order.action_open_new_version_wizard()
        with self.assertRaises(UserError):
            order._create_new_version("Too late")

    def test_new_version_clears_previous_signature(self):
        """A new version drops the signature and acceptance of the previous one."""
        order = self._quotation(require_payment=True, prepayment_percent=1.0)
        order.write({'signature': SIGNATURE, 'signed_by': 'Jane Buyer'})
        self.assertTrue(order.current_version_id.is_accepted, "A portal signature records the accepted version")
        self._new_version(order, reason="Customer asked for another option after signing")
        self.assertFalse(order.signature)
        self.assertFalse(order.current_version_id.is_accepted)

    def test_scenario_three_versions_customer_accepts_rev3(self):
        """After three versions, the signed Rev 3 is recorded as accepted and confirmed."""
        order = self._quotation()
        self._new_version(order, reason="Discount")
        order.order_line.discount = 5.0
        self._new_version(order, reason="Add cables")
        order.order_line = [Command.create({'product_id': self.cable.id, 'product_uom_qty': 10.0})]
        order.write({'signature': SIGNATURE, 'signed_by': 'Jane Buyer'})
        order.action_confirm()

        rev3 = order.current_version_id
        self.assertEqual(rev3.version_number, 3)
        self.assertEqual(order.accepted_version_id, rev3)
        self.assertEqual(order.confirmed_version_id, rev3)
        self.assertEqual((rev3.acceptance_method, rev3.accepted_by), ('signature', 'Jane Buyer'))
        self.assertEqual(order.confirmed_from_label, "Confirmed from Rev 3")
        # The intermediate version keeps its change summary versus Rev 1.
        rev2 = order.version_ids.filtered(lambda v: v.version_number == 2)
        self.assertIn('Discount', rev2.change_summary)

    def test_manual_confirmation_records_accepted_version(self):
        """A manual confirmation records the current version as accepted manually."""
        order = self._quotation()
        order.action_confirm()
        self.assertEqual(order.confirmed_version_id.version_number, 1)
        self.assertEqual(order.confirmed_version_id.acceptance_method, 'manual')
        self.assertEqual(order.confirmed_from_label, "Confirmed from Rev 1")

    def test_ac05_change_after_confirmation_requires_reason(self):
        """Confirmed order lines change only through an amendment, which records the reason and differences."""
        order = self._quotation()
        order.action_confirm()
        line = order.order_line
        with self.assertRaises(UserError):
            order.write({'order_line': [Command.update(line.id, {'product_uom_qty': 12.0})]})
        with self.assertRaises(UserError):
            order.write({'order_line': [Command.create({'product_id': self.cable.id})]})
        with self.assertRaises(UserError):
            order.write({'order_line': [Command.delete(line.id)]})
        # Unchanged values and descriptions are not commercial changes.
        order.write({'order_line': [Command.update(line.id, {'product_uom_qty': 10.0, 'name': 'Panel, grey'})]})

        amendment = self._amend(order)
        self.assertTrue(order.amendment_in_progress)
        self.assertEqual((amendment.kind, amendment.version_number), ('amendment', 2))
        self.assertEqual(order.name, order.version_base_name, "Confirmed orders keep their number")
        order.write({'order_line': [Command.update(line.id, {'product_uom_qty': 12.0})]})
        order.action_finish_amendment()

        self.assertFalse(order.amendment_in_progress)
        self.assertIn('Changed', amendment.change_summary)
        rev1 = order.version_ids.filtered(lambda v: v.version_number == 1)
        row = self.env['sale.order.version']._compare(rev1, amendment)['rows'][0]
        self.assertEqual((row['a']['product_uom_qty'], row['b']['product_uom_qty']), (10.0, 12.0))
        self.assertIn('Customer needs 2 more panels', order.message_ids[0].body + order.message_ids[1].body)
        # Locked again once the amendment is recorded.
        with self.assertRaises(UserError):
            order.write({'order_line': [Command.update(line.id, {'product_uom_qty': 15.0})]})

    def test_amendment_preconditions(self):
        """Amendments are refused on quotations, locked orders and orders already being amended."""
        order = self._quotation()
        with self.assertRaises(UserError):
            order._start_amendment("Not confirmed")
        order.action_confirm()
        order.action_lock()
        with self.assertRaises(UserError):
            order.action_open_amend_wizard()
        order.action_unlock()
        self._amend(order)
        with self.assertRaises(UserError):
            order._start_amendment("Twice")

    def test_fr09_print_any_version(self):
        """Any version can be printed, superseded ones with their frozen amounts."""
        order = self._quotation()
        self._new_version(order)
        order.order_line.discount = 5.0
        for version in order.version_ids:
            html = self.env['ir.actions.report']._render_qweb_html(
                'incipient_sale_order_versioning.action_report_sale_order_version', version.ids)[0].decode()
            self.assertIn(version.name, html)
        rev1 = order.version_ids.filtered(lambda v: v.version_number == 1)
        html = self.env['ir.actions.report']._render_qweb_html(
            'incipient_sale_order_versioning.action_report_sale_order_version', rev1.ids)[0].decode()
        self.assertIn('Superseded version', html)
        self.assertIn('10,000.00', html)

    def test_copy_starts_a_new_history(self):
        """A duplicated order starts without versions or version suffix."""
        order = self._quotation()
        self._new_version(order)
        duplicate = order.copy()
        self.assertFalse(duplicate.version_ids)
        self.assertEqual(duplicate.current_version_number, 1)
        self.assertNotIn('-R', duplicate.name)

    def test_salesman_full_flow(self):
        """A salesperson without accounting rights versions, confirms, amends and compares."""
        order = self._quotation(user_id=self.salesman.id).with_user(self.salesman)
        self._new_version(order)
        order.order_line.discount = 5.0
        order.action_confirm()
        self.assertEqual(order.confirmed_from_label, "Confirmed from Rev 2")
        self._amend(order)
        order.write({'order_line': [Command.update(order.order_line.id, {'product_uom_qty': 12.0})]})
        order.action_finish_amendment()
        self.assertEqual(len(order.version_ids), 3)
        wizard = Form(self.env['sale.order.version.compare'].with_user(self.salesman).with_context(
            **order.action_open_version_compare()['context']))
        self.assertIn('Changed', wizard.comparison_html)

    def test_salesman_access_own_versions_only(self):
        """Salespeople limited to their own documents do not see other people's versions."""
        order = self._quotation(user_id=self.salesman.id)
        order_as_salesman = order.with_user(self.salesman)
        self._new_version(order_as_salesman)
        self.assertEqual(len(order_as_salesman.version_ids), 2)
        versions = self.env['sale.order.version'].with_user(self.other_salesman).search(
            [('order_id', '=', order.id)])
        self.assertFalse(versions, "Own-documents salespeople do not see other people's versions")


@tagged('post_install', '-at_install')
class TestSaleOrderVersionPayment(PaymentCommon, SaleOrderVersionCommon):

    def test_online_payment_records_accepted_version(self):
        """An online payment confirms the order and records the current version as accepted by payment."""
        order = self._quotation(require_payment=True, prepayment_percent=1.0)
        self._new_version(order)
        self.currency = order.currency_id
        self.amount = order.amount_total
        tx = self._create_transaction(flow='redirect', sale_order_ids=[order.id], state='done',
                                      partner_id=order.partner_id.id)
        tx._check_amount_and_confirm_order()
        self.assertEqual(order.state, 'sale')
        self.assertEqual(order.confirmed_version_id.version_number, 2)
        self.assertEqual(order.confirmed_version_id.acceptance_method, 'payment')


@tagged('post_install', '-at_install')
class TestSaleOrderVersionPortal(HttpCase, SaleOrderVersionCommon):

    @mute_logger('odoo.http')
    def test_ac03_ac04_portal_shows_latest_and_records_signature(self):
        """The portal shows the latest version and its signature records it as accepted and confirmed."""
        order = self._quotation(require_signature=True, require_payment=False)
        order.action_quotation_sent()
        self._new_version(order)
        order.order_line.discount = 5.0
        order.action_quotation_sent()

        response = self.url_open(order.get_portal_url())
        self.assertEqual(response.status_code, 200)
        self.assertIn(order.version_base_name + '-R2', response.text)

        result = self.make_jsonrpc_request(f'/my/orders/{order.id}/accept', {
            'access_token': order.access_token, 'name': 'Jane Buyer', 'signature': SIGNATURE,
        })
        self.assertFalse(result.get('error'), result)
        order.invalidate_recordset()
        self.assertEqual(order.state, 'sale')
        self.assertEqual(order.confirmed_from_label, "Confirmed from Rev 2")
        self.assertEqual(order.accepted_version_id.acceptance_method, 'signature')
        self.assertEqual(order.accepted_version_id.accepted_by, 'Jane Buyer')
