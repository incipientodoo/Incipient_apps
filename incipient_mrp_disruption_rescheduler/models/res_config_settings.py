from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    disruption_late_po = fields.Boolean(related='company_id.disruption_late_po', readonly=False)
    disruption_maintenance = fields.Boolean(related='company_id.disruption_maintenance', readonly=False)
    disruption_scrap = fields.Boolean(related='company_id.disruption_scrap', readonly=False)
    disruption_short_receipt = fields.Boolean(related='company_id.disruption_short_receipt', readonly=False)
    disruption_min_delay = fields.Float(related='company_id.disruption_min_delay', readonly=False)
