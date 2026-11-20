from odoo import api, fields, models


class PurchasePpvApprovalWizard(models.TransientModel):
    _name = 'purchase.ppv.approval.wizard'
    _description = 'Purchase Price Variance Approval'

    order_id = fields.Many2one('purchase.order', string='Purchase Order', required=True, readonly=True)
    company_currency_id = fields.Many2one(related='order_id.company_currency_id')
    line_ids = fields.Many2many(
        'purchase.order.line', string='Lines Above Threshold', compute='_compute_line_ids')
    ppv_variance_total = fields.Monetary(related='order_id.ppv_variance_total', currency_field='company_currency_id')
    reason = fields.Text(required=True)

    @api.depends('order_id')
    def _compute_line_ids(self):
        """List the order lines above the approval threshold."""
        for wizard in self:
            wizard.line_ids = wizard.order_id.order_line.filtered('ppv_above_threshold')

    def action_approve(self):
        """Approve the price variance with the given reason and confirm the order."""
        self.ensure_one()
        self.order_id._ppv_approve(self.reason)
        return {'type': 'ir.actions.act_window_close'}
