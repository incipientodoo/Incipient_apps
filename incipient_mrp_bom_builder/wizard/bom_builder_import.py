import base64
import io

from odoo import _, fields, models
from odoo.exceptions import UserError

TEMPLATE_HEADERS = ['Product', 'BoM Type', 'Slot', 'Options', 'Component', 'Quantity', 'Note']
TEMPLATE_EXAMPLE = ['Desk Lamp', 'Manufacture', 'Shade', 'Finish: Oak', 'Oak Shade', 1, 'Example row - delete']
BOM_TYPES = {'manufacture': 'normal', 'normal': 'normal', 'kit': 'phantom', 'phantom': 'phantom',
             'subcontracting': 'subcontract', 'subcontract': 'subcontract'}


class BomBuilderImport(models.TransientModel):
    """Load BoM rules from the standard Excel template.
    Nothing is written unless every row is valid (check first, then load)."""
    _name = 'bom.builder.import'
    _description = 'BoM Builder Rule Import'

    file = fields.Binary(string='Excel file (.xlsx)')
    filename = fields.Char()
    template_file = fields.Binary(readonly=True)
    template_filename = fields.Char(default='bom_builder_rules_template.xlsx')
    state = fields.Selection([('upload', 'Upload'), ('checked', 'Checked'), ('done', 'Loaded')],
                             default='upload')
    report = fields.Text(readonly=True)
    valid_count = fields.Integer(readonly=True)
    error_count = fields.Integer(readonly=True)
    created_count = fields.Integer(readonly=True)
    updated_count = fields.Integer(readonly=True)

    # ------------------------------------------------------------------ template
    def action_download_template(self):
        import openpyxl
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = 'Rules'
        ws.append(TEMPLATE_HEADERS)
        ws.append(TEMPLATE_EXAMPLE)
        help_ws = wb.create_sheet('How to fill')
        for row in [
            ['Column', 'What to enter'],
            ['Product', 'Name or internal reference of the finished product (or kit) that gets the BoM line'],
            ['BoM Type', 'Manufacture, Kit or Subcontracting'],
            ['Slot', 'Where the part goes, e.g. Wood module, Light source, Rigging kit (created if new)'],
            ['Options', 'When the line applies: "Attribute: Value" pairs separated by ";" '
                        '(e.g. "Finish: Oak; Length: 72"). Empty = all variants. '
                        'Several values of one attribute: "Finish: Oak, Walnut"'],
            ['Component', 'Name or internal reference of the component'],
            ['Quantity', 'Quantity per one finished product'],
        ]:
            help_ws.append(row)
        buf = io.BytesIO()
        wb.save(buf)
        self.template_file = base64.b64encode(buf.getvalue())
        return self._reopen()

    # ------------------------------------------------------------------ parsing
    def _find_product(self, model, text):
        text = (text or '').strip()
        if not text:
            return self.env[model]
        rec = self.env[model].search([('default_code', '=', text)], limit=2)
        if len(rec) != 1:
            rec = self.env[model].search([('name', '=', text)], limit=2)
        return rec if len(rec) == 1 else self.env[model]

    def _parse_options(self, text, template):
        """'Finish: Oak, Walnut; Length: 72' -> product.attribute.value records on the template."""
        values = self.env['product.attribute.value']
        for part in filter(None, [p.strip() for p in (text or '').split(';')]):
            if ':' not in part:
                raise ValueError(_('"%s" is not in "Attribute: Value" form', part))
            attr_name, vals = part.split(':', 1)
            line = template.attribute_line_ids.filtered(
                lambda l: l.attribute_id.name.strip().lower() == attr_name.strip().lower())
            if not line:
                raise ValueError(_('%(product)s has no option "%(attr)s"',
                                   product=template.display_name, attr=attr_name.strip()))
            for val in filter(None, [v.strip() for v in vals.split(',')]):
                match = line.value_ids.filtered(lambda v: v.name.strip().lower() == val.lower())
                if not match:
                    raise ValueError(_('Option "%(attr)s" on %(product)s has no value "%(val)s"',
                                       attr=attr_name.strip(), product=template.display_name, val=val))
                values |= match
        return values

    def _read_rows(self):
        if not self.file:
            raise UserError(_('Please upload an Excel file.'))
        import openpyxl
        try:
            wb = openpyxl.load_workbook(io.BytesIO(base64.b64decode(self.file)), data_only=True)
        except Exception as e:
            raise UserError(_('Could not read the file as .xlsx: %s', e))
        ws = wb.worksheets[0]
        rows = list(ws.iter_rows(values_only=True))
        if not rows:
            raise UserError(_('The file is empty.'))
        header = [str(h or '').strip().lower() for h in rows[0]]
        missing = [h for h in TEMPLATE_HEADERS[:6] if h.lower() not in header]
        if missing:
            raise UserError(_('Missing columns: %s', ', '.join(missing)))
        idx = {h: header.index(h.lower()) for h in TEMPLATE_HEADERS if h.lower() in header}
        for n, row in enumerate(rows[1:], start=2):
            if not any(row):
                continue
            yield n, {h: row[i] for h, i in idx.items()}

    def _check(self):
        """Return (parsed rows, error lines)."""
        parsed, errors = [], []
        for n, r in self._read_rows():
            try:
                template = self._find_product('product.template', str(r['Product'] or ''))
                if not template:
                    raise ValueError(_('product "%s" not found (or not unique)', r['Product']))
                bom_type = BOM_TYPES.get(str(r['BoM Type'] or 'manufacture').strip().lower())
                if not bom_type:
                    raise ValueError(_('BoM type "%s" must be Manufacture, Kit or Subcontracting', r['BoM Type']))
                component = self._find_product('product.product', str(r['Component'] or ''))
                if not component:
                    raise ValueError(_('component "%s" not found (or not unique)', r['Component']))
                try:
                    qty = float(r['Quantity'] or 0)
                except (TypeError, ValueError):
                    raise ValueError(_('quantity "%s" is not a number', r['Quantity']))
                if qty <= 0:
                    raise ValueError(_('quantity must be more than 0'))
                values = self._parse_options(str(r['Options'] or ''), template)
                parsed.append({'row': n, 'template': template, 'bom_type': bom_type,
                               'slot': str(r['Slot'] or '').strip(), 'values': values,
                               'component': component, 'qty': qty, 'note': str(r.get('Note') or '')})
            except ValueError as e:
                errors.append(_('Row %(n)s: %(err)s', n=n, err=e))
        return parsed, errors

    # ------------------------------------------------------------------ actions
    def action_check(self):
        self.ensure_one()
        parsed, errors = self._check()
        self.write({
            'state': 'checked',
            'valid_count': len(parsed),
            'error_count': len(errors),
            'report': '\n'.join(errors) if errors else _('All %s rows are valid. Nothing loaded yet.', len(parsed)),
        })
        return self._reopen()

    def action_load(self):
        self.ensure_one()
        parsed, errors = self._check()
        if errors:
            raise UserError(_('Fix these rows first; nothing was loaded:\n%s', '\n'.join(errors)))
        Rule = self.env['bom.builder.rule']
        Slot = self.env['bom.builder.slot']
        created = updated = 0
        for p in parsed:
            slot = Slot.search([('name', '=ilike', p['slot'])], limit=1) if p['slot'] else Slot
            if p['slot'] and not slot:
                slot = Slot.create({'name': p['slot']})
            # same product + type + slot + component + options = same rule -> update, never duplicate
            existing = Rule.search([
                ('product_tmpl_id', '=', p['template'].id), ('bom_type', '=', p['bom_type']),
                ('slot_id', '=', slot.id or False), ('component_id', '=', p['component'].id),
            ]).filtered(lambda r: set(r.attribute_value_ids.ids) == set(p['values'].ids))[:1]
            vals = {'product_tmpl_id': p['template'].id, 'bom_type': p['bom_type'],
                    'slot_id': slot.id or False, 'component_id': p['component'].id,
                    'product_qty': p['qty'], 'attribute_value_ids': [(6, 0, p['values'].ids)],
                    'note': p['note'] or False}
            if existing:
                if existing.product_qty != p['qty'] or (existing.note or '') != p['note']:
                    existing.write({'product_qty': p['qty'], 'note': p['note'] or False})
                    updated += 1
            else:
                Rule.create(vals)
                created += 1
        self.write({'state': 'done', 'created_count': created, 'updated_count': updated,
                    'report': _('Loaded: %(c)s rules created, %(u)s updated.', c=created, u=updated)})
        return self._reopen()

    def _reopen(self):
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
                'view_mode': 'form', 'target': 'new'}
