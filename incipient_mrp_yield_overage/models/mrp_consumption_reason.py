from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class MrpConsumptionReason(models.Model):
    _name = 'mrp.consumption.reason'
    _description = 'Consumption Variance Reason Code'
    _order = 'sequence, code, id'
    _rec_names_search = ['code', 'name']

    sequence = fields.Integer(default=10)
    code = fields.Char(required=True, help='Short code used in reports, e.g. SPILL.')
    name = fields.Char(string='Reason', required=True, translate=True)
    description = fields.Text(translate=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one('res.company', string='Company', index=True,
                                 help='Leave empty to share the reason code with all companies.')
    variance_count = fields.Integer(compute='_compute_variance_count', string='Approved Differences')

    @api.constrains('code', 'company_id')
    def _check_code_unique(self):
        for reason in self:
            duplicate = self.with_context(active_test=False).search_count([
                ('id', '!=', reason.id), ('code', '=', reason.code), ('company_id', '=', reason.company_id.id)])
            if duplicate:
                raise ValidationError(_('The reason code %s already exists.', reason.code))

    def _compute_variance_count(self):
        counts = dict(self.env['mrp.consumption.variance']._read_group(
            [('reason_id', 'in', self.ids)], ['reason_id'], ['__count']))
        for reason in self:
            reason.variance_count = counts.get(reason, 0)

    def _compute_display_name(self):
        for reason in self:
            reason.display_name = '[%s] %s' % (reason.code, reason.name) if reason.code else reason.name

    def action_view_variances(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'incipient_mrp_yield_overage.action_mrp_consumption_variance')
        action.update({'domain': [('reason_id', '=', self.id)], 'context': {'create': False}})
        return action
