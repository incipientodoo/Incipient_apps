from odoo import _, api, fields, models
from odoo.exceptions import UserError


class SaleBlanketOrderLine(models.Model):
    _name = 'sale.blanket.order.line'
    _description = 'Sales Agreement Product'
    _order = 'agreement_id, sequence, id'
    _check_company_auto = True

    agreement_id = fields.Many2one('sale.blanket.order', string="Agreement", required=True, ondelete='cascade',
                                   index=True)
    sequence = fields.Integer(default=10)
    company_id = fields.Many2one(related='agreement_id.company_id', store=True, index=True)
    partner_id = fields.Many2one(related='agreement_id.partner_id', store=True, string="Customer")
    commercial_partner_id = fields.Many2one(related='agreement_id.commercial_partner_id', store=True)
    user_id = fields.Many2one(related='agreement_id.user_id', store=True, string="Salesperson")
    state = fields.Selection(related='agreement_id.state', store=True, string="Agreement Status")
    date_start = fields.Date(related='agreement_id.date_start', store=True)
    date_end = fields.Date(related='agreement_id.date_end', store=True)
    currency_id = fields.Many2one(related='agreement_id.currency_id', store=True)
    product_id = fields.Many2one(
        'product.product', string="Product", required=True, check_company=True, index=True,
        domain="[('sale_ok', '=', True)]")
    product_template_id = fields.Many2one(related='product_id.product_tmpl_id', store=True)
    name = fields.Text(string="Description", compute='_compute_name', store=True, readonly=False, precompute=True)
    product_uom_id = fields.Many2one(
        'uom.uom', string="Unit", required=True, compute='_compute_product_uom_id', store=True, readonly=False,
        precompute=True)
    committed_qty = fields.Float(string="Committed", digits='Product Unit', required=True, default=1.0)
    price_unit = fields.Float(string="Agreed Price", digits='Product Price', required=True,
                              compute='_compute_price_unit', store=True, readonly=False, precompute=True)
    amount_committed = fields.Monetary(compute='_compute_amounts', store=True, string="Committed Amount")
    amount_released = fields.Monetary(compute='_compute_amounts', store=True, string="Released Amount")

    schedule_ids = fields.One2many('sale.blanket.order.schedule', 'agreement_line_id', string="Releases")
    sale_line_ids = fields.One2many('sale.order.line', 'blanket_line_id', string="Order Lines")

    scheduled_qty = fields.Float(compute='_compute_quantities', store=True, digits='Product Unit',
                                 string="Scheduled", help="Quantity planned in the release schedule.")
    released_qty = fields.Float(compute='_compute_quantities', store=True, digits='Product Unit',
                                string="Released",
                                help="Release quotations and confirmed orders consuming the agreement "
                                     "(cancelled orders are not counted).")
    delivered_qty = fields.Float(compute='_compute_quantities', store=True, digits='Product Unit',
                                 string="Delivered")
    invoiced_qty = fields.Float(compute='_compute_quantities', store=True, digits='Product Unit',
                                string="Invoiced")
    remaining_qty = fields.Float(compute='_compute_quantities', store=True, digits='Product Unit',
                                 string="Remaining", help="Committed minus released.")
    unscheduled_qty = fields.Float(compute='_compute_quantities', store=True, digits='Product Unit',
                                   string="Unscheduled", help="Committed quantity not yet planned in the schedule.")
    normal_order_qty = fields.Float(compute='_compute_quantities', store=True, digits='Product Unit',
                                    string="Consumed by Orders",
                                    help="Confirmed normal sales orders (not releases) consuming the agreement.")
    forecast_qty = fields.Float(compute='_compute_forecast_qty', store=True, digits='Product Unit',
                                string="Forecast Demand",
                                help="Unreleased schedule quantity still counted as forecast demand.")
    released_percent = fields.Float(compute='_compute_quantities', store=True, aggregator='avg',
                                    string="Released %")

    _product_unique = models.UniqueIndex('(agreement_id, product_id)',
                                         "A product can only appear once per agreement.")

    @api.depends('product_id')
    def _compute_name(self):
        for line in self:
            if line.product_id:
                line.name = line.product_id.get_product_multiline_description_sale()

    @api.depends('product_id')
    def _compute_product_uom_id(self):
        for line in self:
            if line.product_id:
                line.product_uom_id = line.product_id.uom_id

    @api.depends('product_id', 'product_uom_id', 'agreement_id.pricelist_id', 'committed_qty')
    def _compute_price_unit(self):
        for line in self:
            if not line.product_id or line.agreement_id.state not in (False, 'draft'):
                continue
            pricelist = line.agreement_id.pricelist_id
            if pricelist:
                line.price_unit = pricelist._get_product_price(
                    line.product_id, line.committed_qty or 1.0, uom=line.product_uom_id,
                    date=line.agreement_id.date_start)
            else:
                line.price_unit = line.product_id.uom_id._compute_price(line.product_id.lst_price,
                                                                        line.product_uom_id)

    @api.depends('committed_qty', 'price_unit', 'released_qty')
    def _compute_amounts(self):
        for line in self:
            line.amount_committed = line.committed_qty * line.price_unit
            line.amount_released = line.released_qty * line.price_unit

    def _sale_line_counts(self, sale_line):
        """A release quotation counts as released as soon as it exists; a normal order only once confirmed."""
        if sale_line.state == 'sale':
            return True
        return sale_line.state in ('draft', 'sent') and bool(sale_line.blanket_schedule_id)

    @api.depends('committed_qty', 'product_uom_id', 'agreement_id.state',
                 'schedule_ids.quantity', 'schedule_ids.state',
                 'sale_line_ids.state', 'sale_line_ids.product_uom_qty', 'sale_line_ids.product_uom_id',
                 'sale_line_ids.qty_delivered', 'sale_line_ids.qty_invoiced', 'sale_line_ids.blanket_schedule_id')
    def _compute_quantities(self):
        for line in self:
            released = delivered = invoiced = normal = 0.0
            for sol in line.sale_line_ids:
                if not line._sale_line_counts(sol):
                    continue
                uom = sol.product_uom_id
                qty = uom._compute_quantity(sol.product_uom_qty, line.product_uom_id)
                released += qty
                delivered += uom._compute_quantity(sol.qty_delivered, line.product_uom_id)
                invoiced += uom._compute_quantity(sol.qty_invoiced, line.product_uom_id)
                if not sol.blanket_schedule_id:
                    normal += qty
            schedules = line.schedule_ids.filtered(lambda s: s.state not in ('cancelled', 'rejected'))
            line.scheduled_qty = sum(schedules.mapped('quantity'))
            line.released_qty = released
            line.delivered_qty = delivered
            line.invoiced_qty = invoiced
            line.normal_order_qty = normal
            line.remaining_qty = line.committed_qty - released
            line.unscheduled_qty = max(line.committed_qty - line.scheduled_qty, 0.0)
            line.released_percent = line.committed_qty and 100.0 * released / line.committed_qty

    @api.depends('schedule_ids.forecast_qty')
    def _compute_forecast_qty(self):
        for line in self:
            line.forecast_qty = sum(line.schedule_ids.mapped('forecast_qty'))

    @api.depends('product_id', 'agreement_id')
    def _compute_display_name(self):
        for line in self:
            name = line.product_id.display_name or ''
            if self.env.context.get('blanket_line_show_agreement'):
                name = '%s - %s' % (line.agreement_id.name, name)
            line.display_name = name

    def write(self, vals):
        if 'product_id' in vals and any(line.sale_line_ids for line in self):
            raise UserError(_("The product of an agreement line that already has orders cannot be changed."))
        if 'price_unit' in vals and any(line.state not in ('draft', False) for line in self):
            if not self.env.user.has_group('sales_team.group_sale_manager'):
                raise UserError(_("Only a sales manager can change the agreed price of a confirmed agreement."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_used(self):
        if any(line.sale_line_ids for line in self):
            raise UserError(_("Agreement products with sales orders cannot be removed."))

    def action_view_sale_lines(self):
        self.ensure_one()
        return {
            'name': _("Orders for %s", self.product_id.display_name),
            'type': 'ir.actions.act_window',
            'res_model': 'sale.order.line',
            'view_mode': 'list,form',
            'domain': [('blanket_line_id', '=', self.id)],
            'context': {'create': False},
        }
