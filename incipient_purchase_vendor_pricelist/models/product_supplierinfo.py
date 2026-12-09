from odoo import _, api, models
from odoo.tools import format_amount, format_date, formatLang

# Context key set by the Vendor Price List field on purchase order lines (True),
# or 'with_vendor' to prefix the vendor name (group headers).
LABEL_CONTEXT_KEY = 'incipient_vendor_pricelist_label'


class ProductSupplierinfo(models.Model):
    _inherit = 'product.supplierinfo'

    @api.depends('partner_id', 'price', 'currency_id', 'min_qty', 'product_uom_id', 'date_start', 'date_end')
    @api.depends_context(LABEL_CONTEXT_KEY)
    def _compute_display_name(self):
        """On purchase order lines, show the price, currency, minimum quantity and
        validity dates instead of only the vendor name, so the buyer can tell the
        vendor's price lines apart."""
        if not self.env.context.get(LABEL_CONTEXT_KEY):
            return super()._compute_display_name()
        with_vendor = self.env.context.get(LABEL_CONTEXT_KEY) == 'with_vendor'
        for seller in self:
            label = seller._get_vendor_pricelist_label()
            seller.display_name = f"{seller.partner_id.display_name} · {label}" if with_vendor else label
        return None

    def _get_vendor_pricelist_label(self):
        """e.g. "$ 0.95 USD / kg · Min 500 kg · 01/01/2027 – 12/31/2027"."""
        self.ensure_one()
        return _(
            "%(price)s %(currency)s / %(uom)s · Min %(min_qty)s %(uom)s · %(validity)s",
            price=format_amount(self.env, self.price, self.currency_id),
            currency=self.currency_id.name,
            uom=self.product_uom_id.name,
            min_qty=self._get_min_qty_label(),
            validity=self._get_validity_label(),
        )

    def _get_min_qty_label(self):
        self.ensure_one()
        if float(self.min_qty).is_integer():
            return formatLang(self.env, self.min_qty, digits=0)
        return formatLang(self.env, self.min_qty, dp='Product Unit')

    def _get_validity_label(self):
        self.ensure_one()
        start = format_date(self.env, self.date_start) if self.date_start else False
        end = format_date(self.env, self.date_end) if self.date_end else False
        if start and end:
            return _("%(start)s – %(end)s", start=start, end=end)
        if start:
            return _("From %(start)s", start=start)
        if end:
            return _("Until %(end)s", end=end)
        return _("No validity dates")
