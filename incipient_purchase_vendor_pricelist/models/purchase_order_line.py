from collections import defaultdict

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.tools import float_compare, formatLang

from .product_supplierinfo import LABEL_CONTEXT_KEY

# Order states in which the chosen vendor price line can no longer change: the
# order waits for approval, is confirmed or is cancelled. To choose another line
# the buyer cancels the order and sets it back to RFQ (revision).
VENDOR_PRICELIST_LOCKED_STATES = ('to approve', 'purchase', 'cancel')


class PurchaseOrderLine(models.Model):
    _inherit = 'purchase.order.line'

    vendor_pricelist_id = fields.Many2one(
        'product.supplierinfo',
        string="Vendor Price List",
        compute='_compute_vendor_pricelist_id',
        store=True,
        readonly=False,
        copy=True,
        index='btree_not_null',
        ondelete='set null',
        domain="[('id', 'in', allowed_vendor_pricelist_ids)]",
        help="Vendor price list line used to price this line. Defaults to the line Odoo selects for the "
             "order date; choose another one (for example next year's agreed price) to apply its price.",
    )
    vendor_pricelist_manual = fields.Boolean(
        string="Vendor Price List Chosen Manually",
        compute='_compute_vendor_pricelist_id',
        store=True,
        readonly=False,
        copy=True,
        help="Set when the buyer chose a vendor price list line other than the one Odoo selects by default.",
    )
    allowed_vendor_pricelist_ids = fields.Many2many(
        'product.supplierinfo',
        compute='_compute_allowed_vendor_pricelist_ids',
        help="Technical field: vendor price list lines that can be chosen on this line.",
    )

    # ── Vendor price list selection ─────────────────────────────────────────

    def _is_vendor_pricelist_locked(self):
        self.ensure_one()
        return self.order_id.state in VENDOR_PRICELIST_LOCKED_STATES or bool(self.qty_invoiced)

    def _get_vendor_pricelist_date(self):
        self.ensure_one()
        return fields.Date.context_today(self, timestamp=self.order_id.date_order)

    def _get_standard_vendor_pricelist(self):
        """The vendor price line standard Odoo selects for this line (same call as
        purchase.order.line._compute_selected_seller_id)."""
        self.ensure_one()
        if not self.product_id:
            return self.env['product.supplierinfo']
        return self.product_id._select_seller(
            partner_id=self.partner_id,
            quantity=abs(self.product_qty),
            date=self._get_vendor_pricelist_date(),
            uom_id=self.product_uom_id,
            params=self._get_select_sellers_params(),
        )

    def _get_vendor_pricelist_expiry_date(self):
        """Price lines that ended before this date are not offered: the later of
        today and the order date, so a line whose end date has already passed
        never shows, even on an RFQ dated in the past."""
        self.ensure_one()
        return max(self._get_vendor_pricelist_date(), fields.Date.context_today(self))

    def _get_candidate_vendor_pricelists(self):
        """Price lines of this line's product (and variant) for its company, from
        the vendor or its parent company, whose end date has not passed (see
        _get_vendor_pricelist_expiry_date). Future-dated and undated lines are
        included; the minimum quantity is not a filter (the buyer only gets a
        warning, see BR-04)."""
        self.ensure_one()
        if not self.product_id or not self.partner_id:
            return self.env['product.supplierinfo']
        product = self.product_id.with_company(self.company_id or self.env.company)
        sellers = product._prepare_sellers(params=self._get_select_sellers_params())
        vendors = self.partner_id | self.partner_id.parent_id
        date = self._get_vendor_pricelist_expiry_date()
        return sellers.filtered(
            lambda s: s.partner_id in vendors and (not s.date_end or s.date_end >= date)
        )

    def _is_vendor_pricelist_allowed(self, seller):
        self.ensure_one()
        return bool(seller) and seller in self._get_candidate_vendor_pricelists()

    @api.depends('product_id', 'product_id.seller_ids', 'partner_id', 'company_id', 'order_id.date_order')
    def _compute_allowed_vendor_pricelist_ids(self):
        for line in self:
            line.allowed_vendor_pricelist_ids = line._get_candidate_vendor_pricelists()

    @api.depends('product_id', 'partner_id', 'company_id', 'product_qty', 'product_uom_id', 'order_id.date_order')
    def _compute_vendor_pricelist_id(self):
        for line in self:
            if line._is_vendor_pricelist_locked():
                # Keep the price line the order was confirmed with; a line added
                # to a confirmed order still gets the default one.
                line.vendor_pricelist_id = line.vendor_pricelist_id or line._get_standard_vendor_pricelist()
                line.vendor_pricelist_manual = line.vendor_pricelist_manual
                continue
            chosen = line.vendor_pricelist_id
            if line.vendor_pricelist_manual and chosen and line._is_vendor_pricelist_allowed(chosen):
                # Keep the buyer's choice when only the quantity or unit changed.
                line.vendor_pricelist_id = chosen
                line.vendor_pricelist_manual = True
                continue
            line.vendor_pricelist_id = line._get_standard_vendor_pricelist()
            line.vendor_pricelist_manual = False

    @api.depends('vendor_pricelist_id')
    def _compute_selected_seller_id(self):
        # The chosen vendor price line drives the standard pricing (price, discount,
        # unit and currency conversion, description, lead time).
        result = super()._compute_selected_seller_id()
        for line in self.filtered('vendor_pricelist_id'):
            line.selected_seller_id = line.vendor_pricelist_id
        return result

    @api.depends('vendor_pricelist_id')
    def _compute_price_unit_and_date_planned_and_name(self):
        # Reprice when another vendor price line is chosen (the standard method
        # does not depend on it).
        return super()._compute_price_unit_and_date_planned_and_name()

    def _get_vendor_pricelist_price_unit(self, seller=None):
        """Price of `seller` (default: the chosen price line) converted to the
        line's unit of measure and the order currency, taxes adjusted as in
        standard Odoo."""
        self.ensure_one()
        seller = seller if seller is not None else self.vendor_pricelist_id
        price_unit = self.env['account.tax']._fix_tax_included_price_company(
            seller.price, self.product_id.supplier_taxes_id, self.tax_ids, self.company_id,
        )
        price_unit = seller.currency_id._convert(
            price_unit, self.currency_id, self.company_id,
            self.date_order or fields.Date.context_today(self), False,
        )
        return seller.product_uom_id._compute_price(price_unit, self.product_uom_id)

    def _apply_vendor_pricelist_price(self):
        """Set the unit price and discount from the chosen vendor price line."""
        for line in self:
            if not line.vendor_pricelist_id or line.invoice_lines:
                continue
            line._reset_price_unit(line._get_vendor_pricelist_price_unit())
            line.discount = line.vendor_pricelist_id.discount or 0.0

    def _get_vendor_pricelist_min_qty_warning(self):
        """BR-04: warn (never block) when the ordered quantity is below the
        chosen price line's minimum quantity."""
        self.ensure_one()
        seller = self.vendor_pricelist_id
        if not seller or not seller.min_qty or not self.product_qty:
            return False
        quantity = self.product_qty
        if self.product_uom_id and self.product_uom_id != seller.product_uom_id:
            quantity = self.product_uom_id._compute_quantity(quantity, seller.product_uom_id, round=False)
        precision = self.env['decimal.precision'].precision_get('Product Unit')
        if float_compare(quantity, seller.min_qty, precision_digits=precision) >= 0:
            return False
        return {
            'title': _("Below the minimum quantity"),
            'message': _(
                "The vendor price line %(pricelist)s requires a minimum of %(min_qty)s %(uom)s. "
                "This line orders %(qty)s %(uom)s.",
                pricelist=seller._get_vendor_pricelist_label(),
                min_qty=seller._get_min_qty_label(),
                qty=formatLang(self.env, quantity, dp='Product Unit'),
                uom=seller.product_uom_id.name,
            ),
        }

    @api.onchange('vendor_pricelist_id')
    def _onchange_vendor_pricelist_id(self):
        # Also runs when the compute resets the field (product or vendor changed),
        # so "manual" means: differs from what Odoo selects by default.
        if self._is_vendor_pricelist_locked():
            return None
        was_manual = self.vendor_pricelist_manual
        self.vendor_pricelist_manual = bool(self.vendor_pricelist_id) and (
            self.vendor_pricelist_id != self._get_standard_vendor_pricelist()
        )
        if self.vendor_pricelist_manual or was_manual:
            # The buyer picked a line (or went back to the default one): apply its
            # price even when a unit price was typed before; a price typed
            # afterwards is kept (standard manual-price guard). A reset by the
            # compute (other product or vendor) clears the flag at the same time,
            # so it does not get here and standard pricing applies.
            self._apply_vendor_pricelist_price()
        warning = self._get_vendor_pricelist_min_qty_warning()
        return {'warning': warning} if warning else None

    @api.onchange('product_qty', 'product_uom_id')
    def _onchange_vendor_pricelist_min_qty(self):
        warning = self.vendor_pricelist_manual and self._get_vendor_pricelist_min_qty_warning()
        return {'warning': warning} if warning else None

    # ── Writes and chatter log ──────────────────────────────────────────────

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines.filtered('vendor_pricelist_manual')._log_vendor_pricelist_changes({})
        return lines

    def write(self, vals):
        if 'vendor_pricelist_id' not in vals:
            return super().write(vals)
        previous = {line.id: (line.vendor_pricelist_id, line.vendor_pricelist_manual) for line in self}
        res = super().write(vals)
        if 'vendor_pricelist_manual' not in vals:
            # Direct writes (import, RPC, scripts): same rule as the onchange.
            to_flag = {True: self.browse(), False: self.browse()}
            for line in self.filtered(lambda pol: not pol._is_vendor_pricelist_locked()):
                manual = bool(line.vendor_pricelist_id) and (
                    line.vendor_pricelist_id != line._get_standard_vendor_pricelist()
                )
                if manual != line.vendor_pricelist_manual:
                    to_flag[manual] |= line
            for manual, lines in to_flag.items():
                if lines:
                    super(PurchaseOrderLine, lines).write({'vendor_pricelist_manual': manual})
            if 'price_unit' not in vals:
                self.filtered(
                    lambda pol: (pol.vendor_pricelist_manual or previous[pol.id][1])
                    and not pol._is_vendor_pricelist_locked()
                )._apply_vendor_pricelist_price()
        changed = self.filtered(
            lambda pol: pol.vendor_pricelist_id != previous[pol.id][0]
            and (pol.vendor_pricelist_manual or previous[pol.id][1])
        )
        changed._log_vendor_pricelist_changes({line_id: old for line_id, (old, _manual) in previous.items()})
        return res

    def _log_vendor_pricelist_changes(self, previous):
        """Post one chatter message per order listing the vendor price lines the
        buyer chose (or reset to the default) on its lines."""
        lines_by_order = defaultdict(lambda: self.env['purchase.order.line'])
        for line in self.filtered(lambda pol: pol.product_id and pol.order_id):
            lines_by_order[line.order_id] |= line
        for order, lines in lines_by_order.items():
            items = Markup()
            for line in lines:
                old = previous.get(line.id) or self.env['product.supplierinfo']
                new_label = line.vendor_pricelist_id._get_vendor_pricelist_label() \
                    if line.vendor_pricelist_id else _("None")
                if old:
                    text = _(
                        "%(product)s: %(old)s → %(new)s",
                        product=line.product_id.display_name,
                        old=old._get_vendor_pricelist_label(),
                        new=new_label,
                    )
                else:
                    text = _("%(product)s: %(new)s", product=line.product_id.display_name, new=new_label)
                items += Markup('<li>%s</li>') % text
            order.message_post(body=Markup('%s<ul>%s</ul>') % (_("Vendor price list changed:"), items))

    # ── Grouped lists ───────────────────────────────────────────────────────

    def _web_read_group_groupby_formatter(self, groupby_spec, values):
        """Group headers of "Vendor Price List" show the vendor, price, minimum
        quantity and validity dates."""
        formatter = super()._web_read_group_groupby_formatter(groupby_spec, values)
        if groupby_spec.split(':')[0] != 'vendor_pricelist_id':
            return formatter

        def formatter_vendor_pricelist(value):
            return formatter(value.with_context(**{LABEL_CONTEXT_KEY: 'with_vendor'}) if value else value)

        return formatter_vendor_pricelist
