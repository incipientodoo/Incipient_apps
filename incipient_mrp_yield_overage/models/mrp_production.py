from collections import defaultdict

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.tools import float_compare

from .mrp_consumption_variance import APPROVAL_ACTIVITY, SUPERVISOR_GROUP

PERCENT_DIGITS = 4


class MrpProduction(models.Model):
    _inherit = 'mrp.production'

    yield_variance_ids = fields.One2many('mrp.consumption.variance', 'production_id', string='Consumption Log')
    yield_variance_count = fields.Integer(compute='_compute_yield_variance_count', string='Consumption Differences')
    yield_approval_state = fields.Selection([
        ('none', 'Not Required'),
        ('pending', 'Waiting Approval'),
        ('approved', 'Approved'),
    ], string='Consumption Approval', compute='_compute_yield_approval_state', store=True, index=True,
        help='Waiting Approval: a component was consumed above the BoM tolerance and the order cannot be completed '
             'until a Manufacturing Supervisor approves it with a reason code.')
    yield_tolerance_control = fields.Boolean(related='bom_id.yield_tolerance_control',
                                             string='Consumption Tolerance Control')
    yield_consumption_tolerance = fields.Float(related='bom_id.consumption_tolerance',
                                               string='Consumption Tolerance (%)')
    expected_yield = fields.Float(
        string='Expected Yield (%)', compute='_compute_expected_yield', store=True, readonly=True,
        digits=(16, 2), help='Expected yield of the bill of materials when the order was planned.')
    yield_expected_qty = fields.Float(
        compute='_compute_yield_costs', string='Expected Good Output', digits='Product Unit',
        help='Quantity to produce x expected yield.')
    yield_currency_id = fields.Many2one(related='company_id.currency_id', string='Yield Currency')
    yield_planned_cost = fields.Monetary(
        compute='_compute_yield_costs', currency_field='yield_currency_id', string='Planned Component Cost',
        help='Quantities to consume (overage included) x component cost.')
    yield_overage_cost = fields.Monetary(
        compute='_compute_yield_costs', currency_field='yield_currency_id', string='Planned Overage Cost',
        help='Part of the planned component cost that is expected material loss (overage).')
    yield_zero_loss_unit_cost = fields.Monetary(
        compute='_compute_yield_costs', currency_field='yield_currency_id', string='Unit Cost at Zero Loss',
        help='Component cost per unit without overage and with a 100% yield.')
    yield_planned_unit_cost = fields.Monetary(
        compute='_compute_yield_costs', currency_field='yield_currency_id', string='Planned Cost per Good Unit',
        help='Planned component cost divided by the expected good output: includes the overage and the '
             'expected yield loss.')

    # ------------------------------------------------------------------ computes
    @api.depends('yield_variance_ids')
    def _compute_yield_variance_count(self):
        for production in self:
            production.yield_variance_count = len(production.yield_variance_ids)

    @api.depends('yield_variance_ids.state')
    def _compute_yield_approval_state(self):
        for production in self:
            states = set(production.yield_variance_ids.mapped('state'))
            if 'pending' in states:
                production.yield_approval_state = 'pending'
            elif 'approved' in states:
                production.yield_approval_state = 'approved'
            else:
                production.yield_approval_state = 'none'

    @api.depends('bom_id', 'bom_id.expected_yield', 'state')
    def _compute_expected_yield(self):
        for production in self:
            # Frozen once the order is confirmed: later BoM changes do not rewrite the plan.
            if production.state == 'draft' or not production.expected_yield:
                production.expected_yield = production.bom_id.expected_yield if production.bom_id else 100.0

    @api.depends('move_raw_ids.product_uom_qty', 'move_raw_ids.overage_percent', 'move_raw_ids.product_id',
                 'move_raw_ids.state', 'product_qty', 'expected_yield', 'company_id')
    def _compute_yield_costs(self):
        for production in self:
            planned = zero_loss = 0.0
            for move in production.move_raw_ids.filtered(lambda m: m.state != 'cancel'):
                unit_cost = move.product_id.uom_id._compute_price(
                    move.product_id.with_company(production.company_id).standard_price, move.product_uom)
                planned += move.product_uom_qty * unit_cost
                zero_loss += (move.product_uom_qty - move.overage_qty) * unit_cost
            yield_pct = production.expected_yield or 100.0
            good_output = production.product_qty * yield_pct / 100.0
            production.yield_expected_qty = good_output
            production.yield_planned_cost = planned
            production.yield_overage_cost = planned - zero_loss
            production.yield_zero_loss_unit_cost = zero_loss / production.product_qty if production.product_qty else 0.0
            production.yield_planned_unit_cost = planned / good_output if good_output else 0.0

    # ------------------------------------------------------------------ FR-03 overage in requirements
    def _get_moves_raw_values(self):
        return super(MrpProduction, self.with_context(incipient_apply_overage=True))._get_moves_raw_values()

    def _link_bom(self, bom):
        """'Update BoM' re-applies the current overage of the BoM lines to the open components."""
        before = {move.id: (move.overage_percent, move.product_uom_qty) for move in self.move_raw_ids}
        res = super(MrpProduction, self.with_context(incipient_apply_overage=True))._link_bom(
            bom.with_context(incipient_apply_overage=True))
        for move in self.move_raw_ids.filtered(lambda m: m.bom_line_id and m.state not in ('done', 'cancel')):
            new_pct = move.bom_line_id.overage_percent
            old_pct, old_qty = before.get(move.id, (new_pct, None))
            if old_pct == new_pct:
                continue
            if old_qty is not None and move.product_uom.compare(move.product_uom_qty, old_qty) == 0:
                # quantity left untouched by the standard update (same BoM quantity): swap the overage
                base = move.product_uom_qty / (1.0 + old_pct / 100.0)
                move.product_uom_qty = move.product_uom.round(base * (1.0 + new_pct / 100.0), rounding_method='UP')
            move.overage_percent = new_pct
        return res

    # ------------------------------------------------------------------ FR-06..FR-10 consumption control
    def _yield_get_consumption(self):
        """Planned and actual consumption of the quantity being produced, per component, in the product unit.

        Planned = quantity to consume (overage included) prorated to the quantity producing; actual = picked
        quantity. Same basis as the standard consumption check.
        """
        self.ensure_one()
        result = defaultdict(lambda: [0.0, 0.0])
        ratio = self.qty_producing / self.product_qty if self.qty_producing and self.product_qty else 1.0
        for move in self.move_raw_ids.filtered(lambda m: m.state not in ('done', 'cancel')):
            product_uom = move.product_id.uom_id
            planned = move.product_uom_qty * ratio
            actual = move._get_picked_quantity() if move.picked else 0.0
            result[move.product_id][0] += move.product_uom._compute_quantity(planned, product_uom, round=False)
            result[move.product_id][1] += move.product_uom._compute_quantity(actual, product_uom, round=False)
        return result

    def _yield_evaluate_consumption(self):
        """Compare actual with planned consumption of each component and update the consumption log.

        Over-consumption above the BoM tolerance becomes 'Waiting Approval' unless the same difference (same
        planned and actual quantities) was already approved. The check is idempotent: it runs each time the
        order is completed and refreshes the open (not approved) log lines.
        """
        Variance = self.env['mrp.consumption.variance'].sudo()  # log by any user
        now = fields.Datetime.now()
        for production in self:
            if production.state in ('done', 'cancel') or not production.bom_id.yield_tolerance_control:
                continue
            tolerance = production.bom_id.consumption_tolerance
            logs = production.yield_variance_ids.sudo()  # log by any user
            open_logs = logs.filtered(lambda v: v.state != 'approved')
            approved = logs - open_logs
            kept = Variance
            for product, (planned, actual) in production._yield_get_consumption().items():
                uom = product.uom_id
                planned, actual = uom.round(planned), uom.round(actual)
                difference = uom.round(actual - planned)
                if uom.is_zero(difference):
                    continue
                percent = (difference / planned * 100.0) if not uom.is_zero(planned) else 100.0
                if difference < 0:
                    state = 'under'
                elif not uom.is_zero(planned) and float_compare(
                        percent, tolerance, precision_digits=PERCENT_DIGITS) <= 0:
                    state = 'within'
                else:
                    already = approved.filtered(
                        lambda v: v.product_id == product and uom.compare(v.planned_qty, planned) == 0
                        and uom.compare(v.actual_qty, actual) == 0)
                    if already:
                        continue
                    state = 'pending'
                unit_cost = product.with_company(production.company_id).standard_price
                values = {
                    'bom_id': production.bom_id.id,
                    'product_uom_id': uom.id,
                    'planned_qty': planned,
                    'actual_qty': actual,
                    'difference_qty': difference,
                    'difference_percent': percent,
                    'tolerance_percent': tolerance,
                    'unit_cost': unit_cost,
                    'difference_cost': difference * unit_cost,
                    'state': state,
                    'date': now,
                    'user_id': self.env.user.id,
                }
                log = open_logs.filtered(lambda v: v.product_id == product)[:1]
                if log:
                    log.write(values)
                else:
                    log = Variance.create(dict(values, production_id=production.id, product_id=product.id))
                kept |= log
            (open_logs - kept).unlink()

    def _get_consumption_issues(self):
        """Over-consumption handled by the tolerance control (within tolerance or approved) no longer raises
        the standard consumption warning / block; under-consumption keeps the standard BoM behaviour.
        """
        issues = super()._get_consumption_issues()
        self._yield_evaluate_consumption()
        controlled = self.filtered(lambda p: p.bom_id.yield_tolerance_control)
        if not issues or not controlled:
            return issues
        filtered = []
        for order, product, consumed_qty, expected_qty in issues:
            if order in controlled and product.uom_id.compare(consumed_qty, expected_qty) > 0:
                # over-consumption: within tolerance, approved, or blocked by pre_button_mark_done
                continue
            filtered.append((order, product, consumed_qty, expected_qty))
        return filtered

    def pre_button_mark_done(self):
        """FR-09: the order cannot be completed while a consumption difference waits for approval."""
        res = super().pre_button_mark_done()
        self._yield_evaluate_consumption()
        pending = self.filtered(lambda p: p.yield_approval_state == 'pending')
        if pending:
            return pending._yield_action_approval_wizard()
        return res

    def action_cancel(self):
        res = super().action_cancel()
        cancelled = self.filtered(lambda p: p.state == 'cancel')
        cancelled.yield_variance_ids.filtered(lambda v: v.state == 'pending').sudo().unlink()  # no unlink right
        cancelled.sudo().activity_unlink([APPROVAL_ACTIVITY])  # users cannot unlink activities
        return res

    # ------------------------------------------------------------------ actions
    def _yield_action_approval_wizard(self):
        production = self[:1]
        return {
            'type': 'ir.actions.act_window',
            'name': _('Consumption Above Tolerance'),
            'res_model': 'mrp.consumption.approval.wizard',
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
            'context': {
                'default_production_id': production.id,
                'yield_mark_done_context': {
                    k: v for k, v in self.env.context.items()
                    if k.startswith('skip_') or k in ('mo_ids_to_backorder',)},
            },
        }

    def action_yield_open_approval(self):
        self.ensure_one()
        return self._yield_action_approval_wizard()

    def action_view_yield_variances(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'incipient_mrp_yield_overage.action_mrp_consumption_variance')
        action.update({
            'domain': [('production_id', '=', self.id)],
            'context': {'create': False, 'search_default_filter_pending': False},
        })
        return action

    def _yield_request_approval(self):
        """Notify the Manufacturing Supervisors of the company with a to-do activity on the order."""
        supervisors = self.env.ref(SUPERVISOR_GROUP).sudo().all_user_ids.filtered(  # read group users
            lambda u: u.active and not u.share and u._is_internal() and u.id != self.env.ref('base.user_root').id)
        for production in self:
            pending = production.yield_variance_ids.filtered(lambda v: v.state == 'pending')
            if not pending:
                continue
            users = supervisors.filtered(lambda u: production.company_id in u.company_ids)
            existing = production.activity_ids.filtered(
                lambda a: a.activity_type_id == self.env.ref(APPROVAL_ACTIVITY)).user_id
            summary = _('Approve consumption above tolerance')
            note = Markup('<ul>%s</ul>') % Markup().join(
                Markup('<li>%s</li>') % self.env._('%(component)s: %(pct)s%% over plan (tolerance %(tol)s%%)',
                                          component=v.product_id.display_name, pct=round(v.difference_percent, 2),
                                          tol=v.tolerance_percent)
                for v in pending)
            for user in users - existing:
                production.sudo().activity_schedule(  # users lack write right
                    APPROVAL_ACTIVITY, user_id=user.id, summary=summary, note=note)
            production.message_post(body=Markup('<b>%s</b>%s') % (
                _('Approval requested for consumption above tolerance'), note))
        return True
