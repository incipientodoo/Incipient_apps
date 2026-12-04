from odoo import _, api, fields, models
from odoo.exceptions import UserError


class MrpConsumptionApprovalWizard(models.TransientModel):
    _name = 'mrp.consumption.approval.wizard'
    _description = 'Approve Consumption Above Tolerance'

    production_id = fields.Many2one('mrp.production', string='Manufacturing Order', required=True,
                                    readonly=True)
    line_ids = fields.One2many('mrp.consumption.approval.line', 'wizard_id', string='Components',
                               compute='_compute_line_ids', store=True, readonly=False)
    is_supervisor = fields.Boolean(compute='_compute_is_supervisor')
    default_reason_id = fields.Many2one('mrp.consumption.reason', string='Reason Code for All',
                                        help='Fills the reason code of every component below.')
    note = fields.Text(string='Comment')

    @api.depends('production_id')
    def _compute_line_ids(self):
        for wizard in self:
            pending = wizard.production_id.yield_variance_ids.filtered(lambda v: v.state == 'pending')
            wizard.line_ids = [fields.Command.clear()] + [
                fields.Command.create({'variance_id': variance.id}) for variance in pending]

    def _compute_is_supervisor(self):
        is_supervisor = self.env['mrp.consumption.variance']._is_supervisor()
        for wizard in self:
            wizard.is_supervisor = is_supervisor

    @api.onchange('default_reason_id')
    def _onchange_default_reason_id(self):
        if self.default_reason_id:
            for line in self.line_ids:
                line.reason_id = self.default_reason_id

    def _get_pending_lines(self):
        lines = self.line_ids.filtered(lambda line: line.variance_id.state == 'pending')
        if not lines:
            raise UserError(_('No consumption difference of %s is waiting for approval anymore.',
                              self.production_id.display_name))
        return lines

    def action_approve(self):
        self.ensure_one()
        self.env['mrp.consumption.variance']._check_supervisor()
        lines = self._get_pending_lines()
        reasons, notes = {}, {}
        for line in lines:
            reasons[line.variance_id] = line.reason_id or self.default_reason_id
            notes[line.variance_id] = line.note or self.note
        lines.variance_id._approve(reasons, notes)
        return True

    def action_approve_and_produce(self):
        self.action_approve()
        context = dict(self.env.context.get('yield_mark_done_context') or {})
        return self.production_id.with_context(**context).button_mark_done()

    def action_request_approval(self):
        self.ensure_one()
        self._get_pending_lines()
        self.production_id._yield_request_approval()
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'type': 'info',
                'title': _('Approval requested'),
                'message': _('The Manufacturing Supervisors have been notified. %s can be completed once the '
                             'consumption is approved.', self.production_id.name),
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }


class MrpConsumptionApprovalLine(models.TransientModel):
    _name = 'mrp.consumption.approval.line'
    _description = 'Consumption Approval Line'

    wizard_id = fields.Many2one('mrp.consumption.approval.wizard', required=True, ondelete='cascade')
    variance_id = fields.Many2one('mrp.consumption.variance', required=True, readonly=True)
    product_id = fields.Many2one(related='variance_id.product_id')
    product_uom_id = fields.Many2one(related='variance_id.product_uom_id')
    planned_qty = fields.Float(related='variance_id.planned_qty')
    actual_qty = fields.Float(related='variance_id.actual_qty')
    difference_qty = fields.Float(related='variance_id.difference_qty')
    difference_percent = fields.Float(related='variance_id.difference_percent')
    tolerance_percent = fields.Float(related='variance_id.tolerance_percent')
    difference_cost = fields.Monetary(related='variance_id.difference_cost')
    currency_id = fields.Many2one(related='variance_id.currency_id')
    reason_id = fields.Many2one('mrp.consumption.reason', string='Reason Code')
    note = fields.Char(string='Comment')
