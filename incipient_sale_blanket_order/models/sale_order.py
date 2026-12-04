from odoo import _, api, fields, models


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    blanket_order_id = fields.Many2one(
        'sale.blanket.order', string="Sales Agreement", compute='_compute_blanket_order_id', store=True,
        index='btree_not_null', readonly=True, copy=False,
        help="Agreement this order releases or consumes.")
    blanket_release = fields.Boolean(string="Agreement Release", compute='_compute_blanket_order_id', store=True)

    @api.depends('order_line.blanket_line_id', 'order_line.blanket_schedule_id')
    def _compute_blanket_order_id(self):
        for order in self:
            lines = order.order_line.filtered('blanket_line_id')
            order.blanket_order_id = lines.blanket_line_id.agreement_id[:1]
            order.blanket_release = bool(lines.filtered('blanket_schedule_id'))

    def _compute_duplicated_order_ids(self):
        """Releases of one agreement share its customer reference on purpose: they are not duplicates."""
        res = super()._compute_duplicated_order_ids()
        for order in self.filtered(lambda o: o.blanket_release and o.duplicated_order_ids):
            order.duplicated_order_ids = order.duplicated_order_ids.filtered(
                lambda o: o.blanket_order_id != order.blanket_order_id)
        return res

    def action_confirm(self):
        res = super().action_confirm()
        self._blanket_refresh_planning()
        return res

    def _action_cancel(self):
        res = super()._action_cancel()
        self._blanket_refresh_planning()
        return res

    def _blanket_refresh_planning(self):
        lines = self.order_line.filtered('blanket_line_id')
        if lines:
            self.env['sale.blanket.order.schedule']._refresh_orderpoints(lines.product_id)

    def action_view_blanket_order(self):
        self.ensure_one()
        return {
            'name': _("Sales Agreement"),
            'type': 'ir.actions.act_window',
            'res_model': 'sale.blanket.order',
            'res_id': self.blanket_order_id.id,
            'view_mode': 'form',
        }

    def _blanket_open_action(self):
        if len(self) == 1:
            return {
                'name': self.name,
                'type': 'ir.actions.act_window',
                'res_model': 'sale.order',
                'res_id': self.id,
                'view_mode': 'form',
                'views': [(False, 'form')],
            }
        return {
            'name': _("Release Quotations"),
            'type': 'ir.actions.act_window',
            'res_model': 'sale.order',
            'view_mode': 'list,form',
            'views': [(False, 'list'), (False, 'form')],
            'domain': [('id', 'in', self.ids)],
        }
