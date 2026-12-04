from datetime import timedelta

from markupsafe import Markup

from odoo import Command, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import format_date

SAMPLE_APPROVAL_STATE = [
    ('not_required', 'Not Required'),
    ('to_approve', 'Waiting Approval'),
    ('approved', 'Approved'),
    ('rejected', 'Rejected'),
]

SAMPLE_OUTCOME = [
    ('open', 'In Conversion Window'),
    ('outcome_needed', 'Outcome Needed'),
    ('converted', 'Converted'),
    ('still_testing', 'Still Testing'),
    ('not_converted', 'Not Converted'),
]

SAMPLE_STAGE = [
    ('draft', 'Quotation'),
    ('to_approve', 'Waiting Approval'),
    ('rejected', 'Approval Rejected'),
    ('to_deliver', 'To Deliver'),
    ('in_window', 'In Conversion Window'),
    ('outcome_needed', 'Outcome Needed'),
    ('converted', 'Converted'),
    ('still_testing', 'Still Testing'),
    ('not_converted', 'Not Converted'),
    ('cancelled', 'Cancelled'),
]

# Fields only the sample flow writes (approval, follow-up, outcome and accounting); see write().
SAMPLE_FLOW_FIELDS = {
    'sample_approval_state', 'sample_approved_cost', 'sample_requested_by_id', 'sample_request_date',
    'sample_approver_id', 'sample_approval_date', 'sample_approval_comment', 'sample_followup_scheduled',
    'sample_outcome', 'sample_outcome_reason_id', 'sample_outcome_note', 'sample_outcome_date',
    'sample_outcome_user_id', 'sample_move_id',
}


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    is_sample = fields.Boolean(
        string='Sample Order', copy=True, tracking=True, index=True,
        help='Free sample or trial order: lines are at zero price, nothing is invoiced to the customer and the '
             'sample cost, approval, follow-up and conversion are tracked.')
    sample_currency_id = fields.Many2one(related='company_id.currency_id', string='Company Currency')
    sample_no_opportunity_reason = fields.Char(
        string='No Opportunity Reason', tracking=True,
        help='Why this sample is not linked to an opportunity. Required to confirm a sample without opportunity.')

    # ---------------------------------------------------------------- cost (FR-03, BR-01)
    sample_product_cost = fields.Monetary(
        string='Sample Product Cost', currency_field='sample_currency_id', store=True,
        compute='_compute_sample_cost', help='Product cost x quantity of the sample lines, in company currency.')
    sample_shipping_cost = fields.Monetary(
        string='Sample Shipping Cost', currency_field='sample_currency_id', tracking=True,
        help='Shipping cost of the sample in company currency (e.g. express courier).')
    sample_cost = fields.Monetary(
        string='Sample Cost', currency_field='sample_currency_id', store=True, compute='_compute_sample_cost',
        tracking=True, help='Product cost x quantity + shipping cost, in company currency.')
    sample_cost_limit = fields.Monetary(
        related='company_id.sample_cost_limit', string='Sample Cost Limit', currency_field='sample_currency_id')

    # ---------------------------------------------------------------- approval (FR-04, BR-03)
    sample_approval_state = fields.Selection(
        SAMPLE_APPROVAL_STATE, string='Sample Approval', default='not_required', copy=False, index=True,
        tracking=True, help='Samples above the cost limit wait for a sales manager approval before confirmation.')
    sample_approved_cost = fields.Monetary(
        string='Approved Sample Cost', currency_field='sample_currency_id', copy=False, readonly=True)
    sample_requested_by_id = fields.Many2one('res.users', string='Approval Requested By', copy=False, readonly=True)
    sample_request_date = fields.Datetime(string='Approval Requested On', copy=False, readonly=True)
    sample_approver_id = fields.Many2one('res.users', string='Approved / Rejected By', copy=False, readonly=True)
    sample_approval_date = fields.Datetime(string='Decision Date', copy=False, readonly=True)
    sample_approval_comment = fields.Text(string='Manager Comment', copy=False, readonly=True)

    # ---------------------------------------------------------------- delivery and follow-up (FR-05)
    sample_delivery_date = fields.Date(
        string='Sample Delivered On', store=True, compute='_compute_sample_delivery_date', copy=False,
        help='Date the sample was fully delivered to the customer.')
    sample_followup_date = fields.Date(
        string='Follow-up Due', store=True, compute='_compute_sample_dates', copy=False)
    sample_conversion_deadline = fields.Date(
        string='Conversion Window Ends', store=True, compute='_compute_sample_dates', copy=False)
    sample_followup_scheduled = fields.Boolean(string='Follow-up Scheduled', copy=False, readonly=True)

    # ---------------------------------------------------------------- outcome and conversion (FR-06, FR-07)
    sample_outcome = fields.Selection(
        SAMPLE_OUTCOME, string='Sample Outcome', default='open', copy=False, index=True, tracking=True)
    sample_outcome_reason_id = fields.Many2one(
        'sale.sample.outcome.reason', string='Outcome Reason', copy=False, readonly=True, tracking=True)
    sample_outcome_note = fields.Text(string='Outcome Note', copy=False, readonly=True)
    sample_outcome_date = fields.Date(string='Outcome Recorded On', copy=False, readonly=True)
    sample_outcome_user_id = fields.Many2one('res.users', string='Outcome Recorded By', copy=False, readonly=True)
    sample_stage = fields.Selection(
        SAMPLE_STAGE, string='Sample Status', store=True, compute='_compute_sample_stage', index=True)
    sample_converted_revenue = fields.Monetary(
        string='Converted Revenue', currency_field='sample_currency_id', store=True,
        compute='_compute_sample_conversion',
        help='Untaxed revenue, in company currency, of the paid order lines that converted this sample.')
    sample_conversion_date = fields.Date(
        string='Converted On', store=True, compute='_compute_sample_conversion')
    sample_converted_order_ids = fields.Many2many(
        'sale.order', string='Converted Orders', compute='_compute_sample_converted_orders')
    sample_converted_order_count = fields.Integer(compute='_compute_sample_converted_orders')
    sample_source_line_ids = fields.One2many(
        'sale.order.line', 'sample_converted_order_id', string='Converted Sample Lines',
        help='Sample lines converted by this paid order.')
    sample_source_count = fields.Integer(string='Converted Samples', compute='_compute_sample_source_count')

    # ---------------------------------------------------------------- accounting (BR-05)
    sample_move_id = fields.Many2one(
        'account.move', string='Sample Cost Entry', copy=False, readonly=True,
        help='Journal entry posting the sample cost to the sample expense account.')

    # ------------------------------------------------------------------
    # Computes
    # ------------------------------------------------------------------

    @api.depends('is_sample', 'order_line.sample_line_cost', 'sample_shipping_cost')
    def _compute_sample_cost(self):
        """Sample cost = product cost x quantity of the lines + shipping cost (BR-01)."""
        for order in self:
            if order.is_sample:
                order.sample_product_cost = sum(order.order_line.mapped('sample_line_cost'))
                order.sample_cost = order.sample_product_cost + order.sample_shipping_cost
            else:
                order.sample_product_cost = order.sample_cost = 0.0

    @api.depends('is_sample', 'state', 'delivery_status', 'picking_ids.state', 'picking_ids.date_done')
    def _compute_sample_delivery_date(self):
        """The sample is delivered when all its deliveries are done: take the last delivery date."""
        for order in self:
            date = False
            if order.is_sample and order.state == 'sale' and order.delivery_status == 'full':
                pickings = order.picking_ids.filtered(
                    lambda p: p.state == 'done' and p.location_dest_id.usage == 'customer' and p.date_done)
                if pickings:
                    done = max(pickings.mapped('date_done'))
                    date = fields.Date.context_today(
                        order.with_context(tz=order.user_id.tz or self.env.user.tz or 'UTC'), done)
            order.sample_delivery_date = date

    @api.depends('sample_delivery_date')
    def _compute_sample_dates(self):
        """Follow-up due date and end of the conversion window, counted from the delivery date (BR-02)."""
        for order in self:
            delivery = order.sample_delivery_date
            order.sample_followup_date = delivery and delivery + timedelta(days=order.company_id.sample_followup_days)
            order.sample_conversion_deadline = delivery and delivery + timedelta(
                days=order.company_id.sample_conversion_days)

    @api.depends('is_sample', 'state', 'sample_approval_state', 'sample_delivery_date', 'sample_outcome')
    def _compute_sample_stage(self):
        """Single status of the sample from request to outcome, for lists, filters and reports."""
        for order in self:
            if not order.is_sample:
                order.sample_stage = False
            elif order.state == 'cancel':
                order.sample_stage = 'cancelled'
            elif order.state in ('draft', 'sent'):
                order.sample_stage = order.sample_approval_state if order.sample_approval_state in (
                    'to_approve', 'rejected') else 'draft'
            elif not order.sample_delivery_date and order.sample_outcome != 'converted':
                order.sample_stage = 'to_deliver'
            else:
                order.sample_stage = 'in_window' if order.sample_outcome == 'open' else order.sample_outcome

    @api.depends('order_line.sample_converted', 'order_line.sample_converted_revenue',
                 'order_line.sample_conversion_date')
    def _compute_sample_conversion(self):
        """Sum the conversion of the sample lines: revenue and first conversion date."""
        for order in self:
            lines = order.order_line.filtered('sample_converted')
            order.sample_converted_revenue = sum(lines.mapped('sample_converted_revenue'))
            dates = [d for d in lines.mapped('sample_conversion_date') if d]
            order.sample_conversion_date = min(dates) if dates else False

    @api.depends('order_line.sample_converted_order_id')
    def _compute_sample_converted_orders(self):
        """Paid orders that converted the sample lines."""
        for order in self:
            orders = order.order_line.sample_converted_order_id
            order.sample_converted_order_ids = orders
            order.sample_converted_order_count = len(orders)

    def _compute_sample_source_count(self):
        """Count the sample lines converted by each paid order, for the smart button."""
        groups = self.env['sale.order.line']._read_group(
            [('sample_converted_order_id', 'in', self.ids)], ['sample_converted_order_id'], ['__count'])
        counts = {order.id: count for order, count in groups}
        for order in self:
            order.sample_source_count = counts.get(order.id, 0)

    # ------------------------------------------------------------------
    # ORM
    # ------------------------------------------------------------------

    def write(self, vals):
        """Protect the fields of the sample flow and the sample flag of confirmed orders."""
        if SAMPLE_FLOW_FIELDS & set(vals) and not self.env.su:
            raise AccessError(self.env._('Sample approval, outcome and accounting can only be set by the sample flow.'))
        if 'is_sample' in vals and any(
                order.state not in ('draft', 'sent') and order.is_sample != bool(vals['is_sample'])
                for order in self):
            raise UserError(self.env._('Only quotations can be turned into or out of a sample order.'))
        res = super().write(vals)
        if {'order_line', 'sample_shipping_cost', 'is_sample'} & set(vals):
            self._sample_check_approved_cost()
        return res

    # ------------------------------------------------------------------
    # Confirmation and approval (FR-01, FR-02, FR-04)
    # ------------------------------------------------------------------

    def _sample_refresh_costs(self):
        """Take the current product cost on the sample lines of quotations (the cost is frozen once confirmed)."""
        for line in self.filtered(lambda o: o.is_sample and o.state in ('draft', 'sent')).order_line:
            if line.product_id and not line.display_type:
                cost = line._sample_product_unit_cost()
                if line.company_id.currency_id.compare_amounts(cost, line.sample_unit_cost):
                    line.sample_unit_cost = cost

    def _sample_check_before_confirm(self):
        """Raise if the sample is not linked to an opportunity without reason, or is not free (FR-01, FR-02)."""
        for order in self:
            if not order.opportunity_id and not (order.sample_no_opportunity_reason or '').strip():
                raise UserError(self.env._(
                    'Sample %s must be linked to an opportunity. If there is none, give the reason in '
                    '"No Opportunity Reason".', order.name))
            paid = order.order_line.filtered(
                lambda line: not line.display_type and order.currency_id.compare_amounts(line.price_unit, 0.0))
            if paid:
                raise UserError(self.env._(
                    'Sample %(order)s is free for the customer: set the unit price of %(products)s to zero.',
                    order=order.name, products=', '.join(paid.product_id.mapped('display_name'))))

    def _sample_needs_approval(self):
        """Return whether the sample cost is above the company limit and not covered by an approval (BR-02)."""
        self.ensure_one()
        currency = self.company_id.currency_id
        if not self.is_sample or currency.compare_amounts(self.sample_cost, self.company_id.sample_cost_limit) <= 0:
            return False
        return not (self.sample_approval_state == 'approved'
                    and currency.compare_amounts(self.sample_cost, self.sample_approved_cost) <= 0)

    def action_confirm(self):
        """Confirm samples within the cost limit; send the others to a sales manager for approval (AC-02)."""
        samples = self.filtered(lambda o: o.is_sample and o.state in ('draft', 'sent'))
        if not samples:
            return super().action_confirm()
        samples._sample_refresh_costs()
        samples._sample_check_before_confirm()
        waiting = samples.filtered(lambda o: o._sample_needs_approval())
        waiting.filtered(lambda o: o.sample_approval_state != 'to_approve')._sample_request_approval()
        to_confirm = self - waiting
        res = super(SaleOrder, to_confirm).action_confirm() if to_confirm else True
        if waiting and not to_confirm:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'type': 'warning',
                    'title': self.env._('Sample approval required'),
                    'message': self.env._(
                        'The sample cost is above the limit of %(limit)s: a sales manager must approve it before '
                        'it is confirmed.',
                        limit=waiting[0].company_id.currency_id.format(waiting[0].company_id.sample_cost_limit)),
                    'sticky': False,
                    'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
                },
            }
        return res

    def _confirmation_error_message(self):
        """Block confirming a sample that waits for approval through any other path (portal, automation)."""
        error = super()._confirmation_error_message()
        if error or not self.is_sample:
            return error
        if self._sample_needs_approval():
            return self.env._('Sample %s is above the sample cost limit and waits for a sales manager approval.',
                              self.name)
        return False

    def _sample_check_approver(self):
        """Raise unless the current user is a sales manager (BR-03)."""
        if not self.env.su and not self.env.user.has_group('sales_team.group_sale_manager'):
            raise AccessError(self.env._('Only sales managers can approve or reject samples above the cost limit.'))

    def _sample_approvers(self):
        """Return the internal sales managers of the sample's company."""
        self.ensure_one()
        group = self.env.ref('sales_team.group_sale_manager')
        return self.env['res.users'].sudo().search([  # salespeople cannot read user groups; managers are notified
            ('all_group_ids', 'in', group.id),
            ('share', '=', False),
            ('company_ids', 'in', self.company_id.id),
        ])

    def _sample_request_approval(self):
        """Put the samples in 'Waiting Approval' and give each sales manager an approval activity."""
        now = fields.Datetime.now()
        for order in self:
            order.sudo().write({  # flow fields, see write()
                'sample_approval_state': 'to_approve',
                'sample_requested_by_id': self.env.user.id,
                'sample_request_date': now,
                'sample_approver_id': False,
                'sample_approval_date': False,
                'sample_approval_comment': False,
            })
            currency = order.company_id.currency_id
            body = Markup('<p><b>%s</b></p><p>%s</p>') % (
                self.env._('Sample approval requested by %s', self.env.user.name),
                self.env._('Sample cost %(cost)s is above the limit of %(limit)s.',
                           cost=currency.format(order.sample_cost),
                           limit=currency.format(order.company_id.sample_cost_limit)))
            order.message_post(body=body, subtype_xmlid='mail.mt_note')
            for approver in order._sample_approvers():
                order.sudo().activity_schedule(  # the approvers' activities are not the salesperson's own
                    'incipient_sale_sample_order.mail_activity_sample_approval',
                    user_id=approver.id,
                    summary=self.env._('Approve sample (%s)', currency.format(order.sample_cost)),
                    note=body,
                )

    def _sample_decide(self, approve, comment):
        """Approve (and confirm) or reject the samples as the current sales manager, with a comment (AC-02)."""
        self._sample_check_approver()
        comment = (comment or '').strip()
        if not comment:
            raise UserError(self.env._('Please add a comment for your decision.'))
        for order in self:
            if order.state not in ('draft', 'sent') or order.sample_approval_state != 'to_approve':
                raise UserError(self.env._('Sample %s is not waiting for approval.', order.name))
            order.sudo().write({  # flow fields, see write()
                'sample_approval_state': 'approved' if approve else 'rejected',
                'sample_approved_cost': order.sample_cost if approve else 0.0,
                'sample_approver_id': self.env.user.id,
                'sample_approval_date': fields.Datetime.now(),
                'sample_approval_comment': comment,
            })
            title = (self.env._('Sample approved by %s', self.env.user.name) if approve
                     else self.env._('Sample rejected by %s', self.env.user.name))
            order.message_post(
                body=Markup('<p><b>%s</b></p><p>%s</p>') % (title, comment), subtype_xmlid='mail.mt_note',
                partner_ids=(order.user_id | order.sample_requested_by_id).partner_id.ids)
            order._sample_close_activities('mail_activity_sample_approval', feedback=comment)
        if approve:
            self.action_confirm()
        return True

    def _sample_check_approved_cost(self):
        """Clear an approval when the sample cost of the quotation rises above the approved cost."""
        for order in self.filtered(lambda o: o.state in ('draft', 'sent') and o.sample_approval_state == 'approved'):
            currency = order.company_id.currency_id
            if not order.is_sample or currency.compare_amounts(order.sample_cost, order.sample_approved_cost) > 0:
                order.sudo().write({  # flow fields, see write()
                    'sample_approval_state': 'not_required', 'sample_approved_cost': 0.0})
                order.message_post(body=self.env._(
                    'Sample approval cleared: the sample cost changed after approval.'), subtype_xmlid='mail.mt_note')

    def _sample_close_activities(self, activity_xmlid, feedback=False):
        """Mark the current user's sample activities of this type done with `feedback`, remove the others."""
        activity_type = self.env.ref(f'incipient_sale_sample_order.{activity_xmlid}', raise_if_not_found=False)
        if not activity_type:
            return
        activities = self.env['mail.activity'].sudo().search([  # other users' activities
            ('res_model', '=', 'sale.order'), ('res_id', 'in', self.ids),
            ('activity_type_id', '=', activity_type.id),
        ])
        mine = activities.filtered(lambda a: a.user_id == self.env.user) if feedback else activities.browse()
        if mine:
            mine.action_feedback(feedback=feedback)
        (activities - mine).unlink()

    def action_sample_open_decision(self):
        """Open the wizard where a sales manager approves or rejects the sample with a comment."""
        self.ensure_one()
        self._sample_check_approver()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Sample Approval'),
            'res_model': 'sale.sample.approval.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_order_id': self.id, 'default_decision': self.env.context.get('sample_decision',
                                                                                              'approve')},
        }

    def action_sample_open_outcome(self):
        """Open the wizard where the salesperson records the outcome of the sample (FR-07)."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Record Sample Outcome'),
            'res_model': 'sale.sample.outcome.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_order_id': self.id},
        }

    def action_view_sample_move(self):
        """Open the journal entry of the sample cost."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'account.move',
            'view_mode': 'form',
            'res_id': self.sample_move_id.id,
        }

    def action_view_sample_converted_orders(self):
        """Open the paid orders that converted this sample."""
        self.ensure_one()
        return self._sample_orders_action(self.sample_converted_order_ids, self.env._('Converted Orders'))

    def action_view_sample_sources(self):
        """Open the samples converted by this paid order."""
        self.ensure_one()
        return self._sample_orders_action(self.sample_source_line_ids.order_id, self.env._('Converted Samples'))

    def _sample_orders_action(self, orders, name):
        """Return a window action on `orders` (form view when there is only one)."""
        action = {
            'type': 'ir.actions.act_window',
            'name': name,
            'res_model': 'sale.order',
            'view_mode': 'list,form',
            'domain': [('id', 'in', orders.ids)],
            'context': {'create': False},
        }
        if len(orders) == 1:
            action.update(view_mode='form', res_id=orders.id)
        return action

    # ------------------------------------------------------------------
    # Invoicing (FR-01)
    # ------------------------------------------------------------------

    def _create_invoices(self, grouped=False, final=False, date=None):
        """Samples are free: they are never invoiced to the customer."""
        samples = self.filtered('is_sample')
        if samples:
            raise UserError(self.env._('Sample orders are free and cannot be invoiced: %s',
                                       ', '.join(samples.mapped('name'))))
        return super()._create_invoices(grouped=grouped, final=final, date=date)

    # ------------------------------------------------------------------
    # Conversion (FR-06, BR-04)
    # ------------------------------------------------------------------

    def _action_confirm(self):
        """Look for samples converted by the confirmed paid orders."""
        res = super()._action_confirm()
        self.filtered(lambda o: not o.is_sample)._sample_detect_conversions()
        return res

    def _sample_detect_conversions(self):
        """Mark converted the open sample lines of the same customer whose product (or product category, when
        configured) is on these paid orders, when the order is within the sample's conversion window (AC-04).
        Each product of a paid order converts the oldest matching sample line."""
        SampleLine = self.env['sale.order.line'].sudo()  # samples of other salespeople are converted too
        for order in self:
            paid_lines = order.order_line.filtered(
                lambda line: line.product_id and not line.display_type and not line.is_downpayment
                and line.price_subtotal > 0)
            if not paid_lines:
                continue
            company = order.company_id
            order_date = fields.Date.context_today(order, order.date_order)
            candidates = SampleLine.search([
                ('order_id.is_sample', '=', True),
                ('order_id.state', '=', 'sale'),
                ('order_id.company_id', '=', company.id),
                ('order_id.partner_id', 'child_of', order.partner_id.commercial_partner_id.id),
                ('order_id.sample_delivery_date', '<=', order_date),
                ('order_id.sample_conversion_deadline', '>=', order_date),
                ('sample_converted', '=', False),
                ('display_type', '=', False),
                ('product_id', '!=', False),
            ])
            candidates = candidates.sorted(lambda line: (line.order_id.sample_delivery_date, line.id))
            converted = SampleLine
            for product, lines in paid_lines.grouped('product_id').items():
                remaining = candidates - converted
                target = remaining.filtered(lambda s: s.product_id == product)[:1]
                if not target and company.sample_convert_by_category:
                    target = remaining.filtered(lambda s: s.product_id.categ_id == product.categ_id)[:1]
                if not target:
                    continue
                revenue = sum(lines.mapped('price_subtotal')) / (order.currency_rate or 1.0)
                target.with_context(sample_flow=True).write({
                    'sample_converted': True,
                    'sample_converted_order_id': order.id,
                    'sample_converted_revenue': company.currency_id.round(revenue),
                    'sample_conversion_date': order_date,
                })
                converted |= target
            for sample in converted.order_id:
                sample._sample_mark_converted(converted.filtered(lambda s: s.order_id == sample), order)

    def _sample_mark_converted(self, sample_lines, paid_order):
        """Set the sample outcome to converted and log the conversion on both orders."""
        self.ensure_one()
        self.sudo().write({'sample_outcome': 'converted', 'sample_outcome_reason_id': False})  # flow fields
        products = ', '.join(sample_lines.product_id.mapped('display_name'))
        self.sudo().message_post(  # log as any user
            body=Markup('<p><b>%s</b></p>') % self.env._(
                'Sample converted: the customer ordered %(products)s on %(order)s.',
                products=products, order=paid_order.name),
            subtype_xmlid='mail.mt_note', partner_ids=self.user_id.partner_id.ids)
        paid_order.message_post(
            body=self.env._('This order converted sample %(sample)s (%(products)s).',
                            sample=self.name, products=products),
            subtype_xmlid='mail.mt_note')
        self.sudo()._sample_close_activities('mail_activity_sample_outcome')  # close others' activities
        self.sudo()._sample_close_activities('mail_activity_sample_followup')  # close others' activities

    def _sample_revert_conversions(self):
        """Undo the conversions made by these paid orders (when they are cancelled)."""
        lines = self.env['sale.order.line'].sudo().search([  # other users' lines
            ('sample_converted_order_id', 'in', self.ids)])
        if not lines:
            return
        samples = lines.order_id
        lines.with_context(sample_flow=True).write({
            'sample_converted': False,
            'sample_converted_order_id': False,
            'sample_converted_revenue': 0.0,
            'sample_conversion_date': False,
        })
        today = fields.Date.context_today(self)
        for sample in samples.filtered(lambda s: not any(s.order_line.mapped('sample_converted'))):
            outcome = ('outcome_needed' if sample.sample_conversion_deadline
                       and sample.sample_conversion_deadline < today else 'open')
            sample.sudo().write({'sample_outcome': outcome})  # flow fields
            sample.sudo().message_post(  # log as any user
                body=self.env._('Sample conversion cancelled: the paid order %s was cancelled.',
                                ', '.join(self.mapped('name'))),
                subtype_xmlid='mail.mt_note')

    def _action_cancel(self):
        """Undo conversions of cancelled paid orders, reverse the cost entry and close approvals of samples."""
        res = super()._action_cancel()
        cancelled = self.filtered(lambda o: o.state == 'cancel')
        cancelled.filtered(lambda o: not o.is_sample)._sample_revert_conversions()
        for order in cancelled.filtered('is_sample'):
            if order.sample_approval_state == 'to_approve':
                order.sudo().sample_approval_state = 'not_required'  # flow fields
            order._sample_close_activities('mail_activity_sample_approval')
            order._sample_close_activities('mail_activity_sample_followup')
            order._sample_close_activities('mail_activity_sample_outcome')
            move = order.sudo().sample_move_id  # move not readable by user
            if move.state == 'posted':
                reversal = move._reverse_moves(
                    default_values_list=[{'ref': self.env._('Reversal of sample cost %s', order.name)}], cancel=True)
                order.message_post(body=Markup('<p>%s</p>') % self.env._(
                    'Sample cost entry %(move)s reversed by %(reversal)s.',
                    move=move.name, reversal=reversal.name), subtype_xmlid='mail.mt_note')
        return res

    # ------------------------------------------------------------------
    # Delivery: cost entry (BR-05)
    # ------------------------------------------------------------------

    def _sample_after_delivery(self):
        """Post the sample cost entry of the samples that are now fully delivered."""
        for order in self.filtered(lambda o: o.is_sample and o.state == 'sale' and o.sample_delivery_date):
            if order.company_id.sample_post_expense and not order.sample_move_id:
                order._sample_post_expense()

    def _sample_post_expense(self):
        """Post the delivered sample cost: debit the sample expense account, credit the products' expense
        (cost of goods sold) accounts for the product cost and the shipping account for the shipping cost."""
        self.ensure_one()
        company = self.company_id
        currency = company.currency_id
        partner = self.partner_id.commercial_partner_id
        expense_account = company.sample_expense_account_id
        line_vals = []
        missing = self.env['product.product']
        for line in self.order_line.filtered(lambda ol: ol.product_id and not ol.display_type and ol.qty_delivered > 0):
            amount = currency.round(line.sample_unit_cost * line.qty_delivered)
            if currency.is_zero(amount):
                continue
            credit_account = line.product_id.with_company(company)._get_product_accounts()['expense']
            if not credit_account:
                missing |= line.product_id
                continue
            label = self.env._('Sample %(order)s: %(product)s', order=self.name, product=line.product_id.display_name)
            line_vals += [
                {'name': label, 'account_id': expense_account.id, 'debit': amount, 'credit': 0.0,
                 'partner_id': partner.id},
                {'name': label, 'account_id': credit_account.id, 'debit': 0.0, 'credit': amount,
                 'partner_id': partner.id},
            ]
        if missing:
            self.message_post(body=self.env._(
                'Sample cost not posted: no expense account is set on %s.',
                ', '.join(missing.mapped('display_name'))), subtype_xmlid='mail.mt_note')
            return False
        shipping = currency.round(self.sample_shipping_cost)
        if not currency.is_zero(shipping):
            label = self.env._('Sample %s: shipping', self.name)
            line_vals += [
                {'name': label, 'account_id': expense_account.id, 'debit': shipping, 'credit': 0.0,
                 'partner_id': partner.id},
                {'name': label, 'account_id': company.sample_shipping_account_id.id, 'debit': 0.0,
                 'credit': shipping, 'partner_id': partner.id},
            ]
        if not line_vals:
            return False
        move = self.env['account.move'].sudo().with_company(company).create({  # warehouse users post it
            'move_type': 'entry',
            'journal_id': company.sample_journal_id.id,
            'date': self.sample_delivery_date or fields.Date.context_today(self),
            'ref': self.env._('Sample cost %s', self.name),
            'line_ids': [Command.create(vals) for vals in line_vals],
        })
        move.action_post()
        self.sudo().sample_move_id = move  # flow fields
        self.message_post(body=Markup('<p>%s</p>') % self.env._(
            'Sample cost %(amount)s posted to %(account)s in %(move)s.',
            amount=currency.format(sum(v['debit'] for v in line_vals)),
            account=expense_account.display_name, move=move.name), subtype_xmlid='mail.mt_note')
        return move

    # ------------------------------------------------------------------
    # Follow-up and outcome (FR-05, FR-07, AC-03, AC-05)
    # ------------------------------------------------------------------

    @api.model
    def _cron_sample_followup(self):
        """Create the follow-up activities that are due and flag samples whose conversion window has ended."""
        today = fields.Date.context_today(self)
        due = self.search([
            ('is_sample', '=', True), ('state', '=', 'sale'), ('sample_followup_scheduled', '=', False),
            ('sample_followup_date', '!=', False), ('sample_followup_date', '<=', today),
            ('sample_outcome', '!=', 'converted'),
        ])
        due._sample_schedule_followup()
        expired = self.search([
            ('is_sample', '=', True), ('state', '=', 'sale'), ('sample_outcome', '=', 'open'),
            ('sample_conversion_deadline', '!=', False), ('sample_conversion_deadline', '<', today),
        ])
        expired._sample_mark_outcome_needed()

    def _sample_responsible(self):
        """Return the salesperson of the sample (its creator when none)."""
        self.ensure_one()
        return self.user_id or self.create_uid

    def _sample_schedule_followup(self):
        """Create the follow-up activity of each sample for its salesperson."""
        for order in self:
            order.activity_schedule(
                'incipient_sale_sample_order.mail_activity_sample_followup',
                date_deadline=fields.Date.context_today(order),
                user_id=order._sample_responsible().id,
                summary=self.env._('Follow up sample with %s', order.partner_id.display_name),
                note=self.env._('Sample delivered on %(date)s. Ask the customer about the test results.',
                                date=format_date(self.env, order.sample_delivery_date)),
            )
            order.sudo().sample_followup_scheduled = True  # flow fields

    def _sample_mark_outcome_needed(self):
        """Flag samples whose conversion window ended without order and ask the salesperson for the outcome."""
        for order in self:
            order.sudo().sample_outcome = 'outcome_needed'  # flow fields
            order.activity_schedule(
                'incipient_sale_sample_order.mail_activity_sample_outcome',
                date_deadline=fields.Date.context_today(order),
                user_id=order._sample_responsible().id,
                summary=self.env._('Record the sample outcome'),
                note=self.env._('The conversion window ended on %s without an order for the sampled products.',
                                format_date(self.env, order.sample_conversion_deadline)),
            )

    def _sample_record_outcome(self, outcome, reason=None, note=False):
        """Record the outcome (not converted, still testing) and its reason given by the salesperson."""
        if outcome not in ('not_converted', 'still_testing'):
            raise UserError(self.env._('Only "Not Converted" or "Still Testing" can be recorded by hand.'))
        if outcome == 'not_converted' and not reason:
            raise UserError(self.env._('Please give the reason why the sample did not convert.'))
        for order in self:
            if not order.is_sample or order.state != 'sale' or not order.sample_delivery_date:
                raise UserError(self.env._('The outcome of sample %s can be recorded once it is delivered.',
                                           order.name))
            if order.sample_outcome == 'converted':
                raise UserError(self.env._('Sample %s is already converted.', order.name))
            order.sudo().write({  # flow fields, see write()
                'sample_outcome': outcome,
                'sample_outcome_reason_id': reason.id if reason else False,
                'sample_outcome_note': note or False,
                'sample_outcome_date': fields.Date.context_today(order),
                'sample_outcome_user_id': self.env.user.id,
            })
            label = dict(SAMPLE_OUTCOME)[outcome]
            body = Markup('<p><b>%s</b></p>') % self.env._('Sample outcome: %s', label)
            if reason:
                body += Markup('<p>%s</p>') % self.env._('Reason: %s', reason.name)
            if note:
                body += Markup('<p>%s</p>') % note
            order.message_post(body=body, subtype_xmlid='mail.mt_note')
            feedback = self.env._('Outcome recorded: %s', label)
            order._sample_close_activities('mail_activity_sample_outcome', feedback=feedback)
            order._sample_close_activities('mail_activity_sample_followup', feedback=feedback)
        return True
