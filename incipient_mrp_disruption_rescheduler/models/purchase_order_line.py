from odoo import models


class PurchaseOrderLine(models.Model):
    _inherit = 'purchase.order.line'

    def write(self, vals):
        """Record a late PO disruption when the expected date of a confirmed storable line moves later."""
        if not vals.get('date_planned'):
            return super().write(vals)
        previous = {
            line.id: line.date_planned
            for line in self
            if line.order_id.state == 'purchase' and not line.display_type and line.product_id.is_storable
        }
        res = super().write(vals)
        for line in self.filtered(lambda po_line: po_line.id in previous):
            line._register_late_disruption(previous[line.id])
        return res

    def _register_late_disruption(self, old_date):
        """FR-01: the vendor's expected date moved later on a line still to be received."""
        self.ensure_one()
        new_date = self.date_planned
        if not old_date or not new_date or new_date <= old_date:
            return
        if self.product_uom_id.compare(self.qty_received, self.product_qty) >= 0:
            return
        Event = self.env['mrp.disruption.event']
        order = self.order_id
        Event._register_disruption({
            'event_type': 'late_po',
            'company_id': order.company_id.id,
            'description': self.env._(
                'Late PO: %(po)s, %(product)s %(old)s → %(new)s',
                po=order.name, product=self.product_id.display_name,
                old=Event._format_date(old_date, company=order.company_id),
                new=Event._format_date(new_date, company=order.company_id)),
            'source_document': order.name,
            'source_model': 'purchase.order',
            'source_res_id': order.id,
            'purchase_line_id': self.id,
            'product_id': self.product_id.id,
            'date_old': old_date,
            'date_new': new_date,
            'quantity': self.product_qty - self.qty_received,
            'uom_id': self.product_uom_id.id,
        }, source_key=f'late_po:{self.id}', variant=f'{old_date}>{new_date}')
