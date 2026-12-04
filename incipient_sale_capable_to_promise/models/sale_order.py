from odoo import api, fields, models

from .ctp_engine import CapableToPromiseSimulation

EMPTY_CTP_VALUES = {
    'ctp_state': False,
    'ctp_promise_date': False,
    'ctp_constraint_type': False,
    'ctp_constraint': False,
    'ctp_details': False,
    'ctp_computed_on': False,
}


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    @api.onchange('order_line')
    def _onchange_order_line_ctp(self):
        """Live preview while editing the quotation. The values are recalculated and stored
        by the server when the lines are saved (see sale.order.line create/write)."""
        if self.state not in ('draft', 'sent'):
            return
        for line, values in self._ctp_simulate_lines().items():
            line.update(values)
        delivery_date = self._ctp_delivery_date()
        if delivery_date:
            self.commitment_date = delivery_date

    def action_ctp_recompute(self):
        """Recalculate the promise dates of the quotation lines on demand."""
        self._ctp_refresh()
        return True

    def action_confirm(self):
        """Refresh promise dates with the current load before confirming, so the delivery gets an up-to-date date."""
        # Refresh with the current load so the delivery order gets an up-to-date date.
        self._ctp_refresh()
        return super().action_confirm()

    def _ctp_simulate_lines(self):
        """Simulate the manufactured lines of the order one after the other, so each line
        sees the capacity and components taken by the lines above it.

        :return: {sale.order.line: values to assign}
        """
        self.ensure_one()
        results = {}
        lines = self.order_line.filtered(lambda line: line._ctp_is_candidate()).sorted(lambda line: line.sequence)
        if not lines:
            return results
        simulation = CapableToPromiseSimulation(self.env, self.company_id, self.warehouse_id)
        computed_on = fields.Datetime.now()
        for line in lines:
            if not line.product_uom_qty:
                results[line] = dict(EMPTY_CTP_VALUES)
                continue
            result = simulation.simulate(
                line.product_id, line.product_uom_qty, line.product_uom_id or line.product_id.uom_id)
            values = dict(EMPTY_CTP_VALUES, ctp_state=result['state'], ctp_computed_on=computed_on)
            if result['state'] == 'ok':
                values.update({
                    'ctp_promise_date': result['date'],
                    'ctp_constraint_type': result['constraint_type'],
                    'ctp_constraint': result['constraint'],
                    'ctp_details': result['details'],
                })
            elif result['state'] == 'missing':
                values['ctp_constraint'] = result['message']
            results[line] = values
        return results

    def _ctp_refresh(self):
        """Recalculate and store the promise dates of quotations, then sync the delivery date."""
        for order in self.filtered(lambda o: o.state in ('draft', 'sent')):
            for line, values in order._ctp_simulate_lines().items():
                line.with_context(ctp_skip=True).write(values)
            order._ctp_sync_commitment_date()

    def _ctp_delivery_date(self):
        """Delivery date covering every product line: the promise date for manufactured lines,
        the standard expected date (customer lead time) for the others. False when the order
        has no calculated promise date or the option is disabled."""
        self.ensure_one()
        if not self.company_id.ctp_auto_commitment_date:
            return False
        lines = self.order_line.filtered(lambda line: line._ctp_is_candidate())
        if not any(line.ctp_state == 'ok' for line in lines):
            return False
        return max(
            line.ctp_promise_date if line.ctp_state == 'ok' else line._expected_date()
            for line in lines
        )

    def _ctp_sync_commitment_date(self):
        """Set the quotation delivery date to the calculated delivery date when it differs."""
        for order in self.filtered(lambda o: o.state in ('draft', 'sent')):
            delivery_date = order._ctp_delivery_date()
            if delivery_date and delivery_date != order.commitment_date:
                order.commitment_date = delivery_date
