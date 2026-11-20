from markupsafe import Markup

from odoo import _, fields, models


class SaleReorderDismiss(models.TransientModel):
    _name = 'sale.reorder.dismiss'
    _description = 'Dismiss Reorder'

    prediction_ids = fields.Many2many('sale.reorder.prediction', string='Predictions', required=True)
    reason_id = fields.Many2one('sale.reorder.dismiss.reason', required=True)
    note = fields.Text()

    def action_apply(self):
        """ Dismiss the selected predictions with the reason, close their activities and log it in the chatter. """
        self.ensure_one()
        # Salespeople may only dismiss the predictions they can see (record rules).
        predictions = self.prediction_ids.with_env(self.env)
        predictions.check_access('write')
        feedback = self.reason_id.name + (f': {self.note}' if self.note else '')
        predictions._close_followup_activities(_('Dismissed: %s', feedback))
        predictions.sudo().write({'state': 'dismissed',  # write access checked above; readonly workflow fields
                                  'dismiss_reason_id': self.reason_id.id,
                                  'dismiss_note': self.note})
        body = Markup('%s<br/>%s') % (_('Reorder dismissed: %s', self.reason_id.name), self.note or '')
        for prediction in predictions:
            prediction.message_post(body=body)
        return {'type': 'ir.actions.act_window_close'}
