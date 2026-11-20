from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import format_amount


class PurchaseOrder(models.Model):
    _inherit = 'purchase.order'

    ppv_approval_state = fields.Selection([
        ('not_required', 'Not Required'),
        ('pending', 'Waiting Approval'),
        ('approved', 'Approved'),
    ], string='Price Variance Approval', default='not_required', required=True, copy=False, readonly=True,
        tracking=True)
    ppv_approved_by_id = fields.Many2one('res.users', string='Variance Approved By', copy=False, readonly=True)
    ppv_approval_date = fields.Datetime(string='Variance Approved On', copy=False, readonly=True)
    ppv_approval_reason = fields.Text(string='Approval Reason', copy=False, readonly=True)
    ppv_variance_total = fields.Monetary(
        string='Net Price Variance', currency_field='company_currency_id', compute='_compute_ppv_totals',
        store=True, help='Sum of the line variances against target, in company currency. '
                         'Positive means the order costs more than target.')
    ppv_unfavourable_total = fields.Monetary(
        string='Unfavourable Variance', currency_field='company_currency_id', compute='_compute_ppv_totals',
        store=True)
    ppv_favourable_total = fields.Monetary(
        string='Favourable Variance', currency_field='company_currency_id', compute='_compute_ppv_totals',
        store=True, help='Savings against target, shown as a positive amount.')
    ppv_above_threshold_count = fields.Integer(compute='_compute_ppv_counts', string='Lines Above Threshold')
    ppv_no_target_count = fields.Integer(compute='_compute_ppv_counts', string='Lines Without Target')

    @api.depends('order_line.ppv_variance_total', 'order_line.ppv_status')
    def _compute_ppv_totals(self):
        """Sum the line variances into unfavourable, favourable (savings) and net totals in company currency."""
        for order in self:
            lines = order.order_line
            unfavourable = sum(
                lines.filtered(lambda line: line.ppv_status == 'unfavourable').mapped('ppv_variance_total'))
            favourable = -sum(
                lines.filtered(lambda line: line.ppv_status == 'favourable').mapped('ppv_variance_total'))
            order.ppv_unfavourable_total = unfavourable
            order.ppv_favourable_total = favourable
            order.ppv_variance_total = unfavourable - favourable

    @api.depends('order_line.ppv_above_threshold', 'order_line.ppv_status')
    def _compute_ppv_counts(self):
        """Count the lines above the approval threshold and the lines without a usable target."""
        for order in self:
            order.ppv_above_threshold_count = len(order.order_line.filtered('ppv_above_threshold'))
            order.ppv_no_target_count = len(order.order_line.filtered(
                lambda line: line.ppv_status in ('no_target', 'uom_mismatch')))

    def _ppv_needs_approval(self):
        """Return True when a line exceeds the variance threshold and the variance is not approved yet."""
        self.ensure_one()
        return self.ppv_approval_state != 'approved' and bool(self.order_line.filtered('ppv_above_threshold'))

    def _approval_allowed(self):
        """Block the standard approval while a price variance approval is still required."""
        return super()._approval_allowed() and not self._ppv_needs_approval()

    def button_confirm(self):
        """Refresh the variance before confirming and request manager approval for orders above the threshold."""
        self.filtered(lambda o: o.state in ('draft', 'sent')).order_line._ppv_recompute()
        res = super().button_confirm()
        for order in self.filtered(lambda o: o.state == 'to approve' and o._ppv_needs_approval()):
            if order.ppv_approval_state == 'pending':
                continue
            order.ppv_approval_state = 'pending'
            order._ppv_post_approval_request()
        return res

    def button_approve(self, force=False):
        """Refuse the standard approval for orders whose price variance must be approved with a reason."""
        blocked = self.filtered(lambda o: o.state == 'to approve' and o._ppv_needs_approval())
        if blocked:
            raise UserError(self.env._(
                'Order %(orders)s has lines above the target price threshold. Use "Approve Price Variance" '
                'and give a reason.', orders=', '.join(blocked.mapped('display_name'))))
        return super().button_approve(force=force)

    def button_draft(self):
        """Reset the price variance approval when the order goes back to draft."""
        res = super().button_draft()
        self.write({
            'ppv_approval_state': 'not_required',
            'ppv_approved_by_id': False,
            'ppv_approval_date': False,
            'ppv_approval_reason': False,
        })
        return res

    def action_ppv_refresh(self):
        """Recompute the price variance of open orders with the current target prices."""
        self.filtered(lambda o: o.state in ('draft', 'sent', 'to approve')).order_line._ppv_recompute()
        return True

    def action_ppv_open_approval(self):
        """Open the approval wizard where a purchasing manager gives the reason for the price variance."""
        self.ensure_one()
        self._ppv_check_approver()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Approve Price Variance'),
            'res_model': 'purchase.ppv.approval.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_order_id': self.id},
        }

    def _ppv_check_approver(self):
        """Raise an AccessError unless the current user is a purchasing manager (or superuser)."""
        if not self.env.su and not self.env.user.has_group('purchase.group_purchase_manager'):
            raise AccessError(self.env._('Only purchasing managers can approve price variances.'))

    def _ppv_approve(self, reason, approver_id=None):
        """Approve the price variance of orders waiting for it and confirm them."""
        self._ppv_check_approver()
        reason = (reason or '').strip()
        if not reason:
            raise UserError(self.env._('Please give a reason for approving the price variance.'))
        approver = self.env['res.users'].browse(approver_id) if approver_id else self.env.user
        for order in self:
            if order.state != 'to approve' or not order._ppv_needs_approval():
                raise UserError(self.env._(
                    'Order %s is not waiting for a price variance approval.', order.display_name))
            order.write({
                'ppv_approval_state': 'approved',
                'ppv_approved_by_id': approver.id,
                'ppv_approval_date': fields.Datetime.now(),
                'ppv_approval_reason': reason,
            })
            order.message_post(body=Markup('<p><b>%s</b></p><p>%s</p>') % (
                self.env._('Price variance approved by %s', approver.name), reason))
        # The approver is a purchasing manager, so any amount-based double validation is covered too.
        self.button_approve()
        return True

    def _ppv_post_approval_request(self):
        """Post a chatter note listing the lines above the target price threshold that need approval."""
        self.ensure_one()
        rows = Markup('').join(
            Markup('<li>%s: %s (%s%%, threshold %s%%)</li>') % (
                line.product_id.display_name,
                format_amount(self.env, line.ppv_variance_total, line.company_currency_id),
                round(line.ppv_variance_percent, 2),
                round(line._ppv_threshold(), 2),
            )
            for line in self.order_line.filtered('ppv_above_threshold')
        )
        self.message_post(
            body=Markup('<p>%s</p><ul>%s</ul>') % (
                self.env._('Purchasing manager approval required: lines above the target price threshold.'), rows),
            subtype_xmlid='mail.mt_note',
        )
