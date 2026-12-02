from odoo import api, fields, models


class BomBuilderRule(models.Model):
    """One rule = one BoM line: 'when the product has these option values,
    add this component in this quantity'."""
    _name = 'bom.builder.rule'
    _description = 'BoM Builder Rule'
    _order = 'product_tmpl_id, slot_id, sequence, id'

    name = fields.Char(compute='_compute_name', store=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one('res.company', default=lambda self: self.env.company)

    product_tmpl_id = fields.Many2one(
        'product.template', string='Product', required=True, ondelete='cascade',
        index=True, help='Finished product (or kit) whose BoM receives this line.')
    bom_type = fields.Selection(
        [('normal', 'Manufacture'), ('phantom', 'Kit'), ('subcontract', 'Subcontracting')],
        default='normal', required=True,
        help='Type of the BoM this line is generated into.')
    slot_id = fields.Many2one('bom.builder.slot', string='Slot', ondelete='restrict')

    attribute_value_ids = fields.Many2many(
        'product.attribute.value', string='When option is',
        help='The line applies to a variant when, for each attribute used here, '
             'the variant has one of these values. Leave empty: applies to all variants.')
    component_id = fields.Many2one(
        'product.product', string='Component', required=True, ondelete='restrict')
    product_qty = fields.Float(string='Quantity', default=1.0, digits='Product Unit')
    product_uom_id = fields.Many2one(
        'uom.uom', string='Unit', compute='_compute_uom', store=True, readonly=False)
    note = fields.Char()

    @api.depends('product_tmpl_id', 'component_id', 'slot_id')
    def _compute_name(self):
        for rule in self:
            rule.name = ' / '.join(filter(None, [
                rule.product_tmpl_id.display_name, rule.slot_id.name,
                rule.component_id.display_name]))

    @api.depends('component_id')
    def _compute_uom(self):
        for rule in self:
            if not rule.product_uom_id or rule.product_uom_id != rule.component_id.uom_id:
                rule.product_uom_id = rule.component_id.uom_id

    def _matches(self, value_ids):
        """True if this rule applies to a combination given as a set of
        product.attribute.value ids."""
        self.ensure_one()
        by_attr = {}
        for val in self.attribute_value_ids:
            by_attr.setdefault(val.attribute_id.id, set()).add(val.id)
        return all(vals & value_ids for vals in by_attr.values())
