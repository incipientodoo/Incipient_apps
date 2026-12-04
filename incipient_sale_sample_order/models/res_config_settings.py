from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    sample_cost_limit = fields.Monetary(
        related='company_id.sample_cost_limit', readonly=False, currency_field='currency_id')
    sample_followup_days = fields.Integer(related='company_id.sample_followup_days', readonly=False)
    sample_conversion_days = fields.Integer(related='company_id.sample_conversion_days', readonly=False)
    sample_convert_by_category = fields.Boolean(related='company_id.sample_convert_by_category', readonly=False)
    sample_post_expense = fields.Boolean(related='company_id.sample_post_expense', readonly=False)
    sample_journal_id = fields.Many2one(related='company_id.sample_journal_id', readonly=False)
    sample_expense_account_id = fields.Many2one(related='company_id.sample_expense_account_id', readonly=False)
    sample_shipping_account_id = fields.Many2one(related='company_id.sample_shipping_account_id', readonly=False)
