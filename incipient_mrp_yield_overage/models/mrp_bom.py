from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class MrpBom(models.Model):
    _inherit = 'mrp.bom'

    expected_yield = fields.Float(
        string='Expected Yield (%)', default=100.0, digits=(16, 2), tracking=True,
        help='Share of the produced quantity expected to be good output. Manufacturing orders show the expected '
             'good quantity and the planned cost per good unit with this yield.')
    yield_tolerance_control = fields.Boolean(
        string='Consumption Tolerance Control', tracking=True,
        default=lambda self: self.env.company.yield_tolerance_control,
        help='When a manufacturing order of this BoM is completed, compare the actual consumption of each '
             'component with the planned consumption. Over-consumption above the tolerance needs the approval '
             'of a Manufacturing Supervisor with a reason code.')
    consumption_tolerance = fields.Float(
        string='Consumption Tolerance (%)', digits=(16, 2), tracking=True,
        default=lambda self: self.env.company.yield_consumption_tolerance,
        help='Allowed over-consumption, in percent of the planned consumption (overage included). A difference '
             'equal to the tolerance passes; only a difference above it needs approval.')
    yield_currency_id = fields.Many2one('res.currency', compute='_compute_yield_costs', string='Yield Currency')
    yield_zero_loss_cost = fields.Monetary(
        compute='_compute_yield_costs', currency_field='yield_currency_id', string='Component Cost at Zero Loss',
        help='Cost of the BoM components at their BoM quantities, without overage.')
    yield_overage_cost = fields.Monetary(
        compute='_compute_yield_costs', currency_field='yield_currency_id', string='Planned Overage Cost',
        help='Cost of the planned overage (expected material loss) of the components.')
    yield_planned_cost = fields.Monetary(
        compute='_compute_yield_costs', currency_field='yield_currency_id', string='Planned Component Cost',
        help='Cost of the components including their planned overage, for the BoM quantity.')
    yield_cost_per_good_unit = fields.Monetary(
        compute='_compute_yield_costs', currency_field='yield_currency_id', string='Planned Cost per Good Unit',
        help='Planned component cost divided by the expected good output (BoM quantity x expected yield).')
    yield_has_overage = fields.Boolean(compute='_compute_yield_costs')

    @api.constrains('expected_yield')
    def _check_expected_yield(self):
        for bom in self:
            if bom.expected_yield <= 0 or bom.expected_yield > 100:
                raise ValidationError(_('The expected yield of %s must be above 0%% and at most 100%%.',
                                        bom.display_name))

    @api.constrains('consumption_tolerance')
    def _check_consumption_tolerance(self):
        for bom in self:
            if bom.consumption_tolerance < 0:
                raise ValidationError(_('The consumption tolerance cannot be negative.'))

    @api.depends('bom_line_ids.product_qty', 'bom_line_ids.overage_percent', 'bom_line_ids.product_uom_id',
                 'bom_line_ids.product_id', 'product_qty', 'expected_yield', 'company_id')
    @api.depends_context('company')
    def _compute_yield_costs(self):
        for bom in self:
            company = bom.company_id or self.env.company
            zero_loss = planned = 0.0
            for line in bom.bom_line_ids:
                unit_cost = line.product_id.uom_id._compute_price(
                    line.product_id.with_company(company).standard_price, line.product_uom_id)
                zero_loss += line.product_qty * unit_cost
                planned += line.product_qty_with_overage * unit_cost
            good_output = bom.product_qty * bom.expected_yield / 100.0
            bom.yield_currency_id = company.currency_id
            bom.yield_zero_loss_cost = zero_loss
            bom.yield_planned_cost = planned
            bom.yield_overage_cost = planned - zero_loss
            bom.yield_cost_per_good_unit = planned / good_output if good_output else 0.0
            bom.yield_has_overage = any(bom.bom_line_ids.mapped('overage_percent'))


class MrpBomLine(models.Model):
    _inherit = 'mrp.bom.line'

    overage_percent = fields.Float(
        string='Overage (%)', digits=(16, 2), default=0.0,
        help='Planned waste allowance of this component (spillage, trim, evaporation, start-up waste). '
             'Manufacturing orders require BoM quantity x (1 + overage %).')
    product_qty_with_overage = fields.Float(
        compute='_compute_product_qty_with_overage', string='Qty incl. Overage', digits='Product Unit',
        help='BoM quantity x (1 + overage %).')

    @api.constrains('overage_percent')
    def _check_overage_percent(self):
        for line in self:
            if line.overage_percent < 0:
                raise ValidationError(_('The overage of %s cannot be negative.', line.product_id.display_name))

    @api.depends('product_qty', 'overage_percent', 'product_uom_id')
    def _compute_product_qty_with_overage(self):
        for line in self:
            line.product_qty_with_overage = line._apply_overage(line.product_qty)

    def _apply_overage(self, quantity):
        """BR-01: required quantity = BoM quantity x (1 + overage %), rounded up to the unit of measure."""
        self.ensure_one()
        if not self.overage_percent:
            return quantity
        quantity = quantity * (1.0 + self.overage_percent / 100.0)
        return self.product_uom_id.round(quantity, rounding_method='UP') if self.product_uom_id else quantity

    def _prepare_line_done_values(self, quantity, product, original_quantity, parent_line, boms_done):
        # Only manufacturing orders (requirements, consumption check, BoM update) explode with the overage:
        # kits on deliveries and sales keep the plain BoM quantities.
        if self.env.context.get('incipient_apply_overage'):
            quantity = self._apply_overage(quantity)
        return super()._prepare_line_done_values(quantity, product, original_quantity, parent_line, boms_done)
