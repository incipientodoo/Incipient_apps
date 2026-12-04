from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .product_template import check_hts_format


class CustomsEntryDuty(models.Model):
    _name = 'incipient.customs.entry.duty'
    _description = 'US Customs Entry Duty Layer Amount'
    _order = 'entry_date desc, entry_id, line_sequence, layer_sequence, id'

    line_id = fields.Many2one('incipient.customs.entry.line', string='Entry Line', required=True,
                              ondelete='cascade', index=True)
    entry_id = fields.Many2one(related='line_id.entry_id', store=True, index=True, string='Customs Entry')
    line_sequence = fields.Integer(related='line_id.sequence', store=True, string='Line Sequence')
    line_number = fields.Char(related='line_id.line_number', store=True, string='Line No.')
    layer_id = fields.Many2one('incipient.customs.duty.layer', string='Duty Layer', required=True,
                               ondelete='restrict', index=True)
    layer_sequence = fields.Integer(related='layer_id.sequence', store=True, string='Layer Sequence')
    hts_reference = fields.Char(
        string='Additional HTS', compute='_compute_hts_reference', store=True, readonly=False,
        help="Chapter 99 HTS number reported for this duty layer (e.g. 9903.88.03 for Section 301).")
    rate = fields.Float(string='Rate %', digits=(16, 4), help="Duty rate of this layer as billed by the broker.")
    amount = fields.Monetary(required=True, default=0.0)
    currency_id = fields.Many2one(related='line_id.currency_id', store=True)
    company_currency_id = fields.Many2one(related='entry_id.company_currency_id')
    amount_company = fields.Monetary(
        string='Amount (Company Currency)', compute='_compute_amount_company', store=True,
        currency_field='company_currency_id')
    refund_eligible = fields.Boolean(related='layer_id.refund_eligible', store=True)
    company_id = fields.Many2one(related='line_id.company_id', store=True, index=True)
    entry_date = fields.Date(related='line_id.entry_date', store=True)
    entry_state = fields.Selection(related='entry_id.state', store=True, string='Entry Status')
    refund_status = fields.Selection(related='entry_id.refund_status', store=True)
    product_id = fields.Many2one(related='line_id.product_id', store=True)
    product_categ_id = fields.Many2one(related='line_id.product_id.categ_id', store=True, string='Product Category')
    lot_id = fields.Many2one(related='line_id.lot_id', store=True)
    hts_code = fields.Char(related='line_id.hts_code', store=True, string='HTS Code')
    country_id = fields.Many2one(related='line_id.country_id', store=True, string='Country of Origin')
    vendor_id = fields.Many2one(related='line_id.vendor_id', store=True, string='Vendor')
    port_id = fields.Many2one(related='entry_id.port_id', store=True)
    broker_id = fields.Many2one(related='entry_id.broker_id', store=True)

    _line_layer_uniq = models.Constraint(
        'unique(line_id, layer_id)', 'A duty layer can be recorded only once per entry line.')

    @api.depends('layer_id')
    def _compute_hts_reference(self):
        for duty in self:
            if not duty.hts_reference:
                duty.hts_reference = duty.layer_id.default_hts_reference

    @api.depends('amount', 'entry_date', 'currency_id', 'company_id.currency_id')
    def _compute_amount_company(self):
        for duty in self:
            company = duty.company_id or self.env.company
            currency = duty.currency_id or company.currency_id
            duty.amount_company = currency._convert(
                duty.amount, company.currency_id, company, duty.entry_date or fields.Date.context_today(duty))

    @api.constrains('amount', 'rate')
    def _check_amount(self):
        for duty in self:
            if duty.amount < 0 or duty.rate < 0:
                raise ValidationError(self.env._("Duty amounts and rates cannot be negative."))

    @api.constrains('hts_reference')
    def _check_hts_reference(self):
        for duty in self:
            check_hts_format(self.env, duty.hts_reference)

    @api.depends('layer_id', 'amount')
    def _compute_display_name(self):
        for duty in self:
            duty.display_name = f'{duty.line_id.display_name} - {duty.layer_id.name}'

    @api.model_create_multi
    def create(self, vals_list):
        lines = self.env['incipient.customs.entry.line'].browse(
            [vals['line_id'] for vals in vals_list if vals.get('line_id')])
        lines.entry_id._check_lines_editable()
        return super().create(vals_list)

    def write(self, vals):
        self.entry_id._check_lines_editable()
        return super().write(vals)

    def unlink(self):
        self.entry_id._check_lines_editable()
        return super().unlink()
