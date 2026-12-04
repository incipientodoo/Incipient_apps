from dateutil.relativedelta import relativedelta

from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class ResPartner(models.Model):
    _inherit = 'res.partner'

    otif_tolerance_override = fields.Boolean(
        string='Own OTIF Tolerances',
        help='Use the tolerances below for this vendor instead of the company defaults.')
    otif_on_time_tolerance = fields.Integer(string='On-Time Tolerance (days)')
    otif_qty_tolerance = fields.Float(string='In-Full Quantity Tolerance (%)', digits=(16, 2))
    otif_early_limit = fields.Integer(
        string='Early Delivery Limit (days)', help='0 means early deliveries always count as on time.')

    otif_scored_count = fields.Integer(string='Scored Lines', compute='_compute_otif_rates', compute_sudo=True)
    otif_on_time_rate = fields.Float(string='On Time %', compute='_compute_otif_rates', compute_sudo=True)
    otif_in_full_rate = fields.Float(string='In Full %', compute='_compute_otif_rates', compute_sudo=True)
    otif_rate = fields.Float(
        string='OTIF %', compute='_compute_otif_rates', compute_sudo=True,
        help='Share of the vendor\'s scored purchase order lines delivered both on time and in full over the '
             'vendor score period set in the purchase settings.')

    @api.constrains('otif_on_time_tolerance', 'otif_qty_tolerance', 'otif_early_limit')
    def _check_otif_tolerances(self):
        """Refuse negative vendor tolerances and a quantity tolerance above 100%."""
        for partner in self:
            if min(partner.otif_on_time_tolerance, partner.otif_qty_tolerance, partner.otif_early_limit) < 0:
                raise ValidationError(_('OTIF tolerances cannot be negative.'))
            if partner.otif_qty_tolerance > 100:
                raise ValidationError(_('The in-full quantity tolerance cannot exceed 100%.'))

    def _otif_tolerances(self, company):
        """Return (on-time days, quantity %, early limit days) for this vendor in ``company``."""
        vendor = self.commercial_partner_id
        source = vendor if vendor.otif_tolerance_override else company
        return source.otif_on_time_tolerance, source.otif_qty_tolerance, source.otif_early_limit

    def _otif_score_domain(self):
        """Domain of the vendors' lines scored within the company's vendor score period."""
        company = self.env.company
        date_from = fields.Date.context_today(self) - relativedelta(days=company.otif_score_window)
        return [
            ('otif_vendor_id', 'in', self.commercial_partner_id.ids),
            ('otif_state', '=', 'scored'),
            ('otif_score_date', '>=', date_from),
            ('company_id', 'in', self.env.companies.ids),
        ]

    def _compute_otif_rates(self):
        """Compute the vendor on-time, in-full and OTIF rates over the vendor score period."""
        self.otif_scored_count = 0
        self.otif_on_time_rate = self.otif_in_full_rate = self.otif_rate = 0.0
        partners = self.filtered('id')
        if not partners:
            return
        groups = self.env['purchase.order.line']._read_group(
            partners._otif_score_domain(), ['otif_vendor_id'],
            ['__count', 'otif_on_time_score:avg', 'otif_in_full_score:avg', 'otif_score:avg'])
        results = {vendor: values for vendor, *values in groups}
        for partner in partners:
            count, on_time, in_full, otif = results.get(partner.commercial_partner_id, (0, 0.0, 0.0, 0.0))
            partner.otif_scored_count = count
            partner.otif_on_time_rate = on_time or 0.0
            partner.otif_in_full_rate = in_full or 0.0
            partner.otif_rate = otif or 0.0

    def action_view_otif_analysis(self):
        """Open the OTIF analysis of the vendor's scored lines, grouped by score month."""
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('incipient_purchase_otif.action_purchase_otif_analysis')
        action['domain'] = self._otif_score_domain()
        action['context'] = {'search_default_groupby_receipt_month': 1}
        action['display_name'] = _('OTIF: %s', self.commercial_partner_id.display_name)
        return action
