from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

SHIP_RULES = [
    ('ship_complete', 'Ship complete'),
    ('line_complete', 'Line complete'),
    ('partial_min', 'Partial above minimum value'),
    ('partial', 'Partial allowed'),
]
# Odoo's standard Shipping Policy that matches each restrictive rule (BR-05). "Partial allowed" is
# standard Odoo behaviour and keeps the Shipping Policy chosen on the order / company default.
RULE_PICKING_POLICY = {
    'ship_complete': 'one',
    'line_complete': 'direct',
    'partial_min': 'direct',
}


class ResPartner(models.Model):
    _inherit = 'res.partner'

    ship_rule = fields.Selection(
        SHIP_RULES, string='Shipping Rule', default='partial', tracking=True,
        help="How this customer accepts deliveries:\n"
             "- Ship complete: only the whole order, in one shipment.\n"
             "- Line complete: lines may ship separately, but never part of a line.\n"
             "- Partial above minimum value: partial shipments only when the goods shipped are worth "
             "at least the minimum value (at sales price, untaxed).\n"
             "- Partial allowed: standard Odoo behaviour.")
    ship_min_value = fields.Monetary(
        string='Minimum Partial Value', currency_field='ship_min_currency_id', tracking=True,
        help="Minimum value (sales price, untaxed, in the company currency) a partial shipment must reach. "
             "It is converted to the order currency on each sales order.")
    ship_min_currency_id = fields.Many2one(
        'res.currency', compute='_compute_ship_min_currency_id', string='Minimum Value Currency')

    @api.depends_context('company')
    def _compute_ship_min_currency_id(self):
        for partner in self:
            partner.ship_min_currency_id = (partner.company_id or self.env.company).currency_id

    @api.model
    def _commercial_fields(self):
        return super()._commercial_fields() + ['ship_rule', 'ship_min_value']

    @api.constrains('ship_rule', 'ship_min_value')
    def _check_ship_min_value(self):
        for partner in self:
            if partner.ship_rule == 'partial_min' and partner.ship_min_value <= 0:
                raise ValidationError(_(
                    "%s: set a Minimum Partial Value greater than zero for the rule "
                    "'Partial above minimum value'.", partner.display_name))
            if partner.ship_min_value < 0:
                raise ValidationError(_("The Minimum Partial Value cannot be negative."))
