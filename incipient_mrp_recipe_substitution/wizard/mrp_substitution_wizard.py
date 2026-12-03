from odoo import _, api, Command, fields, models
from odoo.exceptions import UserError


class MrpSubstitutionWizard(models.TransientModel):
    _name = 'mrp.substitution.wizard'
    _description = 'Substitute a Component'

    production_id = fields.Many2one('mrp.production', string='Manufacturing Order', required=True, readonly=True)
    company_id = fields.Many2one(related='production_id.company_id')
    currency_id = fields.Many2one(related='production_id.company_id.currency_id')
    move_id = fields.Many2one(
        'stock.move', string='Component', required=True,
        compute='_compute_move_id', store=True, readonly=False, precompute=True,
        domain="[('raw_material_production_id', '=', production_id), ('bom_line_id.alternate_ids', '!=', False),"
               " ('substitution_id', '=', False), ('state', 'not in', ('done', 'cancel'))]")
    bom_line_id = fields.Many2one(related='move_id.bom_line_id')
    original_product_id = fields.Many2one(related='move_id.product_id', string='Original Component')
    move_uom_id = fields.Many2one(related='move_id.product_uom', string='Unit')
    required_qty = fields.Float(related='move_id.product_uom_qty', string='Requirement', digits='Product Unit')
    shortage_qty = fields.Float(compute='_compute_move_info', string='Shortage', digits='Product Unit')
    substitutable_qty = fields.Float(compute='_compute_move_info', string='Substitutable', digits='Product Unit',
                                     help='Remaining requirement not consumed yet and not awaiting approval.')
    option_ids = fields.One2many('mrp.substitution.wizard.option', 'wizard_id', string='Approved Alternates',
                                 compute='_compute_option_ids', store=True, readonly=True)
    suggested_alternate_id = fields.Many2one('mrp.bom.line.alternate', compute='_compute_move_info',
                                             string='Suggested Alternate')
    alternate_id = fields.Many2one(
        'mrp.bom.line.alternate', string='Alternate',
        compute='_compute_alternate_id', store=True, readonly=False, precompute=True,
        domain="[('bom_line_id', '=', bom_line_id)]",
        help='Only the approved alternates of this bill of materials line can be selected.')
    substitute_product_id = fields.Many2one(related='alternate_id.product_id', string='Substitute')
    conversion_ratio = fields.Float(related='alternate_id.conversion_ratio')
    substitute_uom_id = fields.Many2one(related='alternate_id.product_uom_id', string='Substitute Unit')
    quality_notes = fields.Text(related='alternate_id.quality_notes')
    requires_approval = fields.Boolean(related='alternate_id.requires_approval')
    needs_approval = fields.Boolean(compute='_compute_needs_approval')
    max_qty = fields.Float(compute='_compute_max_qty', string='Max Quantity', digits='Product Unit')
    qty = fields.Float(string='Quantity to Replace', digits='Product Unit',
                       compute='_compute_qty', store=True, readonly=False, precompute=True,
                       help='Quantity of the original component replaced. Partial substitution is allowed.')
    is_partial = fields.Boolean(compute='_compute_result', string='Partial')
    substitute_qty = fields.Float(compute='_compute_result', string='Substitute Quantity', digits='Product Unit')
    substitute_free_qty = fields.Float(compute='_compute_result', string='Substitute In Stock',
                                       digits='Product Unit')
    substitute_stock_ok = fields.Boolean(compute='_compute_result')
    original_cost = fields.Monetary(compute='_compute_result', string='Original Cost')
    substitute_cost = fields.Monetary(compute='_compute_result', string='Substitute Cost')
    cost_difference = fields.Monetary(compute='_compute_result', string='Cost Impact')
    new_allergen_ids = fields.Many2many('mrp.allergen', compute='_compute_result', string='New Allergens')
    allergen_message = fields.Char(compute='_compute_result')
    reason = fields.Text(string='Reason')

    @api.depends('production_id')
    def _compute_move_id(self):
        for wizard in self:
            if wizard.move_id:
                continue
            moves = wizard.production_id.move_raw_ids.filtered(
                lambda m: m.substitution_can_substitute and not m.substitution_id)
            wizard.move_id = (moves.filtered('substitution_shortage_qty') or moves)[:1]

    @api.depends('move_id')
    def _compute_move_info(self):
        Sub = self.env['mrp.substitution']
        for wizard in self:
            move = wizard.move_id
            if not move:
                wizard.shortage_qty = wizard.substitutable_qty = 0.0
                wizard.suggested_alternate_id = False
                continue
            wizard.shortage_qty = move._get_substitution_shortage()
            wizard.substitutable_qty = Sub._get_substitutable_qty(move)
            wizard.suggested_alternate_id = move._get_substitution_suggestion(wizard.shortage_qty)[0] \
                if wizard.shortage_qty else False

    @api.depends('move_id')
    def _compute_alternate_id(self):
        for wizard in self:
            if wizard.alternate_id and wizard.alternate_id.bom_line_id == wizard.move_id.bom_line_id:
                continue
            alternates = wizard.move_id.bom_line_id.alternate_ids.sorted(lambda a: (a.priority, a.id))
            wizard.alternate_id = wizard.suggested_alternate_id or alternates[:1]

    @api.depends('alternate_id', 'move_id')
    def _compute_max_qty(self):
        Sub = self.env['mrp.substitution']
        for wizard in self:
            if not wizard.move_id or not wizard.alternate_id:
                wizard.max_qty = 0.0
                continue
            wizard.max_qty = min(wizard.substitutable_qty,
                                 Sub._get_max_alternate_qty(wizard.move_id, wizard.alternate_id))

    @api.depends('alternate_id', 'move_id')
    def _compute_qty(self):
        for wizard in self:
            target = wizard.shortage_qty or wizard.substitutable_qty
            wizard.qty = min(target, wizard.max_qty)

    @api.depends('alternate_id.requires_approval')
    def _compute_needs_approval(self):
        is_manager = self.env.user.has_group('mrp.group_mrp_manager')
        for wizard in self:
            wizard.needs_approval = wizard.requires_approval and not is_manager

    @api.depends('alternate_id', 'move_id', 'qty')
    def _compute_result(self):
        Sub = self.env['mrp.substitution']
        for wizard in self:
            move, alternate = wizard.move_id, wizard.alternate_id
            if not move or not alternate:
                wizard.update({
                    'is_partial': False, 'substitute_qty': 0.0, 'substitute_free_qty': 0.0,
                    'substitute_stock_ok': False, 'original_cost': 0.0, 'substitute_cost': 0.0,
                    'cost_difference': 0.0, 'new_allergen_ids': False, 'allergen_message': False,
                })
                continue
            costs = Sub._compute_costs(move, alternate, wizard.qty)
            free = alternate._get_free_qty(move.location_id)
            new_allergens = Sub._get_new_allergens(move.raw_material_production_id, alternate.product_id)
            wizard.update({
                'is_partial': move.product_uom.compare(wizard.qty, wizard.substitutable_qty) < 0,
                'substitute_qty': costs['substitute_qty'],
                'substitute_free_qty': free,
                'substitute_stock_ok': alternate.product_uom_id.compare(free, costs['substitute_qty']) >= 0,
                'original_cost': costs['original_cost'],
                'substitute_cost': costs['substitute_cost'],
                'cost_difference': costs['cost_difference'],
                'new_allergen_ids': [Command.set(new_allergens.ids)],
                'allergen_message': _(
                    '%(substitute)s contains %(allergens)s, which is not present in %(product)s or its original '
                    'components. This substitution is blocked.',
                    substitute=alternate.product_id.display_name, allergens=', '.join(new_allergens.mapped('name')),
                    product=move.raw_material_production_id.product_id.display_name) if new_allergens else False,
            })

    @api.depends('move_id')
    def _compute_option_ids(self):
        Sub = self.env['mrp.substitution']
        for wizard in self:
            move = wizard.move_id
            commands = [Command.clear()]
            if move:
                shortage = move._get_substitution_shortage()
                substitutable = Sub._get_substitutable_qty(move)
                base_qty = shortage or substitutable
                suggested = move._get_substitution_suggestion(shortage)[0] if shortage else False
                base_allergens = Sub._get_production_allergens(move.raw_material_production_id)
                for alternate in move.bom_line_id.alternate_ids.sorted(lambda a: (a.priority, a.id)):
                    costs = Sub._compute_costs(move, alternate, base_qty) if base_qty else {}
                    needed = costs.get('substitute_qty', 0.0)
                    free = alternate._get_free_qty(move.location_id)
                    new_allergens = alternate.product_id.allergen_ids - base_allergens
                    commands.append(Command.create({
                        'alternate_id': alternate.id,
                        'needed_qty': needed,
                        'free_qty': free,
                        'stock_ok': alternate.product_uom_id.compare(free, needed) >= 0,
                        'new_allergens': ', '.join(new_allergens.mapped('name')),
                        'cost_difference': costs.get('cost_difference', 0.0),
                        'is_suggested': alternate == suggested,
                    }))
            wizard.option_ids = commands

    def action_confirm(self):
        self.ensure_one()
        if not self.alternate_id:
            raise UserError(_('Select an approved alternate.'))
        substitution = self.env['mrp.substitution']._request_substitution(
            self.move_id, self.alternate_id, self.qty, reason=self.reason)
        if substitution.state == 'to_approve':
            message = _('%(sub)s sent for approval: %(qty)s %(uom)s of %(substitute)s.',
                        sub=substitution.name, qty=substitution.substitute_qty,
                        uom=substitution.substitute_uom_id.name,
                        substitute=substitution.substitute_product_id.display_name)
            kind = 'warning'
        else:
            message = _('%(sub)s: the order now requires %(qty)s %(uom)s of %(substitute)s.',
                        sub=substitution.name, qty=substitution.substitute_qty,
                        uom=substitution.substitute_uom_id.name,
                        substitute=substitution.substitute_product_id.display_name)
            kind = 'success'
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Substitution'),
                'message': message,
                'type': kind,
                'sticky': False,
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }


class MrpSubstitutionWizardOption(models.TransientModel):
    _name = 'mrp.substitution.wizard.option'
    _description = 'Approved Alternate Option'
    _order = 'priority, id'

    wizard_id = fields.Many2one('mrp.substitution.wizard', required=True, ondelete='cascade')
    currency_id = fields.Many2one(related='wizard_id.currency_id')
    alternate_id = fields.Many2one('mrp.bom.line.alternate', string='Approved Alternate', required=True,
                                   ondelete='cascade')
    priority = fields.Integer(related='alternate_id.priority')
    product_id = fields.Many2one(related='alternate_id.product_id', string='Alternate')
    conversion_ratio = fields.Float(related='alternate_id.conversion_ratio', string='Ratio')
    product_uom_id = fields.Many2one(related='alternate_id.product_uom_id', string='Unit')
    requires_approval = fields.Boolean(related='alternate_id.requires_approval', string='Needs Approval')
    needed_qty = fields.Float(string='Needed', digits='Product Unit')
    free_qty = fields.Float(string='In Stock', digits='Product Unit')
    stock_ok = fields.Boolean(string='Enough Stock')
    new_allergens = fields.Char(string='New Allergens')
    cost_difference = fields.Monetary(string='Cost Impact')
    is_suggested = fields.Boolean(string='Suggested')
