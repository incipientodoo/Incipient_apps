from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .res_partner import SHIP_RULES


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    ship_rule = fields.Selection(
        SHIP_RULES, string='Shipping Rule', compute='_compute_ship_rule', store=True,
        help="Customer shipping rule of the sales order, enforced on the delivery to the customer "
             "(the final step) and on its backorders.")
    ship_min_value = fields.Monetary(
        related='sale_id.ship_min_value', string='Minimum Partial Value', currency_field='ship_currency_id')
    ship_currency_id = fields.Many2one(related='sale_id.currency_id', string='Order Currency')
    ship_rule_enforced = fields.Boolean(compute='_compute_ship_rule_status')
    ship_rule_ready = fields.Boolean(
        string='Shipping Rule Met', compute='_compute_ship_rule_status',
        help="The goods reserved for this delivery are a shipment the customer accepts.")
    ship_rule_status = fields.Char(string='Shipping Rule Status', compute='_compute_ship_rule_status')
    ship_available_value = fields.Monetary(
        string='Available Value', compute='_compute_ship_rule_status', currency_field='ship_currency_id',
        help="Value of the reserved goods at sales price, untaxed, in the order currency.")
    ship_has_partial_line = fields.Boolean(compute='_compute_ship_rule_status')
    ship_override_ids = fields.One2many('ship.rule.override', 'picking_id', string='Rule Overrides')
    ship_override_count = fields.Integer(compute='_compute_ship_override_count')

    @api.depends('sale_id.ship_rule', 'picking_type_id.code', 'location_dest_id.usage')
    def _compute_ship_rule(self):
        for picking in self:
            if picking.sale_id and picking.picking_type_id.code == 'outgoing' \
                    and picking.location_dest_id.usage == 'customer':
                picking.ship_rule = picking.sale_id.ship_rule or 'partial'
            else:
                picking.ship_rule = False

    @api.depends('ship_override_ids')
    def _compute_ship_override_count(self):
        for picking in self:
            picking.ship_override_count = len(picking.ship_override_ids)

    # ------------------------------------------------------------------ rule evaluation
    def _ship_is_enforced(self):
        self.ensure_one()
        return self.ship_rule in ('ship_complete', 'line_complete', 'partial_min') \
            and self.state not in ('done', 'cancel')

    def _ship_open_moves(self):
        return self.move_ids.filtered(lambda m: m.state not in ('done', 'cancel') and m.product_uom_qty)

    def _ship_units(self, quantities):
        """Group what would ship into order lines.

        "Complete" is measured against what the sales order still has to deliver, not against
        this transfer's own demand: in multi-step delivery the final step only holds what was picked.

        :param quantities: dict {move: quantity in move UoM}
        :return: list of dicts {product, required, shipped, uom, price, moves}
        """
        self.ensure_one()
        order = self.sudo().sale_id  # warehouse users may lack sale access
        moves = self._ship_open_moves()
        units = []
        by_line = {}
        for move in moves:
            line = move.sudo().sale_line_id  # prices: no sale access
            qty = quantities.get(move, 0.0)
            if line:
                unit = by_line.get(line)
                if not unit:
                    unit = by_line[line] = {
                        'product': line.product_id, 'uom': line.product_uom_id, 'price': line.price_reduce_taxexcl,
                        'required': max(line.product_uom_qty - line.qty_delivered, 0.0),
                        'shipped': 0.0, 'moves': self.env['stock.move'],
                    }
                    units.append(unit)
                unit['shipped'] += move.product_uom._compute_quantity(
                    qty, line.product_uom_id, rounding_method='HALF-UP')
                unit['moves'] |= move
            else:
                company = self.company_id
                price = move.product_id.uom_id._compute_price(move.product_id.lst_price, move.product_uom)
                price = company.currency_id._convert(
                    price, order.currency_id or company.currency_id, company,
                    order.date_order or fields.Date.context_today(self))
                units.append({'product': move.product_id, 'uom': move.product_uom, 'price': price,
                              'required': move.product_uom_qty, 'shipped': qty, 'moves': move})
        # Order lines still to deliver that are not in this transfer yet (e.g. not picked in multi-step).
        if order:
            for line in order.order_line:
                if line in by_line or line.display_type or line.qty_delivered_method != 'stock_move' \
                        or line.product_id.type != 'consu':
                    continue
                remaining = line.product_uom_qty - line.qty_delivered
                if line.product_uom_id.compare(remaining, 0) > 0:
                    units.append({'product': line.product_id, 'uom': line.product_uom_id,
                                  'price': line.price_reduce_taxexcl, 'required': remaining, 'shipped': 0.0,
                                  'moves': self.env['stock.move']})
        return [u for u in units if u['uom'].compare(u['required'], 0) > 0 or u['moves']]

    def _ship_evaluate(self, quantities, readiness=False):
        """Check a shipment against the rule.

        :param quantities: dict {move: quantity in move UoM} of what would ship.
        :param readiness: True to check whether the reserved goods make an acceptable shipment
            (readiness), False to check the shipment being validated.
        :return: (ok, message, value)
        """
        self.ensure_one()
        units = self._ship_units(quantities)
        value = sum(u['shipped'] * u['price'] for u in units)
        full = [u for u in units if u['uom'].compare(u['shipped'], u['required']) >= 0]
        partial = [u for u in units if not u['uom'].is_zero(u['shipped'])
                   and u['uom'].compare(u['shipped'], u['required']) < 0]
        if not units or len(full) == len(units):
            return True, _("Complete shipment: everything still to deliver ships now."), value
        if not readiness and not full and not partial:
            return True, False, value  # nothing to ship: standard Odoo error applies

        def names(us):
            return ", ".join(dict.fromkeys(u['product'].display_name for u in us))

        currency = self.ship_currency_id or self.company_id.currency_id
        rule = self.ship_rule
        if rule == 'ship_complete':
            missing = [u for u in units if u not in full]
            return False, _(
                "Ship complete: %(count)s of %(total)s order lines would not ship complete (%(products)s).",
                count=len(missing), total=len(units), products=names(missing)), value
        if rule == 'line_complete':
            if readiness:
                if full:
                    return True, _("Line complete: %(count)s of %(total)s order lines can ship complete.",
                                   count=len(full), total=len(units)), value
                return False, _("Line complete: no order line is fully available yet."), value
            if partial:
                return False, _(
                    "Line complete: lines cannot ship partially (%(products)s). Ship each of them complete "
                    "or set its quantity to 0 to leave it for the backorder.", products=names(partial)), value
            return True, False, value
        if rule == 'partial_min':
            minimum = self.ship_min_value
            if currency.compare_amounts(value, minimum) >= 0:
                return True, _("Partial above minimum: %(value)s %(what)s, minimum %(min)s.",
                               value=currency.format(value), what=_("available") if readiness else _("to ship"),
                               min=currency.format(minimum)), value
            return False, _("Partial above minimum: %(value)s %(what)s, below the minimum of %(min)s.",
                            value=currency.format(value), what=_("available") if readiness else _("to ship"),
                            min=currency.format(minimum)), value
        return True, False, value

    def _ship_reserved_quantities(self):
        """Quantities reserved per move. A move that is not reserved counts as 0."""
        return {
            m: (m.product_uom_qty if m.state == 'assigned' else m.quantity if m.state == 'partially_available' else 0.0)
            for m in self._ship_open_moves()
        }

    def _ship_shipped_quantities(self):
        """Quantities that validation would ship, following Odoo's picked logic: when some moves are
        picked, only those ship; when none is, every move ships its quantity."""
        moves = self._ship_open_moves()
        any_picked = any(m.picked for m in moves)
        return {m: (m.quantity if (m.picked or not any_picked) else 0.0) for m in moves}

    def _ship_shipment_signature(self, quantities=None):
        quantities = quantities if quantities is not None else self._ship_shipped_quantities()
        return ";".join("%s:%s" % (m.id, round(q, 6)) for m, q in sorted(quantities.items(), key=lambda i: i[0].id))

    @api.depends('ship_rule', 'state', 'move_ids.state', 'move_ids.quantity', 'move_ids.product_uom_qty',
                 'sale_id.ship_min_value')
    def _compute_ship_rule_status(self):
        for picking in self:
            enforced = bool(picking.ship_rule) and picking.ship_rule != 'partial' \
                and picking.state not in ('done', 'cancel', 'draft')
            ok, message, value = (True, False, 0.0)
            if enforced:
                ok, message, value = picking._ship_evaluate(picking._ship_reserved_quantities(), readiness=True)
            picking.ship_rule_enforced = enforced
            picking.ship_rule_ready = ok
            picking.ship_rule_status = message or False
            picking.ship_available_value = value
            picking.ship_has_partial_line = enforced and picking.ship_rule == 'line_complete' and any(
                not u['uom'].is_zero(u['shipped']) and u['uom'].compare(u['shipped'], u['required']) < 0
                for u in picking._ship_units({m: m.quantity for m in picking._ship_open_moves()}))

    # ------------------------------------------------------------------ readiness (FR-04)
    @api.depends('move_type', 'move_ids.state', 'move_ids.picking_id', 'move_ids.quantity',
                 'ship_rule', 'sale_id.ship_min_value')
    def _compute_state(self):
        super()._compute_state()
        for picking in self:
            if picking.state == 'assigned' and picking._ship_is_enforced():
                ok, __, __ = picking._ship_evaluate(picking._ship_reserved_quantities(), readiness=True)
                if not ok:
                    picking.state = 'confirmed'

    # ------------------------------------------------------------------ validation (FR-07)
    def _ship_has_valid_override(self, signature):
        self.ensure_one()
        return bool(self.ship_override_ids.filtered(lambda o: o.signature == signature))

    def _ship_rule_violations(self):
        """Pickings whose shipment breaks the rule and has no matching manager override."""
        violations = []
        for picking in self:
            if not picking._ship_is_enforced():
                continue
            quantities = picking._ship_shipped_quantities()
            ok, message, value = picking._ship_evaluate(quantities)
            if ok:
                continue
            signature = picking._ship_shipment_signature(quantities)
            if picking._ship_has_valid_override(signature):
                continue
            violations.append({'picking': picking, 'message': message, 'value': value, 'signature': signature})
        return violations

    def button_validate(self):
        violations = self.filtered(lambda p: p.state not in ('done', 'cancel'))._ship_rule_violations()
        if violations:
            details = "\n".join("%s (%s): %s" % (v['picking'].name, v['picking'].partner_id.display_name,
                                                 v['message']) for v in violations)
            if not self.env.user.has_group('stock.group_stock_manager'):
                raise UserError(_(
                    "This shipment breaks the customer's shipping rule:\n%(details)s\n\n"
                    "Adjust the quantities, or ask a warehouse manager (Inventory Administrator) "
                    "to override the rule with a reason.", details=details))
            wizard = self.env['ship.rule.override.wizard'].create({
                'picking_ids': [fields.Command.set([v['picking'].id for v in violations])],
                'all_picking_ids': [fields.Command.set(self.ids)],
                'violation_details': details,
            })
            return {
                'name': _('Shipping Rule Override'),
                'type': 'ir.actions.act_window',
                'res_model': 'ship.rule.override.wizard',
                'res_id': wizard.id,
                'view_mode': 'form',
                'views': [(False, 'form')],
                'target': 'new',
                'context': dict(self.env.context),
            }
        return super().button_validate()

    def _ship_log_override(self, reason):
        """Log a manager override for the current shipment of each picking (FR-07, FR-09)."""
        Override = self.env['ship.rule.override']
        overrides = Override
        for picking in self:
            quantities = picking._ship_shipped_quantities()
            ok, message, value = picking._ship_evaluate(quantities)
            overrides |= Override.create({
                'picking_id': picking.id,
                'reason': reason,
                'violation': message or '',
                'shipped_value': value,
                'signature': picking._ship_shipment_signature(quantities),
            })
            picking.message_post(body=Markup("<b>%s</b><br/>%s<br/>%s") % (
                _("Shipping rule overridden"), message or '', _("Reason: %s", reason)))
        return overrides

    # ------------------------------------------------------------------ helpers / actions
    def action_ship_keep_complete_lines(self):
        """Line complete: keep only lines that can ship complete, the rest goes to the backorder (AC-02)."""
        for picking in self:
            if picking.ship_rule != 'line_complete':
                continue
            units = picking._ship_units({m: m.quantity for m in picking._ship_open_moves()})
            for unit in units:
                if unit['uom'].compare(unit['shipped'], unit['required']) < 0:
                    unit['moves'].write({'quantity': 0.0, 'picked': False})
                else:
                    unit['moves'].filtered('quantity').picked = True
        return True

    def action_view_ship_overrides(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'incipient_sale_ship_rules.action_ship_rule_override')
        action['domain'] = [('picking_id', '=', self.id)]
        action['context'] = {'create': False}
        return action
