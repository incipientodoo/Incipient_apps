from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    disruption_late_po = fields.Boolean(string='Late Purchase Orders', default=True)
    disruption_maintenance = fields.Boolean(string='Maintenance', default=True)
    disruption_scrap = fields.Boolean(string='Scrap', default=True)
    disruption_short_receipt = fields.Boolean(string='Short Receipts', default=True)
    disruption_min_delay = fields.Float(
        string='Minimum Delay to React', default=4.0,
        help='Manufacturing orders delayed by less than this number of hours are not proposed.')

    def _disruption_type_enabled(self, event_type):
        """Whether the company reacts to this disruption event type (Manufacturing settings)."""
        self.ensure_one()
        return {
            'late_po': self.disruption_late_po,
            'maintenance': self.disruption_maintenance,
            'scrap': self.disruption_scrap,
            'short_receipt': self.disruption_short_receipt,
        }.get(event_type, False)
