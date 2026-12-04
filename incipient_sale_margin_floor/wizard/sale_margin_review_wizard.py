from odoo import api, fields, models


class SaleMarginReviewWizard(models.TransientModel):
    _name = 'sale.margin.review.wizard'
    _description = 'Review Margin Exception'

    order_id = fields.Many2one('sale.order', string='Quotation', required=True, readonly=True)
    approval_id = fields.Many2one(related='order_id.margin_approval_id')
    pending = fields.Boolean(compute='_compute_request_info')
    requested_by_id = fields.Many2one('res.users', compute='_compute_request_info')
    request_note = fields.Text(string='Justification', compute='_compute_request_info')
    line_ids = fields.Many2many('sale.order.line', string='Lines Below Floor', compute='_compute_line_ids')
    reason_id = fields.Many2one(
        'sale.margin.approval.reason', compute='_compute_reason_id', store=True, readonly=False)
    comment = fields.Text(required=True)

    @api.depends('order_id')
    def _compute_request_info(self):
        """Show who requested the pending approval and their justification, if a request is pending."""
        for wizard in self:
            approval = wizard.order_id.margin_approval_id
            pending = approval.state == 'pending'
            wizard.pending = pending
            wizard.requested_by_id = approval.requested_by_id if pending else False
            wizard.request_note = approval.request_note if pending else False

    @api.depends('order_id')
    def _compute_reason_id(self):
        """Prefill the reason from the pending request, if any."""
        for wizard in self:
            approval = wizard.order_id.margin_approval_id
            wizard.reason_id = approval.reason_id if approval.state == 'pending' else False

    @api.depends('order_id')
    def _compute_line_ids(self):
        """Show the quotation lines below their floor or without cost."""
        for wizard in self:
            wizard.line_ids = wizard.order_id._margin_floor_flagged_lines()

    def action_approve(self):
        """Approve the margin exception with the manager's comment and reason."""
        self.ensure_one()
        self.order_id._margin_floor_decide(True, self.comment, self.reason_id)
        return {'type': 'ir.actions.act_window_close'}

    def action_reject(self):
        """Reject the margin exception with the manager's comment."""
        self.ensure_one()
        self.order_id._margin_floor_decide(False, self.comment, self.reason_id)
        return {'type': 'ir.actions.act_window_close'}
