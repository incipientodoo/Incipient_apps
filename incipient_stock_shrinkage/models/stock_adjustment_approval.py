from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from .stock_quant import CTX_APPROVAL

APPROVAL_STATE = [
    ('to_approve', 'Waiting Approval'),
    ('approved', 'Approved & Applied'),
    ('rejected', 'Rejected'),
    ('cancelled', 'Cancelled'),
]


class StockAdjustmentApproval(models.Model):
    _name = 'stock.adjustment.approval'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Inventory Adjustment Approval'
    _order = 'request_date desc, id desc'
    _check_company_auto = True

    name = fields.Char(string='Reference', required=True, readonly=True, copy=False, default='/')
    company_id = fields.Many2one(
        'res.company', required=True, readonly=True, index=True,
        default=lambda self: self.env.company)
    currency_id = fields.Many2one(related='company_id.currency_id', string='Currency')
    state = fields.Selection(
        APPROVAL_STATE, string='Status', required=True, readonly=True, default='to_approve', index=True,
        tracking=True)
    requested_by_id = fields.Many2one(
        'res.users', string='Applied By', readonly=True, default=lambda self: self.env.user, index=True,
        help='User who applied the adjustment and triggered the approval request.')
    request_date = fields.Datetime(string='Requested On', readonly=True, default=fields.Datetime.now)
    counting_date = fields.Datetime(
        string='Accounting Date', readonly=True,
        help='Date given when the adjustment was applied; the moves are dated with it once approved.')
    inventory_name = fields.Char(string='Inventory Reference', readonly=True)
    threshold = fields.Monetary(
        readonly=True, currency_field='currency_id',
        help='Approval threshold of the company when the request was created.')
    approved_by_id = fields.Many2one('res.users', string='Decided By', readonly=True, tracking=True)
    decision_date = fields.Datetime(string='Decided On', readonly=True)
    decision_note = fields.Text(string='Manager Comment', readonly=True)
    line_ids = fields.One2many('stock.adjustment.approval.line', 'approval_id', string='Lines', readonly=True)
    line_count = fields.Integer(compute='_compute_totals', store=True)
    loss_value = fields.Monetary(
        compute='_compute_totals', store=True, currency_field='currency_id')
    gain_value = fields.Monetary(
        compute='_compute_totals', store=True, currency_field='currency_id')
    total_value = fields.Monetary(
        compute='_compute_totals', store=True, currency_field='currency_id',
        help='Sum of the absolute values of the lines at product cost.')
    move_ids = fields.One2many('stock.move', 'adjustment_approval_id', string='Adjustment Moves')
    move_count = fields.Integer(compute='_compute_move_count')
    can_decide = fields.Boolean(compute='_compute_can_decide')

    @api.depends('line_ids.value', 'line_ids.difference')
    def _compute_totals(self):
        for approval in self:
            lines = approval.line_ids
            approval.line_count = len(lines)
            approval.loss_value = sum(lines.filtered(lambda line: line.difference < 0).mapped('value'))
            approval.gain_value = sum(lines.filtered(lambda line: line.difference > 0).mapped('value'))
            approval.total_value = approval.loss_value + approval.gain_value

    def _compute_move_count(self):
        for approval in self:
            approval.move_count = len(approval.move_ids)

    @api.depends_context('uid')
    def _compute_can_decide(self):
        is_manager = self.env.user.has_group('stock.group_stock_manager')
        for approval in self:
            approval.can_decide = is_manager and approval.state == 'to_approve'

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', '/') == '/':
                vals['name'] = self.env['ir.sequence'].next_by_code('stock.adjustment.approval') or '/'
        return super().create(vals_list)

    # ------------------------------------------------------------------
    # Request
    # ------------------------------------------------------------------

    @api.model
    def _approvers(self, company):
        group = self.env.ref('stock.group_stock_manager')
        # stock users cannot read other users' groups; only the ids are used to assign activities
        return self.env['res.users'].sudo().search([  # read-only lookup of the inventory managers
            ('all_group_ids', 'in', group.id),
            ('share', '=', False),
            ('company_ids', 'in', company.id),
        ])

    @api.model
    def _create_from_quants(self, quants, date=None):
        """Hold `quants` in one approval request per company and notify the inventory managers."""
        approvals = self.browse()
        ctx = self.env.context
        for company in quants.company_id or self.env.company:
            company_quants = quants.filtered(lambda q: (q.company_id or self.env.company) == company)
            # no group can create approvals: requests are always created by the apply flow, never by hand
            approval = self.sudo().with_context(mail_create_nolog=True).create({  # requester stored explicitly
                'company_id': company.id,
                'requested_by_id': self.env.uid,
                'counting_date': date or ctx.get('counting_date') or False,
                'inventory_name': ctx.get('inventory_name') or False,
                'threshold': company.stock_adjustment_threshold,
                'line_ids': [fields.Command.create(quant._adjustment_approval_line_values())
                             for quant in company_quants],
            })
            # quants are not user-writable outside inventory mode; only the approval link is set
            company_quants.sudo().with_context(  # system field written by the approval flow only
                inventory_mode=False).adjustment_approval_id = approval
            approval.message_post(body=self.env._(
                'Adjustment of %(count)s line(s) worth %(value)s at cost applied by %(user)s is above the '
                'approval threshold of %(threshold)s and waits for an inventory manager.',
                count=len(company_quants),
                value=approval._format_amount(approval.total_value),
                user=self.env.user.name,
                threshold=approval._format_amount(company.stock_adjustment_threshold)))
            for approver in self._approvers(company):
                approval.activity_schedule(
                    'incipient_stock_shrinkage.mail_activity_adjustment_approval',
                    user_id=approver.id,
                    summary=self.env._('Approve inventory adjustment'),
                    note=self.env._('%(ref)s: %(count)s line(s), %(value)s at cost.',
                                    ref=approval.name, count=approval.line_count,
                                    value=approval._format_amount(approval.total_value)),
                )
            approvals |= approval
        return approvals.sudo(False)  # hand the requests back without superuser rights

    def _format_amount(self, amount):
        self.ensure_one()
        return self.env['ir.qweb.field.monetary'].value_to_html(amount, {'display_currency': self.currency_id})

    # ------------------------------------------------------------------
    # Decisions
    # ------------------------------------------------------------------

    def _check_approver(self):
        if not self.env.su and not self.env.user.has_group('stock.group_stock_manager'):
            raise AccessError(self.env._('Only inventory managers can approve or reject inventory adjustments.'))
        not_pending = self.filtered(lambda a: a.state != 'to_approve')
        if not_pending:
            raise UserError(self.env._('Request %s is not waiting for approval.', not_pending[0].name))

    def _check_quants_unchanged(self):
        """The count must still be the one that was submitted, on stock that did not move since."""
        self.ensure_one()
        problems = []
        for line in self.line_ids:
            quant = line.quant_id
            if not quant or quant.adjustment_approval_id != self:
                problems.append(self.env._('%s: the count is no longer linked to this request.',
                                           line.product_id.display_name))
            elif not quant.inventory_quantity_set or line.uom_id.compare(
                    quant.inventory_quantity, line.counted_quantity) != 0:
                problems.append(self.env._('%s: the counted quantity was changed.', line.product_id.display_name))
            elif line.uom_id.compare(quant.quantity, line.system_quantity) != 0:
                problems.append(self.env._(
                    '%(product)s: the quantity on hand moved from %(old)s to %(new)s since the count.',
                    product=line.product_id.display_name, old=line.system_quantity, new=quant.quantity))
        if problems:
            raise UserError(self.env._(
                'Request %(ref)s cannot be applied as counted:\n%(problems)s\nReject it and count again.',
                ref=self.name, problems='\n'.join(problems)))

    def action_approve(self):
        self._check_approver()
        for approval in self:
            approval._check_quants_unchanged()
            approval.write({
                'approved_by_id': self.env.uid,
                'decision_date': fields.Datetime.now(),
            })
            quants = approval.line_ids.quant_id
            ctx = {CTX_APPROVAL: approval.id, 'inventory_mode': False}
            if approval.inventory_name:
                ctx['inventory_name'] = approval.inventory_name
            quants.with_context(**ctx)._apply_inventory(approval.counting_date or None)
            quants.with_context(**ctx).inventory_quantity_set = False
            for line in approval.line_ids:
                line.move_id = approval.move_ids.filtered(lambda m, line=line: line._matches_move(m))[:1]
            approval.state = 'approved'
            approval.sudo().activity_unlink([  # removes the to-do of the other managers too
                'incipient_stock_shrinkage.mail_activity_adjustment_approval'])
            approval.message_post(
                body=self.env._('Approved by %s and applied to stock.', self.env.user.name),
                partner_ids=approval.requested_by_id.partner_id.ids)
        return True

    def action_open_reject_wizard(self):
        self._check_approver()
        return {
            'name': self.env._('Reject Adjustment'),
            'type': 'ir.actions.act_window',
            'res_model': 'stock.adjustment.reject.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_approval_ids': self.ids},
        }

    def _reject(self, comment):
        self._check_approver()
        comment = (comment or '').strip()
        if not comment:
            raise UserError(self.env._('Please explain why the adjustment is rejected.'))
        for approval in self:
            # quants are not user-writable outside inventory mode; only the approval link is cleared
            approval.line_ids.quant_id.sudo().with_context(  # system field written by the approval flow only
                inventory_mode=False).adjustment_approval_id = False
            approval.write({
                'state': 'rejected',
                'approved_by_id': self.env.uid,
                'decision_date': fields.Datetime.now(),
                'decision_note': comment,
            })
            approval.sudo().activity_unlink([  # removes the to-do of the other managers too
                'incipient_stock_shrinkage.mail_activity_adjustment_approval'])
            approval.message_post(
                body=Markup('%s<br/>%s') % (
                    self.env._('Rejected by %s. The counts stay in Physical Inventory to be corrected.',
                               self.env.user.name), comment),
                partner_ids=approval.requested_by_id.partner_id.ids)
        return True

    def action_cancel(self):
        for approval in self:
            if approval.state != 'to_approve':
                raise UserError(self.env._('Only requests waiting for approval can be cancelled.'))
            if approval.requested_by_id != self.env.user and not self.env.user.has_group('stock.group_stock_manager'):
                raise AccessError(self.env._('Only the requester or an inventory manager can cancel %s.',
                                             approval.name))
        self.sudo()._cancel(self.env._('Cancelled by %s.', self.env.user.name))  # requester has no write right
        return True

    def _cancel_by_change(self, quants):
        """Counts of pending lines were edited or cleared: the request no longer matches the count."""
        names = ', '.join(quants.product_id.mapped('display_name'))
        # the user who edited the count may be a stock user without write access on approvals
        self.sudo()._cancel(self.env._(  # only cancels requests whose count no longer matches
            'Cancelled automatically: the count of %(products)s was changed by %(user)s.',
            products=names, user=self.env.user.name))

    def _cancel(self, body):
        for approval in self.filtered(lambda a: a.state == 'to_approve'):
            approval.line_ids.quant_id.with_context(inventory_mode=False).adjustment_approval_id = False
            approval.state = 'cancelled'
            approval.activity_unlink(['incipient_stock_shrinkage.mail_activity_adjustment_approval'])
            approval.message_post(body=body)

    def action_view_moves(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'incipient_stock_shrinkage.action_stock_adjustment_moves')
        action['domain'] = [('adjustment_approval_id', '=', self.id)]
        return action

    def action_open_physical_inventory(self):
        self.ensure_one()
        action = self.env['stock.quant'].with_context(inventory_mode=True).action_view_inventory()
        action['context'] = {key: value for key, value in action['context'].items()
                             if not key.startswith('search_default_')}
        action['domain'] = [('id', 'in', self.line_ids.quant_id.ids)]
        return action


class StockAdjustmentApprovalLine(models.Model):
    _name = 'stock.adjustment.approval.line'
    _description = 'Inventory Adjustment Approval Line'
    _order = 'approval_id, id'

    approval_id = fields.Many2one(
        'stock.adjustment.approval', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='approval_id.company_id', store=True)
    currency_id = fields.Many2one(related='approval_id.currency_id')
    state = fields.Selection(related='approval_id.state', string='Status')
    quant_id = fields.Many2one('stock.quant', ondelete='set null', index='btree_not_null')
    product_id = fields.Many2one('product.product', required=True, readonly=True)
    location_id = fields.Many2one('stock.location', required=True, readonly=True)
    lot_id = fields.Many2one('stock.lot', string='Lot/Serial Number', readonly=True)
    package_id = fields.Many2one('stock.package', readonly=True)
    uom_id = fields.Many2one('uom.uom', string='Unit', readonly=True)
    system_quantity = fields.Float(string='On Hand', digits='Product Unit', readonly=True)
    counted_quantity = fields.Float(string='Counted', digits='Product Unit', readonly=True)
    difference = fields.Float(digits='Product Unit', readonly=True)
    unit_cost = fields.Monetary(readonly=True, currency_field='currency_id')
    value = fields.Monetary(
        readonly=True, currency_field='currency_id',
        help='Absolute value of the difference at product cost.')
    reason_id = fields.Many2one('stock.adjustment.reason', readonly=True)
    note = fields.Char(readonly=True)
    counted_by_id = fields.Many2one('res.users', readonly=True)
    move_id = fields.Many2one('stock.move', string='Adjustment Move', readonly=True)

    def _matches_move(self, move):
        """Whether `move` is the adjustment of this line (same product, location, lot and package)."""
        self.ensure_one()
        move_lines = move.move_line_ids
        return move.product_id == self.product_id \
            and self.location_id in (move.location_id | move.location_dest_id) \
            and move_lines.lot_id == self.lot_id \
            and (not self.package_id or self.package_id in (move_lines.package_id | move_lines.result_package_id))


class StockQuant(models.Model):
    _inherit = 'stock.quant'

    def _adjustment_approval_line_values(self):
        self.ensure_one()
        unit_cost = self._adjustment_unit_cost()
        return {
            'quant_id': self.id,
            'product_id': self.product_id.id,
            'location_id': self.location_id.id,
            'lot_id': self.lot_id.id,
            'package_id': self.package_id.id,
            'uom_id': self.product_uom_id.id,
            'system_quantity': self.quantity,
            'counted_quantity': self.inventory_quantity,
            'difference': self.inventory_diff_quantity,
            'unit_cost': unit_cost,
            'value': abs(self.inventory_diff_quantity * unit_cost),
            'reason_id': self.adjustment_reason_id.id,
            'note': self.adjustment_note,
            'counted_by_id': (self.adjustment_counted_by_id or self.user_id or self.env.user).id,
        }
