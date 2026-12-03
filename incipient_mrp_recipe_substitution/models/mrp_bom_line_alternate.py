from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class MrpBomLineAlternate(models.Model):
    _name = 'mrp.bom.line.alternate'
    _description = 'Approved Alternate Component'
    _order = 'bom_line_id, priority, id'
    _rec_names_search = ['product_id']
    _check_company_auto = True

    bom_line_id = fields.Many2one('mrp.bom.line', string='BoM Component', required=True, ondelete='cascade',
                                  index=True)
    bom_id = fields.Many2one(related='bom_line_id.bom_id', store=True, index=True, string='Bill of Materials')
    company_id = fields.Many2one(related='bom_line_id.company_id', store=True, index=True)
    original_product_id = fields.Many2one(related='bom_line_id.product_id', string='Preferred Component')
    original_uom_id = fields.Many2one(related='bom_line_id.product_uom_id', string='Preferred Unit')
    priority = fields.Integer(
        default=10, required=True,
        help='Lower number = higher priority. The highest-priority alternate with enough stock is suggested when '
             'the preferred component is short.')
    product_id = fields.Many2one('product.product', string='Alternate Component', required=True,
                                 check_company=True, domain="[('type', '=', 'consu')]")
    product_uom_id = fields.Many2one(
        'uom.uom', string='Alternate Unit', required=True,
        compute='_compute_product_uom_id', store=True, readonly=False, precompute=True,
        help='Unit in which the converted alternate quantity is expressed.')
    conversion_ratio = fields.Float(
        string='Conversion Ratio', default=1.0, required=True, digits='Product Unit',
        help='Quantity of the alternate (in the alternate unit) that replaces one unit of the preferred '
             'component (in the BoM line unit). Example: 1.05 means 1 kg of the preferred flour is replaced '
             'by 1.05 kg of the alternate.')
    allergen_ids = fields.Many2many(related='product_id.allergen_ids', string='Allergens')
    requires_approval = fields.Boolean(
        string='Requires Approval',
        help='Substitutions with this alternate wait for a Manufacturing Administrator before the manufacturing '
             'order is changed.')
    max_substitution_pct = fields.Float(
        string='Max Substitution (%)', default=100.0, required=True,
        help='Maximum share of the preferred component requirement on one manufacturing order that may be '
             'replaced by this alternate.')
    quality_notes = fields.Text(string='Quality Notes',
                                help='Instructions shown to the operator when this alternate is selected.')
    unit_cost = fields.Float(compute='_compute_costs', string='Alternate Unit Cost', digits='Product Price')
    cost_impact_per_unit = fields.Float(
        compute='_compute_costs', string='Cost Impact / Unit', digits='Product Price',
        help='Cost difference for one unit of the preferred component replaced by this alternate (ratio applied).')
    currency_id = fields.Many2one('res.currency', compute='_compute_costs')
    active = fields.Boolean(default=True)

    _ratio_positive = models.Constraint('CHECK(conversion_ratio > 0)', 'The conversion ratio must be positive.')
    _max_pct_range = models.Constraint(
        'CHECK(max_substitution_pct > 0 AND max_substitution_pct <= 100)',
        'The maximum substitution percentage must be greater than 0 and at most 100.')
    _line_product_uniq = models.Constraint(
        'UNIQUE(bom_line_id, product_id)', 'This product is already an approved alternate of the component.')

    @api.depends('product_id')
    def _compute_product_uom_id(self):
        for alternate in self:
            if alternate.product_id and (not alternate.product_uom_id
                                         or alternate.product_uom_id != alternate.product_id.uom_id):
                alternate.product_uom_id = alternate.product_id.uom_id

    @api.depends('product_id', 'product_uom_id', 'conversion_ratio', 'bom_line_id.product_id',
                 'bom_line_id.product_uom_id')
    def _compute_costs(self):
        for alternate in self:
            company = alternate.company_id or self.env.company
            alternate.currency_id = company.currency_id
            if not alternate.product_id or not alternate.product_uom_id:
                alternate.unit_cost = alternate.cost_impact_per_unit = 0.0
                continue
            unit_cost = alternate.product_id.uom_id._compute_price(
                alternate.product_id.with_company(company).standard_price, alternate.product_uom_id)
            alternate.unit_cost = unit_cost
            line = alternate.bom_line_id
            original_cost = 0.0
            if line.product_id and line.product_uom_id:
                original_cost = line.product_id.uom_id._compute_price(
                    line.product_id.with_company(company).standard_price, line.product_uom_id)
            alternate.cost_impact_per_unit = unit_cost * alternate.conversion_ratio - original_cost

    @api.constrains('product_id', 'product_uom_id')
    def _check_uom(self):
        for alternate in self:
            if not alternate.product_id.uom_id._has_common_reference(alternate.product_uom_id):
                raise ValidationError(_(
                    'The unit %(uom)s is not compatible with the unit %(product_uom)s of %(product)s.',
                    uom=alternate.product_uom_id.name, product_uom=alternate.product_id.uom_id.name,
                    product=alternate.product_id.display_name))

    @api.constrains('product_id', 'bom_line_id')
    def _check_product(self):
        for alternate in self:
            if alternate.product_id == alternate.bom_line_id.product_id:
                raise ValidationError(_(
                    'The alternate %(product)s cannot be the preferred component itself.',
                    product=alternate.product_id.display_name))
            bom = alternate.bom_line_id.bom_id
            if alternate.product_id.product_tmpl_id == bom.product_tmpl_id:
                raise ValidationError(_(
                    'The alternate %(product)s cannot be the product manufactured by the bill of materials.',
                    product=alternate.product_id.display_name))

    @api.depends('product_id', 'bom_line_id')
    def _compute_display_name(self):
        for alternate in self:
            alternate.display_name = alternate.product_id.display_name or ''

    def _convert_original_qty(self, qty, uom):
        """Return the alternate quantity (in the alternate unit) that replaces ``qty`` of the preferred
        component expressed in ``uom`` (BR-02: substitute quantity = original quantity x ratio).
        """
        self.ensure_one()
        line_uom = self.bom_line_id.product_uom_id
        qty_line_uom = uom._compute_quantity(qty, line_uom) if uom and line_uom and uom != line_uom else qty
        return self.product_uom_id.round(qty_line_uom * self.conversion_ratio)

    def _get_free_qty(self, location):
        """Free quantity of the alternate at ``location`` (children included), in the alternate unit."""
        self.ensure_one()
        free = self.product_id.with_context(location=location.id).free_qty if location else 0.0
        return self.product_id.uom_id._compute_quantity(free, self.product_uom_id)
