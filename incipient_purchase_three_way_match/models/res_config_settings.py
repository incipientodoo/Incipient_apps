from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    match_price_tolerance_type = fields.Selection(related='company_id.match_price_tolerance_type', readonly=False)
    match_price_tolerance_pct = fields.Float(related='company_id.match_price_tolerance_pct', readonly=False)
    match_price_tolerance_amount = fields.Monetary(
        related='company_id.match_price_tolerance_amount', readonly=False, currency_field='company_currency_id')
    match_qty_tolerance_type = fields.Selection(related='company_id.match_qty_tolerance_type', readonly=False)
    match_qty_tolerance_pct = fields.Float(related='company_id.match_qty_tolerance_pct', readonly=False)
    match_qty_tolerance_qty = fields.Float(related='company_id.match_qty_tolerance_qty', readonly=False)
    match_block_mode = fields.Selection(related='company_id.match_block_mode', readonly=False)
    match_ap_user_id = fields.Many2one(related='company_id.match_ap_user_id', readonly=False)
    match_approver_id = fields.Many2one(related='company_id.match_approver_id', readonly=False)
    match_schedule_activity = fields.Boolean(related='company_id.match_schedule_activity', readonly=False)

    def action_match_recheck_all(self):
        """Re-check every open vendor bill of the company against purchase orders and receipts."""
        self.env['account.move']._match_recheck_open_bills([('company_id', '=', self.env.company.id)])
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'type': 'success',
                'message': self.env._('Open vendor bills were matched again.'),
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }
