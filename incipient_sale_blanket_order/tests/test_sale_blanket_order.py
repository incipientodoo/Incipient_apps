from datetime import date

from freezegun import freeze_time

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, new_test_user, tagged

from odoo.addons.sale.tests.common import SaleCommon


class BlanketOrderCommon(SaleCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.write({'blanket_planning_horizon': 90, 'blanket_release_lead_days': 7,
                           'blanket_consume_normal_orders': True})
        cls.warehouse = cls.env['stock.warehouse'].search([('company_id', '=', cls.company.id)], limit=1)
        cls.stock_location = cls.warehouse.lot_stock_id
        cls.product_a = cls.env['product.product'].create({
            'name': 'BO Bracket A', 'type': 'consu', 'is_storable': True, 'list_price': 7.5,
            'taxes_id': [Command.clear()],
        })
        cls.product_b = cls.env['product.product'].create({
            'name': 'BO Housing B', 'type': 'consu', 'is_storable': True, 'list_price': 20.0,
            'taxes_id': [Command.clear()],
        })
        cls.salesman = new_test_user(cls.env, login='bo_salesman', groups='sales_team.group_sale_salesman')
        cls.other_salesman = new_test_user(cls.env, login='bo_other', groups='sales_team.group_sale_salesman')
        cls.manager = new_test_user(cls.env, login='bo_manager', groups='sales_team.group_sale_manager')
        cls.planner = new_test_user(cls.env, login='bo_planner', groups='stock.group_stock_user')

    def _agreement(self, committed=12000.0, price=5.0, user=None, start=date(2027, 1, 1), end=date(2027, 12, 31),
                   **vals):
        """AC-01 base: 12,000 units of Product A at $5.00 from 1 Jan to 31 Dec."""
        return self.env['sale.blanket.order'].create(dict({
            'partner_id': self.partner.id,
            'user_id': (user or self.salesman).id,
            'date_start': start,
            'date_end': end,
            'warehouse_id': self.warehouse.id,
            'pricelist_id': False,
            'line_ids': [Command.create({'product_id': self.product_a.id, 'committed_qty': committed,
                                         'price_unit': price})],
        }, **vals))

    def _generate_monthly(self, agreement, **vals):
        wizard = self.env['sale.blanket.schedule.wizard'].with_context(default_agreement_id=agreement.id).create(
            dict({'frequency': 'monthly', 'quantity_mode': 'split'}, **vals))
        wizard.action_generate()
        return agreement.schedule_ids.sorted('date')

    def _confirmed_with_schedule(self, **vals):
        agreement = self._agreement(**vals)
        self._generate_monthly(agreement)
        agreement.action_confirm()
        return agreement

    def _release_on(self, agreement, release_date):
        schedule = agreement.schedule_ids.filtered(lambda s: s.date == release_date)
        schedule.action_release()
        return schedule


@tagged('post_install', '-at_install')
class TestSaleBlanketOrder(BlanketOrderCommon):

    def test_ac01_monthly_schedule(self):
        """AC-01: a monthly schedule of a 12,000 / year agreement gives 12 releases of 1,000."""
        agreement = self._agreement()
        schedules = self._generate_monthly(agreement)
        self.assertEqual(len(schedules), 12)
        self.assertEqual(set(schedules.mapped('quantity')), {1000.0})
        self.assertEqual(schedules[0].date, date(2027, 1, 1))
        self.assertEqual(schedules[-1].date, date(2027, 12, 1))
        self.assertEqual(agreement.line_ids.scheduled_qty, 12000.0)
        self.assertEqual(agreement.line_ids.unscheduled_qty, 0.0)

    def test_schedule_fixed_quantity_and_weekly(self):
        """FR-02: fixed quantity per release stops at the committed quantity; weekly frequency works."""
        agreement = self._agreement(committed=2500.0, end=date(2027, 3, 31))
        schedules = self._generate_monthly(agreement, quantity_mode='fixed', quantity=1000.0)
        self.assertEqual(schedules.mapped('quantity'), [1000.0, 1000.0, 500.0])
        weekly = self._generate_monthly(agreement, frequency='weekly', quantity_mode='fixed', quantity=200.0)
        self.assertEqual(sum(weekly.mapped('quantity')), 2500.0)
        self.assertEqual((weekly[1].date - weekly[0].date).days, 7)

    @freeze_time('2027-01-25')
    def test_ac02_release_order(self):
        """AC-02: releasing 1 Feb creates a 1,000 x $5.00 quotation linked to the agreement; 11,000 remain."""
        agreement = self._confirmed_with_schedule()
        schedule = self._release_on(agreement.with_user(self.salesman), date(2027, 2, 1))
        order = schedule.sale_order_id
        self.assertTrue(order)
        self.assertEqual(order.state, 'draft', "BR-05: the release stays a quotation for review")
        self.assertEqual(order.blanket_order_id, agreement)
        self.assertTrue(order.blanket_release)
        self.assertEqual(order.order_line.product_uom_qty, 1000.0)
        self.assertEqual(order.order_line.price_unit, 5.0)
        self.assertEqual(order.commitment_date.date(), date(2027, 2, 1))
        self.assertEqual(schedule.state, 'quotation')
        self.assertEqual(agreement.line_ids.released_qty, 1000.0)
        self.assertEqual(agreement.line_ids.remaining_qty, 11000.0)
        self.assertEqual(agreement.sale_order_count, 1)

    @freeze_time('2027-01-01')
    def test_ac03_forecast_demand_horizon(self):
        """AC-03: a 90-day horizon on 1 Jan shows 3,000 units of agreement forecast for Jan-Mar."""
        agreement = self._confirmed_with_schedule()
        Schedule = self.env['sale.blanket.order.schedule']
        horizon_end = Schedule._get_horizon_end()
        self.assertEqual(horizon_end, date(2027, 3, 31))
        demand = Schedule._get_forecast_demand(self.product_a, horizon_end)
        self.assertEqual(demand[(self.product_a.id, self.warehouse.id)], 3000.0)
        action = Schedule.action_open_forecast()
        in_horizon = Schedule.search(action['domain'])
        self.assertEqual(in_horizon, agreement.schedule_ids.filtered(lambda s: s.date <= date(2027, 3, 31)))

    @freeze_time('2027-01-01')
    def test_br03_only_confirmed_agreements_forecast(self):
        """BR-03: draft agreements create no forecast demand and cannot release."""
        agreement = self._agreement()
        self._generate_monthly(agreement)
        self.assertFalse(sum(agreement.schedule_ids.mapped('forecast_qty')))
        with self.assertRaises(UserError):
            agreement.schedule_ids[0].action_release()

    @freeze_time('2027-01-01')
    def test_ac04_no_double_counting(self):
        """AC-04: once the February release is a confirmed order, February has 1,000 from the order and 0
        from the agreement forecast; the reordering rule's total demand is unchanged (test scenario 4)."""
        agreement = self._confirmed_with_schedule()
        orderpoint = self.env['stock.warehouse.orderpoint'].create({
            'product_id': self.product_a.id, 'location_id': self.stock_location.id,
            'warehouse_id': self.warehouse.id, 'product_min_qty': 0.0, 'product_max_qty': 0.0,
            # manual: an auto orderpoint would create a receipt on SO confirmation and offset the demand
            'trigger': 'manual',
        })
        self.assertEqual(orderpoint.blanket_forecast_qty, 3000.0)
        self.assertEqual(orderpoint.qty_forecast, -3000.0)
        self.assertEqual(orderpoint.qty_to_order, 3000.0)

        february = self._release_on(agreement, date(2027, 2, 1))
        # Still a quotation: the forecast is kept so the demand does not vanish from planning.
        self.assertEqual(february.forecast_qty, 1000.0)
        february.sale_order_id.action_confirm()
        self.assertEqual(february.state, 'ordered')
        self.assertEqual(february.forecast_qty, 0.0)
        self.env.invalidate_all()
        self.assertEqual(orderpoint.blanket_forecast_qty, 2000.0)
        moves = february.sale_order_id.picking_ids.move_ids
        self.assertEqual(sum(moves.mapped('product_uom_qty')), 1000.0)
        self.assertEqual(orderpoint.qty_forecast, -3000.0, "Total demand stays the same")
        self.assertEqual(orderpoint.qty_to_order, 3000.0)

    @freeze_time('2027-01-01')
    def test_replenishment_creates_rule_for_agreement_products(self):
        """FR-06: products with agreement forecast but no reordering rule appear in the replenishment report."""
        self._confirmed_with_schedule()
        self.assertFalse(self.env['stock.warehouse.orderpoint'].search([('product_id', '=', self.product_a.id)]))
        self.env['stock.warehouse.orderpoint'].with_context(force_orderpoint_recompute=True)._get_orderpoint_action()
        orderpoint = self.env['stock.warehouse.orderpoint'].search([('product_id', '=', self.product_a.id)])
        self.assertEqual(len(orderpoint), 1)
        self.assertEqual(orderpoint.trigger, 'manual')
        self.assertEqual(orderpoint.qty_to_order, 3000.0)

    @freeze_time('2027-01-25')
    def test_ac05_over_release_requires_manager_approval(self):
        """AC-05: with 500 remaining, a release of 800 warns and waits for a sales manager."""
        agreement = self._agreement(committed=1000.0, end=date(2027, 6, 30))
        Schedule = self.env['sale.blanket.order.schedule']
        first = Schedule.create({'agreement_id': agreement.id, 'agreement_line_id': agreement.line_ids.id,
                                 'date': date(2027, 2, 1), 'quantity': 500.0})
        second = Schedule.create({'agreement_id': agreement.id, 'agreement_line_id': agreement.line_ids.id,
                                  'date': date(2027, 3, 1), 'quantity': 800.0})
        agreement.action_confirm()
        first.action_release()
        self.assertEqual(agreement.line_ids.remaining_qty, 500.0)

        action = second.with_user(self.salesman).action_release()
        self.assertEqual(action['res_model'], 'sale.blanket.release.wizard')
        wizard = self.env['sale.blanket.release.wizard'].browse(action['res_id'])
        self.assertEqual(wizard.over_schedule_ids, second)
        with self.assertRaises(UserError):
            wizard.with_user(self.salesman).action_release_anyway()
        wizard.with_user(self.salesman).action_request_approval()
        self.assertEqual(second.state, 'to_approve')
        self.assertFalse(second.sale_order_id)
        self.assertTrue(agreement.activity_ids.filtered(lambda a: a.user_id == self.manager))
        with self.assertRaises(UserError):
            second.with_user(self.salesman).action_approve_release()

        second.with_user(self.manager).action_approve_release()
        self.assertEqual(second.state, 'quotation')
        self.assertEqual(agreement.line_ids.remaining_qty, -300.0)

    @freeze_time('2027-01-25')
    def test_over_release_rejected(self):
        agreement = self._agreement(committed=100.0, end=date(2027, 6, 30))
        schedule = self.env['sale.blanket.order.schedule'].create({
            'agreement_id': agreement.id, 'agreement_line_id': agreement.line_ids.id,
            'date': date(2027, 2, 1), 'quantity': 150.0})
        agreement.action_confirm()
        schedule._release()
        self.assertEqual(schedule.state, 'to_approve')
        schedule.with_user(self.manager).action_reject_release()
        self.assertEqual(schedule.state, 'rejected')
        self.assertEqual(schedule.forecast_qty, 0.0, "Rejected releases are not forecast demand")
        schedule.action_reset()
        self.assertEqual(schedule.state, 'scheduled')

    @freeze_time('2027-01-25')
    def test_boundary_release_equal_to_remaining(self):
        """Test scenario 2: a release equal to the remaining quantity needs no approval; the next one does."""
        agreement = self._agreement(committed=2000.0, end=date(2027, 6, 30))
        self._generate_monthly(agreement, date_to=date(2027, 2, 28))
        agreement.action_confirm()
        january, february = agreement.schedule_ids.sorted('date')
        self.assertEqual(january.quantity, 1000.0)
        january.action_release()
        result = february.with_user(self.salesman).action_release()
        self.assertEqual(result['res_model'], 'sale.order', "Exactly the remaining quantity: no warning")
        self.assertEqual(agreement.line_ids.remaining_qty, 0.0)
        extra = self.env['sale.blanket.order.schedule'].create({
            'agreement_id': agreement.id, 'agreement_line_id': agreement.line_ids.id,
            'date': date(2027, 3, 1), 'quantity': 1.0})
        result = extra.with_user(self.salesman).action_release()
        self.assertEqual(result['res_model'], 'sale.blanket.release.wizard')

    def test_ac06_expired_agreement_blocks_release(self):
        """AC-06 / FR-08: no release after the end date or once closed; BR-06 extension with approval."""
        with freeze_time('2027-01-01'):
            agreement = self._confirmed_with_schedule(end=date(2027, 6, 30))
        with freeze_time('2027-07-02'):
            open_schedule = agreement.schedule_ids.filtered(lambda s: s.state == 'scheduled')[:1]
            with self.assertRaises(UserError):
                open_schedule.action_release()
            self.env['sale.blanket.order']._cron_expire_agreements()
            self.assertEqual(agreement.state, 'expired')
            self.assertFalse(sum(agreement.schedule_ids.mapped('forecast_qty')))
            with self.assertRaises(UserError):
                agreement.action_release_due()
            with self.assertRaises(UserError):
                self.env['sale.blanket.order.schedule'].create({
                    'agreement_id': agreement.id, 'agreement_line_id': agreement.line_ids.id,
                    'date': date(2027, 6, 1), 'quantity': 10.0})

            # Salesperson requests an extension, the sales manager approves it.
            wizard = self.env['sale.blanket.extension.wizard'].with_user(self.salesman).create({
                'agreement_id': agreement.id, 'date_end': date(2027, 9, 30), 'reason': 'Customer delayed'})
            wizard.action_confirm()
            self.assertEqual(agreement.state, 'expired')
            self.assertEqual(agreement.extension_date_end, date(2027, 9, 30))
            with self.assertRaises(UserError):
                agreement.with_user(self.salesman).action_approve_extension()
            agreement.with_user(self.manager).action_approve_extension()
            self.assertEqual(agreement.state, 'confirmed')
            self.assertEqual(agreement.date_end, date(2027, 9, 30))
            self.assertFalse(agreement.extension_date_end)

            # Or the user closes it: unreleased releases are cancelled, nothing can be released any more.
            agreement.action_close()
            self.assertEqual(agreement.state, 'closed')
            self.assertEqual(set(agreement.schedule_ids.mapped('state')), {'cancelled'})
            with self.assertRaises(UserError):
                agreement.schedule_ids[:1].action_release()

    def test_ac07_automatic_release(self):
        """AC-07: with automatic release 7 days ahead, the job on 25 Jan creates the 1 Feb release order."""
        with freeze_time('2027-01-01'):
            agreement = self._agreement(auto_release=True, release_lead_days=7)
            self._generate_monthly(agreement, date_from=date(2027, 2, 1))
            agreement.action_confirm()
        with freeze_time('2027-01-24'):
            self.env['sale.blanket.order']._cron_auto_release()
            self.assertFalse(agreement.sale_order_ids)
        with freeze_time('2027-01-25'):
            self.env['sale.blanket.order']._cron_auto_release()
            february = agreement.schedule_ids.filtered(lambda s: s.date == date(2027, 2, 1))
            self.assertEqual(february.state, 'quotation')
            self.assertEqual(february.sale_order_id.order_line.price_unit, 5.0)
            self.assertEqual(len(agreement.sale_order_ids), 1, "Only the release due within 7 days")

    @freeze_time('2027-01-25')
    def test_auto_release_over_commitment_waits_for_approval(self):
        agreement = self._agreement(committed=100.0, end=date(2027, 6, 30), auto_release=True, release_lead_days=7)
        schedule = self.env['sale.blanket.order.schedule'].create({
            'agreement_id': agreement.id, 'agreement_line_id': agreement.line_ids.id,
            'date': date(2027, 2, 1), 'quantity': 150.0})
        agreement.action_confirm()
        self.env['sale.blanket.order']._cron_auto_release()
        self.assertEqual(schedule.state, 'to_approve')
        self.assertFalse(agreement.sale_order_ids)

    @freeze_time('2027-01-25')
    def test_normal_flow_deliver_invoice_balances(self):
        """Test scenario 1: release February, deliver and invoice: balances update."""
        agreement = self._confirmed_with_schedule()
        february = self._release_on(agreement, date(2027, 2, 1))
        order = february.sale_order_id
        order.action_confirm()
        self.env['stock.quant']._update_available_quantity(self.product_a, self.stock_location, 1000.0)
        picking = order.picking_ids
        picking.action_assign()
        picking.move_ids.quantity = 1000.0
        picking.move_ids.picked = True
        picking.button_validate()
        order._create_invoices().action_post()
        line = agreement.line_ids
        self.assertEqual(line.released_qty, 1000.0)
        self.assertEqual(line.delivered_qty, 1000.0)
        self.assertEqual(line.invoiced_qty, 1000.0)
        self.assertEqual(line.remaining_qty, 11000.0)
        self.assertEqual(agreement.delivered_qty, 1000.0)

    @freeze_time('2027-01-25')
    def test_br02_cancelled_release_returns_to_remaining(self):
        """BR-02: cancelling a release order returns its quantity to remaining; it can be released again."""
        agreement = self._confirmed_with_schedule()
        february = self._release_on(agreement, date(2027, 2, 1))
        february.sale_order_id._action_cancel()
        self.assertEqual(agreement.line_ids.remaining_qty, 12000.0)
        self.assertEqual(february.state, 'scheduled')
        self.assertEqual(february.forecast_qty, 1000.0)
        february.action_release()
        self.assertEqual(february.state, 'quotation')

    @freeze_time('2027-01-25')
    def test_br01_agreed_price_override_needs_manager(self):
        """BR-01: the agreed price is used; only a sales manager may override it."""
        agreement = self._confirmed_with_schedule()
        february = self._release_on(agreement, date(2027, 2, 1))
        sale_line = february.sale_line_id
        with self.assertRaises(UserError):
            sale_line.with_user(self.salesman).write({'price_unit': 4.0})
        with self.assertRaises(UserError):
            sale_line.with_user(self.salesman).write({'product_uom_qty': 900.0, 'discount': 10.0})
        sale_line.with_user(self.manager).write({'price_unit': 4.5})
        self.assertEqual(sale_line.price_unit, 4.5)

    @freeze_time('2027-01-25')
    def test_br07_normal_order_consumes_agreement(self):
        """BR-07: a normal confirmed order consumes the balance and the earliest forecast, at the agreed price."""
        agreement = self._confirmed_with_schedule()
        with Form(self.env['sale.order'].with_user(self.salesman)) as order_form:
            order_form.partner_id = self.partner
            with order_form.order_line.new() as line:
                line.product_id = self.product_a
                line.product_uom_qty = 600.0
        order = order_form.save()
        self.assertEqual(order.order_line.blanket_line_id, agreement.line_ids)
        self.assertEqual(order.order_line.price_unit, 5.0)
        self.assertEqual(order.blanket_order_id, agreement)
        self.assertFalse(order.blanket_release)
        self.assertEqual(agreement.line_ids.remaining_qty, 12000.0, "A normal quotation does not consume yet")
        order.action_confirm()
        self.assertEqual(agreement.line_ids.released_qty, 600.0)
        self.assertEqual(agreement.line_ids.normal_order_qty, 600.0)
        self.assertEqual(agreement.line_ids.remaining_qty, 11400.0)
        first = agreement.schedule_ids.sorted('date')[0]
        self.assertEqual(first.forecast_qty, 400.0, "The earliest release forecast is reduced")
        self.assertEqual(sum(agreement.schedule_ids.mapped('forecast_qty')), 11400.0)

    def test_normal_order_other_customer_not_consumed(self):
        with freeze_time('2027-01-25'):
            self._confirmed_with_schedule()
            other = self.env['res.partner'].create({'name': 'Other customer'})
            order = self.env['sale.order'].create({
                'partner_id': other.id,
                'order_line': [Command.create({'product_id': self.product_a.id, 'product_uom_qty': 5.0})]})
            self.assertFalse(order.order_line.blanket_line_id)
            self.assertEqual(order.order_line.price_unit, 7.5)

    def test_normal_order_setting_disabled(self):
        self.company.blanket_consume_normal_orders = False
        with freeze_time('2027-01-25'):
            self._confirmed_with_schedule()
            order = self.env['sale.order'].create({
                'partner_id': self.partner.id,
                'order_line': [Command.create({'product_id': self.product_a.id, 'product_uom_qty': 5.0})]})
            self.assertFalse(order.order_line.blanket_line_id)

    @freeze_time('2027-01-25')
    def test_release_due_groups_products_by_date(self):
        """Release Due creates one quotation per release date with every product due that day."""
        agreement = self._agreement(release_lead_days=7)
        agreement.line_ids = [Command.create({'product_id': self.product_b.id, 'committed_qty': 120.0,
                                              'price_unit': 18.0})]
        self._generate_monthly(agreement)
        agreement.action_confirm()
        agreement.action_release_due()
        orders = agreement.sale_order_ids
        self.assertEqual(len(orders), 2, "1 Jan (overdue) and 1 Feb")
        february = orders.filtered(lambda o: o.commitment_date.date() == date(2027, 2, 1))
        self.assertEqual(set(february.order_line.mapped('product_id').ids), {self.product_a.id, self.product_b.id})
        self.assertEqual(february.order_line.filtered(lambda line: line.product_id == self.product_b).price_unit, 18.0)

    def test_constraints(self):
        agreement = self._agreement()
        with self.assertRaises(Exception):
            self.env['sale.blanket.order.schedule'].create({
                'agreement_id': agreement.id, 'agreement_line_id': agreement.line_ids.id,
                'date': date(2028, 1, 15), 'quantity': 10.0})
        with self.assertRaises(UserError):
            self._agreement(committed=0.0).action_confirm()
        with freeze_time('2028-02-01'), self.assertRaises(UserError):
            self._agreement().action_confirm()
        draft = self._agreement()
        draft.unlink()
        confirmed = self._agreement()
        confirmed.action_confirm()
        with self.assertRaises(UserError):
            confirmed.unlink()

    def test_security_own_documents(self):
        """Salespeople (own documents) only see their agreements; planners read them all."""
        mine = self._agreement(user=self.salesman)
        theirs = self._agreement(user=self.other_salesman)
        visible = self.env['sale.blanket.order'].with_user(self.salesman).search([('id', 'in', (mine | theirs).ids)])
        self.assertEqual(visible, mine)
        with self.assertRaises(AccessError):
            theirs.with_user(self.salesman).read(['name'])
        self.assertEqual(
            self.env['sale.blanket.order'].with_user(self.planner).search_count([('id', 'in', (mine | theirs).ids)]), 2)
        with self.assertRaises(AccessError):
            mine.with_user(self.planner).write({'client_order_ref': 'X'})
        manager_visible = self.env['sale.blanket.order'].with_user(self.manager).search(
            [('id', 'in', (mine | theirs).ids)])
        self.assertEqual(manager_visible, mine | theirs)

    @freeze_time('2027-01-25')
    def test_dashboard_data(self):
        agreement = self._confirmed_with_schedule()
        data = self.env['sale.blanket.order'].get_dashboard_data()
        self.assertEqual(data['kpi']['active_count'], 1)
        self.assertEqual(data['kpi']['committed_qty'], 12000.0)
        self.assertEqual(data['kpi']['overdue_count'], 1, "1 Jan release not released yet")
        self.assertEqual(data['kpi']['upcoming_count'], 1, "1 Feb within 30 days")
        self.assertEqual(data['balances'][0]['id'], agreement.id)

    @freeze_time('2027-01-25')
    def test_report_renders(self):
        agreement = self._confirmed_with_schedule()
        html = self.env['ir.actions.report']._render_qweb_html(
            'incipient_sale_blanket_order.action_report_sale_blanket_order', agreement.ids)[0]
        self.assertIn(agreement.name.encode(), html)
