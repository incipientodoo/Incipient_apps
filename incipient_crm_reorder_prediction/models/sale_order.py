from odoo import _, fields, models


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    reorder_prediction_ids = fields.One2many('sale.reorder.prediction', 'sale_order_id',
                                             string='Reorder Predictions')
    reorder_prediction_count = fields.Integer(compute='_compute_reorder_prediction_count')

    def _compute_reorder_prediction_count(self):
        """ Count the reorder predictions this quotation was created for. """
        counts = dict(self.env['sale.reorder.prediction']._read_group(
            [('sale_order_id', 'in', self.ids)], ['sale_order_id'], ['__count']))
        for order in self:
            order.reorder_prediction_count = counts.get(order, 0)

    def _action_confirm(self):
        """ Close the reorder activities of the confirmed orders and update the predictions right away. """
        res = super()._action_confirm()
        self.activity_feedback(['incipient_crm_reorder_prediction.mail_activity_type_reorder'],
                               feedback=_('Quotation confirmed.'))
        self._update_reorder_predictions()
        return res

    def _action_cancel(self):
        """ Update the predictions of the cancelled orders that were confirmed, so they stop counting. """
        confirmed = self.filtered(lambda order: order.state == 'sale')
        res = super()._action_cancel()
        confirmed._update_reorder_predictions()
        return res

    def _update_reorder_predictions(self):
        """ Update the predictions of the customers and products of these orders right away (step 5). """
        Prediction = self.env['sale.reorder.prediction'].sudo()  # also other salespeople's predictions
        for company, orders in self.grouped('company_id').items():
            products = orders.order_line.filtered(lambda line: not line.display_type).product_id
            if products:
                Prediction._recompute_predictions(company=company, partners=orders.partner_id.commercial_partner_id,
                                                  products=products)

    def action_view_reorder_predictions(self):
        """ Open the reorder predictions this quotation was created for. """
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'incipient_crm_reorder_prediction.action_sale_reorder_prediction')
        action['domain'] = [('sale_order_id', '=', self.id)]
        action['context'] = {}
        return action


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    order_date = fields.Datetime(related='order_id.date_order', string='Order Date')

    def _is_reorder_line(self):
        """ Lines that tell what the customer buys: not shipping, global discount or loyalty reward lines. """
        self.ensure_one()
        return not (self._is_delivery() or self._is_global_discount()
                    or ('is_reward_line' in self._fields and self.is_reward_line))
