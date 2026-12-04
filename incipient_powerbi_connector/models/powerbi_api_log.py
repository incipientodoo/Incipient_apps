from datetime import timedelta

from odoo import api, fields, models


class PowerbiApiLog(models.Model):
    """One line per API call (menu Power BI > API Audit Trail).

    Written by the controllers in their own transaction, so failed calls are kept too.
    """
    _name = 'incipient.powerbi.api.log'
    _description = 'Power BI API Call Log'
    _order = 'called_at desc, id desc'
    _rec_name = 'endpoint'

    called_at = fields.Datetime(required=True, default=fields.Datetime.now, index=True, readonly=True)
    endpoint = fields.Char(required=True, readonly=True)
    table_name = fields.Char(readonly=True, index=True)
    token_id = fields.Many2one(
        'incipient.powerbi.token', string='API Token', ondelete='set null', index=True, readonly=True)
    user_id = fields.Many2one('res.users', string='User', ondelete='set null', readonly=True)
    status = fields.Selection([('success', 'Success'), ('failure', 'Failure')], required=True, readonly=True)
    http_status = fields.Integer(string='HTTP Status', readonly=True, aggregator=None)
    record_count = fields.Integer(string='Records Returned', readonly=True)
    duration_ms = fields.Integer(string='Duration (ms)', readonly=True, aggregator='avg')
    ip_address = fields.Char(string='IP Address', readonly=True)
    error_message = fields.Text(readonly=True)

    @api.model
    def _gc_old_logs(self):
        """Cron: delete API logs and deletion log entries older than their retention periods."""
        # sudo: ir.config_parameter is system-only; the retention setting is not sensitive.
        days = int(self.env['ir.config_parameter'].sudo().get_param(  # sudo: system param
            'incipient_powerbi_connector.log_retention_days', 90))
        if days > 0:
            self.search([('called_at', '<', fields.Datetime.now() - timedelta(days=days))]).unlink()
        self.env['incipient.powerbi.deletion.log']._gc_old_entries()
