import base64
import csv
import io
import re
from collections import defaultdict

from odoo import Command, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_is_zero

try:
    import openpyxl
except ImportError:  # pragma: no cover - declared in external_dependencies
    openpyxl = None
try:
    import xlsxwriter
except ImportError:  # pragma: no cover
    xlsxwriter = None

# Base columns of the broker file, modelled on the CBP Form 7501 / ACE ES-003 "Entry Summary Line
# Details" report: one row per entry summary line (and lot), duty layers and fees as extra columns.
BASE_COLUMNS = [
    ('entry_number', 'Entry Number', ['entry number', 'entry no', 'entry summary number', 'entry']),
    ('line_number', 'Line Number', ['line number', 'line no', 'line', 'entry line number']),
    ('product', 'Product Code', ['product code', 'internal reference', 'part number', 'sku', 'item code',
                                 'product', 'default code']),
    ('lot', 'Lot/Serial', ['lot/serial', 'lot', 'lot number', 'serial', 'serial number', 'lot serial']),
    ('hts', 'HTS Number', ['hts number', 'hts code', 'hts', 'hts no', 'tariff number', 'htsus']),
    ('country', 'Country of Origin', ['country of origin', 'origin', 'coo', 'origin country', 'country']),
    ('quantity', 'Quantity', ['quantity', 'qty', 'line quantity', 'units']),
    ('entered_value', 'Entered Value', ['entered value', 'line entered value', 'line tariff goods value',
                                        'value', 'customs value']),
]


def _norm(value):
    return re.sub(r'[^a-z0-9]+', ' ', str(value or '').lower()).strip()


class CustomsEntryImport(models.TransientModel):
    _name = 'incipient.customs.entry.import'
    _description = 'Import Broker Entry Summary'

    entry_id = fields.Many2one('incipient.customs.entry', required=True, ondelete='cascade')
    file = fields.Binary(string='Broker File', help="XLSX or CSV export of the broker's entry summary.")
    filename = fields.Char()
    mode = fields.Selection(
        [('append', 'Add to existing lines'), ('replace', 'Replace existing lines and fees')],
        default='replace', required=True)
    template_file = fields.Binary(readonly=True)
    template_filename = fields.Char(readonly=True)
    column_help = fields.Html(compute='_compute_column_help', sanitize=False)

    @api.depends('entry_id')
    def _compute_column_help(self):
        layers = self[:1]._get_layers()
        fee_types = self[:1]._get_fee_types()
        layer_cols = ', '.join(f'<code>{layer.code} Amount</code> / <code>{layer.code} Rate</code> / '
                               f'<code>{layer.code} HTS</code>' for layer in layers)
        fee_cols = ', '.join(f'<code>{fee.code} Fee</code>' for fee in fee_types)
        base = ', '.join(f'<code>{label}</code>' for __, label, __ in BASE_COLUMNS)
        for wizard in self:
            wizard.column_help = (
                f'<p class="mb-1">One row per entry summary line (and lot). Columns: {base}.</p>'
                f'<p class="mb-1">Duty layers: {layer_cols or "-"}.</p>'
                f'<p class="mb-0">Entry fees (summed over all rows): {fee_cols or "-"}.</p>')

    def _get_layers(self):
        company = self[:1].entry_id.company_id or self.env.company
        return self.env['incipient.customs.duty.layer'].search(
            [('company_id', 'in', [False, company.id])])

    def _get_fee_types(self):
        company = self[:1].entry_id.company_id or self.env.company
        return self.env['incipient.customs.fee.type'].search(
            [('company_id', 'in', [False, company.id])])

    # ------------------------------------------------------------------ template
    def _get_template_headers(self):
        headers = [label for __, label, __ in BASE_COLUMNS]
        for layer in self._get_layers():
            headers += [f'{layer.code} Amount', f'{layer.code} Rate', f'{layer.code} HTS']
        headers += [f'{fee.code} Fee' for fee in self._get_fee_types()]
        return headers

    def action_download_template(self):
        self.ensure_one()
        if not xlsxwriter:
            raise UserError(self.env._("The Python library xlsxwriter is required to build the template."))
        output = io.BytesIO()
        workbook = xlsxwriter.Workbook(output, {'in_memory': True})
        bold = workbook.add_format({'bold': True, 'bg_color': '#F5F1E9', 'border': 1})
        sheet = workbook.add_worksheet('Entry Lines')
        for col, header in enumerate(self._get_template_headers()):
            sheet.write(0, col, header, bold)
            sheet.set_column(col, col, max(14, len(header) + 2))
        sheet.freeze_panes(1, 0)
        info = workbook.add_worksheet('Instructions')
        info.set_column(0, 0, 24)
        info.set_column(1, 1, 100)
        rows = [
            ('Entry Number', 'Optional. When filled it must match the entry you import into.'),
            ('Line Number', 'Line number of the entry summary (CBP Form 7501 column 27).'),
            ('Product Code', 'Internal reference, barcode or exact product name.'),
            ('Lot/Serial', 'Lot or serial number for tracked products (must exist on the receipt).'),
            ('HTS Number', 'HTS classification as filed by the broker, e.g. 8471.30.0100. '
                           'Empty: taken from the product.'),
            ('Country of Origin', 'ISO 2-letter code (CN, VN, MX...) or country name. Empty: lot or product origin.'),
            ('Quantity', "Quantity in the product's unit of measure."),
            ('Entered Value', 'Entered value of the line in the entry currency.'),
            ('<LAYER> Amount', 'Duty billed for the layer (BASE, S301, S232, IEEPA, OTHER or your own codes).'),
            ('<LAYER> Rate', 'Optional duty rate in percent (7.5 or 7.5%).'),
            ('<LAYER> HTS', 'Optional Chapter 99 HTS number of the layer, e.g. 9903.88.03.'),
            ('<FEE> Fee', 'Entry fees (MPF, HMF...). Values of all rows are added up per fee type.'),
            ('Note', 'Amounts are recorded as billed by the broker. The app does not classify goods or '
                     'calculate duty rates and is not customs or legal advice.'),
        ]
        info.write(0, 0, 'Column', bold)
        info.write(0, 1, 'Content', bold)
        for row, (col, text) in enumerate(rows, start=1):
            info.write(row, 0, col)
            info.write(row, 1, text)
        workbook.close()
        self.write({
            'template_file': base64.b64encode(output.getvalue()),
            'template_filename': 'customs_entry_import_template.xlsx',
        })
        return {
            'type': 'ir.actions.act_url',
            'url': f'/web/content/{self._name}/{self.id}/template_file/{self.template_filename}?download=true',
            'target': 'download',
        }

    # ------------------------------------------------------------------ parsing
    def _read_rows(self):
        """Return (header list, list of (row number, row values))."""
        self.ensure_one()
        if not self.file:
            raise UserError(self.env._("Select the broker file to import."))
        content = base64.b64decode(self.file)
        name = (self.filename or '').lower()
        if name.endswith(('.xlsx', '.xlsm')) or content[:2] == b'PK':
            if not openpyxl:
                raise UserError(self.env._("The Python library openpyxl is required to read XLSX files."))
            try:
                workbook = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
            except Exception as error:  # noqa: BLE001 - any parsing error is reported to the user
                raise UserError(self.env._("The file could not be read as an Excel workbook: %s", error)) from error
            sheet = workbook['Entry Lines'] if 'Entry Lines' in workbook.sheetnames else workbook.worksheets[0]
            rows = [list(row) for row in sheet.iter_rows(values_only=True)]
        else:
            try:
                text = content.decode('utf-8-sig')
            except UnicodeDecodeError:
                text = content.decode('latin-1')
            dialect = csv.Sniffer().sniff(text[:2048], delimiters=',;\t') if text.strip() else csv.excel
            rows = list(csv.reader(io.StringIO(text), dialect))
        # The header is the first row with at least two non-empty cells.
        header_index = next((i for i, row in enumerate(rows)
                             if sum(1 for cell in row if cell not in (None, '')) >= 2), None)
        if header_index is None:
            raise UserError(self.env._("The file is empty."))
        header = [_norm(cell) for cell in rows[header_index]]
        data = [(i + 1, row) for i, row in enumerate(rows) if i > header_index
                and any(cell not in (None, '') for cell in row)]
        return header, data

    def _map_columns(self, header):
        mapping = {}
        for key, __, aliases in BASE_COLUMNS:
            for alias in aliases:
                if alias in header:
                    mapping[key] = header.index(alias)
                    break
        layer_cols = {}
        for layer in self._get_layers():
            code, name = _norm(layer.code), _norm(layer.name)
            cols = {}
            for kind, suffixes in (('amount', ['amount', 'duty', 'duty amount', '']),
                                   ('rate', ['rate', 'duty rate', 'rate %']),
                                   ('hts', ['hts', 'hts number', 'hts reference'])):
                for prefix in (code, name):
                    candidates = [_norm(f'{prefix} {suffix}') for suffix in suffixes]
                    found = next((header.index(c) for c in candidates if c and c in header), None)
                    if found is not None:
                        cols[kind] = found
                        break
            if 'amount' in cols:
                layer_cols[layer] = cols
        fee_cols = {}
        for fee_type in self._get_fee_types():
            code, name = _norm(fee_type.code), _norm(fee_type.name)
            candidates = [_norm(f'{code} fee'), _norm(f'{code} amount'), code, name, _norm(f'{name} amount')]
            found = next((header.index(c) for c in candidates if c in header
                          and header.index(c) not in mapping.values()), None)
            if found is not None:
                fee_cols[fee_type] = found
        missing = [label for key, label, __ in BASE_COLUMNS
                   if key in ('product', 'quantity', 'entered_value') and key not in mapping]
        if missing:
            raise UserError(self.env._(
                "The file misses the required column(s): %(cols)s. Download the template to see the expected "
                "layout.", cols=', '.join(missing)))
        if not layer_cols:
            raise UserError(self.env._(
                "No duty layer column was found (e.g. 'BASE Amount', 'S301 Amount', 'IEEPA Amount'). Column "
                "names follow the codes of the duty layers in Purchase > Configuration > Duty Layers."))
        return mapping, layer_cols, fee_cols

    @staticmethod
    def _cell(row, index):
        if index is None or index >= len(row):
            return None
        value = row[index]
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value

    def _to_float(self, value, label, row_number, errors):
        if value in (None, ''):
            return 0.0
        if isinstance(value, (int, float)):
            return float(value)
        text = str(value).replace('$', '').replace(',', '').replace('%', '').strip()
        negative = text.startswith('(') and text.endswith(')')
        text = text.strip('()')
        try:
            number = float(text)
        except ValueError:
            errors.append(self.env._("Row %(row)s: '%(value)s' is not a number (%(col)s).",
                                     row=row_number, value=value, col=label))
            return 0.0
        return -number if negative else number

    @staticmethod
    def _to_text(value):
        if value is None:
            return ''
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
        return str(value).strip()

    def _find_product(self, code):
        Product = self.env['product.product'].with_context(active_test=False)
        company_domain = [('company_id', 'in', [False, self.entry_id.company_id.id])]
        for field in ('default_code', 'barcode', 'name'):
            product = Product.search([(field, '=', code)] + company_domain, limit=2)
            if len(product) == 1:
                return product
        return Product

    def _find_country(self, value):
        Country = self.env['res.country']
        if len(value) == 2:
            country = Country.search([('code', '=ilike', value)], limit=1)
            if country:
                return country
        return Country.search([('name', '=ilike', value)], limit=1)

    # ------------------------------------------------------------------ import
    def action_import(self):
        self.ensure_one()
        entry = self.entry_id
        if entry.state != 'draft':
            raise UserError(self.env._("Lines can only be imported on draft entries."))
        header, data = self._read_rows()
        mapping, layer_cols, fee_cols = self._map_columns(header)
        errors = []
        line_values = []
        fee_totals = defaultdict(float)
        sequence = 0 if self.mode == 'replace' else max(entry.line_ids.mapped('sequence') or [0])
        for row_number, row in data:
            number = self._to_text(self._cell(row, mapping.get('entry_number')))
            if number and _norm(number) != _norm(entry.name):
                errors.append(self.env._(
                    "Row %(row)s: entry number %(number)s does not match entry %(entry)s.",
                    row=row_number, number=number, entry=entry.name))
                continue
            for fee_type, index in fee_cols.items():
                fee_totals[fee_type] += self._to_float(self._cell(row, index), fee_type.code, row_number, errors)
            code = self._to_text(self._cell(row, mapping['product']))
            if not code:
                # Fee-only rows (e.g. a totals row with MPF/HMF) are allowed.
                continue
            product = self._find_product(code)
            if not product:
                errors.append(self.env._("Row %(row)s: product '%(code)s' not found (internal reference, barcode "
                                         "or name).", row=row_number, code=code))
                continue
            lot = self.env['stock.lot']
            lot_name = self._to_text(self._cell(row, mapping.get('lot')))
            if lot_name:
                lot = self.env['stock.lot'].search([('product_id', '=', product.id), ('name', '=', lot_name),
                                                    ('company_id', 'in', [False, entry.company_id.id])], limit=1)
                if not lot:
                    errors.append(self.env._("Row %(row)s: lot '%(lot)s' of %(product)s not found.",
                                             row=row_number, lot=lot_name, product=product.display_name))
                    continue
            country = self.env['res.country']
            country_value = self._to_text(self._cell(row, mapping.get('country')))
            if country_value:
                country = self._find_country(country_value)
                if not country:
                    errors.append(self.env._("Row %(row)s: country of origin '%(country)s' not recognised.",
                                             row=row_number, country=country_value))
                    continue
            country = country or lot.customs_origin_country_id or product.product_tmpl_id._get_customs_origin_country()
            hts = self._to_text(self._cell(row, mapping.get('hts'))) or product.hts_code or ''
            duties = []
            for layer, cols in layer_cols.items():
                amount = self._to_float(self._cell(row, cols['amount']), f'{layer.code} Amount', row_number, errors)
                rate = self._to_float(self._cell(row, cols.get('rate')), f'{layer.code} Rate', row_number, errors)
                hts_ref = self._to_text(self._cell(row, cols.get('hts')))
                if float_is_zero(amount, precision_rounding=entry.currency_id.rounding) and not rate and not hts_ref:
                    continue
                duties.append(Command.create({
                    'layer_id': layer.id, 'amount': amount, 'rate': rate,
                    'hts_reference': hts_ref or layer.default_hts_reference,
                }))
            sequence += 1
            line_values.append({
                'entry_id': entry.id,
                'sequence': sequence,
                'line_number': self._to_text(self._cell(row, mapping.get('line_number'))) or str(sequence),
                'product_id': product.id,
                'lot_id': lot.id,
                'hts_code': hts,
                'country_id': country.id,
                'quantity': self._to_float(self._cell(row, mapping['quantity']), 'Quantity', row_number, errors),
                'entered_value': self._to_float(self._cell(row, mapping['entered_value']), 'Entered Value',
                                                row_number, errors),
                'duty_ids': duties,
            })
        if errors:
            raise UserError(self.env._("The broker file was not imported:\n%s", '\n'.join(errors[:50])))
        if not line_values:
            raise UserError(self.env._("The file contains no entry lines."))
        if self.mode == 'replace':
            entry.line_ids.unlink()
            if fee_cols:
                entry.fee_ids.unlink()
        fee_commands = [Command.create({'fee_type_id': fee_type.id, 'amount': amount})
                        for fee_type, amount in fee_totals.items()
                        if not float_is_zero(amount, precision_rounding=entry.currency_id.rounding)]
        self.env['incipient.customs.entry.line'].create(line_values)
        if fee_commands:
            entry.write({'fee_ids': fee_commands})
        entry.message_post(body=self.env._(
            "%(count)s line(s) imported from %(file)s.", count=len(line_values), file=self.filename or 'broker file'))
        return {'type': 'ir.actions.act_window_close'}
