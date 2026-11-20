from odoo.exceptions import ValidationError
from odoo.tests import Form, TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestDualUom(TransactionCase):

    @classmethod
    def setUpClass(cls):
        """Create lb-based bag and pallet units, an unrelated unit, partners and a flour product sold in bags."""
        super().setUpClass()
        cls.warehouse = cls.env['stock.warehouse'].search([('company_id', '=', cls.env.company.id)], limit=1)
        cls.stock_location = cls.warehouse.lot_stock_id
        cls.lb = cls.env.ref('uom.product_uom_lb')
        cls.lb.active = True
        # Standard Odoo 19 units defined relative to the product unit
        cls.bag = cls.env['uom.uom'].create(
            {'name': 'Bag (50 lb)', 'relative_factor': 50, 'relative_uom_id': cls.lb.id})
        cls.pallet = cls.env['uom.uom'].create({
            'name': 'Pallet (40 bags)', 'relative_factor': 40, 'relative_uom_id': cls.bag.id})
        cls.sack = cls.env['uom.uom'].create({'name': 'Sack'})  # no relation to lb
        cls.vendor = cls.env['res.partner'].create({'name': 'Flour Mill'})
        cls.customer = cls.env['res.partner'].create({'name': 'Bakery'})
        cls.flour = cls.env['product.product'].create({
            'name': 'Flour', 'is_storable': True, 'uom_id': cls.lb.id, 'incipient_secondary_uom_id': cls.bag.id})
        cls.plain = cls.env['product.product'].create({'name': 'Plain', 'is_storable': True, 'uom_id': cls.lb.id})

    def _render(self, report, records):
        """Render a QWeb report for the records and return its HTML as text."""
        return str(self.env['ir.actions.report']._render_qweb_html(report, records.ids)[0])

    # ------------------------------------------------------------------ product configuration
    def test_secondary_unit_choices_follow_product_unit(self):
        """Only other units sharing the product unit's reference are proposed as secondary units."""
        allowed = self.flour.product_tmpl_id.incipient_allowed_uom_ids
        self.assertIn(self.bag, allowed)
        self.assertIn(self.pallet, allowed)
        self.assertNotIn(self.lb, allowed, "The product unit itself is not a secondary unit")
        self.assertNotIn(self.sack, allowed, "Units without a common reference are not proposed")

    def test_secondary_unit_choices_per_unit_family(self):
        """lb proposes g, kg, oz, t...; Units proposes Pack of 6; other families never appear."""
        weight = self.flour.product_tmpl_id.incipient_allowed_uom_ids
        for xmlid in ('uom.product_uom_gram', 'uom.product_uom_kgm', 'uom.product_uom_ton'):
            self.assertIn(self.env.ref(xmlid), weight, xmlid)
        for xmlid in ('uom.product_uom_unit', 'uom.product_uom_hour', 'uom.product_uom_litre', 'uom.product_uom_meter'):
            self.assertNotIn(self.env.ref(xmlid), weight, xmlid)
        unit_product = self.env['product.product'].create(
            {'name': 'Chair', 'uom_id': self.env.ref('uom.product_uom_unit').id})
        units = unit_product.product_tmpl_id.incipient_allowed_uom_ids
        self.assertIn(self.env.ref('uom.product_uom_pack_6'), units)
        self.assertNotIn(self.lb, units)
        self.assertNotIn(self.env.ref('uom.product_uom_kgm'), units)

    def test_secondary_unit_requires_common_reference(self):
        """An unrelated unit or the product unit itself is refused as secondary unit."""
        with self.assertRaises(ValidationError):
            self.env['product.product'].create({
                'name': 'Feed', 'uom_id': self.lb.id, 'incipient_secondary_uom_id': self.sack.id})
        with self.assertRaises(ValidationError):
            self.env['product.product'].create({
                'name': 'Feed', 'uom_id': self.lb.id, 'incipient_secondary_uom_id': self.lb.id})

    # ------------------------------------------------------------------ documents
    def test_sale_order_line(self):
        """Sales lines convert the quantity to bags, unrounded, and print it on the quotation."""
        order = self.env['sale.order'].create({
            'partner_id': self.customer.id,
            'order_line': [(0, 0, {'product_id': self.flour.id, 'product_uom_qty': 2000}),
                           (0, 0, {'product_id': self.plain.id, 'product_uom_qty': 10})],
        })
        line, plain_line = order.order_line
        self.assertEqual(line.incipient_secondary_qty, 40)
        self.assertEqual(line.incipient_secondary_uom_id, self.bag)
        self.assertEqual(line.incipient_secondary_display, '40.00 Bag (50 lb)')
        self.assertFalse(plain_line.incipient_secondary_display)
        line.product_uom_qty = 163.5
        self.assertAlmostEqual(line.incipient_secondary_qty, 3.27, msg="Quantities are converted, never rounded")
        html = self._render('sale.action_report_saleorder', order)
        self.assertIn('o_incipient_secondary_qty', html)
        self.assertIn('3.27', html)

    def test_sale_line_in_secondary_unit_not_printed_twice(self):
        """A line already sold in the secondary unit gets no extra printed line."""
        order = self.env['sale.order'].create({
            'partner_id': self.customer.id,
            'order_line': [(0, 0, {'product_id': self.flour.id, 'product_uom_qty': 40, 'product_uom_id': self.bag.id})],
        })
        self.assertEqual(order.order_line.incipient_secondary_qty, 40)
        # Odoo already prints 2,000 lb under 40 Bag: no extra line from this module
        self.assertNotIn('o_incipient_secondary_qty', self._render('sale.action_report_saleorder', order))

    def test_purchase_order_line(self):
        """Purchase lines show the quantity in bags and print it on the RFQ and order."""
        with Form(self.env['purchase.order']) as po_form:
            po_form.partner_id = self.vendor
            with po_form.order_line.new() as line:
                line.product_id = self.flour
                line.product_qty = 1000
        order = po_form.record
        self.assertEqual(order.order_line.product_qty, 1000)
        self.assertEqual(order.order_line.incipient_secondary_display, '20.00 Bag (50 lb)')
        for report in ('purchase.action_report_purchase_order', 'purchase.report_purchase_quotation'):
            self.assertIn('o_incipient_secondary_qty', self._render(report, order), report)

    def test_delivery_and_picking_reports(self):
        """Transfers convert demand and reserved quantity and print bags on delivery slips and picking operations."""
        self.env['stock.quant']._update_available_quantity(self.flour, self.stock_location, 2000)
        order = self.env['sale.order'].create({
            'partner_id': self.customer.id,
            'order_line': [(0, 0, {'product_id': self.flour.id, 'product_uom_qty': 2000})],
        })
        order.action_confirm()
        picking = order.picking_ids
        move = picking.move_ids
        self.assertEqual(move.incipient_secondary_qty, 40)
        self.assertEqual(move.incipient_secondary_quantity, 40, "Reserved quantity is converted too")
        self.assertEqual(move.incipient_secondary_display, '40.00 Bag (50 lb)')
        self.assertEqual(move.move_line_ids.incipient_secondary_qty, 40)
        for report in ('stock.action_report_delivery', 'stock.action_report_picking'):
            html = self._render(report, picking)
            self.assertIn('o_incipient_secondary_qty', html, report)
            self.assertIn('Bag (50 lb)', html, report)
        picking.button_validate()
        self.assertEqual(picking.state, 'done')
        self.assertIn('o_incipient_secondary_qty', self._render('stock.action_report_delivery', picking),
                      "Done delivery slips print both units too")

    def test_manufacturing_order(self):
        """Manufacturing orders show and print the quantity to produce in bags."""
        component = self.env['product.product'].create({'name': 'Wheat', 'is_storable': True, 'uom_id': self.lb.id})
        self.env['mrp.bom'].create({
            'product_tmpl_id': self.flour.product_tmpl_id.id,
            'product_uom_id': self.lb.id,
            'bom_line_ids': [(0, 0, {'product_id': component.id, 'product_qty': 1.0, 'product_uom_id': self.lb.id})],
        })
        production = self.env['mrp.production'].create({'product_id': self.flour.id, 'product_qty': 200})
        self.assertEqual(production.incipient_secondary_qty, 4)
        self.assertEqual(production.incipient_secondary_display, '4.00 Bag (50 lb)')
        self.assertIn('o_incipient_secondary_qty',
                      self._render('mrp.action_report_production_order', production))

    def test_changing_secondary_unit_updates_documents(self):
        """Setting a secondary unit on a product recomputes its open order lines."""
        order = self.env['sale.order'].create({
            'partner_id': self.customer.id,
            'order_line': [(0, 0, {'product_id': self.plain.id, 'product_uom_qty': 2000})],
        })
        self.assertFalse(order.order_line.incipient_secondary_qty)
        self.plain.incipient_secondary_uom_id = self.pallet
        self.assertEqual(order.order_line.incipient_secondary_qty, 1, "2,000 lb = 1 pallet of 40 x 50 lb bags")

    def test_stock_reports(self):
        """Inventory > Reporting > Stock and > Locations show the on-hand quantity in the secondary unit."""
        self.env['stock.quant']._update_available_quantity(self.flour, self.stock_location, 2000)
        self.assertEqual(self.flour.incipient_secondary_qty_available_display, '40.00 Bag (50 lb)')
        self.assertEqual(self.flour.incipient_secondary_free_qty_display, '40.00 Bag (50 lb)')
        quant = self.env['stock.quant'].search([('product_id', '=', self.flour.id),
                                                ('location_id', '=', self.stock_location.id)])
        self.assertEqual(quant.incipient_secondary_display, '40.00 Bag (50 lb)')
        self.assertFalse(self.plain.incipient_secondary_qty_available_display)
        for model, view in (('product.product', 'stock.product_product_stock_tree'),
                            ('stock.quant', 'stock.view_stock_quant_tree_editable'),
                            ('stock.quant', 'stock.view_stock_quant_tree')):
            arch = self.env[model].get_view(self.env.ref(view).id, 'list')['arch']
            self.assertIn('(Secondary)', arch, view)

    def test_product_form_general_tab(self):
        """The secondary unit field appears on the product form right below Quantity On Hand."""
        # Like the other unit fields on the form, it is shown to users with Units of Measure enabled
        self.env.user.group_ids |= self.env.ref('uom.group_uom')
        arch = self.env['product.template'].get_view(
            self.env.ref('product.product_template_form_view').id, 'form')['arch']
        general = arch[arch.index('name="general_information"'):arch.index('name="sales"')]
        self.assertIn('incipient_secondary_uom_id', general)
        self.assertLess(general.index('name="qty_available"'), general.index('name="incipient_secondary_uom_id"'),
                        "The secondary unit is shown right below Quantity On Hand")
        self.assertLess(
            general.index('name="incipient_secondary_uom_id"'), general.index('name="group_standard_price"'))
