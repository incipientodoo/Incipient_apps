from odoo import api, fields, models

CTP_TRIGGER_FIELDS = {'product_id', 'product_uom_qty', 'product_uom_id'}


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    ctp_state = fields.Selection([
        ('na', "Not Manufactured"),
        ('ok', "Calculated"),
        ('missing', "Missing Data"),
    ], string="Promise Status", readonly=True, copy=False)
    ctp_promise_date = fields.Datetime(
        string="Promise Date", readonly=True, copy=False,
        help="Earliest feasible completion date simulated from current work-center load and component supply.")
    ctp_constraint_type = fields.Selection([
        ('routing', "Routing Duration"),
        ('workcenter', "Work Center"),
        ('component', "Component"),
    ], string="Constraint Type", readonly=True, copy=False)
    ctp_constraint = fields.Char(
        string="Binding Constraint", readonly=True, copy=False,
        help="What prevents the promise date from being earlier, or the missing data when no date could be calculated.")
    ctp_details = fields.Text(string="Simulation Details", readonly=True, copy=False)
    ctp_computed_on = fields.Datetime(string="Calculated On", readonly=True, copy=False)

    @api.model_create_multi
    def create(self, vals_list):
        """Recalculate the promise dates of the orders that received new lines."""
        lines = super().create(vals_list)
        if not self.env.context.get('ctp_skip'):
            lines.order_id._ctp_refresh()
        return lines

    def write(self, vals):
        """Recalculate the promise dates when the product, quantity or unit of a line changes."""
        res = super().write(vals)
        if not self.env.context.get('ctp_skip') and CTP_TRIGGER_FIELDS & set(vals):
            self.order_id._ctp_refresh()
        return res

    def unlink(self):
        """Update the delivery date of the orders after their lines are removed."""
        orders = self.order_id
        res = super().unlink()
        if not self.env.context.get('ctp_skip'):
            orders.exists()._ctp_sync_commitment_date()
        return res

    def _ctp_is_candidate(self):
        """Lines the promise-date engine looks at: real, storable-type product lines."""
        self.ensure_one()
        return not self.display_type and self.product_id and self.product_id.type == 'consu'

    def action_ctp_details(self):
        """Open the simulation details of the line in a dialog."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Promise Date Simulation"),
            'res_model': 'sale.order.line',
            'res_id': self.id,
            'view_mode': 'form',
            'views': [(self.env.ref('incipient_sale_capable_to_promise.sale_order_line_ctp_details_form').id, 'form')],
            'target': 'new',
        }
