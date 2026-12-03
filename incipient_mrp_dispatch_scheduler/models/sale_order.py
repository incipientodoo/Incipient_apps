from odoo import api, fields, models

from .res_partner import DISPATCH_PRIORITIES


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    dispatch_priority = fields.Selection(
        DISPATCH_PRIORITIES, string='Customer Priority',
        compute='_compute_dispatch_priority', store=True, readonly=False, precompute=True, tracking=True,
        help="Priority used to sequence the work orders of this order's manufacturing orders. "
             "Defaults to the customer's priority.")

    @api.depends('partner_id')
    def _compute_dispatch_priority(self):
        for order in self:
            partner = order.partner_id
            order.dispatch_priority = partner.dispatch_priority or partner.commercial_partner_id.dispatch_priority
