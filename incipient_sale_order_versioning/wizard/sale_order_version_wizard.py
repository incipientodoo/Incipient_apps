from odoo import _, api, fields, models


class SaleOrderVersionWizard(models.TransientModel):
    _name = 'sale.order.version.wizard'
    _description = "New Order Version / Amendment"

    order_id = fields.Many2one('sale.order', required=True, readonly=True)
    mode = fields.Selection([('version', "New Version"), ('amendment', "Amend Order")],
                            required=True, default='version', readonly=True)
    current_version_name = fields.Char(compute='_compute_version_preview')
    next_version_name = fields.Char(compute='_compute_version_preview')
    reason_category_id = fields.Many2one('sale.order.version.reason')
    reason = fields.Text(required=True)

    @api.depends('order_id', 'mode')
    def _compute_version_preview(self):
        """Preview the current reference and the name of the version or amendment about to be created."""
        for wizard in self:
            order = wizard.order_id
            versions = order.sudo().version_ids  # ignore record rules: version numbers are never reused
            number = (max(versions.mapped('version_number'), default=1)) + 1
            wizard.current_version_name = order.name
            if wizard.mode == 'version':
                base = order.version_base_name or order.name
                wizard.next_version_name = '%s%s%s' % (base, order.company_id.sale_version_suffix or '', number)
            else:
                wizard.next_version_name = _("Rev %s (amendment of %s)", number, order.name)

    @api.onchange('reason_category_id')
    def _onchange_reason_category_id(self):
        """Prefill an empty reason with the selected reason category."""
        if self.reason_category_id and not self.reason:
            self.reason = self.reason_category_id.name

    def action_confirm(self):
        """Create the new version or start the amendment with the entered reason."""
        self.ensure_one()
        if self.mode == 'version':
            self.order_id._create_new_version(self.reason, self.reason_category_id)
        else:
            self.order_id._start_amendment(self.reason, self.reason_category_id)
        return {'type': 'ir.actions.act_window_close'}
