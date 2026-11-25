from odoo import _, api, fields, models
from odoo.fields import Domain


class PurchaseOrder(models.Model):
    _inherit = 'purchase.order'

    otif_vendor_rate = fields.Float(related='partner_id.commercial_partner_id.otif_rate', string='Vendor OTIF %')
    otif_vendor_on_time_rate = fields.Float(related='partner_id.commercial_partner_id.otif_on_time_rate')
    otif_vendor_in_full_rate = fields.Float(related='partner_id.commercial_partner_id.otif_in_full_rate')
    otif_vendor_scored_count = fields.Integer(related='partner_id.commercial_partner_id.otif_scored_count')
    otif_late_line_count = fields.Integer(
        string='Late Lines', compute='_compute_otif_late_line_count',
        help='Lines past their promise date: open lines still to be received and lines received late.')
    otif_order_scored_count = fields.Integer(string='Order Scored Lines', compute='_compute_otif_order_score')
    otif_order_ok_count = fields.Integer(string='OTIF Lines', compute='_compute_otif_order_score')
    otif_order_rate = fields.Float(
        string='Order OTIF %', compute='_compute_otif_order_score',
        help='Share of the scored lines of this order delivered on time and in full.')

    @api.depends('order_line.otif_state', 'order_line.otif_reference_date', 'order_line.otif_on_time',
                 'order_line.otif_delay_days')
    @api.depends_context('company')
    def _compute_otif_late_line_count(self):
        """Count the lines of the order past their promise date: still open, or received late."""
        late_domain = Domain('otif_expedite_status', 'in', ['late']) | Domain([
            ('otif_state', '=', 'scored'), ('otif_on_time', '=', False), ('otif_delay_days', '>', 0)])
        groups = self.env['purchase.order.line']._read_group(
            Domain('order_id', 'in', self.ids) & late_domain, ['order_id'], ['__count'])
        counts = {order.id: count for order, count in groups}
        for order in self:
            order.otif_late_line_count = counts.get(order.id, 0)

    @api.depends('order_line.otif_state', 'order_line.otif_score')
    def _compute_otif_order_score(self):
        """OTIF result of the order: scored lines, OTIF lines and their share."""
        groups = self.env['purchase.order.line']._read_group(
            [('order_id', 'in', self.ids), ('otif_state', '=', 'scored')], ['order_id'], ['__count', 'otif_score:avg'])
        results = {order.id: (count, rate or 0.0) for order, count, rate in groups}
        for order in self:
            count, rate = results.get(order.id, (0, 0.0))
            order.otif_order_scored_count = count
            order.otif_order_rate = rate
            order.otif_order_ok_count = round(count * rate / 100)

    def action_otif_view_order_analysis(self):
        """Open the scored lines of this order in the OTIF analysis list."""
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('incipient_purchase_otif.action_purchase_otif_analysis')
        action.update({
            'domain': [('order_id', '=', self.id), ('otif_state', '=', 'scored')],
            'context': {},
            'view_mode': 'list,pivot,graph',
            'views': [(self.env.ref('incipient_purchase_otif.purchase_order_line_otif_view_list').id, 'list'),
                      (self.env.ref('incipient_purchase_otif.purchase_order_line_otif_view_pivot').id, 'pivot'),
                      (self.env.ref('incipient_purchase_otif.purchase_order_line_otif_view_graph').id, 'graph')],
            'display_name': _('OTIF: %s', self.name),
        })
        return action

    def button_approve(self, force=False):
        """Approve the order, then capture the expected date as confirmed date on its lines."""
        result = super().button_approve(force=force)
        self.filtered(lambda o: o.state == 'purchase').order_line._otif_set_confirmed_dates()
        return result

    def action_otif_reschedule(self):
        """Open the reschedule wizard for all the lines of the order."""
        self.ensure_one()
        return self.order_line.action_otif_reschedule()

    def action_otif_view_vendor_analysis(self):
        """Open the OTIF analysis of the order's vendor."""
        self.ensure_one()
        return self.partner_id.action_view_otif_analysis()

    def _update_date_planned_for_lines(self, updated_dates):
        """Log expected date changes made by the vendor on the portal with a portal reason."""
        reason = _('Updated by the vendor on the portal.')
        updated_dates = [(line.with_context(otif_change_reason=reason), date) for line, date in updated_dates]
        return super()._update_date_planned_for_lines(updated_dates)
