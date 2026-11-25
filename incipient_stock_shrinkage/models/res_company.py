from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    stock_adjustment_approval = fields.Boolean(
        string='Approve Large Adjustments', default=True,
        help='Hold inventory adjustment lines whose value at product cost is above the threshold '
             'until an inventory manager approves them.')
    stock_adjustment_threshold = fields.Monetary(
        string='Approval Threshold', currency_field='currency_id', default=500.0,
        help='Absolute value of a count difference (quantity x product cost) above which the adjustment line '
             'needs an inventory manager approval. A difference exactly at the threshold needs no approval.')
    stock_adjustment_manager_bypass = fields.Boolean(
        string='Managers Apply Directly', default=True,
        help='Inventory managers apply large adjustments themselves; the move records them as approver. '
             'When unticked, adjustments above the threshold are held whoever applies them.')
