import base64
import io
from collections import defaultdict

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import UserError

from ..models.customs_entry import REFUND_STATUS

try:
    import xlsxwriter
except ImportError:  # pragma: no cover
    xlsxwriter = None


class CustomsRefundReport(models.TransientModel):
    _name = 'incipient.customs.refund.report'
    _description = 'Customs Duty Refund Report'

    def _default_layers(self):
        return self.env['incipient.customs.duty.layer'].search(
            [('refund_eligible', '=', True), ('company_id', 'in', [False, self.env.company.id])])

    date_from = fields.Date(required=True, default=lambda self: fields.Date.context_today(self) - relativedelta(years=1))
    date_to = fields.Date(required=True, default=fields.Date.context_today)
    layer_ids = fields.Many2many(
        'incipient.customs.duty.layer', 'incipient_customs_refund_report_layer_rel', 'wizard_id', 'layer_id',
        string='Duty Layers', default=_default_layers,
        help="Duty layers to report. Defaults to the refund-eligible layers.")
    refund_status = fields.Selection(
        REFUND_STATUS + [('all', 'All')], string='Claim Status', default='all', required=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related='company_id.currency_id')
    duty_count = fields.Integer(compute='_compute_summary')
    entry_count = fields.Integer(compute='_compute_summary')
    amount_total = fields.Monetary(compute='_compute_summary', string='Total Duty')
    export_file = fields.Binary(readonly=True)
    export_filename = fields.Char(readonly=True)

    @api.constrains('date_from', 'date_to')
    def _check_dates(self):
        for wizard in self:
            if wizard.date_from > wizard.date_to:
                raise UserError(self.env._("The start date must be before the end date."))

    def _get_domain(self):
        self.ensure_one()
        domain = [
            ('entry_state', '=', 'confirmed'),
            ('entry_date', '>=', self.date_from),
            ('entry_date', '<=', self.date_to),
            ('company_id', '=', self.company_id.id),
            ('amount', '!=', 0.0),
        ]
        if self.layer_ids:
            domain.append(('layer_id', 'in', self.layer_ids.ids))
        if self.refund_status != 'all':
            domain.append(('refund_status', '=', self.refund_status))
        return domain

    def _get_duties(self):
        return self.env['incipient.customs.entry.duty'].search(self._get_domain())

    @api.depends('date_from', 'date_to', 'layer_ids', 'refund_status', 'company_id')
    def _compute_summary(self):
        for wizard in self:
            if not (wizard.date_from and wizard.date_to and wizard.company_id):
                wizard.duty_count = wizard.entry_count = 0
                wizard.amount_total = 0.0
                continue
            duties = wizard._get_duties()
            wizard.duty_count = len(duties)
            wizard.entry_count = len(duties.entry_id)
            wizard.amount_total = sum(duties.mapped('amount_company'))

    def action_view(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'incipient_purchase_customs_entry.action_customs_refund_duty')
        action['domain'] = self._get_domain()
        action['display_name'] = self.env._(
            "Refund Report %(start)s - %(end)s", start=self.date_from, end=self.date_to)
        return action

    def action_view_entries(self):
        self.ensure_one()
        entries = self._get_duties().entry_id
        action = self.env['ir.actions.act_window']._for_xml_id(
            'incipient_purchase_customs_entry.action_customs_refund_claims')
        action['domain'] = [('id', 'in', entries.ids)]
        return action

    def action_export_xlsx(self):
        self.ensure_one()
        if not xlsxwriter:
            raise UserError(self.env._("The Python library xlsxwriter is required for the export."))
        duties = self._get_duties()
        if not duties:
            raise UserError(self.env._("No duty matches the selected range and layers."))
        output = io.BytesIO()
        workbook = xlsxwriter.Workbook(output, {'in_memory': True})
        bold = workbook.add_format({'bold': True, 'bg_color': '#F5F1E9', 'border': 1})
        money = workbook.add_format({'num_format': '#,##0.00'})
        money_bold = workbook.add_format({'num_format': '#,##0.00', 'bold': True, 'top': 1})
        date_fmt = workbook.add_format({'num_format': 'yyyy-mm-dd'})
        status_labels = dict(REFUND_STATUS)

        sheet = workbook.add_worksheet('Refund-Eligible Duty')
        sheet.write(0, 0, self.env._('Refund report %(start)s - %(end)s (%(layers)s)', start=self.date_from,
                                     end=self.date_to, layers=', '.join(self.layer_ids.mapped('code')) or 'all'))
        headers = ['Entry Number', 'Entry Date', 'Port', 'Broker', 'Line', 'Product', 'Lot/Serial', 'HTS Number',
                   'Country of Origin', 'Duty Layer', 'Additional HTS', 'Rate %',
                   f'Amount ({duties[:1].currency_id.name or ""})', f'Amount ({self.currency_id.name})',
                   'Claim Status']
        for col, header in enumerate(headers):
            sheet.write(2, col, header, bold)
        widths = [20, 12, 22, 24, 6, 34, 14, 14, 16, 18, 14, 8, 14, 14, 12]
        for col, width in enumerate(widths):
            sheet.set_column(col, col, width)
        row = 3
        for duty in duties.sorted(lambda d: (d.entry_date, d.entry_id.name, d.line_sequence, d.layer_sequence)):
            sheet.write_datetime(row, 1, fields.Datetime.to_datetime(duty.entry_date), date_fmt)
            values = [duty.entry_id.name, None, duty.port_id.display_name or '', duty.broker_id.name or '',
                      duty.line_number or '', duty.product_id.display_name, duty.lot_id.name or '',
                      duty.hts_code or '', duty.country_id.code or '', duty.layer_id.name, duty.hts_reference or '',
                      duty.rate]
            for col, value in enumerate(values):
                if col != 1:
                    sheet.write(row, col, value)
            sheet.write_number(row, 12, duty.amount, money)
            sheet.write_number(row, 13, duty.amount_company, money)
            sheet.write(row, 14, status_labels.get(duty.refund_status, ''))
            row += 1
        sheet.write(row, 11, self.env._('Total'), bold)
        sheet.write_number(row, 13, sum(duties.mapped('amount_company')), money_bold)
        sheet.freeze_panes(3, 0)

        summary = workbook.add_worksheet('By Entry')
        heads = ['Entry Number', 'Entry Date', 'Lines', f'Amount ({self.currency_id.name})', 'Claim Status',
                 'Claim Date', 'Claim Reference', 'Received Amount']
        for col, header in enumerate(heads):
            summary.write(0, col, header, bold)
            summary.set_column(col, col, 18)
        totals = defaultdict(float)
        for duty in duties:
            totals[duty.entry_id] += duty.amount_company
        row = 1
        for entry in sorted(totals, key=lambda e: (e.entry_date, e.name)):
            summary.write(row, 0, entry.name)
            summary.write_datetime(row, 1, fields.Datetime.to_datetime(entry.entry_date), date_fmt)
            summary.write_number(row, 2, len(duties.filtered(lambda d, e=entry: d.entry_id == e).line_id))
            summary.write_number(row, 3, totals[entry], money)
            summary.write(row, 4, status_labels.get(entry.refund_status, ''))
            if entry.refund_claim_date:
                summary.write_datetime(row, 5, fields.Datetime.to_datetime(entry.refund_claim_date), date_fmt)
            summary.write(row, 6, entry.refund_claim_reference or '')
            summary.write_number(row, 7, entry.refund_received_amount, money)
            row += 1
        summary.write(row, 2, self.env._('Total'), bold)
        summary.write_number(row, 3, sum(totals.values()), money_bold)
        workbook.close()
        self.write({
            'export_file': base64.b64encode(output.getvalue()),
            'export_filename': f'customs_refund_report_{self.date_from}_{self.date_to}.xlsx',
        })
        return {
            'type': 'ir.actions.act_url',
            'url': f'/web/content/{self._name}/{self.id}/export_file/{self.export_filename}?download=true',
            'target': 'download',
        }
