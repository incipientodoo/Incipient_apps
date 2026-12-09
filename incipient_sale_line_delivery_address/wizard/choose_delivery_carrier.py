from markupsafe import Markup

from odoo import _, api, fields, models


class ChooseDeliveryCarrier(models.TransientModel):
    _inherit = 'choose.delivery.carrier'

    is_multi_delivery_address = fields.Boolean(compute='_compute_is_multi_delivery_address')
    address_rate_details = fields.Html(string='Cost per Delivery Address', readonly=True, sanitize=False)

    @api.depends('order_id')
    def _compute_is_multi_delivery_address(self):
        for wizard in self:
            wizard.is_multi_delivery_address = bool(wizard.order_id) and wizard.order_id._is_multi_delivery_address()

    def _get_delivery_rate(self):
        if not self.order_id._is_multi_delivery_address():
            self.address_rate_details = False
            return super()._get_delivery_rate()
        rates = self.order_id._rate_shipment_per_delivery_address(self.carrier_id)
        errors = [r for r in rates if not r.get('success')]
        if errors:
            self.address_rate_details = False
            return {'error_message': '\n'.join(
                '%s: %s' % (r['address'].display_name, r.get('error_message') or _("no rate")) for r in errors)}
        currency = self.order_id.currency_id
        rows = Markup().join(
            Markup('<tr><td>%s</td><td class="text-end">%s</td><td class="text-end">%s</td></tr>') % (
                r['address'].display_name, len(r['lines']), currency.format(r['price']))
            for r in rates)
        self.address_rate_details = Markup(
            '<table class="table table-sm mb-0"><thead><tr><th>%s</th><th class="text-end">%s</th>'
            '<th class="text-end">%s</th></tr></thead><tbody>%s</tbody></table>') % (
            _("Delivery Address"), _("Lines"), _("Cost"), rows)
        warnings = [r['warning_message'] for r in rates if r.get('warning_message')]
        self.delivery_message = '\n'.join(dict.fromkeys(warnings)) or False
        self.delivery_price = sum(r['price'] for r in rates)
        self.display_price = sum(r['carrier_price'] for r in rates)
        return {'no_rate': any(r.get('no_rate') for r in rates)}
