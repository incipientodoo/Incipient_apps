from odoo import api, fields, models
from odoo.exceptions import ValidationError


class ResCompany(models.Model):
    _inherit = 'res.company'

    sample_cost_limit = fields.Monetary(
        string='Sample Cost Limit', currency_field='currency_id', default=75.0,
        help='Samples whose cost (product cost x quantity + shipping) is above this amount need a sales manager '
             'approval before confirmation. A sample exactly at the limit does not.')
    sample_followup_days = fields.Integer(
        string='Sample Follow-up Delay', default=10,
        help='Number of days after delivery when a follow-up activity is created for the salesperson.')
    sample_conversion_days = fields.Integer(
        string='Sample Conversion Window', default=90,
        help='Number of days after delivery during which a paid order for the sampled product marks the sample '
             'converted.')
    sample_convert_by_category = fields.Boolean(
        string='Convert on Same Product Category',
        help='A paid order for another product of the same product category also converts the sample.')
    sample_post_expense = fields.Boolean(
        string='Post Sample Cost',
        help='When a sample is delivered, post its cost to the sample / marketing expense account instead of '
             'cost of goods sold.')
    sample_journal_id = fields.Many2one(
        'account.journal', string='Sample Cost Journal', check_company=True,
        domain="[('type', '=', 'general')]")
    sample_expense_account_id = fields.Many2one(
        'account.account', string='Sample Expense Account', check_company=True,
        domain="[('account_type', 'in', ('expense', 'expense_direct_cost'))]",
        help='Debited with the product cost and the shipping cost of delivered samples.')
    sample_shipping_account_id = fields.Many2one(
        'account.account', string='Sample Shipping Account', check_company=True,
        help='Credited with the shipping cost of delivered samples (e.g. accrued freight or a freight expense '
             'account).')

    @api.constrains('sample_cost_limit', 'sample_followup_days', 'sample_conversion_days')
    def _check_sample_settings(self):
        """Reject negative sample limits and delays."""
        for company in self:
            if company.sample_cost_limit < 0:
                raise ValidationError(self.env._('The sample cost limit cannot be negative.'))
            if company.sample_followup_days < 0 or company.sample_conversion_days < 0:
                raise ValidationError(self.env._('Sample follow-up delay and conversion window cannot be negative.'))

    @api.constrains('sample_post_expense', 'sample_journal_id', 'sample_expense_account_id',
                    'sample_shipping_account_id')
    def _check_sample_accounting(self):
        """Posting sample costs needs a journal, an expense account and a shipping account."""
        for company in self.filtered('sample_post_expense'):
            if not (company.sample_journal_id and company.sample_expense_account_id
                    and company.sample_shipping_account_id):
                raise ValidationError(self.env._(
                    'To post sample costs, set the sample cost journal, the sample expense account and the '
                    'sample shipping account.'))
