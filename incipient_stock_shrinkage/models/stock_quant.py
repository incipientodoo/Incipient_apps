from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_compare

# Context keys used by the adjustment control flow.
CTX_RAISE = 'incipient_adjustment_raise'        # raise instead of opening the reason wizard / holding lines
CTX_APPROVAL = 'incipient_adjustment_approval_id'  # applying the lines of an approved request
CTX_SKIP = 'incipient_adjustment_skip_control'  # technical bypass for programmatic adjustments
CTX_COUNTER = 'incipient_adjustment_set_counter'  # the flow itself sets or clears the counter


class StockQuant(models.Model):
    _inherit = 'stock.quant'

    adjustment_reason_id = fields.Many2one(
        'stock.adjustment.reason', string='Reason', index='btree_not_null',
        domain="['|', ('company_id', '=', False), ('company_id', '=', company_id)]",
        help='Why the counted quantity differs from the quantity on hand.')
    adjustment_note = fields.Char()
    adjustment_counted_by_id = fields.Many2one(
        'res.users', string='Counted By', readonly=True,
        help='User who entered the counted quantity.')
    adjustment_approval_id = fields.Many2one(
        'stock.adjustment.approval', string='Approval Request', readonly=True, copy=False,
        index='btree_not_null')
    adjustment_approval_state = fields.Selection(related='adjustment_approval_id.state', string='Approval')
    adjustment_value = fields.Monetary(
        string='Difference Value', compute='_compute_adjustment_value', currency_field='currency_id',
        help='Value of the counted difference at product cost.')
    adjustment_needs_approval = fields.Boolean(
        string='Needs Approval', compute='_compute_adjustment_value',
        help='The value of the difference is above the approval threshold of the company.')

    @api.depends('inventory_diff_quantity', 'inventory_quantity_set', 'product_id', 'company_id')
    def _compute_adjustment_value(self):
        for quant in self:
            quant.adjustment_value = quant._adjustment_signed_value()
            quant.adjustment_needs_approval = quant._adjustment_above_threshold()

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @api.model
    def _get_inventory_fields_write(self):
        return super()._get_inventory_fields_write() + [
            'adjustment_reason_id', 'adjustment_note', 'adjustment_counted_by_id']

    @api.model
    def _adjustment_default_loss_location(self, company):
        """Default inventory loss location of `company` (BR-04)."""
        location_id = self.env['ir.default'].with_company(company)._get_model_defaults(
            'product.template').get('property_stock_inventory')
        return self.env['stock.location'].browse(location_id).exists()

    def _adjustment_company(self):
        return self.company_id or self.env.company

    def _adjustment_unit_cost(self):
        self.ensure_one()
        return self.product_id.with_company(self._adjustment_company()).standard_price

    def _adjustment_signed_value(self):
        """Value of the count difference at product cost, negative for a loss."""
        self.ensure_one()
        if not self.inventory_quantity_set or not self.product_id:
            return 0.0
        return self.inventory_diff_quantity * self._adjustment_unit_cost()

    def _adjustment_has_difference(self):
        self.ensure_one()
        return self.inventory_quantity_set and not self.product_uom_id.is_zero(self.inventory_diff_quantity)

    def _adjustment_above_threshold(self):
        """BR-02: the absolute value of the difference at product cost is strictly above the threshold."""
        self.ensure_one()
        company = self._adjustment_company()
        if not company.stock_adjustment_approval or not self._adjustment_has_difference():
            return False
        return float_compare(abs(self._adjustment_signed_value()), company.stock_adjustment_threshold,
                             precision_rounding=company.currency_id.rounding) > 0

    def _adjustment_user_can_bypass(self):
        self.ensure_one()
        return self._adjustment_company().stock_adjustment_manager_bypass and \
            self.env.user.has_group('stock.group_stock_manager')

    def _adjustment_missing_reason(self):
        """Quants with a difference that have no reason yet, or no note while their reason requires one."""
        return self.filtered(lambda q: q._adjustment_has_difference() and (
            not q.adjustment_reason_id or (q.adjustment_reason_id.note_required and not q.adjustment_note)))

    def _adjustment_check_reason_direction(self):
        wrong = self.filtered(lambda q: q._adjustment_has_difference() and q.adjustment_reason_id
                              and not q.adjustment_reason_id._allows_quantity(q.inventory_diff_quantity))
        if wrong:
            lines = '\n'.join('- %s @ %s: %s (%s)' % (
                q.product_id.display_name, q.location_id.display_name, q.adjustment_reason_id.name,
                dict(q.adjustment_reason_id._fields['direction']._description_selection(self.env)).get(
                    q.adjustment_reason_id.direction)) for q in wrong)
            raise UserError(self.env._(
                'These reasons cannot be used for the direction of the difference:\n%s', lines))

    # ------------------------------------------------------------------
    # ORM
    # ------------------------------------------------------------------

    def _adjustment_protect_counter(self, vals):
        """FR-06: the counter is always the user who enters the counted quantity, never a value sent by the client."""
        if self.env.su or self.env.context.get(CTX_COUNTER) or self.env.context.get(CTX_APPROVAL) \
                or not self._is_inventory_mode():
            return vals
        vals = dict(vals)
        vals.pop('adjustment_counted_by_id', None)
        if vals.get('inventory_quantity') is not None:
            vals['adjustment_counted_by_id'] = self.env.uid
        return vals

    @api.model_create_multi
    def create(self, vals_list):
        return super().create([self._adjustment_protect_counter(vals) for vals in vals_list])

    def write(self, vals):
        vals = self._adjustment_protect_counter(vals)
        if not self.env.context.get(CTX_APPROVAL) and (
                {'inventory_quantity', 'adjustment_reason_id'} & set(vals)):
            pending = self.filtered(lambda q: q.adjustment_approval_id.state == 'to_approve')
            if pending:
                pending.adjustment_approval_id._cancel_by_change(pending)
        return super().write(vals)

    def action_clear_inventory_quantity(self):
        if not self.env.context.get(CTX_APPROVAL):
            pending = self.filtered(lambda q: q.adjustment_approval_id.state == 'to_approve')
            if pending:
                pending.adjustment_approval_id._cancel_by_change(pending)
        res = super().action_clear_inventory_quantity()
        self.with_context(**{CTX_COUNTER: True}).write({
            'adjustment_reason_id': False,
            'adjustment_note': False,
            'adjustment_counted_by_id': False,
        })
        # quants are not user-writable outside inventory mode; only the approval link is cleared
        self.sudo().with_context(inventory_mode=False).adjustment_approval_id = False  # system field of the flow
        return res

    # ------------------------------------------------------------------
    # Apply flow
    # ------------------------------------------------------------------

    def action_set_inventory_quantity(self):
        res = super().action_set_inventory_quantity()
        if not isinstance(res, dict):  # not the "Quantities Already Set" warning
            self.filtered('inventory_quantity_set').with_context(
                **{CTX_COUNTER: True}).adjustment_counted_by_id = self.env.user
        return res

    def _set_inventory_quantity(self):
        # Inline edits of the quantity on hand apply immediately: no wizard can be opened from here.
        return super(StockQuant, self.with_context(**{CTX_RAISE: True}))._set_inventory_quantity()

    def action_apply_inventory(self, date=None):
        ctx = self.env.context
        if ctx.get(CTX_SKIP) or ctx.get(CTX_APPROVAL):
            return super().action_apply_inventory(date)

        pending = self.filtered(lambda q: q.adjustment_approval_id.state == 'to_approve')
        quants = self - pending
        if pending and not quants:
            raise UserError(self.env._(
                'These counts are waiting for an inventory manager approval (%s).',
                ', '.join(pending.adjustment_approval_id.mapped('name'))))

        # FR-02 / BR-01: every non-zero difference needs a reason (and a note when the reason asks for one).
        missing = quants._adjustment_missing_reason()
        if missing:
            if ctx.get(CTX_RAISE):
                raise UserError(self.env._(
                    'Every inventory adjustment needs a reason. Set the counted quantity in Inventory > '
                    'Physical Inventory and apply it with a reason instead of editing the quantity on hand.'))
            return self.env['stock.adjustment.reason.wizard']._open_for_quants(quants, date)
        quants._adjustment_check_reason_direction()

        # FR-04: hold the lines above the approval threshold.
        to_hold = quants.filtered(lambda q: q._adjustment_above_threshold() and not q._adjustment_user_can_bypass())
        approvals = self.env['stock.adjustment.approval']
        if to_hold:
            if ctx.get(CTX_RAISE):
                raise UserError(self.env._(
                    'This adjustment is above the approval threshold. Set the counted quantity in Inventory > '
                    'Physical Inventory and apply it to send it for approval.'))
            approvals = self.env['stock.adjustment.approval']._create_from_quants(to_hold, date)
        to_apply = quants - to_hold

        res = None
        if to_apply:
            res = super(StockQuant, to_apply).action_apply_inventory(date)
        if not approvals:
            return res
        next_action = res if isinstance(res, dict) else {'type': 'ir.actions.client', 'tag': 'soft_reload'}
        message = self.env._(
            '%(count)s line(s) above the approval threshold were sent for approval (%(refs)s). '
            'They will be applied when an inventory manager approves them.',
            count=len(to_hold), refs=', '.join(approvals.mapped('name')))
        if pending:
            message += ' ' + self.env._('%s line(s) were skipped because they are already waiting for approval.',
                                        len(pending))
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': self.env._('Approval required'),
                'message': message,
                'type': 'warning',
                'sticky': False,
                'next': next_action,
            },
        }

    def _get_inventory_move_values(self, qty, location_id, location_dest_id, package_id=False, package_dest_id=False):
        reason = self.adjustment_reason_id
        company = self._adjustment_company()
        reason_location = reason.with_company(company).loss_location_id if reason else False
        if reason_location and reason_location.company_id in (company, self.env['res.company']):
            # FR-05: post to the loss location of the reason instead of the default one.
            if location_id.usage == 'inventory':
                location_id = reason_location
            elif location_dest_id.usage == 'inventory':
                location_dest_id = reason_location
        res = super()._get_inventory_move_values(qty, location_id, location_dest_id, package_id, package_dest_id)
        if not self._adjustment_has_difference():
            return res
        ctx = self.env.context
        approval = self.env['stock.adjustment.approval'].browse(ctx.get(CTX_APPROVAL))
        if approval:
            applied_by = approval.requested_by_id
            approved_by = approval.approved_by_id or self.env.user
        else:
            applied_by = self.env.user
            approved_by = self.env.user if self._adjustment_above_threshold() else self.env['res.users']
        res.update({
            'adjustment_reason_id': reason.id,
            'adjustment_note': self.adjustment_note,
            'adjustment_counted_by_id': (self.adjustment_counted_by_id or self.user_id or applied_by).id,
            'adjustment_applied_by_id': applied_by.id,
            'adjustment_approved_by_id': approved_by.id,
            'adjustment_approval_id': approval.id,
        })
        if reason:
            name = res.get('inventory_name') or self.env._('Quantity Updated')
            res['inventory_name'] = '%s - %s' % (name, reason.name)
        return res
