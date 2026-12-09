from datetime import datetime, time

import pytz

from odoo import api, fields, models


class ProductCostAtDate(models.TransientModel):
    _name = 'product.cost.at.date'
    _description = 'Product Cost at Date'

    product_tmpl_id = fields.Many2one('product.template', string='Product')
    product_id = fields.Many2one(
        'product.product', string='Variant', required=True,
        domain="[('product_tmpl_id', '=', product_tmpl_id)] if product_tmpl_id else []")
    date = fields.Date(string='Date', required=True, default=fields.Date.context_today)
    company_id = fields.Many2one(
        'res.company', string='Company', required=True, default=lambda self: self.env.company,
        domain=lambda self: [('id', 'in', self.env.companies.ids)])
    currency_id = fields.Many2one(related='company_id.currency_id')
    uom_id = fields.Many2one(related='product_id.uom_id', string='Unit')
    cost = fields.Float(string='Cost at Date', digits='Product Price', compute='_compute_cost')
    current_cost = fields.Float(string='Current Cost', digits='Product Price', compute='_compute_cost')
    history_id = fields.Many2one('product.cost.history', string='Cost Set By', compute='_compute_cost')
    explanation = fields.Char(compute='_compute_cost')
    history_ids = fields.Many2many(
        'product.cost.history', string='Changes up to the Date', compute='_compute_cost')

    @api.onchange('product_tmpl_id')
    def _onchange_product_tmpl_id(self):
        if self.product_tmpl_id and self.product_id.product_tmpl_id != self.product_tmpl_id:
            self.product_id = self.product_tmpl_id.product_variant_ids[:1]

    def _end_of_day_utc(self):
        """Last moment of the chosen day in the user's timezone, as a naive UTC datetime."""
        tz = pytz.timezone(self.env.user.tz or self.env.context.get('tz') or 'UTC')
        local = tz.localize(datetime.combine(self.date, time.max))
        return local.astimezone(pytz.utc).replace(tzinfo=None)

    @api.depends('product_id', 'date', 'company_id')
    def _compute_cost(self):
        History = self.env['product.cost.history']
        for wizard in self:
            wizard.history_ids = History
            if not (wizard.product_id and wizard.date and wizard.company_id):
                wizard.cost = wizard.current_cost = 0.0
                wizard.history_id = False
                wizard.explanation = False
                continue
            at = wizard._end_of_day_utc()
            cost, line = History._get_line_at_date(wizard.product_id, at, wizard.company_id)
            wizard.cost = cost
            wizard.current_cost = wizard.product_id.with_company(wizard.company_id).standard_price
            wizard.history_id = line
            wizard.history_ids = History.search([
                ('product_id', '=', wizard.product_id.id), ('company_id', '=', wizard.company_id.id),
                ('date', '<=', at)], limit=20)
            if not line:
                wizard.explanation = self.env._('No cost change is recorded for this product: the cost has not '
                                                'changed since the history started.')
            elif line.date <= at:
                wizard.explanation = self.env._('Cost set by the last change on or before this date.')
            else:
                wizard.explanation = self.env._('No change recorded before this date: cost before the first '
                                                'recorded change.')

    def action_open_history(self):
        self.ensure_one()
        return self.product_id.action_open_cost_history()
