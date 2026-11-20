from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

FOLLOWUP_TYPES = [
    ('activity', 'Activity'),
    ('opportunity', 'Opportunity'),
    ('quotation', 'Draft Quotation'),
]

# Settings that change the predictions themselves (not only the follow-ups).
RECOMPUTE_FIELDS = ('reorder_min_orders', 'reorder_history_months', 'reorder_lead_days', 'reorder_tolerance_days',
                    'reorder_default_user_id')


class ResCompany(models.Model):
    _inherit = 'res.company'

    reorder_min_orders = fields.Integer(
        'Minimum Orders to Predict', default=3,
        help='A customer and product pair is only predicted with at least this many orders in the history window.')
    reorder_history_months = fields.Integer(
        'History Window (Months)', default=12,
        help='Confirmed sales of this many months are used to learn the buying rhythm.')
    reorder_lead_days = fields.Integer(
        'Follow-up Lead Time (Days)', default=5,
        help='The follow-up is created this many days before the expected order date.')
    reorder_tolerance_days = fields.Integer(
        'Overdue Tolerance (Days)', default=7,
        help='A reorder is overdue when the customer has not ordered this many days after the expected date.')
    reorder_followup_type = fields.Selection(FOLLOWUP_TYPES, 'Follow-up Type', default='activity', required=True)
    reorder_default_user_id = fields.Many2one(
        'res.users', 'Default Follow-up User', domain=[('share', '=', False)],
        help='Receives the follow-ups of customers with neither a salesperson nor a sales team leader.')
    reorder_skip_low_confidence = fields.Boolean(
        'Skip Low-Confidence Follow-ups',
        help='Do not create follow-ups for irregular buyers whose order intervals vary a lot. '
             'Their predictions are still calculated and listed.')

    @api.constrains('reorder_min_orders', 'reorder_history_months', 'reorder_lead_days', 'reorder_tolerance_days')
    def _check_reorder_values(self):
        """ Ensure the reorder settings are usable: at least two orders, one month of history, no negative days. """
        for company in self:
            if company.reorder_min_orders < 2:
                raise ValidationError(_('At least two orders are needed to measure an interval.'))
            if company.reorder_history_months < 1:
                raise ValidationError(_('The history window must be at least one month.'))
            if company.reorder_lead_days < 0 or company.reorder_tolerance_days < 0:
                raise ValidationError(_('The lead time and the overdue tolerance cannot be negative.'))

    def write(self, vals):
        """ Recalculate the company's predictions when a setting that changes them is modified. """
        changed = self.browse()
        if any(name in vals for name in RECOMPUTE_FIELDS):
            changed = self.filtered(lambda company: any(
                company._fields[name].convert_to_write(company[name], company) != vals[name]
                for name in RECOMPUTE_FIELDS if name in vals))
        res = super().write(vals)
        for company in changed:
            Prediction = self.env['sale.reorder.prediction'].sudo()  # settings affect every salesperson
            Prediction._recompute_predictions(company=company)
        return res
