from psycopg2 import IntegrityError

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, new_test_user, tagged
from odoo.tests.common import TransactionCase
from odoo.tools import mute_logger


@tagged('post_install', '-at_install')
class TestCrmWinLoss(TransactionCase):

    @classmethod
    def setUpClass(cls):
        """Create salespeople, a manager, a sales team, stages, competitors and reasons for the win/loss tests."""
        super().setUpClass()
        cls.currency = cls.env.company.currency_id
        cls.salesman = new_test_user(cls.env, login='wl_salesman', groups='sales_team.group_sale_salesman')
        cls.salesman_2 = new_test_user(cls.env, login='wl_salesman_2', groups='sales_team.group_sale_salesman')
        cls.manager = new_test_user(cls.env, login='wl_manager', groups='sales_team.group_sale_manager')
        cls.team = cls.env['crm.team'].create({'name': 'WL Team'})
        cls.stage_new = cls.env['crm.stage'].create({'name': 'WL New', 'sequence': 1})
        cls.stage_won = cls.env['crm.stage'].create({'name': 'WL Won', 'sequence': 70, 'is_won': True})
        cls.rival = cls.env['crm.competitor'].create({'name': 'Rival Co', 'website': 'https://rival.example'})
        cls.other = cls.env['crm.competitor'].create({'name': 'Other Corp'})
        cls.categ = cls.env['product.category'].create({'name': 'WL Valves'})
        cls.reason_price = cls.env['crm.lost.reason'].create({'name': 'Price'})
        cls.win_lead_time = cls.env.ref('incipient_crm_win_loss.win_reason_lead_time')

    def _opportunity(self, name='WL Opportunity', revenue=11000.0, competitors=None, user=None):
        """Create an opportunity for a salesperson with the given expected revenue and competitor prices."""
        return self.env['crm.lead'].with_user(user or self.salesman).create({
            'name': name, 'type': 'opportunity', 'expected_revenue': revenue, 'stage_id': self.stage_new.id,
            'user_id': (user or self.salesman).id, 'team_id': self.team.id, 'product_categ_id': self.categ.id,
            'competitor_line_ids': [
                Command.create({'competitor_id': c.id, 'price': p}) for c, p in (competitors or [])
            ],
        })

    def _win(self, lead, reason=None):
        """Mark the opportunity won through the win reason wizard."""
        action = lead.action_set_won_rainbowman()
        self.assertEqual(action['res_model'], 'crm.lead.win')
        wizard = self.env['crm.lead.win'].with_user(lead.env.user).with_context(**action['context']).create({
            'win_reason_id': (reason or self.win_lead_time).id})
        return wizard.action_win_reason_apply()

    def _lose(self, lead, reason=None, competitor=None, price=0.0):
        """Mark the opportunity lost through the lost wizard, optionally naming the winning competitor."""
        wizard = self.env['crm.lead.lost'].with_user(lead.env.user).create({
            'lead_ids': lead.ids, 'lost_reason_id': (reason or self.reason_price).id,
            'lost_competitor_id': competitor and competitor.id, 'lost_competitor_price': price})
        return wizard.action_lost_reason_apply()

    def test_ac01_competitor_on_opportunity_and_history(self):
        """A competitor added to an opportunity appears in its history and opportunities list."""
        lead = self._opportunity()
        lead.write({'competitor_line_ids': [Command.create({'competitor_id': self.rival.id, 'price': 10500.0})]})
        self.assertEqual(lead.competitor_line_ids.competitor_id, self.rival)
        self.assertEqual(lead.competitor_line_ids.price, 10500.0)
        self.assertEqual(lead.competitor_line_ids.currency_id, self.currency)
        self.rival.invalidate_recordset()
        self.assertEqual(self.rival.deal_count, 1)
        self.assertEqual(self.rival.open_count, 1)
        self.assertIn(lead, self.rival.line_ids.lead_id)
        action = self.rival.action_view_opportunities()
        self.assertIn(lead, self.env['crm.lead'].with_context(**action['context']).search(action['domain']))

    def test_ac02_win_reason_required(self):
        """An opportunity cannot be marked won, by button or stage, without a win reason."""
        lead = self._opportunity()
        # The Won button asks for a reason instead of closing the opportunity.
        action = lead.action_set_won_rainbowman()
        self.assertEqual(action['res_model'], 'crm.lead.win')
        self.assertEqual(lead.won_status, 'pending')
        # Any other way to reach a won stage is blocked.
        with self.assertRaises(UserError):
            lead.action_set_won()
        with self.assertRaises(UserError):
            lead.write({'stage_id': self.stage_won.id})
        with self.assertRaisesRegex(AssertionError, 'win_reason_id is a required field'):
            with Form(self.env['crm.lead.win'].with_context(**action['context'])) as wizard:
                wizard.win_reason_id = self.env['crm.win.reason']
        self.assertEqual(lead.won_status, 'pending')

    def test_scenario_won_with_two_competitors(self):
        """A won deal with two competitors is reported once per competitor and with a 100% win rate."""
        lead = self._opportunity(competitors=[(self.rival, 10500.0), (self.other, 12000.0)])
        res = self._win(lead)
        self.assertEqual(res['effect']['type'], 'rainbow_man')
        self.assertEqual(lead.won_status, 'won')
        self.assertEqual(lead.win_reason_id, self.win_lead_time)
        report = self.env['crm.win.loss.report'].search([('lead_id', '=', lead.id)])
        self.assertRecordValues(report, [{'won_status': 'won', 'win_reason_id': self.win_lead_time.id,
                                          'competitor_count': 2, 'win_rate': 100.0}])
        rows = self.env['crm.competitor.report'].search([('lead_id', '=', lead.id)])
        self.assertEqual(rows.competitor_id, self.rival | self.other)
        self.assertEqual(set(rows.mapped('won_status')), {'won'})

    def test_ac03_loss_with_competitor_in_reports(self):
        """A loss to a competitor is recorded on the opportunity, both reports and the competitor history."""
        lead = self._opportunity(competitors=[(self.rival, 10500.0)])
        self._lose(lead, competitor=self.rival)
        self.assertEqual(lead.won_status, 'lost')
        self.assertRecordValues(lead, [{'lost_reason_id': self.reason_price.id, 'lost_competitor_id': self.rival.id}])
        report = self.env['crm.win.loss.report'].search([('lead_id', '=', lead.id)])
        self.assertRecordValues(report, [{'won_status': 'lost', 'lost_reason_id': self.reason_price.id,
                                          'lost_competitor_id': self.rival.id}])
        row = self.env['crm.competitor.report'].search([('lead_id', '=', lead.id)])
        self.assertRecordValues(row, [{'competitor_id': self.rival.id, 'is_winner': True,
                                       'lost_reason_id': self.reason_price.id}])
        self.rival.invalidate_recordset()
        self.assertEqual((self.rival.lost_count, self.rival.lost_to_count), (1, 1))

    def test_ac04_win_rate_by_competitor(self):
        """4 wins out of 10 deals give a 40% win rate by competitor, category, salesperson, team and month."""
        for i in range(10):
            lead = self._opportunity(name=f'WL Deal {i}', competitors=[(self.rival, 0.0)])
            self._win(lead) if i < 4 else self._lose(lead)
        groups = self.env['crm.competitor.report']._read_group(
            [('competitor_id', '=', self.rival.id)], ['competitor_id'], ['nbr_deals:sum', 'won_count:sum',
                                                                        'lost_count:sum', 'win_rate:avg'])
        self.assertEqual(groups, [(self.rival, 10, 4, 6, 40.0)])
        self.rival.invalidate_recordset()
        self.assertEqual((self.rival.won_count, self.rival.lost_count), (4, 6))
        self.assertAlmostEqual(self.rival.win_rate, 40.0)
        # The same opportunities report a 40% win rate by category, salesperson and team.
        for groupby in ('product_categ_id', 'user_id', 'team_id', 'date_closed:month'):
            [(_group, win_rate)] = self.env['crm.win.loss.report']._read_group(
                [('team_id', '=', self.team.id)], [groupby], ['win_rate:avg'])
            self.assertAlmostEqual(win_rate, 40.0)

    def test_ac05_price_gap(self):
        """Losing at 11,000 to a competitor quoting 10,500 shows a 500 (4.5%) price gap."""
        lead = self._opportunity(revenue=11000.0, competitors=[(self.rival, 10500.0)])
        self._lose(lead, competitor=self.rival)
        self.assertRecordValues(lead, [{'has_price_gap': True, 'win_loss_amount': 11000.0,
                                        'winning_competitor_price': 10500.0, 'price_gap': 500.0}])
        self.assertEqual(lead.price_gap_percent, 4.5)  # 500 / 11,000 = 4.545%, shown with one decimal
        report = self.env['crm.win.loss.report'].search([('lead_id', '=', lead.id)])
        self.assertRecordValues(report, [{'price_gap': 500.0, 'price_gap_percent': 4.5, 'has_price_gap': True}])

    def test_price_gap_entered_in_lost_wizard(self):
        """The winning competitor and its price can be recorded while marking lost."""
        lead = self._opportunity(revenue=20000.0)
        self._lose(lead, competitor=self.other, price=19000.0)
        self.assertEqual(lead.competitor_line_ids.competitor_id, self.other)
        self.assertRecordValues(lead, [{'lost_competitor_id': self.other.id, 'price_gap': 1000.0}])
        self.assertAlmostEqual(lead.price_gap_percent, 5.0)

    def test_price_gap_other_currency(self):
        """A competitor price in another currency is converted before computing the gap."""
        eur = self.env.ref('base.EUR')
        eur.active = True
        rate_currency = eur if self.currency != eur else self.env.ref('base.USD')
        rate_currency.active = True
        self.env['res.currency.rate'].search([('currency_id', '=', rate_currency.id)]).unlink()
        self.env['res.currency.rate'].create({'currency_id': rate_currency.id, 'rate': 0.5, 'name': '2000-01-01'})
        lead = self._opportunity(revenue=11000.0)
        lead.write({'competitor_line_ids': [Command.create({
            'competitor_id': self.rival.id, 'price': 5000.0, 'currency_id': rate_currency.id})]})
        self._lose(lead, competitor=self.rival)
        self.assertEqual(lead.winning_competitor_price, 10000.0)
        self.assertEqual(lead.price_gap, 1000.0)

    def test_boundary_lost_without_competitor(self):
        """A loss reason is required, but the winning competitor is optional."""
        lead = self._opportunity()
        with self.assertRaises(UserError):
            self.env['crm.lead.lost'].create({'lead_ids': lead.ids}).action_lost_reason_apply()
        with self.assertRaises(UserError):
            lead.action_set_lost()
        self.assertEqual(lead.won_status, 'pending')
        self._lose(lead)
        self.assertRecordValues(lead, [{'won_status': 'lost', 'lost_competitor_id': False, 'has_price_gap': False}])
        report = self.env['crm.win.loss.report'].search([('lead_id', '=', lead.id)])
        self.assertFalse(report.price_gap)
        self.assertFalse(report.has_price_gap)

    def test_lead_does_not_require_reason(self):
        """A plain lead can be marked lost without a loss reason."""
        lead = self.env['crm.lead'].create({'name': 'WL Lead', 'type': 'lead'})
        self.env['crm.lead.lost'].create({'lead_ids': lead.ids}).action_lost_reason_apply()
        self.assertFalse(lead.active)

    def test_restore_and_reopen_clear_reasons(self):
        """Restoring a lost or reopening a won opportunity clears its reasons."""
        lead = self._opportunity(competitors=[(self.rival, 10500.0)])
        self._lose(lead, competitor=self.rival)
        lead.action_restore()
        self.assertRecordValues(lead, [{'won_status': 'pending', 'lost_reason_id': False,
                                        'lost_competitor_id': False, 'has_price_gap': False}])
        self.assertFalse(lead.competitor_line_ids.is_winner)
        self._win(lead)
        lead.write({'stage_id': self.stage_new.id})
        self.assertRecordValues(lead, [{'won_status': 'pending', 'win_reason_id': False}])

    def test_unique_competitor_per_opportunity(self):
        """The same competitor cannot be added twice to one opportunity."""
        lead = self._opportunity(competitors=[(self.rival, 1.0)])
        with self.assertRaises(IntegrityError), mute_logger('odoo.sql_db'), self.cr.savepoint():
            lead.write({'competitor_line_ids': [Command.create({'competitor_id': self.rival.id})]})

    def test_access_rights(self):
        """Only managers maintain competitors and win reasons; salespeople see only their own data."""
        # Salespeople use competitors and reasons but only managers maintain the lists.
        with self.assertRaises(AccessError):
            self.env['crm.competitor'].with_user(self.salesman).create({'name': 'New Rival'})
        with self.assertRaises(AccessError):
            self.env['crm.win.reason'].with_user(self.salesman).create({'name': 'Luck'})
        self.env['crm.competitor'].with_user(self.manager).create({'name': 'New Rival'})
        self.env['crm.win.reason'].with_user(self.manager).create({'name': 'Luck'})
        # Salespeople only see competitor lines and report rows of their own opportunities.
        mine = self._opportunity(competitors=[(self.rival, 100.0)])
        theirs = self._opportunity(competitors=[(self.rival, 200.0)], user=self.salesman_2)
        self._lose(mine)
        self._lose(theirs)
        lines = self.env['crm.lead.competitor'].with_user(self.salesman).search([('competitor_id', '=', self.rival.id)])
        self.assertEqual(lines.lead_id, mine)
        rows = self.env['crm.win.loss.report'].with_user(self.salesman).search([('team_id', '=', self.team.id)])
        self.assertEqual(rows.lead_id, mine)
        rows = self.env['crm.win.loss.report'].with_user(self.manager).search([('team_id', '=', self.team.id)])
        self.assertEqual(rows.lead_id, mine | theirs)

    def test_report_rows_open_the_opportunity(self):
        """Rows of both analysis reports open their opportunity."""
        lead = self._opportunity(competitors=[(self.rival, 10500.0)])
        self._lose(lead, competitor=self.rival)
        rows = [self.env[model].search([('lead_id', '=', lead.id)])
                for model in ('crm.win.loss.report', 'crm.competitor.report')]
        for row in rows:
            action = row.action_open_lead()
            self.assertEqual((action['res_model'], action['res_id']), ('crm.lead', lead.id))
