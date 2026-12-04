from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

SUBSTITUTABLE_MO_STATES = ('confirmed', 'progress', 'to_close')


class MrpSubstitution(models.Model):
    _name = 'mrp.substitution'
    _description = 'Component Substitution'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'id desc'
    _check_company_auto = True

    name = fields.Char(string='Reference', required=True, copy=False, readonly=True, default=lambda self: _('New'))
    state = fields.Selection([
        ('to_approve', 'To Approve'),
        ('done', 'Substituted'),
        ('rejected', 'Rejected'),
        ('cancel', 'Cancelled'),
    ], string='Status', required=True, default='to_approve', readonly=True, tracking=True, index=True)
    production_id = fields.Many2one('mrp.production', string='Manufacturing Order', required=True, readonly=True,
                                    ondelete='cascade', index=True, check_company=True)
    company_id = fields.Many2one('res.company', required=True, readonly=True, index=True,
                                 default=lambda self: self.env.company)
    product_id = fields.Many2one(related='production_id.product_id', string='Finished Product', store=True)
    bom_line_id = fields.Many2one('mrp.bom.line', string='BoM Component', readonly=True, ondelete='set null')
    original_move_id = fields.Many2one('stock.move', string='Original Component Move', readonly=True,
                                       ondelete='set null', index='btree_not_null')
    original_product_id = fields.Many2one('product.product', string='Original Component', required=True,
                                          readonly=True)
    alternate_id = fields.Many2one('mrp.bom.line.alternate', string='Approved Alternate', readonly=True,
                                   ondelete='restrict')
    substitute_product_id = fields.Many2one('product.product', string='Substitute', required=True, readonly=True)
    conversion_ratio = fields.Float(string='Ratio', readonly=True, digits='Product Unit')
    original_qty = fields.Float(string='Original Qty Replaced', readonly=True, digits='Product Unit')
    original_uom_id = fields.Many2one('uom.uom', string='Original Unit', readonly=True)
    substitute_qty = fields.Float(string='Substitute Qty', readonly=True, digits='Product Unit')
    substitute_uom_id = fields.Many2one('uom.uom', string='Substitute Unit', readonly=True)
    is_partial = fields.Boolean(string='Partial', readonly=True,
                                help='Only part of the original component requirement was replaced.')
    currency_id = fields.Many2one(related='company_id.currency_id')
    original_unit_cost = fields.Monetary(string='Original Unit Cost', readonly=True)
    substitute_unit_cost = fields.Monetary(string='Substitute Unit Cost', readonly=True)
    original_cost = fields.Monetary(string='Original Cost', readonly=True)
    substitute_cost = fields.Monetary(string='Substitute Cost', readonly=True)
    cost_difference = fields.Monetary(string='Cost Impact', readonly=True,
                                      help='Substitute cost minus the cost of the original quantity replaced.')
    quality_notes = fields.Text(string='Quality Notes', readonly=True)
    allergen_check = fields.Char(string='Allergen Check', readonly=True)
    reason = fields.Text(string='Reason')
    reject_reason = fields.Text(string='Rejection Reason', readonly=True)
    requested_by_id = fields.Many2one('res.users', string='Requested By', readonly=True,
                                      default=lambda self: self.env.user)
    request_date = fields.Datetime(string='Requested On', readonly=True, default=fields.Datetime.now)
    approved_by_id = fields.Many2one('res.users', string='Approved By', readonly=True)
    approval_date = fields.Datetime(string='Approved On', readonly=True)
    user_id = fields.Many2one('res.users', string='Substituted By', readonly=True)
    date = fields.Datetime(string='Substituted On', readonly=True)
    requires_approval = fields.Boolean(readonly=True)
    production_qty = fields.Float(string='Order Quantity at Substitution', readonly=True, digits='Product Unit',
                                  help='Quantity to produce when the substitution was applied; used to scale the '
                                       'expected consumption when the order quantity changes later.')
    substitute_move_id = fields.Many2one('stock.move', string='Substitute Component Move', readonly=True,
                                         ondelete='set null', index='btree_not_null')
    substitute_lot_ids = fields.Many2many(related='substitute_move_id.lot_ids', string='Substitute Lots')
    substitute_move_state = fields.Selection(related='substitute_move_id.state', string='Substitute Move Status')

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                company_id = vals.get('company_id') or self.env.company.id
                vals['name'] = self.env['ir.sequence'].with_company(company_id).next_by_code(
                    'mrp.substitution') or _('New')
        return super().create(vals_list)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_done(self):
        if any(sub.state == 'done' for sub in self):
            raise UserError(_('A completed substitution is part of the traceability record and cannot be deleted.'))

    # ------------------------------------------------------------------
    # Rules
    # ------------------------------------------------------------------
    @api.constrains('alternate_id', 'substitute_product_id', 'bom_line_id')
    def _check_approved_alternate(self):
        """BR-01 / AC-03: only an alternate defined on the BoM line of the replaced component may be used."""
        for sub in self:
            alternate = sub.alternate_id
            if (not alternate or alternate.product_id != sub.substitute_product_id
                    or (sub.bom_line_id and alternate.bom_line_id != sub.bom_line_id)):
                raise ValidationError(_(
                    '%(product)s is not an approved alternate of %(component)s on this bill of materials.',
                    product=sub.substitute_product_id.display_name,
                    component=sub.original_product_id.display_name))

    @api.model
    def _get_production_allergens(self, production):
        """Allergens already in the finished product: those declared on the product plus those of the
        original (non-substitute) components of the manufacturing order.
        """
        allergens = production.product_id.allergen_ids
        for move in production.move_raw_ids.filtered(lambda m: not m.substitution_id):
            product = move.bom_line_id.product_id or move.product_id
            allergens |= product.allergen_ids
        return allergens

    @api.model
    def _get_new_allergens(self, production, product):
        return product.allergen_ids - self._get_production_allergens(production)

    @api.model
    def _get_pending_qty(self, move, alternate=False):
        domain = [('original_move_id', '=', move.id), ('state', '=', 'to_approve')]
        if alternate:
            domain.append(('alternate_id', '=', alternate.id))
        return sum(self.sudo().search(domain).mapped('original_qty'))  # all users' requests

    @api.model
    def _get_substitutable_qty(self, move, exclude=False):
        """Quantity of the original component move that can still be replaced (BR-04: partial allowed)."""
        consumed = move.quantity if move.picked else 0.0
        pending = self._get_pending_qty(move)
        if exclude:
            pending -= sum(exclude.filtered(lambda s: s.state == 'to_approve'
                                            and s.original_move_id == move).mapped('original_qty'))
        return max(move.product_uom.round(move.product_uom_qty - consumed - pending), 0.0)

    @api.model
    def _get_max_alternate_qty(self, move, alternate, exclude=False):
        """Quantity of ``move`` that may still be replaced by ``alternate`` under its max substitution %."""
        Sub = self.sudo()  # count all users' requests
        done = Sub.search([('original_move_id', '=', move.id), ('state', '=', 'done')])
        requirement = move.product_uom_qty + sum(
            sub.original_uom_id._compute_quantity(sub.original_qty, move.product_uom, round=False) for sub in done)
        used_subs = Sub.search([('original_move_id', '=', move.id), ('alternate_id', '=', alternate.id),
                                ('state', 'in', ('done', 'to_approve'))])
        if exclude:
            used_subs -= exclude
        used = sum(sub.original_uom_id._compute_quantity(sub.original_qty, move.product_uom, round=False)
                   for sub in used_subs)
        allowed = requirement * alternate.max_substitution_pct / 100.0 - used
        return max(move.product_uom.round(allowed, rounding_method='DOWN'), 0.0)

    @api.model
    def _compute_costs(self, move, alternate, qty):
        company = move.company_id or self.env.company
        original = move.product_id.with_company(company)
        substitute = alternate.product_id.with_company(company)
        original_unit_cost = original.uom_id._compute_price(original.standard_price, move.product_uom)
        substitute_qty = alternate._convert_original_qty(qty, move.product_uom)
        substitute_unit_cost = substitute.uom_id._compute_price(substitute.standard_price, alternate.product_uom_id)
        currency = company.currency_id
        original_cost = currency.round(original_unit_cost * qty)
        substitute_cost = currency.round(substitute_unit_cost * substitute_qty)
        return {
            'substitute_qty': substitute_qty,
            'original_unit_cost': original_unit_cost,
            'substitute_unit_cost': substitute_unit_cost,
            'original_cost': original_cost,
            'substitute_cost': substitute_cost,
            'cost_difference': substitute_cost - original_cost,
        }

    @api.model
    def _check_rules(self, move, alternate, qty, exclude=False):
        """Validate a substitution request; raise a UserError explaining the first rule that blocks it."""
        production = move.raw_material_production_id
        if not production or not move.bom_line_id:
            raise UserError(_('Only components coming from a bill of materials line can be substituted.'))
        if production.state not in SUBSTITUTABLE_MO_STATES:
            raise UserError(_('Components can only be substituted on a confirmed or in-progress manufacturing '
                              'order (%s).', production.name))
        if move.state in ('done', 'cancel'):
            raise UserError(_('The component move of %s is already done or cancelled.', move.product_id.display_name))
        if not alternate or alternate.bom_line_id != move.bom_line_id or not alternate.active:
            product_name = alternate.product_id.display_name if alternate else _('This product')
            raise UserError(_(
                '%(product)s is not an approved alternate of %(component)s. Only the alternates defined on the '
                'bill of materials line may be used.',
                product=product_name, component=move.product_id.display_name))
        new_allergens = self._get_new_allergens(production, alternate.product_id)
        if new_allergens:
            raise UserError(_(
                'Substitution blocked: %(substitute)s contains %(allergens)s, which is not present in '
                '%(product)s or its original components. A substitute must not introduce a new allergen.',
                substitute=alternate.product_id.display_name,
                allergens=', '.join(new_allergens.mapped('name')),
                product=production.product_id.display_name))
        if move.product_uom.compare(qty, 0.0) <= 0:
            raise UserError(_('The quantity to substitute must be positive.'))
        substitutable = self._get_substitutable_qty(move, exclude=exclude)
        if move.product_uom.compare(qty, substitutable) > 0:
            raise UserError(_(
                'You can substitute at most %(qty)s %(uom)s of %(component)s (remaining requirement not yet '
                'consumed or awaiting approval).',
                qty=substitutable, uom=move.product_uom.name, component=move.product_id.display_name))
        max_qty = self._get_max_alternate_qty(move, alternate, exclude=exclude)
        if move.product_uom.compare(qty, max_qty) > 0:
            raise UserError(_(
                '%(substitute)s may replace at most %(pct)s%% of the %(component)s requirement: %(qty)s %(uom)s '
                'remaining on this order.',
                substitute=alternate.product_id.display_name, pct=round(alternate.max_substitution_pct, 2),
                component=move.product_id.display_name, qty=max_qty, uom=move.product_uom.name))
        return True

    @api.model
    def _request_substitution(self, move, alternate, qty, reason=False):
        """Create a substitution from the operator's request; apply it at once unless the alternate requires
        approval and the user is not a Manufacturing Administrator.
        """
        self._check_rules(move, alternate, qty)
        production = move.raw_material_production_id
        costs = self._compute_costs(move, alternate, qty)
        substitutable = self._get_substitutable_qty(move)
        vals = {
            'production_id': production.id,
            'company_id': production.company_id.id,
            'bom_line_id': move.bom_line_id.id,
            'original_move_id': move.id,
            'original_product_id': move.product_id.id,
            'alternate_id': alternate.id,
            'substitute_product_id': alternate.product_id.id,
            'conversion_ratio': alternate.conversion_ratio,
            'original_qty': qty,
            'original_uom_id': move.product_uom.id,
            'substitute_uom_id': alternate.product_uom_id.id,
            'is_partial': move.product_uom.compare(qty, substitutable) < 0,
            'quality_notes': alternate.quality_notes,
            'allergen_check': _('No new allergen'),
            'requires_approval': alternate.requires_approval,
            'reason': reason,
            **costs,
        }
        substitution = self.create(vals)
        if alternate.requires_approval and not self.env.user.has_group('mrp.group_mrp_manager'):
            substitution._request_approval()
        else:
            if alternate.requires_approval:
                substitution.write({'approved_by_id': self.env.user.id, 'approval_date': fields.Datetime.now()})
            substitution._apply()
        return substitution

    def _get_approvers(self):
        self.ensure_one()
        group = self.env.ref('mrp.group_mrp_manager')
        return group.sudo().all_user_ids.filtered(  # users may lack group read
            lambda u: not u.share and u.active and self.company_id in u.company_ids
            and u != self.env.ref('base.user_root'))

    def _request_approval(self):
        activity_type = self.env.ref('incipient_mrp_recipe_substitution.mail_activity_type_substitution_approval')
        for sub in self:
            for approver in sub._get_approvers():
                sub.sudo().activity_schedule(  # requester may lack mail rights
                    activity_type_id=activity_type.id, user_id=approver.id,
                    summary=_('Approve substitution %(sub)s on %(mo)s', sub=sub.name, mo=sub.production_id.name))
            sub.production_id.message_post(body=Markup(_(
                '<b>Substitution requested</b> (%(sub)s): %(qty)s %(uom)s of %(original)s by %(sub_qty)s %(sub_uom)s '
                'of %(substitute)s. Waiting for approval.')) % {
                    'sub': sub._get_html_link(), 'qty': sub.original_qty, 'uom': sub.original_uom_id.name,
                    'original': sub.original_product_id.display_name, 'sub_qty': sub.substitute_qty,
                    'sub_uom': sub.substitute_uom_id.name, 'substitute': sub.substitute_product_id.display_name})

    def _apply(self):
        """Change the manufacturing order: reduce (or cancel) the original component move and add the
        substitute move at the converted quantity (FR-06, FR-09).
        """
        for sub in self:
            move = sub.original_move_id
            if not move:
                raise UserError(_('The original component move of %s no longer exists.', sub.name))
            sub._check_rules(move, sub.alternate_id, sub.original_qty, exclude=sub)
            production = sub.production_id
            costs = self._compute_costs(move, sub.alternate_id, sub.original_qty)
            remaining = move.product_uom.round(move.product_uom_qty - sub.original_qty)
            consumed = move.quantity if move.picked else 0.0
            if move.product_uom.is_zero(remaining) and move.product_uom.is_zero(consumed):
                move._action_cancel()
            else:
                move.with_context(incipient_substitution=True).write({'product_uom_qty': remaining})
            move_vals = production._get_move_raw_values(
                sub.substitute_product_id, costs['substitute_qty'], sub.substitute_uom_id,
                operation_id=move.operation_id.id)
            move_vals.update({
                'sequence': move.sequence,
                'substitution_id': sub.id,
                'manual_consumption': move.manual_consumption,
            })
            new_move = self.env['stock.move'].create(move_vals)
            new_move = new_move._action_confirm(merge=False)
            new_move._action_assign()
            if move.state not in ('done', 'cancel') and not move.picked:
                move._action_assign()
            sub.write({
                **costs,
                'state': 'done',
                'substitute_move_id': new_move[:1].id,
                'production_qty': production.product_qty,
                'user_id': self.env.user.id,
                'date': fields.Datetime.now(),
            })
            sub.activity_unlink(['incipient_mrp_recipe_substitution.mail_activity_type_substitution_approval'])
            production.message_post(body=Markup(_(
                '<b>Component substituted</b> (%(sub)s): %(qty)s %(uom)s of %(original)s replaced by %(sub_qty)s '
                '%(sub_uom)s of %(substitute)s (ratio %(ratio)s). Cost impact: %(cost)s.')) % {
                    'sub': sub._get_html_link(), 'qty': sub.original_qty, 'uom': sub.original_uom_id.name,
                    'original': sub.original_product_id.display_name, 'sub_qty': sub.substitute_qty,
                    'sub_uom': sub.substitute_uom_id.name, 'substitute': sub.substitute_product_id.display_name,
                    'ratio': sub.conversion_ratio,
                    'cost': self.env['ir.qweb.field.monetary'].value_to_html(
                        sub.cost_difference, {'display_currency': sub.currency_id})})
        return True

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def _check_approver(self):
        if not self.env.user.has_group('mrp.group_mrp_manager'):
            raise AccessError(_('Only a Manufacturing Administrator can approve or reject substitutions.'))

    def action_approve(self):
        self._check_approver()
        for sub in self:
            if sub.state != 'to_approve':
                raise UserError(_('%s is not waiting for approval.', sub.name))
        self.write({'approved_by_id': self.env.user.id, 'approval_date': fields.Datetime.now()})
        self._apply()
        return True

    def action_open_reject_wizard(self):
        self._check_approver()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Reject Substitution'),
            'res_model': 'mrp.substitution.reject.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_substitution_ids': self.ids},
        }

    def _reject(self, reason):
        self._check_approver()
        for sub in self:
            if sub.state != 'to_approve':
                raise UserError(_('%s is not waiting for approval.', sub.name))
        self.write({'state': 'rejected', 'reject_reason': reason, 'approved_by_id': self.env.user.id,
                    'approval_date': fields.Datetime.now()})
        self.activity_unlink(['incipient_mrp_recipe_substitution.mail_activity_type_substitution_approval'])
        for sub in self:
            sub.production_id.message_post(body=Markup(_(
                '<b>Substitution rejected</b> (%(sub)s): %(substitute)s for %(original)s. Reason: %(reason)s')) % {
                    'sub': sub._get_html_link(), 'substitute': sub.substitute_product_id.display_name,
                    'original': sub.original_product_id.display_name, 'reason': reason})
        return True

    def action_cancel(self):
        for sub in self:
            if sub.state != 'to_approve':
                raise UserError(_('Only a substitution waiting for approval can be cancelled.'))
            if sub.requested_by_id != self.env.user and not self.env.user.has_group('mrp.group_mrp_manager'):
                raise AccessError(_('Only the requester or a Manufacturing Administrator can cancel %s.', sub.name))
        self.sudo().write({'state': 'cancel'})  # cancel regardless of ACL
        self.sudo().activity_unlink(  # clear approvers' activities
            ['incipient_mrp_recipe_substitution.mail_activity_type_substitution_approval'])
        return True

    def action_view_production(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'mrp.production',
            'res_id': self.production_id.id,
            'view_mode': 'form',
        }
