from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, tagged
from odoo.tests.common import TransactionCase
from odoo.tools import mute_logger


@tagged('post_install', '-at_install')
class TestFirstArticleInspection(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.measure_type = cls.env.ref('quality_control.test_type_measure')
        cls.passfail_type = cls.env.ref('quality_control.test_type_passfail')
        cls.inspector = cls.env['res.users'].create({
            'name': 'Ivy Inspector', 'login': 'ivy_fai_test', 'email': 'ivy@example.com',
            'group_ids': [Command.set([cls.env.ref('incipient_mrp_first_article_inspection.group_fai_inspector').id])],
        })
        cls.operator = cls.env['res.users'].create({
            'name': 'Oscar Operator', 'login': 'oscar_fai_test', 'email': 'oscar@example.com',
            'group_ids': [Command.set([cls.env.ref('mrp.group_mrp_user').id])],
        })
        cls.fai_admin = cls.env['res.users'].create({
            'name': 'Fay Admin', 'login': 'fay_fai_test', 'email': 'fay@example.com',
            'group_ids': [Command.set([cls.env.ref('incipient_mrp_first_article_inspection.group_fai_manager').id,
                                       cls.env.ref('stock.group_stock_user').id])],
        })
        cls.env.company.fai_inspector_id = cls.inspector
        cls.component = cls.env['product.product'].create({'name': 'Bar stock', 'is_storable': True})
        cls.part = cls.env['product.product'].create({
            'name': 'Pump Housing', 'is_storable': True, 'fai_required': True, 'drawing_revision': 'B',
            'fai_point_ids': [
                Command.create({'title': 'Bore diameter', 'test_type_id': cls.measure_type.id, 'sequence': 1,
                                'norm': 25.0, 'tolerance_min': 24.98, 'tolerance_max': 25.02, 'norm_unit': 'mm',
                                'fai_instrument': 'Bore micrometer'}),
                Command.create({'title': 'Surface finish', 'test_type_id': cls.passfail_type.id, 'sequence': 2}),
            ],
        })
        cls.plain = cls.env['product.product'].create({'name': 'Spacer', 'is_storable': True})
        for product in cls.part | cls.plain:
            cls.env['mrp.bom'].create({
                'product_tmpl_id': product.product_tmpl_id.id, 'product_qty': 1,
                'bom_line_ids': [Command.create({'product_id': cls.component.id, 'product_qty': 1})],
            })
        cls.Fai = cls.env['mrp.fai']

    def _mo(self, product=None, user=None):
        env = self.env(user=user) if user else self.env
        form = Form(env['mrp.production'])
        form.product_id = product or self.part
        form.product_qty = 1
        return form.save()

    def _fais(self, product=None):
        return self.Fai.search([('product_tmpl_id', '=', (product or self.part).product_tmpl_id.id)])

    def _pass(self, fai):
        for check in fai.check_ids:
            if check.test_type == 'measure':
                check.measure = check.fai_norm
            else:
                check.quality_state = 'pass'
        fai.action_pass()

    def test_01_new_part_creates_fai(self):
        """AC-01: the first MO of an FAI product creates an FAI linked to it, with one quality check per
        characteristic (control point)."""
        mo = self._mo()
        mo.action_confirm()
        fai = self._fais()
        self.assertEqual(len(fai), 1)
        self.assertEqual(fai.production_id, mo)
        self.assertEqual(fai.revision, 'B')
        self.assertEqual(fai.state, 'open')
        self.assertEqual(fai.user_id, self.inspector)
        self.assertTrue(fai.team_id)
        checks = fai.check_ids
        self.assertEqual(checks.mapped('title'), ['Bore diameter', 'Surface finish'])
        self.assertEqual(checks.point_id, self.part.fai_point_ids)
        self.assertEqual(checks.mapped('test_type'), ['measure', 'passfail'])
        self.assertEqual(checks.product_id, self.part)
        self.assertEqual(set(checks.mapped('quality_state')), {'none'})
        self.assertEqual(checks[0].fai_tolerance_max, 25.02)
        self.assertEqual(checks[0].fai_instrument, 'Bore micrometer')
        self.assertEqual(mo.fai_id, fai)
        self.assertTrue(mo.fai_is_first)
        self.assertEqual(self.part.fai_status, 'open')
        self.assertTrue(fai.activity_ids.filtered(lambda a: a.user_id == self.inspector))

    def test_02_product_not_flagged(self):
        """BR-01: products not flagged never get an FAI."""
        mo = self._mo(self.plain)
        mo.action_confirm()
        self.assertFalse(mo.fai_id)
        self.assertFalse(self._fais(self.plain))
        self.assertEqual(self.plain.fai_status, 'not_required')

    def test_03_repeat_order_same_revision(self):
        """AC-02 / FR-04: later MOs at the same revision reuse the FAI (open or passed)."""
        first = self._mo()
        first.action_confirm()
        second = self._mo()
        second.action_confirm()
        fai = self._fais()
        self.assertEqual(len(fai), 1)
        self.assertEqual(second.fai_id, fai)
        self.assertFalse(second.fai_is_first)
        self._pass(fai)
        third = self._mo()
        third.action_confirm()
        self.assertEqual(len(self._fais()), 1)
        self.assertEqual(third.fai_id, fai)
        self.assertEqual(third.fai_state, 'passed')
        self.assertEqual(len(fai.check_ids), 2, 'repeat orders add no checks')

    def test_04_new_revision(self):
        """AC-03 / FR-05: a revision change creates a new FAI on the next confirmed MO."""
        mo_b = self._mo()
        mo_b.action_confirm()
        fai_b = self._fais()
        self._pass(fai_b)
        self.part.drawing_revision = 'C'
        self.assertEqual(self.part.fai_status, 'pending')
        self.assertFalse(fai_b.is_current_revision)
        mo_c = self._mo()
        mo_c.action_confirm()
        fai_c = self._fais() - fai_b
        self.assertEqual(len(fai_c), 1)
        self.assertEqual(fai_c.revision, 'C')
        self.assertEqual(fai_c.production_id, mo_c)
        self.assertEqual(mo_c.fai_revision, 'C')
        self.assertEqual(len(fai_c.check_ids), 2)
        self.assertEqual(mo_b.fai_id, fai_b, 'older orders keep their revision evidence')

    def test_05_pass_outcome(self):
        """AC-04: measured values are judged against the limits; passing records the inspector and date;
        incomplete or failing results cannot pass; results are locked afterwards."""
        mo = self._mo()
        mo.action_confirm()
        fai = mo.fai_id.with_user(self.inspector)
        with self.assertRaises(UserError):
            fai.action_pass()
        bore, finish = fai.check_ids
        bore.measure = 25.04
        finish.quality_state = 'pass'
        self.assertEqual(bore.quality_state, 'fail')
        self.assertEqual(bore.measure_success, 'fail')
        self.assertEqual(bore.user_id, self.inspector)
        self.assertTrue(bore.control_date)
        with self.assertRaises(UserError):
            fai.action_pass()
        bore.measure = 25.01
        self.assertEqual(bore.quality_state, 'pass')
        fai.action_pass()
        self.assertEqual(fai.state, 'passed')
        self.assertEqual(fai.inspector_id, self.inspector)
        self.assertTrue(fai.date_inspected)
        self.assertFalse(fai.activity_ids)
        self.assertEqual(self.part.fai_status, 'passed')
        with self.assertRaises(UserError):
            bore.measure = 30.0
        with self.assertRaises(UserError):
            bore.do_fail()

    def test_06_zero_measurement_is_a_value(self):
        """A measured 0 is judged against the limits, an untouched check is still to do."""
        point = self.env['quality.point'].create({
            'title': 'Runout', 'test_type_id': self.measure_type.id, 'norm': 0.0,
            'tolerance_min': 0.0, 'tolerance_max': 0.05, 'fai_product_tmpl_id': self.part.product_tmpl_id.id})
        mo = self._mo()
        mo.action_confirm()
        runout = mo.fai_id.check_ids.filtered(lambda c: c.point_id == point)
        self.assertEqual(runout.quality_state, 'none')
        runout.measure = 0.0
        self.assertEqual(runout.quality_state, 'pass')

    def test_07_missing_revision_warning(self):
        """AC-05: no revision -> no FAI, the MO is flagged with a message and activity; setting the
        revision creates the FAI for the waiting order."""
        self.part.drawing_revision = False
        self.assertEqual(self.part.fai_status, 'missing_revision')
        mo = self._mo()
        mo.action_confirm()
        self.assertFalse(mo.fai_id)
        self.assertTrue(mo.fai_missing_revision)
        self.assertTrue(mo.activity_ids)
        self.assertIn('no drawing revision', mo.message_ids[0].body)
        self.assertFalse(self._fais())
        self.part.drawing_revision = 'A'
        self.assertTrue(mo.fai_id)
        self.assertEqual(mo.fai_id.revision, 'A')
        self.assertEqual(len(mo.fai_id.check_ids), 2)
        self.assertFalse(mo.fai_missing_revision)
        self.assertFalse(mo.activity_ids.filtered(
            lambda a: a.activity_type_id.name == 'Drawing Revision Missing'))

    def test_08_simultaneous_orders(self):
        """Boundary: two MOs confirmed together for a new part create only one FAI."""
        mos = self._mo() | self._mo()
        mos.action_confirm()
        fai = self._fais()
        self.assertEqual(len(fai), 1)
        self.assertEqual(mos.fai_id, fai)
        self.assertEqual(fai.production_id, mos.sorted('id')[0])
        self.assertEqual(len(fai.check_ids), 2)

    def test_09_unique_index(self):
        """BR-02 is enforced in the database too."""
        self._mo().action_confirm()
        with self.assertRaises(Exception), self.cr.savepoint(), mute_logger('odoo.sql_db'):
            self.Fai.create({'product_tmpl_id': self.part.product_tmpl_id.id, 'revision': 'B'})

    def test_10_fail_raises_alert_and_reinspect(self):
        """A failed FAI keeps its evidence and raises a quality alert; a re-inspection covers the revision
        again with new checks."""
        mo = self._mo()
        mo.action_confirm()
        fai = mo.fai_id.with_user(self.inspector)
        fai.check_ids[0].measure = 25.06
        wizard = self.env['mrp.fai.fail.wizard'].with_user(self.inspector).create(
            {'fai_id': fai.id, 'reason': 'Bore oversize'})
        wizard.action_confirm()
        self.assertEqual(fai.state, 'failed')
        self.assertEqual(fai.failure_reason, 'Bore oversize')
        self.assertEqual(self.part.fai_status, 'failed')
        alert = fai.alert_ids
        self.assertEqual(len(alert), 1)
        self.assertEqual(alert.check_id, fai.check_ids[0])
        self.assertEqual(alert.production_id, mo)
        self.assertEqual(alert.product_tmpl_id, self.part.product_tmpl_id)
        self.assertIn('Bore oversize', alert.description)
        self.assertIn(alert, mo.quality_alert_ids)
        action = fai.action_new_attempt()
        attempt = self.Fai.browse(action['res_id'])
        self.assertEqual(attempt.attempt, 2)
        self.assertEqual(attempt.state, 'open')
        self.assertEqual(attempt.production_id, mo)
        self.assertEqual(mo.fai_id, attempt)
        self.assertEqual(len(attempt.check_ids), 2)
        self.assertEqual(set(attempt.check_ids.mapped('quality_state')), {'none'})
        self.assertEqual(fai.check_ids[0].quality_state, 'fail', 'the failed attempt keeps its results')
        with self.assertRaises(UserError):
            fai.action_new_attempt()

    def test_11_failed_fai_next_order(self):
        """A failed FAI does not cover the revision: the next MO creates a new attempt."""
        mo = self._mo()
        mo.action_confirm()
        mo.fai_id._action_fail('Wrong thread')
        mo2 = self._mo()
        mo2.action_confirm()
        self.assertEqual(mo2.fai_id.attempt, 2)
        self.assertEqual(mo2.fai_id.production_id, mo2)

    def test_12_cancelled_first_order_relinks(self):
        """When the first MO is cancelled before inspection, the next MO becomes the first article and the
        FAI keeps its checks."""
        mo = self._mo()
        mo.action_confirm()
        fai = mo.fai_id
        mo.action_cancel()
        self.assertEqual(len(fai.check_ids), 2, 'cancelling the order does not delete FAI checks')
        mo2 = self._mo()
        mo2.action_confirm()
        self.assertEqual(len(self._fais()), 1)
        self.assertEqual(fai.production_id, mo2)

    def test_13_access_rights(self):
        """Operators confirm orders (FAI created as superuser) but cannot record first-article results;
        they keep their own quality checks."""
        mo = self._mo(user=self.operator)
        mo.action_confirm()
        fai = mo.fai_id.with_user(self.operator)
        self.assertEqual(fai.state, 'open')
        self.assertEqual(len(fai.check_ids), 2, 'operators can read the FAI checks')
        with self.assertRaises(AccessError):
            fai.action_pass()
        with self.assertRaises(AccessError):
            fai.check_ids[0].measure = 25.0
        own_check = self.env['quality.check'].with_user(self.operator).create({
            'title': 'Routine check', 'product_id': self.plain.id, 'test_type_id': self.passfail_type.id})
        own_check.do_pass()
        self.assertEqual(own_check.quality_state, 'pass')
        with self.assertRaises(AccessError):
            self.env['mrp.fai'].with_user(self.inspector).create(
                {'product_tmpl_id': self.part.product_tmpl_id.id, 'revision': 'Z'})
        with self.assertRaises(UserError):
            fai.sudo().unlink()  # bypass unlink restriction

    def test_14_cancel_and_check_again(self):
        """A cancelled FAI frees the revision; Check FAI on the order creates a new one."""
        mo = self._mo()
        mo.action_confirm()
        fai = mo.fai_id
        fai.action_cancel()
        self.assertTrue(mo.fai_check_visible)
        mo.action_fai_check()
        self.assertNotEqual(mo.fai_id, fai)
        self.assertEqual(mo.fai_id.state, 'open')
        fai.unlink()
        self.assertFalse(self.env['quality.check'].search([('fai_id', '=', fai.id)]))

    def test_15_reset(self):
        mo = self._mo()
        mo.action_confirm()
        fai = mo.fai_id
        fai._action_fail('x')
        fai.action_reset()
        self.assertEqual(fai.state, 'open')
        self.assertFalse(fai.inspector_id)
        fai.check_ids[0].measure = 25.0
        self.assertEqual(fai.check_ids[0].quality_state, 'pass', 'a reset inspection can be edited again')

    def test_16_report(self):
        mo = self._mo()
        mo.action_confirm()
        mo.fai_id.check_ids[0].measure = 25.01
        html, _ = self.env['ir.actions.report']._render_qweb_html(
            'incipient_mrp_first_article_inspection.action_report_mrp_fai', mo.fai_id.ids)
        self.assertIn(b'Bore diameter', html)
        self.assertIn(b'25.01', html)

    def test_17_fai_points_not_in_standard_checks(self):
        """FAI characteristics never create the standard manufacturing quality checks and FAI checks never
        block the production: blocking production is out of scope. Regular control points still work."""
        mrp_type = self.env['stock.picking.type'].search(
            [('code', '=', 'mrp_operation'), ('company_id', '=', self.env.company.id)], limit=1)
        self.assertIn(mrp_type, self.part.fai_point_ids.picking_type_ids)
        regular = self.env['quality.point'].create({
            'title': 'Final visual', 'picking_type_ids': [Command.set(mrp_type.ids)],
            'product_ids': [Command.set(self.part.ids)], 'test_type_id': self.passfail_type.id})
        mo = self._mo()
        mo.picking_type_id = mrp_type
        mo.action_confirm()
        self.assertEqual(mo.check_ids.point_id, regular)
        self.assertFalse(mo.check_ids & mo.fai_id.check_ids)
        mo.check_ids.do_pass()
        mo.qty_producing = 1
        for move in mo.move_raw_ids:
            move.quantity = move.product_uom_qty
            move.picked = True
        res = mo.button_mark_done()
        self.assertIs(res, True, 'no quality-check blocking or wizard: %s' % res)
        self.assertEqual(mo.state, 'done')
        self.assertEqual(mo.fai_id.state, 'open')

    def test_18_specification_kept_on_inspection(self):
        """Changing a characteristic's limits after the inspection was created does not change its result:
        the inspection keeps the specification it was judged against."""
        mo = self._mo()
        mo.action_confirm()
        bore = mo.fai_id.check_ids[0]
        bore.measure = 25.015
        self.assertEqual(bore.quality_state, 'pass')
        self.part.fai_point_ids[0].tolerance_max = 25.01
        self.assertEqual(bore.fai_tolerance_max, 25.02)
        self.assertEqual(bore.measure_success, 'pass')
        bore.measure = 25.018
        self.assertEqual(bore.quality_state, 'pass')

    def test_19_characteristics_rights_and_copy(self):
        """FAI administrators maintain FAI characteristics but not the other control points; duplicating a
        product duplicates its characteristics."""
        Point = self.env['quality.point'].with_user(self.fai_admin)
        point = Point.create({'title': 'Thread', 'test_type_id': self.passfail_type.id,
                              'fai_product_tmpl_id': self.part.product_tmpl_id.id})
        point.title = 'Thread M8'
        self.assertTrue(point.picking_type_ids)
        mrp_type = point.picking_type_ids[:1]
        with self.assertRaises(AccessError):
            Point.create({'title': 'Receipt check', 'test_type_id': self.passfail_type.id,
                          'picking_type_ids': [Command.set(mrp_type.ids)]})
        stock_manager = self.env['res.users'].create({
            'name': 'Sam Stock', 'login': 'sam_fai_test',
            'group_ids': [Command.set([self.env.ref('stock.group_stock_manager').id,
                                       self.env.ref('product.group_product_manager').id])],
        })
        self.assertFalse(stock_manager.has_group('incipient_mrp_first_article_inspection.group_fai_manager'))
        copy = self.part.product_tmpl_id.with_user(stock_manager).copy()
        self.assertEqual(copy.fai_point_ids.mapped('title'), self.part.fai_point_ids.mapped('title'))
        self.assertNotEqual(copy.fai_point_ids, self.part.fai_point_ids)

    def test_20_uninstall_hook(self):
        """Uninstalling removes the FAI characteristics so they cannot turn into regular control points."""
        from odoo.addons.incipient_mrp_first_article_inspection import uninstall_hook
        mo = self._mo()
        mo.action_confirm()
        self._pass(mo.fai_id)
        uninstall_hook(self.env)
        self.assertFalse(self.env['quality.point'].with_context(active_test=False).search(
            [('fai_product_tmpl_id', '!=', False)]))
        self.assertFalse(self.env['quality.check'].search([('fai_id', '!=', False)]))

    def test_21_micron_precision(self):
        """Install raises the Quality Tests precision so micron tolerances and measures are not rounded."""
        self.assertGreaterEqual(self.env.ref('quality.decimal_quality').digits, 4)
        point = self.env['quality.point'].create({
            'title': 'Bore', 'test_type_id': self.measure_type.id, 'norm': 52.0, 'tolerance_min': 51.985,
            'tolerance_max': 52.015, 'fai_product_tmpl_id': self.part.product_tmpl_id.id})
        self.assertEqual(point.tolerance_min, 51.985)
        mo = self._mo()
        mo.action_confirm()
        bore = mo.fai_id.check_ids.filtered(lambda c: c.point_id == point)
        bore.measure = 52.004
        self.assertEqual(bore.measure, 52.004)
        self.assertEqual(bore.quality_state, 'pass')
        bore.measure = 52.016
        self.assertEqual(bore.quality_state, 'fail')
        finish = mo.fai_id.check_ids.filtered(lambda c: c.test_type == 'passfail')
        self.assertFalse(finish.fai_unit, 'pass/fail checks have no unit')
