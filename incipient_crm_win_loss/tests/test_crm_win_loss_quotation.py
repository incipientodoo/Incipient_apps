from odoo import Command
from odoo.tests import Form, tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install')
class TestCrmWinLossQuotation(TransactionCase):

    @classmethod
    def setUpClass(cls):
        """Create a customer, a product, a competitor and an opportunity facing it."""
        super().setUpClass()
        cls.partner = cls.env['res.partner'].create({'name': 'WL Customer'})
        cls.product = cls.env['product.product'].create({'name': 'WL Valve', 'list_price': 1.0, 'taxes_id': False})
        cls.rival = cls.env['crm.competitor'].create({'name': 'Rival Co'})
        cls.reason = cls.env['crm.lost.reason'].create({'name': 'Price'})
        cls.lead = cls.env['crm.lead'].create({
            'name': 'WL Quoted Opportunity', 'type': 'opportunity', 'partner_id': cls.partner.id,
            'expected_revenue': 9000.0,
            'competitor_line_ids': [Command.create({'competitor_id': cls.rival.id, 'price': 10500.0})],
        })

    def _quotation(self, amount):
        """Create a quotation of the given untaxed amount linked to the opportunity."""
        return self.env['sale.order'].create({
            'partner_id': self.partner.id, 'opportunity_id': self.lead.id,
            'order_line': [Command.create({'product_id': self.product.id, 'product_uom_qty': 1,
                                           'price_unit': amount, 'tax_ids': False})],
        })

    def test_expected_revenue_without_quotation(self):
        """Without a quotation our price is the expected revenue."""
        self.assertEqual(self.lead.win_loss_amount_source, 'expected_revenue')
        self.assertEqual(self.lead.win_loss_amount, 9000.0)

    def test_price_gap_uses_quotation_total(self):
        """The price gap uses the quotation total, even after it is cancelled."""
        order = self._quotation(11000.0)
        self.env['crm.lead.lost'].create({
            'lead_ids': self.lead.ids, 'lost_reason_id': self.reason.id, 'lost_competitor_id': self.rival.id,
        }).action_lost_reason_apply()
        self.assertRecordValues(self.lead, [{
            'win_loss_amount_source': 'quotation', 'win_loss_order_id': order.id, 'win_loss_amount': 11000.0,
            'price_gap': 500.0, 'has_price_gap': True}])
        # A quotation cancelled after the loss still is the price we offered.
        order._action_cancel()
        self.assertEqual(self.lead.win_loss_order_id, order)
        self.assertEqual(self.lead.price_gap, 500.0)
        report = self.env['crm.win.loss.report'].search([('lead_id', '=', self.lead.id)])
        self.assertEqual(report.amount, 11000.0)
        self.assertEqual(report.price_gap, 500.0)

    def test_confirmed_order_preferred(self):
        """A confirmed order is preferred over newer open quotations as our price."""
        self._quotation(12000.0)
        confirmed = self._quotation(11500.0)
        confirmed.action_confirm()
        self._quotation(13000.0)
        self.assertEqual(self.lead.win_loss_order_id, confirmed)
        self.assertEqual(self.lead.win_loss_amount, 11500.0)

    def test_edit_opportunity_form_with_quotations(self):
        """Editing the opportunity form recomputes our price on new records (onchange) without crashing."""
        self._quotation(12000.0)
        latest = self._quotation(11000.0)
        with Form(self.lead) as form:
            form.expected_revenue = 15000.0
            self.assertEqual(form.win_loss_amount_source, 'quotation')
        self.assertEqual(self.lead.expected_revenue, 15000.0)
        self.assertEqual(self.lead.win_loss_order_id, latest)
        self.assertEqual(self.lead.win_loss_amount, 11000.0)

    def test_edit_opportunity_form_without_quotation(self):
        """Editing the expected revenue on the form updates our price when no quotation is linked."""
        with Form(self.lead) as form:
            form.expected_revenue = 9500.0
            self.assertEqual(form.win_loss_amount, 9500.0)
        self.assertEqual(self.lead.win_loss_amount_source, 'expected_revenue')
