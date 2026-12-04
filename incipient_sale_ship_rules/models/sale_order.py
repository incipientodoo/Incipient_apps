from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from .res_partner import RULE_PICKING_POLICY, SHIP_RULES


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    ship_rule = fields.Selection(
        SHIP_RULES, string='Shipping Rule', compute='_compute_ship_rule', store=True, readonly=False,
        precompute=True, tracking=True,
        help="Taken from the customer. Changing it for this order needs a reason. "
             "Deliveries and their backorders follow this rule.")
    ship_min_value = fields.Monetary(
        string='Minimum Partial Value', compute='_compute_ship_min_value', store=True, readonly=False,
        precompute=True, tracking=True, currency_field='currency_id',
        help="Minimum value (sales price, untaxed, in the order currency) a partial shipment must reach.")
    ship_rule_reason = fields.Char(
        string='Rule Change Reason', tracking=True, copy=False,
        help="Why this order uses a different shipping rule than the customer's.")
    ship_rule_customized = fields.Boolean(
        string='Rule Changed on Order', compute='_compute_ship_rule_customized', store=True,
        help="The shipping rule or minimum value differs from the customer's.")
    picking_policy = fields.Selection(
        compute='_compute_picking_policy', store=True, readonly=False, precompute=True)

    @api.depends('partner_id')
    def _compute_ship_rule(self):
        for order in self:
            order.ship_rule = order.partner_id.commercial_partner_id.ship_rule or 'partial'

    def _ship_customer_min_value(self):
        """Customer's minimum partial value converted to the order currency (BR-02)."""
        self.ensure_one()
        partner = self.partner_id.commercial_partner_id
        if not partner or not partner.ship_min_value:
            return 0.0
        company = self.company_id or self.env.company
        currency = self.currency_id or company.currency_id
        return company.currency_id._convert(
            partner.ship_min_value, currency, company, self.date_order or fields.Date.context_today(self))

    @api.depends('partner_id', 'currency_id', 'company_id')
    def _compute_ship_min_value(self):
        for order in self:
            order.ship_min_value = order._ship_customer_min_value()

    @api.depends('ship_rule', 'ship_min_value', 'partner_id.commercial_partner_id.ship_rule',
                 'partner_id.commercial_partner_id.ship_min_value')
    def _compute_ship_rule_customized(self):
        for order in self:
            customer_rule = order.partner_id.commercial_partner_id.ship_rule or 'partial'
            customized = order.ship_rule != customer_rule
            if not customized and order.ship_rule == 'partial_min':
                customized = order.currency_id.compare_amounts(
                    order.ship_min_value, order._ship_customer_min_value()) != 0
            order.ship_rule_customized = customized

    @api.depends('ship_rule')
    def _compute_picking_policy(self):
        default_policy = self.env['ir.default']._get('sale.order', 'picking_policy') or 'direct'
        for order in self:
            order.picking_policy = RULE_PICKING_POLICY.get(order.ship_rule) or default_policy

    @api.constrains('ship_rule', 'ship_min_value', 'ship_rule_reason')
    def _check_ship_rule(self):
        for order in self:
            if order.ship_rule == 'partial_min' and order.currency_id.compare_amounts(order.ship_min_value, 0) <= 0:
                raise ValidationError(_(
                    "%s: set a Minimum Partial Value greater than zero for the rule "
                    "'Partial above minimum value'.", order.name))
            if order.ship_rule_customized and not (order.ship_rule_reason or '').strip():
                raise ValidationError(_(
                    "%s: the shipping rule differs from the customer's rule. "
                    "Enter a Rule Change Reason.", order.name))

    @api.model_create_multi
    def create(self, vals_list):
        orders = super().create(vals_list)
        orders._ship_sync_picking_policy()
        return orders

    def write(self, vals):
        res = super().write(vals)
        if 'ship_rule' in vals or 'picking_policy' in vals:
            self._ship_sync_picking_policy()
        return res

    def _ship_sync_picking_policy(self):
        """Keep Odoo's standard Shipping Policy aligned with the rule (BR-05), also on open
        transfers when the rule changes after confirmation."""
        for order in self:
            policy = RULE_PICKING_POLICY.get(order.ship_rule) or order.picking_policy
            if order.picking_policy != policy:
                super(SaleOrder, order).write({'picking_policy': policy})
            open_pickings = order.picking_ids.filtered(
                lambda p: p.state not in ('done', 'cancel') and p.move_type != policy)
            if open_pickings:
                open_pickings.write({'move_type': policy})
