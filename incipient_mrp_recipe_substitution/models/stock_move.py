from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .mrp_substitution import SUBSTITUTABLE_MO_STATES


class StockMove(models.Model):
    _inherit = 'stock.move'

    substitution_id = fields.Many2one('mrp.substitution', string='Substitution', copy=False, readonly=True,
                                      index='btree_not_null',
                                      help='Substitution that added this component to the manufacturing order.')
    substituted_product_id = fields.Many2one(related='substitution_id.original_product_id',
                                             string='Substitute For')
    substitution_has_alternates = fields.Boolean(compute='_compute_substitution_info', string='Has Alternates')
    substitution_can_substitute = fields.Boolean(compute='_compute_substitution_info', string='Can Substitute')
    substitution_shortage_qty = fields.Float(
        compute='_compute_substitution_info', string='Shortage', digits='Product Unit',
        help='Part of the remaining requirement that is neither reserved nor free in the source location.')
    substitution_suggested_alternate_id = fields.Many2one(
        'mrp.bom.line.alternate', compute='_compute_substitution_info', string='Suggested Alternate')
    substitution_suggestion = fields.Char(compute='_compute_substitution_info', string='Suggestion')

    @api.depends('bom_line_id.alternate_ids', 'state', 'product_uom_qty', 'quantity', 'picked',
                 'raw_material_production_id.state')
    def _compute_substitution_info(self):
        for move in self:
            production = move.raw_material_production_id
            alternates = move.bom_line_id.alternate_ids if production else self.env['mrp.bom.line.alternate']
            open_move = (production.state in SUBSTITUTABLE_MO_STATES
                         and move.state not in ('done', 'cancel') and bool(move.id))
            move.substitution_has_alternates = bool(alternates)
            move.substitution_can_substitute = bool(alternates) and open_move
            move.substitution_shortage_qty = move._get_substitution_shortage() if open_move else 0.0
            alternate, full = (move._get_substitution_suggestion()
                               if move.substitution_can_substitute and move.substitution_shortage_qty
                               else (self.env['mrp.bom.line.alternate'], False))
            move.substitution_suggested_alternate_id = alternate
            if alternate:
                move.substitution_suggestion = (
                    _('Use %s', alternate.product_id.display_name) if full
                    else _('Use %s (partial stock)', alternate.product_id.display_name))
            elif move.substitution_can_substitute and move.substitution_shortage_qty:
                move.substitution_suggestion = _('No alternate in stock')
            else:
                move.substitution_suggestion = False

    def _get_substitution_shortage(self):
        """Remaining requirement not covered by the reserved quantity, the free stock of the source location
        or a substitution waiting for approval, in the move unit.
        """
        self.ensure_one()
        consumed = self.quantity if self.picked else 0.0
        pending = self.env['mrp.substitution']._get_pending_qty(self) if self.id else 0.0
        needed = self.product_uom_qty - consumed - pending
        reserved = 0.0 if self.picked else self.quantity
        free = self.product_id.with_context(location=self.location_id.id).free_qty
        free = self.product_id.uom_id._compute_quantity(free, self.product_uom, round=False)
        shortage = needed - reserved - max(free, 0.0)
        return max(self.product_uom.round(shortage), 0.0)

    def _get_substitution_suggestion(self, shortage=None):
        """FR-04 / AC-01: highest-priority approved alternate that has enough free stock for the converted
        shortage and does not introduce a new allergen. Falls back to the highest-priority alternate with some
        stock. Returns (alternate, covers_fully).
        """
        self.ensure_one()
        Sub = self.env['mrp.substitution']
        production = self.raw_material_production_id
        if shortage is None:
            shortage = self._get_substitution_shortage()
        base_allergens = Sub._get_production_allergens(production)
        substitutable = Sub._get_substitutable_qty(self)
        fallback = self.env['mrp.bom.line.alternate']
        for alternate in self.bom_line_id.alternate_ids.sorted(lambda a: (a.priority, a.id)):
            if alternate.product_id.allergen_ids - base_allergens:
                continue
            qty = min(shortage, substitutable, Sub._get_max_alternate_qty(self, alternate))
            if self.product_uom.compare(qty, 0.0) <= 0:
                continue
            needed = alternate._convert_original_qty(qty, self.product_uom)
            free = alternate._get_free_qty(self.location_id)
            if alternate.product_uom_id.compare(free, needed) >= 0 and self.product_uom.compare(qty, shortage) >= 0:
                return alternate, True
            if not fallback and alternate.product_uom_id.compare(free, 0.0) > 0:
                fallback = alternate
        return fallback, False

    @api.depends_context('substitution_component_name')
    def _compute_display_name(self):
        if not self.env.context.get('substitution_component_name'):
            return super()._compute_display_name()
        for move in self:
            move.display_name = '%s (%s %s)' % (
                move.product_id.display_name, move.product_uom.round(move.product_uom_qty), move.product_uom.name)

    @api.model
    def _search_display_name(self, operator, value):
        if self.env.context.get('substitution_component_name'):
            return [('product_id', operator, value)]
        return super()._search_display_name(operator, value)

    def write(self, vals):
        """AC-03: a component coming from a BoM line cannot be swapped by hand for another product on a
        manufacturing order: substitutions must go through the approved alternates.
        """
        if 'product_id' in vals and not self.env.context.get('incipient_substitution'):
            for move in self:
                if (move.raw_material_production_id and move.bom_line_id
                        and move.raw_material_production_id.state != 'draft'
                        and vals['product_id'] != move.product_id.id):
                    raise UserError(_(
                        'The component %(product)s comes from the bill of materials and cannot be replaced by '
                        'hand. Use "Substitute" to choose one of its approved alternates.',
                        product=move.product_id.display_name))
        return super().write(vals)

    def action_open_substitution_wizard(self):
        self.ensure_one()
        return self.raw_material_production_id.with_context(
            default_move_id=self.id).action_open_substitution_wizard()
