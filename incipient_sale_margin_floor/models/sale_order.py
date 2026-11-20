from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

MARGIN_APPROVAL_STATE = [
    ('not_required', 'Not Required'),
    ('required', 'Approval Required'),
    ('pending', 'Waiting Approval'),
    ('approved', 'Approved'),
    ('rejected', 'Rejected'),
]


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    margin_approval_state = fields.Selection(
        MARGIN_APPROVAL_STATE, string='Margin Approval', compute='_compute_margin_approval_state', store=True,
        index=True, copy=False,
        help='Approval Required: a line is below its minimum margin (or has no cost) and the quotation cannot be '
             'confirmed until a sales manager approves it.')
    margin_approval_id = fields.Many2one(
        'sale.margin.approval', string='Current Margin Approval', copy=False, readonly=True)
    margin_approval_ids = fields.One2many('sale.margin.approval', 'order_id', string='Margin Approvals')
    margin_approval_count = fields.Integer(compute='_compute_margin_approval_count')
    margin_floor_flagged_count = fields.Integer(
        compute='_compute_margin_floor_flagged', string='Lines Below Minimum Margin')
    margin_floor_cost_missing_count = fields.Integer(
        compute='_compute_margin_floor_flagged', string='Lines Without Cost')
    margin_approval_decided_by_id = fields.Many2one(related='margin_approval_id.approver_id')
    margin_approval_decision_date = fields.Datetime(related='margin_approval_id.decision_date')
    margin_approval_comment = fields.Text(related='margin_approval_id.decision_comment')

    @api.depends('order_line.margin_floor_status', 'order_line.margin_percent',
                 'order_line.margin_floor_approved', 'order_line.margin_floor_approved_percent',
                 'margin_approval_id.state')
    def _compute_margin_approval_state(self):
        """Derive the margin approval status from the flagged lines and the state of the current approval."""
        for order in self:
            flagged = order.order_line.filtered(lambda line: line._margin_floor_needs_approval())
            approval_state = order.sudo().margin_approval_id.state  # ignore record rules: state only
            if not flagged:
                order.margin_approval_state = 'not_required'
            elif approval_state == 'approved' and all(line._margin_floor_is_covered() for line in flagged):
                order.margin_approval_state = 'approved'
            elif approval_state in ('pending', 'rejected'):
                order.margin_approval_state = approval_state
            else:
                order.margin_approval_state = 'required'

    @api.depends('order_line.margin_floor_status')
    def _compute_margin_floor_flagged(self):
        """Count the lines below their minimum margin or without cost, and those without cost only."""
        for order in self:
            statuses = order.order_line.mapped('margin_floor_status')
            order.margin_floor_flagged_count = statuses.count('below') + statuses.count('cost_missing')
            order.margin_floor_cost_missing_count = statuses.count('cost_missing')

    @api.depends('margin_approval_ids')
    def _compute_margin_approval_count(self):
        """Count the margin approvals of each quotation for the smart button."""
        groups = self.env['sale.margin.approval']._read_group(
            [('order_id', 'in', self.ids)], ['order_id'], ['__count'])
        counts = {order.id: count for order, count in groups}
        for order in self:
            order.margin_approval_count = counts.get(order.id, 0)

    # ------------------------------------------------------------------
    # Confirmation block (FR-05)
    # ------------------------------------------------------------------

    def _margin_approval_blocking(self):
        """Return whether the quotation cannot be confirmed or accepted until its margin exception is approved."""
        self.ensure_one()
        return self.state in ('draft', 'sent') and self.margin_approval_state in ('required', 'pending', 'rejected')

    def _confirmation_error_message(self):
        """Block confirmation with a message explaining the missing, pending or rejected margin approval."""
        error = super()._confirmation_error_message()
        if error or not self._margin_approval_blocking():
            return error
        if self.margin_approval_state == 'pending':
            return self.env._(
                'Quotation %s is waiting for a sales manager to approve its margin exception.', self.name)
        if self.margin_approval_state == 'rejected':
            return self.env._(
                'The margin exception of quotation %s was rejected. Improve the margin of the flagged lines or '
                'request approval again.', self.name)
        return self.env._(
            'Margin approval required: quotation %(order)s has %(count)s line(s) below the minimum margin or '
            'without a product cost. Request approval from a sales manager before confirming it.',
            order=self.name, count=self.margin_floor_flagged_count)

    def _has_to_be_signed(self):
        """Hide the portal signature while the quotation is waiting for a margin approval."""
        # The customer cannot accept online a quotation that is still waiting for a margin approval.
        return super()._has_to_be_signed() and not self._margin_approval_blocking()

    def _has_to_be_paid(self):
        """Hide the portal payment while the quotation is waiting for a margin approval."""
        return super()._has_to_be_paid() and not self._margin_approval_blocking()

    def action_cancel(self):
        """Cancel the pending margin approval request of cancelled quotations and close the approvers' activities."""
        res = super().action_cancel()
        for order in self.filtered(lambda o: o.state == 'cancel' and o.margin_approval_id.state == 'pending'):
            order.margin_approval_id.sudo().state = 'cancelled'  # salesmen have read-only access to margin approvals
            order._margin_floor_close_activities()
            order._margin_floor_log(Markup('<p>%s</p>') % self.env._(
                'Margin approval request cancelled: the quotation was cancelled.'))
        return res

    # ------------------------------------------------------------------
    # Request, approve, reject (FR-06, FR-07)
    # ------------------------------------------------------------------

    def action_margin_open_request(self):
        """Open the wizard where the salesperson asks a sales manager to approve the margin exception."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Request Margin Approval'),
            'res_model': 'sale.margin.request.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_order_id': self.id, 'dialog_size': 'extra-large'},
        }

    def action_margin_open_review(self):
        """Open the wizard where a sales manager approves or rejects the margin exception."""
        self.ensure_one()
        self._margin_floor_check_approver()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Review Margin Exception'),
            'res_model': 'sale.margin.review.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_order_id': self.id, 'dialog_size': 'extra-large'},
        }

    def action_view_margin_approvals(self):
        """Open the margin approval history of the quotation."""
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'incipient_sale_margin_floor.action_sale_margin_approval')
        action['domain'] = [('order_id', '=', self.id)]
        action['context'] = {'default_order_id': self.id, 'create': False}
        return action

    def _margin_floor_flagged_lines(self):
        """Return the lines below their minimum margin or without cost."""
        return self.order_line.filtered(lambda line: line._margin_floor_needs_approval())

    def _margin_floor_check_approver(self):
        """Raise an AccessError unless the current user is a sales manager (or superuser)."""
        if not self.env.su and not self.env.user.has_group('sales_team.group_sale_manager'):
            raise AccessError(self.env._('Only sales managers can approve or reject margin exceptions.'))

    def _margin_floor_approvers(self):
        """Return the internal sales managers of the quotation's company, who are notified of a request."""
        self.ensure_one()
        group = self.env.ref('sales_team.group_sale_manager')
        return self.env['res.users'].sudo().search([  # salesmen cannot read user groups; approvers are only notified
            ('all_group_ids', 'in', group.id),
            ('share', '=', False),
            ('company_ids', 'in', self.company_id.id),
        ])

    def _margin_floor_request(self, reason, note=False):
        """Ask the sales managers to approve the margin exception of these quotations."""
        reason.ensure_one()
        for order in self:
            if order.margin_approval_state not in ('required', 'rejected'):
                raise UserError(self.env._('Quotation %s does not need a margin approval request.', order.name))
            if order.state not in ('draft', 'sent'):
                raise UserError(self.env._('Only quotations can be sent for margin approval.'))
            approval = self.env['sale.margin.approval']._margin_floor_create(
                dict(order._margin_floor_approval_values(), reason_id=reason.id, request_note=note or False))
            approval._snapshot_lines(order._margin_floor_flagged_lines())
            order.sudo().margin_approval_id = approval  # write() reserves the approval link to the flow (superuser)
            approvers = order._margin_floor_approvers()
            body = order._margin_floor_lines_summary(
                self.env._('Margin approval requested by %(user)s. Reason: %(reason)s',
                           user=self.env.user.name, reason=reason.name), note)
            order._margin_floor_log(body)
            for approver in approvers - self.env.user:
                order.activity_schedule(
                    'incipient_sale_margin_floor.mail_activity_margin_approval',
                    user_id=approver.id,
                    summary=self.env._('Approve margin exception'),
                    note=body,
                )
        return True

    def _margin_floor_decide(self, approve, comment, reason=None):
        """Approve or reject the margin exception of these quotations as the current sales manager."""
        self._margin_floor_check_approver()
        comment = (comment or '').strip()
        if not comment:
            raise UserError(self.env._('Please add a comment for your decision.'))
        now = fields.Datetime.now()
        for order in self:
            if order.state not in ('draft', 'sent') or order.margin_approval_state not in (
                    'required', 'pending', 'rejected'):
                raise UserError(self.env._('Quotation %s is not waiting for a margin decision.', order.name))
            approval = order.margin_approval_id.sudo()  # the flow writes it whatever the record rules
            if approval.state != 'pending':
                # Manager decides without a prior request from the salesperson.
                if not reason:
                    raise UserError(self.env._('Please select the reason for the margin exception.'))
                approval = self.env['sale.margin.approval']._margin_floor_create(order._margin_floor_approval_values())
                order.sudo().margin_approval_id = approval  # write() reserves the approval link to the flow (superuser)
            flagged = order._margin_floor_flagged_lines()
            values = {
                'state': 'approved' if approve else 'rejected',
                'approver_id': self.env.user.id,
                'decision_date': now,
                'decision_comment': comment,
                'amount_untaxed': order._margin_floor_amount_company(),
            }
            if reason:
                values['reason_id'] = reason.id
            approval.write(values)
            approval._snapshot_lines(flagged)
            if approve:
                for line in flagged:
                    line.sudo().with_context(margin_floor_no_sync=True).write({  # superuser-only fields
                        'margin_floor_approved': True,
                        'margin_floor_approved_percent': line._margin_floor_margin(),
                    })
            title = (self.env._('Margin exception approved by %s', self.env.user.name) if approve
                     else self.env._('Margin exception rejected by %s', self.env.user.name))
            body = Markup('<p><b>%s</b></p><p>%s</p>') % (title, comment)
            if approval.reason_id:
                body += Markup('<p>%s</p>') % self.env._('Reason: %s', approval.reason_id.name)
            order._margin_floor_log(body, partner_ids=(approval.requested_by_id | order.user_id).partner_id.ids)
            order._margin_floor_close_activities(feedback=comment)
        return True

    def _margin_floor_log(self, body, partner_ids=None):
        """Log an approval event on the quotation and on its current margin approval record.
        Mentioned users are notified once, from the quotation."""
        self.ensure_one()
        self.message_post(body=body, subtype_xmlid='mail.mt_note', partner_ids=partner_ids or [])
        if self.margin_approval_id:
            self.margin_approval_id.sudo().message_post(  # posting needs write access; salesmen only read approvals
                body=body, subtype_xmlid='mail.mt_note')

    def _margin_floor_approval_values(self):
        """Return the values of a new margin approval record for this quotation, requested by the current user."""
        self.ensure_one()
        return {
            'order_id': self.id,
            'partner_id': self.partner_id.commercial_partner_id.id,
            'salesperson_id': self.user_id.id,
            'team_id': self.team_id.id,
            'requested_by_id': self.env.user.id,
            'request_date': fields.Datetime.now(),
            'amount_untaxed': self._margin_floor_amount_company(),
        }

    def _margin_floor_amount_company(self):
        """Return the untaxed amount of the quotation converted to company currency."""
        self.ensure_one()
        return self.amount_untaxed / (self.currency_rate or 1.0)

    def _margin_floor_close_activities(self, feedback=False):
        """Close the margin approval activities: mark the decider's done with `feedback`, remove the others."""
        activity_type = self.env.ref('incipient_sale_margin_floor.mail_activity_margin_approval',
                                     raise_if_not_found=False)
        if not activity_type:
            return
        activities = self.env['mail.activity'].sudo().search([  # the approvers' activities are not the user's own
            ('res_model', '=', 'sale.order'), ('res_id', 'in', self.ids),
            ('activity_type_id', '=', activity_type.id),
        ])
        if feedback:
            # The decider's activity is marked done with the comment; the other approvers' ones are withdrawn.
            mine = activities.filtered(lambda a: a.user_id == self.env.user)
            mine.action_feedback(feedback=feedback)
            (activities - mine).unlink()
        else:
            activities.unlink()

    def _margin_floor_lines_summary(self, title, note=False):
        """Build the HTML message listing the flagged lines with their margin and floor, under `title` and `note`."""
        self.ensure_one()
        rows = Markup('').join(
            Markup('<li>%s: %s</li>') % (
                line.product_id.display_name,
                self.env._('cost missing') if line.margin_floor_status == 'cost_missing' else
                self.env._('margin %(margin)s%% (minimum %(floor)s%%)',
                           margin=round(line._margin_floor_margin(), 2), floor=round(line.margin_floor, 2)),
            )
            for line in self._margin_floor_flagged_lines()
        )
        body = Markup('<p><b>%s</b></p>') % title
        if note:
            body += Markup('<p>%s</p>') % note
        return body + Markup('<ul>%s</ul>') % rows

    # ------------------------------------------------------------------
    # Clearing the approval after a change (FR-08)
    # ------------------------------------------------------------------

    def _margin_floor_sync_approval(self):
        """Clear approvals that no longer cover the quotation because a line margin fell after approval, and
        withdraw pending requests of quotations that no longer need one."""
        if self.env.context.get('margin_floor_no_sync'):
            return
        orders = self.filtered(
            lambda o: o.state in ('draft', 'sent')
            and o.sudo().margin_approval_id.state in ('approved', 'pending'))  # ignore record rules: state only
        if not orders:
            return
        orders.flush_recordset(['margin_approval_state'])
        for order in orders.filtered(
                lambda o: o.margin_approval_state == 'not_required'
                and o.sudo().margin_approval_id.state == 'pending'):  # ignore record rules: state only
            order.margin_approval_id.sudo().state = 'cancelled'  # salesmen have read-only access to margin approvals
            order._margin_floor_close_activities()
            order._margin_floor_log(Markup('<p>%s</p>') % self.env._(
                'Margin approval request withdrawn: all lines are now at or above their minimum margin.'))
        orders = orders.filtered(
            lambda o: o.sudo().margin_approval_id.state == 'approved')  # ignore record rules: state only
        for order in orders.filtered(lambda o: o.margin_approval_state == 'required'):
            uncovered = order._margin_floor_flagged_lines().filtered(
                lambda line: not line._margin_floor_is_covered())
            details = Markup('').join(
                Markup('<li>%s</li>') % (
                    self.env._('%(product)s: margin %(margin)s%%, approved at %(approved)s%%',
                               product=line.product_id.display_name, margin=round(line._margin_floor_margin(), 2),
                               approved=round(line.margin_floor_approved_percent, 2))
                    if line.margin_floor_approved else
                    self.env._('%(product)s: new line below the minimum margin (%(margin)s%%)',
                               product=line.product_id.display_name, margin=round(line._margin_floor_margin(), 2))
                )
                for line in uncovered
            )
            approval = order.margin_approval_id
            approval.sudo().write({  # salesmen have read-only access to margin approvals
                'state': 'cleared',
                'cleared_date': fields.Datetime.now(),
                'cleared_note': '\n'.join(
                    f'{line.product_id.display_name}: {line._margin_floor_margin():.2f}%' for line in uncovered),
            })
            order.order_line.filtered('margin_floor_approved').sudo().with_context(  # superuser-only fields
                margin_floor_no_sync=True).write({'margin_floor_approved': False, 'margin_floor_approved_percent': 0.0})
            order._margin_floor_log(
                Markup('<p><b>%s</b></p><ul>%s</ul>') % (
                    self.env._('Margin approval cleared: the margin fell after approval. A new approval is required.'),
                    details),
                partner_ids=(order.user_id | approval.approver_id).partner_id.ids,
            )

    def write(self, vals):
        """Protect the approval link from manual edits and clear approvals after a change that lowers the margin."""
        if 'margin_approval_id' in vals and not self.env.su:
            raise AccessError(self.env._('The margin approval of a quotation can only be set by the approval flow.'))
        res = super().write(vals)
        if {'partner_id', 'pricelist_id', 'currency_id', 'date_order', 'order_line'} & set(vals):
            self._margin_floor_sync_approval()
        return res
