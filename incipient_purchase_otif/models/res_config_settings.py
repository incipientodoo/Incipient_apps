from odoo import _, fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    otif_on_time_tolerance = fields.Integer(related='company_id.otif_on_time_tolerance', readonly=False)
    otif_qty_tolerance = fields.Float(related='company_id.otif_qty_tolerance', readonly=False)
    otif_early_limit = fields.Integer(related='company_id.otif_early_limit', readonly=False)
    otif_expedite_horizon = fields.Integer(related='company_id.otif_expedite_horizon', readonly=False)
    otif_score_window = fields.Integer(related='company_id.otif_score_window', readonly=False)

    def action_otif_rescore(self):
        """Rescore the company's purchase lines with the current tolerances and report how many."""
        self.ensure_one()
        lines = self.env['purchase.order.line'].search([
            ('company_id', '=', self.company_id.id), ('otif_state', '!=', 'na')])
        lines._otif_rescore()
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {
                'type': 'success', 'sticky': False,
                'message': _('%(count)s purchase order lines rescored with the current tolerances.',
                             count=len(lines)),
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }
