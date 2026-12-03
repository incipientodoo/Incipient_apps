from odoo import api, fields, models
from odoo.exceptions import ValidationError


class ResConfigSettings(models.TransientModel):
    """Settings > Power BI: retention periods, page size and the connection addresses."""
    _inherit = 'res.config.settings'

    powerbi_log_retention_days = fields.Integer(
        string='Keep API Calls (days)', default=90,
        config_parameter='incipient_powerbi_connector.log_retention_days',
        help='API audit trail lines older than this are deleted every day. 0 keeps them forever.')
    powerbi_deletion_log_retention_days = fields.Integer(
        string='Keep Deleted Records (days)', default=90,
        config_parameter='incipient_powerbi_connector.deletion_log_retention_days',
        help='Deleted-record entries older than this are deleted every day. 0 keeps them forever. '
             'Keep it longer than the gap between two Power BI refreshes.')
    powerbi_max_page_size = fields.Integer(
        string='Maximum Rows per Page', default=10000,
        config_parameter='incipient_powerbi_connector.max_page_size',
        help='Largest page the API returns in one call. OData pages hold at most 5,000 rows.')
    powerbi_odata_url = fields.Char(string='OData URL', compute='_compute_powerbi_urls')
    powerbi_rest_url = fields.Char(string='REST API URL', compute='_compute_powerbi_urls')

    def _compute_powerbi_urls(self):
        """Addresses to paste in Power BI, built from the web.base.url system parameter."""
        for settings in self:
            base_url = settings.get_base_url().rstrip('/')
            settings.powerbi_odata_url = f'{base_url}/odata'
            settings.powerbi_rest_url = f'{base_url}/powerbi/v1/tables'

    @api.constrains('powerbi_log_retention_days', 'powerbi_deletion_log_retention_days', 'powerbi_max_page_size')
    def _check_powerbi_numbers(self):
        """Retention periods cannot be negative and a page must hold at least one row."""
        for settings in self:
            if settings.powerbi_log_retention_days < 0 or settings.powerbi_deletion_log_retention_days < 0:
                raise ValidationError(self.env._('Retention periods cannot be negative.'))
            if settings.powerbi_max_page_size < 1:
                raise ValidationError(self.env._('The maximum rows per page must be at least 1.'))
