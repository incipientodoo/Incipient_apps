from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

SUPERVISOR_GROUP = 'incipient_mrp_yield_overage.group_mrp_consumption_supervisor'
APPROVAL_ACTIVITY = 'incipient_mrp_yield_overage.mail_activity_consumption_approval'


class MrpConsumptionVariance(models.Model):
    _name = 'mrp.consumption.variance'
    _description = 'Consumption Difference Log'
    _order = 'date desc, id desc'
    _rec_name = 'product_id'

    production_id = fields.Many2one('mrp.production', string='Manufacturing Order', required=True,
                                    ondelete='cascade', index=True, readonly=True)
    company_id = fields.Many2one(related='production_id.company_id', store=True, index=True)
    bom_id = fields.Many2one('mrp.bom', string='Bill of Materials', readonly=True, index='btree_not_null')
    finished_product_id = fields.Many2one(related='production_id.product_id', string='Finished Product',
                                          store=True)
    product_id = fields.Many2one('product.product', string='Component', required=True, readonly=True,
                                 index=True)
    product_uom_id = fields.Many2one('uom.uom', string='Unit', required=True, readonly=True)
    planned_qty = fields.Float(string='Planned', digits='Product Unit', readonly=True,
                               help='Planned consumption for the quantity produced, overage included.')
    actual_qty = fields.Float(string='Actual', digits='Product Unit', readonly=True)
    difference_qty = fields.Float(string='Difference', digits='Product Unit', readonly=True,
                                  help='Actual minus planned consumption.')
    difference_percent = fields.Float(string='Difference (%)', digits=(16, 2), readonly=True,
                                      help='Difference in percent of the planned consumption. A component '
                                           'consumed without any planned quantity counts as 100%.')
    tolerance_percent = fields.Float(string='Tolerance (%)', digits=(16, 2), readonly=True)
    currency_id = fields.Many2one(related='company_id.currency_id', string='Currency')
    unit_cost = fields.Monetary(string='Unit Cost', readonly=True, currency_field='currency_id')
    difference_cost = fields.Monetary(string='Cost Impact', readonly=True, currency_field='currency_id',
                                      help='Difference x component cost at the time of the check.')
    state = fields.Selection([
        ('under', 'Under-consumption'),
        ('within', 'Within Tolerance'),
        ('pending', 'Waiting Approval'),
        ('approved', 'Approved'),
    ], string='Status', required=True, readonly=True, index=True,
        help='Under-consumption and over-consumption within the tolerance are only logged. Over-consumption above '
             'the tolerance waits for a Manufacturing Supervisor.')
    reason_id = fields.Many2one('mrp.consumption.reason', string='Reason Code', readonly=True)
    note = fields.Text(string='Comment', readonly=True)
    date = fields.Datetime(string='Recorded On', required=True, readonly=True, default=fields.Datetime.now,
                           help='When the difference was last recorded at the completion of the order.')
    user_id = fields.Many2one('res.users', string='Recorded By', readonly=True,
                              default=lambda self: self.env.user)
    approver_id = fields.Many2one('res.users', string='Approved By', readonly=True)
    approval_date = fields.Datetime(string='Approved On', readonly=True)

    @api.model
    def _is_supervisor(self):
        return self.env.user.has_group(SUPERVISOR_GROUP)

    def _check_supervisor(self):
        """AC-04: only Manufacturing Supervisors (or administrators) approve consumption differences."""
        if not self._is_supervisor():
            raise AccessError(_(
                'Only a Manufacturing Supervisor can approve consumption above the tolerance. '
                'Use "Request Approval" to notify the supervisors.'))

    def _approve(self, reason_by_variance, note_by_variance=None):
        """Approve waiting differences. reason_by_variance: {variance: mrp.consumption.reason}."""
        self._check_supervisor()
        note_by_variance = note_by_variance or {}
        not_pending = self.filtered(lambda v: v.state != 'pending')
        if not_pending:
            raise UserError(_('Only differences waiting for approval can be approved (%s).',
                              ', '.join(not_pending.mapped('product_id.display_name'))))
        now = fields.Datetime.now()
        for variance in self:
            reason = reason_by_variance.get(variance)
            if not reason:
                raise UserError(_('A reason code is required to approve the over-consumption of %s.',
                                  variance.product_id.display_name))
            variance.sudo().write({  # supervisor lacks log write access
                'state': 'approved',
                'reason_id': reason.id,
                'note': note_by_variance.get(variance) or False,
                'approver_id': self.env.user.id,
                'approval_date': now,
            })
        for production in self.production_id:
            variances = self.filtered(lambda v: v.production_id == production)
            rows = Markup().join(
                Markup('<li>%s</li>') % self.env._(
                    '%(component)s: planned %(planned)s, actual %(actual)s %(uom)s (%(pct)s%% over, tolerance '
                    '%(tol)s%%) - %(reason)s',
                    component=v.product_id.display_name, planned=v.planned_qty, actual=v.actual_qty,
                    uom=v.product_uom_id.name, pct=round(v.difference_percent, 2), tol=v.tolerance_percent,
                    reason=v.reason_id.display_name)
                for v in variances)
            production.message_post(body=Markup('<b>%s</b><ul>%s</ul>') % (
                _('Consumption above tolerance approved'), rows))
            if production.yield_approval_state != 'pending':
                production.sudo().activity_feedback(  # supervisor lacks production write
                    [APPROVAL_ACTIVITY], feedback=_('Approved by %s', self.env.user.name))
        return True
