from odoo import api, fields, models


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    delivery_at_risk = fields.Boolean(
        string='At Risk', readonly=True, copy=False, tracking=True, index=True,
        help='Set when an accepted reschedule proposal makes the committed delivery date unreachable.')
    delivery_risk_date = fields.Datetime(string='Latest Expected Date', readonly=True, copy=False)
    delivery_risk_reason = fields.Text(string='At-Risk Reason', readonly=True, copy=False)
    delivery_risk_badge = fields.Char(string='Delivery Risk', compute='_compute_delivery_risk_badge')

    @api.depends('delivery_at_risk')
    def _compute_delivery_risk_badge(self):
        """Show an "At Risk" badge on sales orders flagged by an accepted reschedule proposal."""
        for order in self:
            order.delivery_risk_badge = self.env._('At Risk') if order.delivery_at_risk else False

    def write(self, vals):
        """Clear the delivery risk when a new commitment date meets the latest expected date."""
        res = super().write(vals)
        if vals.get('commitment_date'):
            # The customer agreed a new date that the latest expected date meets.
            self.filtered(
                lambda o: o.delivery_at_risk and o.delivery_risk_date and o.commitment_date >= o.delivery_risk_date
            ).action_clear_delivery_risk()
        return res

    def action_clear_delivery_risk(self):
        """Remove the delivery risk flag from the sales orders and log who cleared it."""
        for order in self.filtered('delivery_at_risk'):
            order.write({'delivery_at_risk': False})
            order.message_post(body=self.env._('Delivery risk cleared by %s.', self.env.user.name),
                               subtype_xmlid='mail.mt_note')
        return True
