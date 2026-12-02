from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestBomBuilder(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Attr = cls.env['product.attribute']
        cls.finish = Attr.create({'name': 'Finish', 'create_variant': 'dynamic', 'value_ids': [
            (0, 0, {'name': n}) for n in ('Oak', 'Walnut', 'Ash')]})
        cls.length = Attr.create({'name': 'Length', 'create_variant': 'dynamic', 'value_ids': [
            (0, 0, {'name': n}) for n in ('36', '72')]})
        cls.light = Attr.create({'name': 'Light', 'create_variant': 'dynamic', 'value_ids': [
            (0, 0, {'name': n}) for n in ('LED A', 'LED B')]})
        cls.product = cls.env['product.template'].create({
            'name': 'Test Fixture', 'type': 'consu',
            'attribute_line_ids': [(0, 0, {'attribute_id': a.id, 'value_ids': [(6, 0, a.value_ids.ids)]})
                                   for a in (cls.finish, cls.length, cls.light)]})
        Prod = cls.env['product.product']
        cls.wood = {v: Prod.create({'name': 'Wood %s' % v.name, 'type': 'consu'}) for v in cls.finish.value_ids}
        cls.led_a = Prod.create({'name': 'LED A part', 'type': 'consu'})
        cls.led_b = Prod.create({'name': 'LED B part', 'type': 'consu'})
        Slot = cls.env['bom.builder.slot']
        cls.slot_wood = Slot.create({'name': 'Wood'})
        cls.slot_light = Slot.create({'name': 'Light source'})
        Rule = cls.env['bom.builder.rule']
        for val, part in cls.wood.items():
            Rule.create({'product_tmpl_id': cls.product.id, 'slot_id': cls.slot_wood.id,
                         'attribute_value_ids': [(6, 0, val.ids)], 'component_id': part.id})
        # only LED A has a rule: LED B combinations are a gap
        Rule.create({'product_tmpl_id': cls.product.id, 'slot_id': cls.slot_light.id,
                     'attribute_value_ids': [(6, 0, cls.light.value_ids[:1].ids)],
                     'component_id': cls.led_a.id})

    def _batch(self):
        return self.env['bom.builder.batch'].create({
            'name': 'T', 'product_tmpl_ids': [(6, 0, self.product.ids)]})

    def test_01_coverage_gaps(self):
        """AC-01: 3 finishes x 2 lengths x 2 lights, LED B missing -> 6 gaps."""
        gaps = self.env['bom.builder.batch']._coverage_gaps(self.product)
        self.assertEqual(len(gaps), 6)
        self.assertTrue(all(slot == self.slot_light for slot, _vals in gaps))

    def test_02_no_duplicates_on_reload(self):
        """AC-02: generating twice creates nothing new the second time."""
        b1 = self._batch()
        b1.action_generate()
        self.assertEqual(b1.created_count, 5)  # 1 BoM + 4 lines
        b2 = self._batch()
        b2.action_generate()
        self.assertEqual(b2.created_count, 0)
        self.assertEqual(b2.skipped_count, 5)
        self.assertEqual(self.env['mrp.bom'].search_count([('product_tmpl_id', '=', self.product.id)]), 1)

    def test_03_changed_quantity_updates(self):
        """AC-03: a changed quantity is an update, not a new line."""
        self._batch().action_generate()
        rule = self.env['bom.builder.rule'].search([('component_id', '=', self.led_a.id)])
        rule.product_qty = 3
        b2 = self._batch()
        b2.action_generate()
        self.assertEqual(b2.updated_count, 1)
        self.assertEqual(b2.created_count, 0)
        line = self.env['mrp.bom.line'].search([('product_id', '=', self.led_a.id)])
        self.assertEqual(line.product_qty, 3)

    def test_04_attribute_filter_on_lines(self):
        """Each wood line applies only to its finish value."""
        self._batch().action_generate()
        line = self.env['mrp.bom.line'].search([('product_id', '=', self.wood[self.finish.value_ids[0]].id)])
        self.assertEqual(line.bom_product_template_attribute_value_ids.product_attribute_value_id,
                         self.finish.value_ids[0])

    def test_05_undo(self):
        """AC-06: undo archives the BoMs the batch created."""
        b = self._batch()
        b.action_generate()
        bom = b.bom_ids
        self.assertTrue(bom.active)
        b.action_undo()
        self.assertFalse(bom.active)
        self.assertEqual(b.state, 'undone')


@tagged('post_install', '-at_install')
class TestBomBuilderImport(TestBomBuilder):

    def _xlsx(self, rows):
        import base64, io, openpyxl
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(['Product', 'BoM Type', 'Slot', 'Options', 'Component', 'Quantity', 'Note'])
        for r in rows:
            ws.append(r)
        buf = io.BytesIO()
        wb.save(buf)
        return base64.b64encode(buf.getvalue())

    def test_10_import_and_reload(self):
        """FR-01 / AC-02: import creates rules; same file again creates none."""
        rows = [['Test Fixture', 'Manufacture', 'Light source', 'Light: LED B', 'LED B part', 1, '']]
        wiz = self.env['bom.builder.import'].create({'file': self._xlsx(rows)})
        wiz.action_check()
        self.assertEqual((wiz.valid_count, wiz.error_count), (1, 0))
        wiz.action_load()
        self.assertEqual(wiz.created_count, 1)
        # coverage is now complete
        self.assertFalse(self.env['bom.builder.batch']._coverage_gaps(self.product))
        wiz2 = self.env['bom.builder.import'].create({'file': self._xlsx(rows)})
        wiz2.action_check()
        wiz2.action_load()
        self.assertEqual((wiz2.created_count, wiz2.updated_count), (0, 0))

    def test_11_bad_rows_block_load(self):
        """BR-01: one bad row -> nothing loaded."""
        rows = [['Test Fixture', 'Manufacture', 'Light source', 'Light: LED B', 'LED B part', 1, ''],
                ['Test Fixture', 'Manufacture', 'Light source', 'Light: LED Z', 'LED B part', 1, '']]
        wiz = self.env['bom.builder.import'].create({'file': self._xlsx(rows)})
        wiz.action_check()
        self.assertEqual(wiz.error_count, 1)
        before = self.env['bom.builder.rule'].search_count([])
        with self.assertRaises(Exception):
            wiz.action_load()
        self.assertEqual(self.env['bom.builder.rule'].search_count([]), before)
