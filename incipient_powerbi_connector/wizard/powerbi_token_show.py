from odoo import fields, models


class PowerbiTokenShow(models.TransientModel):
    """Pop-up that shows a newly generated token once, so the administrator can copy it."""
    _name = 'incipient.powerbi.token.show'
    _description = 'Show Power BI API Token Once'

    token_id = fields.Many2one(
        'incipient.powerbi.token', string='Token Record', required=True, readonly=True, ondelete='cascade')
    token = fields.Char(string='API Token', readonly=True)
    odata_url = fields.Char(string='OData URL', compute='_compute_odata_url')

    def _compute_odata_url(self):
        """Address to paste in Power BI's OData connector, with the token as the Basic password."""
        for wizard in self:
            wizard.odata_url = wizard.get_base_url().rstrip('/') + '/odata'

    def action_close(self):
        """Button I have copied it: close the pop-up."""
        # Wipe the plain token as soon as the dialog is dismissed.
        self.token = False
        return {'type': 'ir.actions.act_window_close'}
