from odoo import api, fields, models


class SaleMarginRequestWizard(models.TransientModel):
    _name = 'sale.margin.request.wizard'
    _description = 'Request Margin Approval'

    order_id = fields.Many2one('sale.order', string='Quotation', required=True, readonly=True)
    line_ids = fields.Many2many('sale.order.line', string='Lines Below Floor', compute='_compute_line_ids')
    reason_id = fields.Many2one('sale.margin.approval.reason', required=True)
    note = fields.Text(
        string='Justification', help='Explain why this quotation should be sold below the minimum margin.')

    @api.depends('order_id')
    def _compute_line_ids(self):
        """Show the quotation lines below their floor or without cost."""
        for wizard in self:
            wizard.line_ids = wizard.order_id._margin_floor_flagged_lines()

    def action_request(self):
        """Send the margin approval request with the chosen reason and justification."""
        self.ensure_one()
        self.order_id._margin_floor_request(self.reason_id, self.note)
        return {'type': 'ir.actions.act_window_close'}
