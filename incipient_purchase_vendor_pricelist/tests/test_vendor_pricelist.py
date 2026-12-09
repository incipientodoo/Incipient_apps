from datetime import timedelta

from odoo import fields
from odoo.tests import Form, TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestVendorPricelist(TransactionCase):
    """PLAT-1586: the buyer chooses the vendor price list line used on each
    purchase order line, e.g. next year's agreed price on an order placed now."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.group_ids += cls.env.ref('uom.group_uom')
        cls.company = cls.env.company
        today = fields.Date.context_today(cls.env.user)
        cls.today = today
        cls.kg = cls.env.ref('uom.product_uom_kgm')
        cls.bag = cls.env['uom.uom'].create({
            'name': 'Bag 25 kg', 'relative_factor': 25.0, 'relative_uom_id': cls.kg.id,
        })
        cls.vendor = cls.env['res.partner'].create({'name': 'Mill A', 'is_company': True})
        cls.vendor_contact = cls.env['res.partner'].create({'name': 'Mill A Buyer Desk', 'parent_id': cls.vendor.id})
        cls.other_vendor = cls.env['res.partner'].create({'name': 'Mill B', 'is_company': True})
        cls.product = cls.env['product.product'].create({
            'name': 'Flour T55', 'type': 'consu', 'is_storable': True, 'uom_id': cls.kg.id,
            'uom_ids': [(6, 0, cls.bag.ids)], 'supplier_taxes_id': [(5, 0, 0)],
        })
        cls.other_product = cls.env['product.product'].create({
            'name': 'Rye Flour', 'type': 'consu', 'uom_id': cls.kg.id, 'supplier_taxes_id': [(5, 0, 0)],
        })
        cls.no_price_product = cls.env['product.product'].create({
            'name': 'Sample Sack', 'type': 'consu', 'supplier_taxes_id': [(5, 0, 0)], 'standard_price': 3.0,
        })
        Seller = cls.env['product.supplierinfo']
        common = {'partner_id': cls.vendor.id, 'product_tmpl_id': cls.product.product_tmpl_id.id,
                  'product_uom_id': cls.kg.id}
        cls.current = Seller.create(dict(
            common, price=0.78, date_start=today - timedelta(days=2), date_end=today + timedelta(days=25)))
        cls.future = Seller.create(dict(
            common, price=0.95, min_qty=5.0,
            date_start=today + timedelta(days=30), date_end=today + timedelta(days=395)))
        cls.expired = Seller.create(dict(
            common, price=0.70, date_start=today - timedelta(days=60), date_end=today - timedelta(days=3)))
        cls.other_vendor_line = Seller.create(dict(common, partner_id=cls.other_vendor.id, price=0.50))
        cls.other_product_line = Seller.create({
            'partner_id': cls.vendor.id, 'product_tmpl_id': cls.other_product.product_tmpl_id.id,
            'product_uom_id': cls.kg.id, 'price': 1.20,
        })

    def _new_po(self, qty=10.0, product=None, partner=None):
        po_form = Form(self.env['purchase.order'])
        po_form.partner_id = partner or self.vendor
        with po_form.order_line.new() as line:
            line.product_id = product or self.product
            line.product_qty = qty
        return po_form

    def _choose(self, po_form, seller, **values):
        with po_form.order_line.edit(0) as line:
            for field, value in values.items():
                setattr(line, field, value)
            line.vendor_pricelist_id = seller
        return po_form

    # ── Acceptance criteria ─────────────────────────────────────────────────

    def test_ac01_default_is_standard_price_line(self):
        po = self._new_po().save()
        line = po.order_line
        self.assertEqual(line.vendor_pricelist_id, self.current)
        self.assertEqual(line.vendor_pricelist_id, line.selected_seller_id)
        self.assertFalse(line.vendor_pricelist_manual)
        self.assertAlmostEqual(line.price_unit, 0.78)

    def test_ac02_select_future_price_line(self):
        po_form = self._new_po()
        with po_form.order_line.edit(0) as line:
            line.vendor_pricelist_id = self.future
            self.assertAlmostEqual(line.price_unit, 0.95)
        po = po_form.save()
        self.assertEqual(po.order_line.vendor_pricelist_id, self.future)
        self.assertTrue(po.order_line.vendor_pricelist_manual)
        self.assertAlmostEqual(po.order_line.price_unit, 0.95)
        bodies = ' '.join(po.message_ids.mapped('body'))
        self.assertIn('Vendor price list changed', bodies)
        self.assertIn('Flour T55: $&nbsp;0.95 USD / kg · Min 5 kg ·', bodies)

    def test_ac03_ac04_only_relevant_lines(self):
        line = self._new_po().save().order_line
        # other vendor, other product and expired lines are excluded
        self.assertEqual(line.allowed_vendor_pricelist_ids, self.current | self.future)

    def test_ac04_line_ending_on_order_date_is_kept(self):
        ends_today = self.env['product.supplierinfo'].create({
            'partner_id': self.vendor.id, 'product_tmpl_id': self.product.product_tmpl_id.id,
            'price': 0.80, 'date_end': self.today,
        })
        self.assertIn(ends_today, self._new_po().save().order_line.allowed_vendor_pricelist_ids)

    def test_ac04_ended_line_hidden_on_backdated_rfq(self):
        """A line whose end date has passed is hidden even when the RFQ is dated
        before that end date; a line ending after the order date is shown when
        the order date is in the future."""
        po_form = self._new_po()
        po_form.date_order = fields.Datetime.now() - timedelta(days=10)
        line = po_form.save().order_line
        self.assertNotIn(self.expired, line.allowed_vendor_pricelist_ids)  # ended 3 days ago
        self.assertIn(self.current, line.allowed_vendor_pricelist_ids)
        po_form = self._new_po()
        po_form.date_order = fields.Datetime.now() + timedelta(days=28)
        line = po_form.save().order_line
        self.assertNotIn(self.current, line.allowed_vendor_pricelist_ids)  # ends in 25 days
        self.assertIn(self.future, line.allowed_vendor_pricelist_ids)

    def test_ac05_unit_conversion(self):
        po_form = self._new_po()
        with po_form.order_line.edit(0) as line:
            line.product_uom_id = self.bag
            line.vendor_pricelist_id = self.future
            self.assertAlmostEqual(line.price_unit, 0.95 * 25)
        self.assertAlmostEqual(po_form.save().order_line.price_unit, 23.75)

    def test_ac06_manual_price_kept(self):
        po_form = self._choose(self._new_po(), self.future)
        with po_form.order_line.edit(0) as line:
            line.price_unit = 1.10
        po = po_form.save()
        self.assertAlmostEqual(po.order_line.price_unit, 1.10)
        self.assertEqual(po.order_line.vendor_pricelist_id, self.future)
        po.order_line.product_qty = 12
        self.assertAlmostEqual(po.order_line.price_unit, 1.10)

    def test_back_to_default_line_after_typed_price(self):
        """FR-06: choosing the default line again replaces a typed price."""
        po_form = self._choose(self._new_po(), self.future)
        with po_form.order_line.edit(0) as line:
            line.price_unit = 1.10
            line.vendor_pricelist_id = self.current
            self.assertAlmostEqual(line.price_unit, 0.78)
        po = po_form.save()
        self.assertFalse(po.order_line.vendor_pricelist_manual)
        self.assertAlmostEqual(po.order_line.price_unit, 0.78)
        # same through a direct write
        po.order_line.vendor_pricelist_id = self.future
        po.order_line.price_unit = 1.10
        po.order_line.vendor_pricelist_id = self.current
        self.assertAlmostEqual(po.order_line.price_unit, 0.78)

    def test_ac07_read_only_once_confirmed(self):
        po = self._choose(self._new_po(), self.future).save()
        po.button_confirm()
        self.assertEqual(po.state, 'purchase')
        self.assertEqual(po.order_line.vendor_pricelist_id, self.future)
        with Form(po) as po_form, po_form.order_line.edit(0) as line, self.assertRaises(AssertionError):
            line.vendor_pricelist_id = self.current
        # a later change of quantity or date does not reset the confirmed choice
        po.order_line.product_qty = 40
        self.assertEqual(po.order_line.vendor_pricelist_id, self.future)
        self.assertAlmostEqual(po.order_line.price_unit, 0.95)

    # ── Business rules ──────────────────────────────────────────────────────

    def test_br02_overlapping_lines_all_shown_default_standard(self):
        overlap = self.env['product.supplierinfo'].create({
            'partner_id': self.vendor.id, 'product_tmpl_id': self.product.product_tmpl_id.id,
            'product_uom_id': self.kg.id, 'price': 0.82,
            'date_start': self.today - timedelta(days=5), 'date_end': self.today + timedelta(days=10),
        })
        line = self._new_po().save().order_line
        self.assertIn(overlap, line.allowed_vendor_pricelist_ids)
        self.assertIn(self.current, line.allowed_vendor_pricelist_ids)
        self.assertEqual(line.vendor_pricelist_id, line.product_id._select_seller(
            partner_id=self.vendor, quantity=10, date=self.today, uom_id=self.kg))
        self.assertEqual(line.vendor_pricelist_id, self.current)  # cheapest wins in standard

    def test_br03_order_date_unchanged(self):
        po_form = self._new_po()
        date_before = po_form.date_order
        po = self._choose(po_form, self.future).save()
        self.assertEqual(po.date_order, date_before)

    def test_br04_min_qty_warning_only(self):
        po_form = self._new_po(qty=2.0)
        with self.assertLogs('odoo.tests.form.onchange', level='WARNING') as logs:
            self._choose(po_form, self.future)
        self.assertIn('minimum', logs.output[0])
        po = po_form.save()
        self.assertEqual(po.order_line.vendor_pricelist_id, self.future)
        self.assertAlmostEqual(po.order_line.price_unit, 0.95)

    # ── Filters, conversion and writes ──────────────────────────────────────

    def test_contact_of_vendor_sees_company_lines(self):
        line = self._new_po(partner=self.vendor_contact).save().order_line
        self.assertEqual(line.allowed_vendor_pricelist_ids, self.current | self.future)
        self.assertEqual(line.vendor_pricelist_id, self.current)

    def test_other_company_and_variant_lines_excluded(self):
        company_b = self.env['res.company'].create({'name': 'Company B'})
        other_company_line = self.env['product.supplierinfo'].create({
            'partner_id': self.vendor.id, 'product_tmpl_id': self.product.product_tmpl_id.id,
            'price': 0.60, 'company_id': company_b.id,
        })
        attribute = self.env['product.attribute'].create({
            'name': 'Grade', 'value_ids': [(0, 0, {'name': 'Fine'}), (0, 0, {'name': 'Coarse'})],
        })
        template = self.env['product.template'].create({
            'name': 'Semolina', 'type': 'consu', 'supplier_taxes_id': [(5, 0, 0)],
            'attribute_line_ids': [(0, 0, {'attribute_id': attribute.id, 'value_ids': [(6, 0, attribute.value_ids.ids)]})],
        })
        fine, coarse = template.product_variant_ids
        Seller = self.env['product.supplierinfo']
        tmpl_line = Seller.create({'partner_id': self.vendor.id, 'product_tmpl_id': template.id, 'price': 2.0})
        fine_line = Seller.create({'partner_id': self.vendor.id, 'product_tmpl_id': template.id,
                                   'product_id': fine.id, 'price': 2.5})
        coarse_line = Seller.create({'partner_id': self.vendor.id, 'product_tmpl_id': template.id,
                                     'product_id': coarse.id, 'price': 1.5})
        self.assertNotIn(other_company_line, self._new_po().save().order_line.allowed_vendor_pricelist_ids)
        allowed = self._new_po(product=fine).save().order_line.allowed_vendor_pricelist_ids
        self.assertEqual(allowed, tmpl_line | fine_line)
        self.assertNotIn(coarse_line, allowed)

    def test_currency_conversion(self):
        eur = self.env.ref('base.EUR')
        eur.active = True
        self.env['res.currency.rate'].search([('currency_id', 'in', (eur | self.company.currency_id).ids)]).unlink()
        self.env['res.currency.rate'].create({
            'currency_id': eur.id, 'rate': 0.5, 'name': '2000-01-01', 'company_id': self.company.id,
        })
        eur_line = self.env['product.supplierinfo'].create({
            'partner_id': self.vendor.id, 'product_tmpl_id': self.product.product_tmpl_id.id,
            'product_uom_id': self.kg.id, 'price': 1.0, 'currency_id': eur.id,
            'date_start': self.today + timedelta(days=30),
        })
        po_form = self._choose(self._new_po(), eur_line)
        self.assertAlmostEqual(po_form.save().order_line.price_unit, 2.0)  # 1 EUR = 2 USD

    def test_no_price_lines_manual_price(self):
        """Test scenario 3: empty dropdown, the buyer types the price."""
        po_form = self._new_po(product=self.no_price_product)
        with po_form.order_line.edit(0) as line:
            line.price_unit = 4.25
        line = po_form.save().order_line
        self.assertFalse(line.allowed_vendor_pricelist_ids)
        self.assertFalse(line.vendor_pricelist_id)
        self.assertAlmostEqual(line.price_unit, 4.25)

    def test_choice_kept_on_quantity_change_reset_on_product_change(self):
        po_form = self._new_po()
        with po_form.order_line.edit(0) as line:
            line.vendor_pricelist_id = self.future
            line.product_qty = 40
            self.assertEqual(line.vendor_pricelist_id, self.future)
            self.assertAlmostEqual(line.price_unit, 0.95)
            line.product_id = self.other_product
            self.assertEqual(line.vendor_pricelist_id, self.other_product_line)
            self.assertFalse(line.vendor_pricelist_manual)

    def test_direct_write(self):
        po = self._new_po().save()
        line = po.order_line
        line.vendor_pricelist_id = self.future
        self.assertTrue(line.vendor_pricelist_manual)
        self.assertAlmostEqual(line.price_unit, 0.95)
        self.assertIn('Vendor price list changed', ' '.join(po.message_ids.mapped('body')))
        line.vendor_pricelist_id = self.current
        self.assertFalse(line.vendor_pricelist_manual)
        self.assertAlmostEqual(line.price_unit, 0.78)

    # ── Revision and Replenishment ──────────────────────────────────────────

    def test_revision_cancel_set_to_draft(self):
        """Test scenario 4 (part): cancel, set back to RFQ and choose another line."""
        po = self._choose(self._new_po(), self.future).save()
        po.button_confirm()
        po.button_cancel()
        po.button_draft()
        self.assertEqual(po.state, 'draft')
        self.assertEqual(po.order_line.vendor_pricelist_id, self.future)
        with Form(po) as po_form, po_form.order_line.edit(0) as line:
            line.vendor_pricelist_id = self.current
        self.assertEqual(po.order_line.vendor_pricelist_id, self.current)
        self.assertAlmostEqual(po.order_line.price_unit, 0.78)

    def test_copy_keeps_choice(self):
        po = self._choose(self._new_po(), self.future).save()
        copy = po.copy()
        self.assertEqual(copy.order_line.vendor_pricelist_id, self.future)
        self.assertTrue(copy.order_line.vendor_pricelist_manual)
        self.assertAlmostEqual(copy.order_line.price_unit, 0.95)

    def _replenish(self, qty):
        warehouse = self.env['stock.warehouse'].search([('company_id', '=', self.company.id)], limit=1)
        self.product.route_ids = [(4, warehouse.buy_pull_id.route_id.id)]
        self.env['stock.rule'].run([self.env['stock.rule'].Procurement(
            self.product, qty, self.kg, warehouse.lot_stock_id, 'replenish', 'replenish', self.company,
            {'warehouse_id': warehouse, 'date_planned': fields.Datetime.now() + timedelta(days=10)},
        )])
        return self.env['purchase.order'].search([('partner_id', '=', self.vendor.id), ('state', '=', 'draft')])

    def test_replenishment_rfq_default_and_merge_keeps_choice(self):
        """Test scenario 4: Replenishment creates the RFQ with the default line;
        more quantity from Replenishment keeps the buyer's chosen line and price."""
        self.other_vendor_line.unlink()
        po = self._replenish(10)
        self.assertEqual(len(po), 1)
        line = po.order_line
        self.assertEqual(line.vendor_pricelist_id, self.current)
        self.assertAlmostEqual(line.price_unit, 0.78)
        line.vendor_pricelist_id = self.future
        self.assertAlmostEqual(line.price_unit, 0.95)
        po2 = self._replenish(20)
        self.assertEqual(po2, po)
        self.assertEqual(len(po.order_line), 1)
        self.assertAlmostEqual(po.order_line.product_qty, 30)
        self.assertEqual(po.order_line.vendor_pricelist_id, self.future)
        self.assertAlmostEqual(po.order_line.price_unit, 0.95)
        po.button_confirm()
        self.assertEqual(po.state, 'purchase')
        self.assertAlmostEqual(po.amount_untaxed, 28.5)

    def test_group_by_vendor_pricelist_label(self):
        self._choose(self._new_po(), self.future).save()
        groups = self.env['purchase.order.line'].web_read_group(
            [('product_id', '=', self.product.id)], ['vendor_pricelist_id'], ['__count'])['groups']
        labels = [g['vendor_pricelist_id'][1] for g in groups if g['vendor_pricelist_id']]
        self.assertTrue(any(label.startswith('Mill A · $') and 'Min 5 kg' in label for label in labels), labels)
