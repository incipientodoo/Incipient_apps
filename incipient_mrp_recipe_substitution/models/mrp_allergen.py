from odoo import fields, models


class MrpAllergen(models.Model):
    _name = 'mrp.allergen'
    _description = 'Allergen'
    _order = 'sequence, name'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(help='Short code printed on labels and reports, e.g. GLU for gluten.')
    sequence = fields.Integer(default=10)
    color = fields.Integer()
    description = fields.Text(translate=True)
    active = fields.Boolean(default=True)
    product_count = fields.Integer(compute='_compute_product_count', string='Products')

    _name_uniq = models.Constraint('UNIQUE(name)', 'An allergen with this name already exists.')

    def _compute_product_count(self):
        groups = self.env['product.template']._read_group(
            [('allergen_ids', 'in', self.ids)], ['allergen_ids'], ['__count'])
        counts = {allergen.id: count for allergen, count in groups}
        for allergen in self:
            allergen.product_count = counts.get(allergen.id, 0)

    def action_view_products(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('mrp.product_template_action')
        action.update({
            'domain': [('allergen_ids', 'in', self.ids)],
            'context': {'default_allergen_ids': self.ids},
            'name': self.name,
        })
        return action
