from odoo import fields, models


class StockAdjustmentRejectWizard(models.TransientModel):
    _name = 'stock.adjustment.reject.wizard'
    _description = 'Reject Inventory Adjustment'

    approval_ids = fields.Many2many('stock.adjustment.approval', string='Requests')
    comment = fields.Text(string='Reason for Rejection', required=True)

    def action_reject(self):
        self.ensure_one()
        self.approval_ids._reject(self.comment)
        return {'type': 'ir.actions.act_window_close'}
