from odoo import _, api, fields, models
from odoo.fields import Domain
from odoo.exceptions import ValidationError


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    incipient_secondary_uom_id = fields.Many2one(
        'uom.uom', string='Secondary Unit', domain="[('id', 'in', incipient_allowed_uom_ids)]",
        help="Unit shown beside the product unit on orders, transfers, manufacturing orders and printed "
             "documents, e.g. Bag (50 lb) for a product in lb. Only the units sharing the product unit's "
             "reference are proposed: g, kg, oz and t for lb, Pack of 6 for Units.")
    incipient_allowed_uom_ids = fields.Many2many('uom.uom', compute='_compute_incipient_allowed_uom_ids')

    @api.depends('uom_id')
    def _compute_incipient_allowed_uom_ids(self):
        """Propose as secondary units the other units sharing the product unit's reference."""
        # Units share a reference when they belong to the same tree, i.e. have the same root in parent_path.
        roots = {uom.parent_path.split('/')[0] for uom in self.uom_id}
        uoms = self.env['uom.uom'].search(
            Domain.OR(Domain('parent_path', '=like', f'{root}/%') for root in roots)) if roots else self.env['uom.uom']
        for template in self:
            template.incipient_allowed_uom_ids = template.uom_id and uoms.filtered(
                lambda uom: uom != template.uom_id and uom._has_common_reference(template.uom_id))

    @api.constrains('uom_id', 'incipient_secondary_uom_id')
    def _check_incipient_secondary_uom(self):
        """Ensure the secondary unit differs from the product unit and converts from it."""
        for template in self:
            secondary = template.incipient_secondary_uom_id
            if not secondary:
                continue
            if secondary == template.uom_id or not secondary._has_common_reference(template.uom_id):
                raise ValidationError(_(
                    "The secondary unit %(unit)s of %(product)s must be another unit sharing the reference "
                    "of %(uom)s, e.g. Bag (50 lb) for lb.",
                    unit=secondary.name, product=template.display_name, uom=template.uom_id.name))
