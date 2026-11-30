from odoo import fields, models

from .res_company import MATCH_TOLERANCE_FIELDS, TOLERANCE_TYPES


class ResPartner(models.Model):
    _inherit = 'res.partner'

    match_tolerance_override = fields.Boolean(
        string='Vendor Match Tolerances',
        help='Use the tolerances below for this vendor instead of the company tolerances.')
    match_price_tolerance_type = fields.Selection(TOLERANCE_TYPES, string='Price Tolerance Type', default='percent')
    match_price_tolerance_pct = fields.Float(string='Price Tolerance (%)', default=2.0, digits=(16, 2))
    match_price_tolerance_amount = fields.Float(
        string='Price Tolerance (Amount / Unit)', default=0.0, digits='Product Price',
        help='Accepted price increase per unit, in company currency.')
    match_qty_tolerance_type = fields.Selection(TOLERANCE_TYPES, string='Quantity Tolerance Type', default='percent')
    match_qty_tolerance_pct = fields.Float(string='Quantity Tolerance (%)', default=0.0, digits=(16, 2))
    match_qty_tolerance_qty = fields.Float(string='Quantity Tolerance (Units)', default=0.0, digits='Product Unit')

    def _match_tolerances(self, company):
        """Tolerances for this vendor in the given company: vendor override, else company settings."""
        partner = self.commercial_partner_id
        if partner.match_tolerance_override:
            values = {fname: partner[fname] for fname in MATCH_TOLERANCE_FIELDS}
            values['match_price_tolerance_type'] = values['match_price_tolerance_type'] or 'percent'
            values['match_qty_tolerance_type'] = values['match_qty_tolerance_type'] or 'percent'
            values['source'] = 'vendor'
            return values
        values = company._match_tolerances()
        values['source'] = 'company'
        return values

    def write(self, vals):
        res = super().write(vals)
        if 'match_tolerance_override' in vals or any(fname in vals for fname in MATCH_TOLERANCE_FIELDS):
            partners = self.commercial_partner_id
            self.env['account.move']._match_recheck_open_bills(
                [('commercial_partner_id', 'in', partners.ids)])
        return res
