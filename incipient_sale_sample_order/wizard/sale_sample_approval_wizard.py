from odoo import fields, models


class SaleSampleApprovalWizard(models.TransientModel):
    _name = 'sale.sample.approval.wizard'
    _description = 'Approve or Reject a Sample'

    order_id = fields.Many2one('sale.order', string='Sample', required=True, readonly=True)
    decision = fields.Selection(
        [('approve', 'Approve'), ('reject', 'Reject')], required=True, default='approve')
    currency_id = fields.Many2one(related='order_id.sample_currency_id')
    partner_id = fields.Many2one(related='order_id.partner_id')
    opportunity_id = fields.Many2one(related='order_id.opportunity_id')
    user_id = fields.Many2one(related='order_id.user_id', string='Salesperson')
    sample_product_cost = fields.Monetary(related='order_id.sample_product_cost')
    sample_shipping_cost = fields.Monetary(related='order_id.sample_shipping_cost')
    sample_cost = fields.Monetary(related='order_id.sample_cost')
    sample_cost_limit = fields.Monetary(related='order_id.sample_cost_limit')
    comment = fields.Text(required=True)

    def action_confirm_decision(self):
        """Apply the manager's decision with the comment; an approved sample is confirmed."""
        self.ensure_one()
        self.order_id._sample_decide(self.decision == 'approve', self.comment)
        return {'type': 'ir.actions.act_window_close'}
