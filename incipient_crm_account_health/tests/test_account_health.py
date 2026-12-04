from datetime import timedelta
from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import new_test_user, tagged
from odoo.tests.common import TransactionCase

from odoo.addons.incipient_crm_account_health.models.crm_account_health import CrmAccountHealth

# Orders every 14 days, the last one 35 days ago: rhythm sub-score 25, spend +100% (4 orders vs 2).
SLOWING = [35, 49, 63, 77, 91, 105]
ON_RHYTHM = [7, 21, 35, 49, 63, 77, 91, 105, 119, 133, 147, 161]


@tagged('post_install', '-at_install')
class TestAccountHealth(TransactionCase):

    @classmethod
    def setUpClass(cls):
        """Set up salespeople, a manager, a product and the health activity type, with tickets scoring off."""
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.health_use_tickets = False
        cls.today = fields.Date.context_today(cls.env['crm.account.health'])
        cls.salesman = new_test_user(cls.env, login='ah_salesman', groups='sales_team.group_sale_salesman')
        cls.salesman_2 = new_test_user(cls.env, login='ah_salesman_2', groups='sales_team.group_sale_salesman')
        cls.manager = new_test_user(cls.env, login='ah_manager', groups='sales_team.group_sale_manager')
        cls.product = cls.env['product.product'].create({'name': 'AH Valve', 'type': 'consu', 'list_price': 1000.0})
        cls.activity_type = cls.env.ref('incipient_crm_account_health.mail_activity_type_account_health')

    def _customer(self, name, days_ago, amount=1000.0, user=None):
        """Create a company customer with one confirmed order for each number of days ago."""
        partner = self.env['res.partner'].create({'name': name, 'is_company': True,
                                                  'user_id': (user or self.salesman).id})
        for days in days_ago:
            self._order(partner, days, amount)
        return partner

    def _order(self, partner, days_ago, amount=1000.0, user=None):
        """Create a confirmed order for ``partner`` dated ``days_ago`` days back."""
        order = self.env['sale.order'].create({
            'partner_id': partner.id,
            'user_id': (user or self.salesman).id,
            'order_line': [Command.create({'product_id': self.product.id, 'product_uom_qty': 1,
                                           'price_unit': amount, 'tax_ids': False})],
        })
        order.action_confirm()
        order.date_order = fields.Datetime.now() - timedelta(days=days_ago)
        return order

    def _overdue_invoice(self, partner, amount, days_overdue):
        """Create and post a customer invoice that has been due for ``days_overdue`` days."""
        invoice = self.env['account.move'].create({
            'move_type': 'out_invoice',
            'partner_id': partner.id,
            'invoice_date': self.today - timedelta(days=days_overdue),
            'invoice_date_due': self.today - timedelta(days=days_overdue),
            'invoice_line_ids': [Command.create({'product_id': self.product.id, 'quantity': 1,
                                                 'price_unit': amount, 'tax_ids': False})],
        })
        invoice.action_post()
        return invoice

    def _run(self, partners=None):
        """Run the health calculation for the test company, optionally limited to ``partners``."""
        self.env['crm.account.health']._compute_health_scores(self.company, partners)

    def _health(self, partner):
        """Return the health record of ``partner``."""
        return self.env['crm.account.health'].search([('partner_id', '=', partner.id)])

    def _set_previous(self, partner, score, band):
        """Simulate an earlier calculation stored on the customer."""
        health = self._health(partner)
        health.write({'state': 'scored', 'score': score, 'band': band, 'last_computed': fields.Datetime.now()})
        health.partner_id.activity_ids.unlink()
        return health

    def _health_activities(self, partner):
        """Return the account health review activities of ``partner``."""
        return partner.activity_ids.filtered(lambda a: a.activity_type_id == self.activity_type)

    def test_ac01_score_with_factor_breakdown(self):
        """A scored customer gets a factor breakdown adding up to the score, figures and a kept history."""
        partner = self._customer('AH Score', SLOWING)
        self._overdue_invoice(partner, 500.0, 20)
        self._run(partner)
        health = self._health(partner)
        self.assertEqual(health.state, 'scored')
        self.assertTrue(0 <= health.score <= 100)
        self.assertEqual(set(health.factor_ids.mapped('factor')), {'frequency', 'spend', 'overdue'})
        self.assertAlmostEqual(sum(health.factor_ids.mapped('contribution')), health.score, delta=0.5)
        self.assertAlmostEqual(sum(health.factor_ids.mapped('effective_weight')), 100.0, places=1)
        self.assertEqual(len(health.history_ids), 1)
        self.assertEqual(health.history_ids.factor_ids, health.factor_ids)
        self.assertEqual(health.order_count, 6)
        self.assertEqual(health.revenue_12m, 6000.0)
        self.assertEqual(health.overdue_amount, 500.0)
        self.assertEqual(health.overdue_days, 20)
        # A second run keeps the history.
        self._run(partner)
        self.assertEqual(len(health.history_ids), 2)
        self.assertEqual(health.trend, 'stable')

    def test_ac02_slowing_orders_lower_the_score(self):
        """A customer ordering later than its usual rhythm loses points on the Order Rhythm factor."""
        partner = self._customer('AH Slowing', SLOWING)
        self._run(partner)
        health = self._health(partner)
        rhythm = health.factor_ids.filtered(lambda f: f.factor == 'frequency')
        self.assertEqual(health.avg_order_interval, 14.0)
        self.assertEqual(health.days_since_last_order, 35)
        self.assertAlmostEqual(rhythm.subscore, 25.0)
        self.assertGreater(rhythm.points_lost, 0)
        # (25 * 30 + 100 * 30 + 100 * 25) / 85
        self.assertEqual(health.score, 74)
        self.assertIn('Order Rhythm', health.main_reasons)

    def test_ac03_band_drop_creates_activity_with_reasons(self):
        """Dropping a band schedules one review activity for the salesperson listing the main reasons."""
        partner = self._customer('AH Band Drop', SLOWING)
        self._run(partner)
        health = self._set_previous(partner, 72, 'healthy')
        self._overdue_invoice(partner, 3000.0, 60)
        self._run(partner)
        self.assertEqual(health.band, 'watch')
        self.assertEqual(health.previous_score, 72)
        self.assertEqual(health.previous_band, 'healthy')
        self.assertEqual(health.trend, 'down')
        activity = self._health_activities(partner)
        self.assertEqual(len(activity), 1)
        self.assertEqual(activity.user_id, self.salesman)
        self.assertIn('Healthy', activity.summary)
        self.assertIn('Watch', activity.summary)
        self.assertIn('Overdue Invoices', activity.note)
        self.assertIn('Order Rhythm', activity.note)
        self.assertTrue(health.last_history_id.alert_sent)

    def test_ac03_large_drop_within_band_alerts_once(self):
        """A large point drop within the same band alerts once and refreshes the open activity."""
        partner = self._customer('AH Big Drop', SLOWING)
        self._run(partner)
        self._set_previous(partner, 95, 'healthy')
        self._run(partner)
        self.assertEqual(len(self._health_activities(partner)), 1)
        # A further alert refreshes the open activity instead of adding a second one.
        self._set_previous(partner, 95, 'healthy')
        self._health(partner).partner_id.activity_schedule(
            'incipient_crm_account_health.mail_activity_type_account_health', user_id=self.salesman.id)
        self._run(partner)
        self.assertEqual(len(self._health_activities(partner)), 1)
        self.assertIn('95', self._health_activities(partner).summary)

    def test_ac04_stable_customer_no_alert(self):
        """A small score change within the band creates no alert."""
        partner = self._customer('AH Stable', SLOWING)
        self._run(partner)
        health = self._set_previous(partner, 80, 'healthy')
        self._run(partner)
        self.assertEqual(health.score, 74)
        self.assertEqual(health.score_change, -6)
        self.assertFalse(self._health_activities(partner))
        self.assertFalse(health.last_history_id.alert_sent)

    def test_ac05_helpdesk_missing_rebalances_weights(self):
        """Without Helpdesk the tickets factor is left out and the other weights are rebalanced."""
        self.company.health_use_tickets = True
        partner = self._customer('AH No Helpdesk', SLOWING)
        with patch.object(CrmAccountHealth, '_health_helpdesk_available', lambda self: False):
            self._run(partner)
        health = self._health(partner)
        self.assertNotIn('tickets', health.factor_ids.mapped('factor'))
        rhythm = health.factor_ids.filtered(lambda f: f.factor == 'frequency')
        self.assertAlmostEqual(rhythm.effective_weight, 30 / 85 * 100, places=1)
        self.assertAlmostEqual(sum(health.factor_ids.mapped('effective_weight')), 100.0, places=1)
        self.assertEqual(health.score, 74)

    def test_ac06_new_customer_not_enough_history(self):
        """A customer with too few orders is marked as not enough history, without score, band or alert."""
        partner = self._customer('AH New', [5, 20])
        self._run(partner)
        health = self._health(partner)
        self.assertEqual(health.state, 'insufficient')
        self.assertFalse(health.band)
        self.assertFalse(health.factor_ids)
        self.assertEqual(health.revenue_at_risk, 0.0)
        self.assertEqual(partner.health_state, 'insufficient')
        self.assertFalse(self._health_activities(partner))

    def test_scenario1_regular_customer_is_healthy(self):
        """A customer ordering on its usual rhythm scores 100, is healthy and gets no alert."""
        partner = self._customer('AH Regular', ON_RHYTHM)
        self._run(partner)
        health = self._health(partner)
        self.assertEqual(health.score, 100)
        self.assertEqual(health.band, 'healthy')
        self.assertEqual(health.revenue_at_risk, 0.0)
        self.assertFalse(self._health_activities(partner))
        self.assertEqual(partner.health_score, 100)
        self.assertEqual(partner.health_band, 'healthy')

    def test_scenario2_band_limits(self):
        """Scores map to the configured bands and inconsistent band thresholds are refused."""
        Health = self.env['crm.account.health']
        self.assertEqual(Health._band_for_score(100, self.company), 'healthy')
        self.assertEqual(Health._band_for_score(70, self.company), 'healthy')
        self.assertEqual(Health._band_for_score(69, self.company), 'watch')
        self.assertEqual(Health._band_for_score(40, self.company), 'watch')
        self.assertEqual(Health._band_for_score(39, self.company), 'at_risk')
        self.assertEqual(Health._band_for_score(0, self.company), 'at_risk')
        self.company.health_band_healthy = 80
        self.assertEqual(Health._band_for_score(70, self.company), 'watch')
        with self.assertRaises(ValidationError):
            self.company.health_band_watch = 90

    def test_scenario3_stopped_ordering_and_overdue_is_at_risk(self):
        """A customer that stopped ordering and has large overdue invoices is at risk and alerted."""
        partner = self._customer('AH Stopped', [200, 214, 228, 242, 256], amount=2000.0)
        self._overdue_invoice(partner, 8000.0, 100)
        self._run(partner)
        health = self._health(partner)
        self.assertEqual(health.band, 'at_risk')
        self.assertEqual(health.revenue_at_risk, 10000.0)
        activity = self._health_activities(partner)
        self.assertEqual(len(activity), 1)
        self.assertIn('Order Rhythm', activity.note)
        self.assertIn('Overdue Invoices', activity.note)

    def test_scenario4_helpdesk_complaints(self):
        """Open complaint tickets lower the support tickets factor (requires Helpdesk)."""
        if 'helpdesk.ticket' not in self.env:
            self.skipTest('Helpdesk is not installed')
        self.company.health_use_tickets = True
        partner = self._customer('AH Complaints', ON_RHYTHM)
        team = self.env['helpdesk.team'].create({'name': 'AH Support'})
        complaint = self.env['helpdesk.tag'].create({'name': 'Complaint'})
        self.env['helpdesk.ticket'].create([{
            'name': f'Damaged delivery {i}', 'team_id': team.id, 'partner_id': partner.id,
            'tag_ids': [Command.link(complaint.id)]} for i in range(3)])
        self._run(partner)
        health = self._health(partner)
        tickets = health.factor_ids.filtered(lambda f: f.factor == 'tickets')
        self.assertEqual(health.open_ticket_count, 3)
        self.assertEqual(health.complaint_count, 3)
        self.assertEqual(tickets.subscore, 0.0)
        self.assertEqual(health.score, 85)
        self.assertIn('Support Tickets', health.main_reasons)

    def test_seasonal_customer_compares_last_year(self):
        """A seasonal customer's recent spend is compared with the same period last year."""
        partner = self._customer('AH Seasonal', [10, 30, 50, 120, 150])
        self._order(partner, 380, 5000.0)
        self._run(partner)
        spend = self._health(partner).factor_ids.filtered(lambda f: f.factor == 'spend')
        self.assertEqual(spend.subscore, 100.0)
        partner.health_seasonal = True
        self._run(partner)
        health = self._health(partner)
        spend = health.factor_ids.filtered(lambda f: f.factor == 'spend')
        self.assertEqual(health.spend_previous, 5000.0)
        self.assertAlmostEqual(spend.subscore, 60.0)
        self.assertIn('last year', spend.value_display)

    def test_account_manager_fallback_and_inactive(self):
        """The latest order's salesperson is the fallback manager; customers without recent sales become inactive."""
        partner = self._customer('AH No Salesperson', ON_RHYTHM[:4])
        partner.user_id = False
        self._order(partner, 3, user=self.salesman_2)
        self._run(partner)
        health = self._health(partner)
        self.assertEqual(health.user_id, self.salesman_2)
        self.env['sale.order'].search([('partner_id', '=', partner.id)]).date_order = \
            fields.Datetime.now() - timedelta(days=500)
        self._run(partner)
        self.assertEqual(health.state, 'inactive')
        self.assertFalse(health.band)

    def test_security(self):
        """Salespeople see only their customers' health; only managers may recalculate every customer."""
        mine = self._customer('AH Mine', ON_RHYTHM)
        other = self._customer('AH Other', ON_RHYTHM, user=self.salesman_2)
        self._run(mine | other)
        Health = self.env['crm.account.health']
        visible = Health.with_user(self.salesman).search([('partner_id', 'in', (mine | other).ids)])
        self.assertEqual(visible.partner_id, mine)
        self.assertEqual(Health.with_user(self.manager).search_count([('partner_id', 'in', (mine | other).ids)]), 2)
        with self.assertRaises(AccessError):
            visible.with_user(self.salesman).write({'user_id': self.salesman_2.id})
        with self.assertRaises(AccessError):
            Health.with_user(self.salesman).action_recompute_all()
        # The list header button sends the selected ids (possibly none).
        action = Health.with_user(self.manager).browse(visible.ids).action_recompute_all()
        self.assertEqual(action['tag'], 'soft_reload')
        self.assertEqual(len(self._health(other).history_ids), 2)
        mine.with_user(self.salesman).action_compute_account_health()
        self.assertEqual(len(self._health(mine).history_ids), 3)
