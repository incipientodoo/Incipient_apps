from collections import defaultdict

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    delivery_address_id = fields.Many2one(
        'res.partner', string='Delivery Address',
        compute='_compute_delivery_address_id', store=True, readonly=False, precompute=True, recursive=True, copy=True,
        index='btree_not_null', ondelete='restrict',
        help="Where this line's goods are delivered. Defaults to the order's delivery address and can be any "
             "delivery address of the customer. Lines with different addresses get separate deliveries.")
    delivery_address_locked = fields.Boolean(
        compute='_compute_delivery_address_locked',
        help="Technical: the line's goods were (partly) shipped, so its delivery address can no longer change.")

    # ------------------------------------------------------------------ computes

    @api.depends('order_id.partner_shipping_id', 'order_id.partner_id', 'linked_line_id.delivery_address_id')
    def _compute_delivery_address_id(self):
        followers = {}
        for order in self.order_id:
            # A draft order whose goods lines all share one address follows the order's delivery address
            # when that changes (the usual single-address order). Mixed orders keep their line addresses.
            addresses = order.order_line._lines_with_delivery_address().delivery_address_id
            followers[order] = order.state in ('draft', 'sent') and len(addresses) == 1 and addresses
        for line in self:
            order = line.order_id
            if line.linked_line_id:
                line.delivery_address_id = line.linked_line_id.delivery_address_id or order.partner_shipping_id
                continue
            current = line.delivery_address_id
            if line.display_type:
                line.delivery_address_id = False
            elif not current or not order._is_allowed_line_delivery_address(current):
                line.delivery_address_id = order.partner_shipping_id
            elif followers.get(order) and current == followers[order] and not line.is_delivery:
                line.delivery_address_id = order.partner_shipping_id

    @api.depends('qty_delivered', 'move_ids.state')
    def _compute_delivery_address_locked(self):
        for line in self:
            line.delivery_address_locked = bool(line.qty_delivered) or any(
                move.state == 'done' and move.location_dest_id.usage == 'customer' for move in line.move_ids)

    # ------------------------------------------------------------------ constraints

    @api.constrains('delivery_address_id', 'order_id')
    def _check_delivery_address_id(self):
        for line in self:
            address = line.delivery_address_id
            if address and not line.order_id._is_allowed_line_delivery_address(address):
                raise ValidationError(_(
                    "%(address)s is not a delivery address of %(customer)s. A line can only be delivered to the "
                    "customer or one of its delivery addresses.",
                    address=address.display_name, customer=line.order_id.partner_id.commercial_partner_id.display_name))

    # ------------------------------------------------------------------ helpers

    def _lines_with_delivery_address(self):
        """Goods/service lines that carry a delivery address (no sections, notes, shipping or down payments)."""
        return self.filtered(lambda l: not l.display_type and not l.is_delivery and not l.is_downpayment)

    # ------------------------------------------------------------------ ORM

    def write(self, vals):
        if 'delivery_address_id' not in vals:
            return super().write(vals)
        new_address = self.env['res.partner'].browse(vals['delivery_address_id'])
        changed = self.filtered(lambda l: l.delivery_address_id != new_address)
        locked = changed.filtered('delivery_address_locked')
        if locked:
            raise UserError(_(
                "The delivery address can't be changed on lines whose goods were already shipped:\n%s",
                '\n'.join('- %s: %s' % (l.order_id.name, l.name.splitlines()[0] if l.name else '') for l in locked)))
        old_addresses = {line: line.delivery_address_id for line in changed}
        res = super().write(vals)
        confirmed = changed.filtered(lambda l: l.state == 'sale')
        if confirmed:
            confirmed._reassign_moves_to_delivery_address()
            confirmed.order_id.filtered('delivery_set').write({'recompute_delivery_price': True})
            by_order = defaultdict(list)
            for line in confirmed:
                by_order[line.order_id].append(line)
            for order, lines in by_order.items():
                body = Markup('<p>%s</p><ul>%s</ul>') % (
                    _("Delivery address changed:"),
                    Markup().join(
                        Markup('<li>%s: %s &#8594; %s</li>') % (
                            line.product_id.display_name or line.name,
                            old_addresses[line].display_name or '-', line.delivery_address_id.display_name)
                        for line in lines))
                order.message_post(body=body)
        return res

    def _prepare_procurement_values(self):
        values = super()._prepare_procurement_values()
        if self.delivery_address_id:
            values['partner_id'] = self.delivery_address_id.id
        return values

    def _get_location_final(self):
        location = super()._get_location_final()
        address = self.delivery_address_id
        order_address = self.order_id.partner_shipping_id
        # Only replace the standard customer location (not e.g. an inter-company override).
        if address and address != order_address and location == order_address.property_stock_customer:
            return address.property_stock_customer
        return location

    # ------------------------------------------------------------------ move reassignment

    def _reassign_moves_to_delivery_address(self):
        """Move the open stock moves of confirmed lines to the delivery of their (new) address.

        A delivery whose open moves all move together to an address without another open delivery is simply
        readdressed (it keeps its reference). Otherwise the moves leave it and join, or create, the delivery
        for the new address; a delivery left empty is removed.
        """
        Move = self.env['stock.move']
        open_moves = Move
        for line in self:
            moves = line.move_ids.filtered(lambda m: m.state not in ('done', 'cancel'))
            if moves:
                moves.write({'partner_id': line.delivery_address_id.id})
                open_moves |= moves
        customer_moves = open_moves.filtered(lambda m: m.picking_id and m.location_dest_id.usage == 'customer')
        to_assign = Move
        for picking in customer_moves.picking_id:
            moves = customer_moves.filtered(lambda m: m.picking_id == picking)
            picking_open_moves = picking.move_ids.filtered(lambda m: m.state not in ('done', 'cancel'))
            partners = moves.partner_id
            if moves == picking_open_moves and len(partners) == 1:
                other = moves[0]._search_picking_for_assignation()
                if not other or other == picking:
                    picking.partner_id = partners
                    continue
            to_assign |= moves
        if not to_assign:
            return
        old_pickings = to_assign.picking_id
        to_assign.write({'picking_id': False})
        to_assign._assign_picking()
        for move in to_assign:
            move.move_line_ids.write({'picking_id': move.picking_id.id})
        old_pickings.filtered(lambda p: not p.move_ids and p.state != 'done').unlink()
        to_assign.picking_id.filtered(lambda p: p.state == 'draft').action_confirm()
