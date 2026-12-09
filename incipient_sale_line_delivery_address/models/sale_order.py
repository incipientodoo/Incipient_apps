from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    allowed_line_delivery_address_ids = fields.Many2many(
        'res.partner', compute='_compute_allowed_line_delivery_address_ids',
        help="Technical: addresses a line of this order can be delivered to.")
    delivery_address_count = fields.Integer(
        string='Delivery Addresses', compute='_compute_delivery_address_count', store=True)
    has_multiple_delivery_addresses = fields.Boolean(
        string='Multiple Delivery Addresses', compute='_compute_delivery_address_count', store=True)
    delivery_address_summary_ids = fields.One2many(
        'sale.order.delivery.address', string='Delivery Address Summary',
        compute='_compute_delivery_address_summary_ids')

    @api.depends('order_line.delivery_address_id', 'order_line.price_subtotal', 'order_line.qty_delivered',
                 'picking_ids.state')
    def _compute_delivery_address_summary_ids(self):
        Summary = self.env['sale.order.delivery.address']
        rows = Summary.search([('order_id', 'in', self.ids)]) if self.ids else Summary
        for order in self:
            order.delivery_address_summary_ids = rows.filtered(lambda r: r.order_id == order)

    @api.depends('partner_id', 'partner_shipping_id')
    def _compute_allowed_line_delivery_address_ids(self):
        for order in self:
            order.allowed_line_delivery_address_ids = order._get_allowed_line_delivery_addresses()

    @api.depends('order_line.delivery_address_id', 'order_line.display_type', 'order_line.is_delivery')
    def _compute_delivery_address_count(self):
        for order in self:
            count = len(order.order_line._lines_with_delivery_address().delivery_address_id)
            order.delivery_address_count = count
            order.has_multiple_delivery_addresses = count > 1

    # ------------------------------------------------------------------ address rules

    def _get_allowed_line_delivery_addresses(self):
        """The customer company, its delivery addresses (any level) and the order's own delivery address."""
        self.ensure_one()
        Partner = self.env['res.partner']
        if not self.partner_id:
            return self.partner_shipping_id
        commercial = self.partner_id.commercial_partner_id
        children = Partner.search([
            ('id', 'child_of', commercial.id),
            ('type', '=', 'delivery'),
        ])
        return commercial | children | self.partner_shipping_id

    def _is_allowed_line_delivery_address(self, address):
        self.ensure_one()
        if not address or address == self.partner_shipping_id:
            return True
        if not self.partner_id:
            return False
        commercial = self.partner_id.commercial_partner_id
        if address == commercial:
            return True
        return address.type == 'delivery' and address.commercial_partner_id == commercial

    def _get_delivery_address_groups(self):
        """Ordered {address: lines} of the goods lines, in the order addresses first appear."""
        self.ensure_one()
        groups = {}
        for line in self.order_line._lines_with_delivery_address().sorted(lambda l: (l.sequence, l.id)):
            address = line.delivery_address_id or self.partner_shipping_id
            groups.setdefault(address, self.env['sale.order.line'])
            groups[address] |= line
        return groups

    def _is_multi_delivery_address(self):
        self.ensure_one()
        return len(self._get_delivery_address_groups()) > 1

    # ------------------------------------------------------------------ ORM

    def write(self, vals):
        if 'partner_shipping_id' not in vals:
            return super().write(vals)
        old = {order: order.partner_shipping_id for order in self}
        res = super().write(vals)
        for order, old_address in old.items():
            new_address = order.partner_shipping_id
            if new_address == old_address:
                continue
            # Lines that went to the order's previous delivery address follow the new one (unless shipped).
            followers = order.order_line._lines_with_delivery_address().filtered(
                lambda l: l.delivery_address_id == old_address and not l.delivery_address_locked)
            if followers:
                followers.write({'delivery_address_id': new_address.id})
        return res

    # ------------------------------------------------------------------ shipping cost per address

    def _prepare_delivery_address_rating_order(self, address, lines, carrier):
        """An in-memory copy of the order holding only `lines`, shipped to `address`, for carrier rating."""
        self.ensure_one()
        line_vals = []
        for line in lines:
            line_vals.append(Command.create({
                'name': line.name,
                'product_id': line.product_id.id,
                'product_uom_qty': line.product_uom_qty,
                'product_uom_id': line.product_uom_id.id,
                'price_unit': line.price_unit,
                'discount': line.discount,
                'tax_ids': [Command.set(line.tax_ids.ids)],
                'delivery_address_id': address.id,
            }))
        return self.env['sale.order'].new({
            'name': self.name,
            'company_id': self.company_id.id,
            'partner_id': self.partner_id.id,
            'partner_invoice_id': self.partner_invoice_id.id,
            'partner_shipping_id': address.id,
            'pricelist_id': self.pricelist_id.id,
            'currency_id': self.currency_id.id,
            'fiscal_position_id': self.fiscal_position_id.id,
            'date_order': self.date_order,
            'user_id': self.user_id.id,
            'warehouse_id': self.warehouse_id.id,
            'carrier_id': carrier.id,
            'order_line': line_vals,
        })

    def _rate_shipment_per_delivery_address(self, carrier):
        """Rate `carrier` once per delivery address of the order.

        :return: list of dicts {address, lines, success, price, carrier_price, error_message, warning_message}
        """
        self.ensure_one()
        results = []
        for address, lines in self._get_delivery_address_groups().items():
            goods = lines.filtered(lambda l: l.product_id.type == 'consu')
            if not goods:
                continue
            virtual = self._prepare_delivery_address_rating_order(address, goods, carrier)
            rate = carrier.with_context(order_weight=False).rate_shipment(virtual)
            rate.update(address=address, lines=goods)
            results.append(rate)
        return results

    def _prepare_delivery_line_vals(self, carrier, price_unit):
        values = super()._prepare_delivery_line_vals(carrier, price_unit)
        address_id = self.env.context.get('line_delivery_address_id')
        if address_id:
            address = self.env['res.partner'].browse(address_id)
            values['delivery_address_id'] = address.id
            values['name'] = '%s\n%s' % (values['name'], _("Deliver to: %s", address.display_name))
        return values

    def _create_delivery_line(self, carrier, price_unit):
        if self.env.context.get('line_delivery_address_id') or not self._is_multi_delivery_address():
            return super()._create_delivery_line(carrier, price_unit)
        rates = self._rate_shipment_per_delivery_address(carrier)
        errors = [r for r in rates if not r.get('success')]
        if errors:
            raise UserError('\n'.join(
                '%s: %s' % (r['address'].display_name, r.get('error_message') or _("no rate")) for r in errors))
        lines = self.env['sale.order.line']
        for rate in rates:
            lines |= super(SaleOrder, self.with_context(line_delivery_address_id=rate['address'].id)) \
                ._create_delivery_line(carrier, rate['price'])
        return lines

    # ------------------------------------------------------------------ actions

    def action_view_delivery_addresses(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _("Delivery Addresses"),
            'res_model': 'sale.order.delivery.address',
            'view_mode': 'list',
            'domain': [('order_id', '=', self.id)],
            'context': {'create': False},
        }

    # ------------------------------------------------------------------ report

    def _get_report_lines_by_delivery_address(self, lines):
        """Regroup the report lines per delivery address for multi-address orders.

        Sections and notes travel with the next goods line (or the previous one at the end of the order).
        :return: (sorted lines, {line id: address}) - the address map is empty for single-address orders.
        """
        self.ensure_one()
        if not self._is_multi_delivery_address():
            return lines, {}
        lines = lines.sorted(lambda l: (l.sequence, l.id))
        effective = {}
        pending = []
        last = self.partner_shipping_id
        for line in lines:
            if line.display_type or line.is_downpayment:
                pending.append(line)
                continue
            address = line.delivery_address_id or self.partner_shipping_id
            for waiting in pending:
                effective[waiting.id] = address
            pending = []
            effective[line.id] = address
            last = address
        for waiting in pending:
            effective[waiting.id] = last
        order = []
        for line in lines:
            if effective[line.id] not in order:
                order.append(effective[line.id])
        positions = {line.id: index for index, line in enumerate(lines)}
        sorted_lines = lines.sorted(lambda l: (order.index(effective[l.id]), positions[l.id]))
        return sorted_lines, effective
