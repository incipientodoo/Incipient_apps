from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class ResCompany(models.Model):
    _inherit = 'res.company'

    otif_on_time_tolerance = fields.Integer(
        string='On-Time Tolerance (days)', default=0,
        help='A receipt is on time when it arrives no later than the confirmed date plus this number of days.')
    otif_qty_tolerance = fields.Float(
        string='In-Full Quantity Tolerance (%)', default=0.0, digits=(16, 2),
        help='A line is in full when the received quantity differs from the ordered quantity by no more '
             'than this percentage.')
    otif_early_limit = fields.Integer(
        string='Early Delivery Limit (days)', default=0,
        help='Receipts arriving more than this number of days before the confirmed date are scored late. '
             '0 means early deliveries always count as on time.')
    otif_expedite_horizon = fields.Integer(
        string='Expediting Horizon (days)', default=3,
        help='Open lines whose confirmed date falls within this number of days appear on the expediting list.')
    otif_score_window = fields.Integer(
        string='Vendor Score Period (days)', default=365,
        help='The vendor OTIF score shown on vendors and purchase orders covers lines received in this many '
             'past days.')

    @api.constrains('otif_on_time_tolerance', 'otif_qty_tolerance', 'otif_early_limit',
                    'otif_expedite_horizon', 'otif_score_window')
    def _check_otif_settings(self):
        """Refuse negative OTIF settings, a quantity tolerance above 100% and an empty score period."""
        for company in self:
            if min(company.otif_on_time_tolerance, company.otif_qty_tolerance, company.otif_early_limit,
                   company.otif_expedite_horizon) < 0:
                raise ValidationError(_('OTIF tolerances and the expediting horizon cannot be negative.'))
            if company.otif_qty_tolerance > 100:
                raise ValidationError(_('The in-full quantity tolerance cannot exceed 100%.'))
            if company.otif_score_window < 1:
                raise ValidationError(_('The vendor score period must be at least one day.'))
