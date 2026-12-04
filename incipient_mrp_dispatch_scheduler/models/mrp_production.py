from odoo import api, fields, models

from .res_partner import DISPATCH_PRIORITIES


class MrpProduction(models.Model):
    _inherit = 'mrp.production'

    dispatch_sale_id = fields.Many2one(
        'sale.order', string='Dispatch Sales Order', compute='_compute_dispatch_values',
        help='Sales order that supplies the customer priority and the fallback due date.')
    dispatch_priority = fields.Selection(
        DISPATCH_PRIORITIES, string='Customer Priority', compute='_compute_dispatch_values')
    dispatch_due_date = fields.Datetime(
        compute='_compute_dispatch_values',
        help='Deadline of the manufacturing order, or the delivery date of its sales order when empty.')

    @api.depends('date_deadline', 'sale_line_id.order_id', 'reference_ids.sale_ids')
    def _compute_dispatch_values(self):
        # Planners may not have access to every sales order: read the link with superuser rights.
        for production in self:
            production_su = production.sudo()  # read-only lookup of the linked sales order, see comment above
            sales = (production_su.sale_line_id.order_id | production_su.reference_ids.sale_ids)
            sale = sales.filtered(lambda s: s.state == 'sale')[:1] or sales[:1]
            production.dispatch_sale_id = sale.id
            production.dispatch_priority = sale.dispatch_priority
            production.dispatch_due_date = (
                production.date_deadline or sale.commitment_date or sale.expected_date or False)
