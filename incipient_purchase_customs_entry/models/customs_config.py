from odoo import api, fields, models
from odoo.exceptions import ValidationError


class CustomsDutyLayer(models.Model):
    _name = 'incipient.customs.duty.layer'
    _description = 'Customs Duty Layer'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(
        required=True,
        help="Short code used in the broker import file (column '<code> Amount', '<code> Rate', '<code> HTS') "
             "and in reports, e.g. BASE, S301, S232, IEEPA.")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    product_id = fields.Many2one(
        'product.product', string='Landed Cost Product',
        domain="[('type', '=', 'service'), ('landed_cost_ok', '=', True)]",
        help="Service product (flagged as a landed cost) used on the landed cost line of this duty layer. "
             "Its expense account is credited when the landed cost is validated.")
    refund_eligible = fields.Boolean(
        help="Duty of this layer is eligible for a refund claim (e.g. a tariff ruled invalid). "
             "It appears on the refund report and in the entry's refund-eligible amount.")
    default_hts_reference = fields.Char(
        string='Default HTS Reference',
        help="Chapter 99 HTS number usually reported for this layer, proposed on new duty lines.")
    company_id = fields.Many2one('res.company', help="Leave empty to share the layer between companies.")
    color = fields.Integer()
    note = fields.Text(string='Description', translate=True)

    _code_company_uniq = models.Constraint(
        'unique(code, company_id)', 'The code of a duty layer must be unique per company.')

    @api.constrains('code')
    def _check_code(self):
        for layer in self:
            if layer.code and not layer.code.strip():
                raise ValidationError(self.env._("The duty layer code cannot be blank."))


class CustomsFeeType(models.Model):
    _name = 'incipient.customs.fee.type'
    _description = 'Customs Entry Fee Type'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(
        required=True,
        help="Short code used in the broker import file (column '<code> Fee'), e.g. MPF, HMF.")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    product_id = fields.Many2one(
        'product.product', string='Landed Cost Product',
        domain="[('type', '=', 'service'), ('landed_cost_ok', '=', True)]",
        help="Service product (flagged as a landed cost) used on the landed cost line of this fee.")
    company_id = fields.Many2one('res.company', help="Leave empty to share the fee type between companies.")
    note = fields.Text(string='Description', translate=True)

    _code_company_uniq = models.Constraint(
        'unique(code, company_id)', 'The code of a fee type must be unique per company.')


class CustomsPort(models.Model):
    _name = 'incipient.customs.port'
    _description = 'US Port of Entry'
    _order = 'code, id'
    _rec_names_search = ['code', 'name']

    code = fields.Char(required=True, help="CBP port code, e.g. 2704 for Los Angeles.")
    name = fields.Char(required=True, translate=True)
    active = fields.Boolean(default=True)

    _code_uniq = models.Constraint('unique(code)', 'A port of entry with this code already exists.')

    @api.depends('code', 'name')
    def _compute_display_name(self):
        for port in self:
            port.display_name = f'{port.code} - {port.name}' if port.code else port.name
