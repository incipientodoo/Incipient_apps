from odoo import fields, models

from .res_company import FOLLOWUP_TYPES


class ResPartner(models.Model):
    _inherit = 'res.partner'

    reorder_excluded = fields.Boolean(
        'Exclude from Reorder Prediction',
        help='No reorder prediction and no follow-up for this customer.')
    reorder_followup_type = fields.Selection(
        FOLLOWUP_TYPES, 'Reorder Follow-up',
        help="Follow-up created before this customer's expected reorders. Leave empty to use the company setting.")
    reorder_prediction_count = fields.Integer('Reorder Predictions', compute='_compute_reorder_prediction_count')

    def _compute_reorder_prediction_count(self):
        """ Count the reorder predictions of the commercial partner for the smart button. """
        counts = dict(self.env['sale.reorder.prediction']._read_group(
            [('partner_id', 'in', self.commercial_partner_id.ids)], ['partner_id'], ['__count']))
        for partner in self:
            partner.reorder_prediction_count = counts.get(partner.commercial_partner_id, 0)

    def write(self, vals):
        """ Update the exclusion of the customer's predictions when its exclusion flag changes. """
        res = super().write(vals)
        if 'reorder_excluded' in vals:
            self.env['sale.reorder.prediction'].sudo().search(  # every salesperson's predictions of the customer
                [('partner_id', 'in', self.commercial_partner_id.ids)])._update_exclusion()
        return res

    def action_view_reorder_predictions(self):
        """ Open the reorder predictions of this customer, hiding the excluded ones by default. """
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'incipient_crm_reorder_prediction.action_sale_reorder_prediction')
        action['domain'] = [('partner_id', '=', self.commercial_partner_id.id)]
        action['context'] = {'search_default_not_excluded': 1}
        return action
