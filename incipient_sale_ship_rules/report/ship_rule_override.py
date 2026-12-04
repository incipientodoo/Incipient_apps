from odoo import api, fields, models

from ..models.res_partner import SHIP_RULES


class ShipRuleOverride(models.Model):
    _name = 'ship.rule.override'
    _description = 'Shipping Rule Override'
    _order = 'date desc, id desc'
    _rec_name = 'picking_id'

    date = fields.Datetime(string='Date', default=fields.Datetime.now, required=True, readonly=True)
    picking_id = fields.Many2one('stock.picking', string='Delivery', required=True, readonly=True,
                                 ondelete='cascade', index=True)
    sale_id = fields.Many2one('sale.order', string='Sales Order', compute='_compute_from_picking',
                              store=True, readonly=True, index=True)
    partner_id = fields.Many2one('res.partner', string='Customer', compute='_compute_from_picking',
                                 store=True, readonly=True, index=True)
    company_id = fields.Many2one('res.company', string='Company', compute='_compute_from_picking',
                                 store=True, readonly=True, index=True)
    currency_id = fields.Many2one('res.currency', string='Currency', compute='_compute_from_picking',
                                  store=True, readonly=True)
    ship_rule = fields.Selection(SHIP_RULES, string='Shipping Rule', compute='_compute_from_picking',
                                 store=True, readonly=True)
    ship_min_value = fields.Monetary(string='Minimum Partial Value', compute='_compute_from_picking',
                                     store=True, readonly=True)
    user_id = fields.Many2one('res.users', string='Overridden By', default=lambda self: self.env.user,
                              required=True, readonly=True, index=True)
    reason = fields.Char(string='Reason', required=True, readonly=True)
    violation = fields.Char(string='Rule Broken', readonly=True)
    shipped_value = fields.Monetary(string='Shipped Value', readonly=True,
                                    help="Value of the goods shipped at sales price, untaxed.")
    signature = fields.Char(readonly=True, help="Technical: the quantities the override was given for.")
    override_count = fields.Integer(string='# Overrides', default=1, readonly=True)

    @api.depends('picking_id')
    def _compute_from_picking(self):
        for override in self:
            picking = override.picking_id
            override.sale_id = picking.sale_id
            partner = picking.sale_id.partner_id or picking.partner_id
            override.partner_id = partner.commercial_partner_id
            override.company_id = picking.company_id
            override.currency_id = picking.sale_id.currency_id or picking.company_id.currency_id
            override.ship_rule = picking.ship_rule
            override.ship_min_value = picking.ship_min_value
