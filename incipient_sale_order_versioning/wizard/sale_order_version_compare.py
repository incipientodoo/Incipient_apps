from odoo import _, api, fields, models
from odoo.exceptions import UserError


class SaleOrderVersionCompare(models.TransientModel):
    _name = 'sale.order.version.compare'
    _description = "Compare Order Versions"

    order_id = fields.Many2one('sale.order', required=True, readonly=True)
    version_a_id = fields.Many2one('sale.order.version', string="Compare", required=True,
                                   domain="[('order_id', '=', order_id)]")
    version_b_id = fields.Many2one('sale.order.version', string="With", required=True,
                                   domain="[('order_id', '=', order_id)]")
    comparison_html = fields.Html(compute='_compute_comparison_html', sanitize=False)

    @api.constrains('order_id', 'version_a_id', 'version_b_id')
    def _check_same_order(self):
        """Ensure both compared versions belong to the wizard's order."""
        for wizard in self:
            if (wizard.version_a_id | wizard.version_b_id).order_id != wizard.order_id:
                raise UserError(_("Both versions must belong to %s.", wizard.order_id.name))

    @api.depends('version_a_id', 'version_b_id')
    def _compute_comparison_html(self):
        """Render the comparison of the two selected versions."""
        for wizard in self:
            if wizard.version_a_id and wizard.version_b_id:
                wizard.comparison_html = self.env['sale.order.version']._render_comparison(
                    wizard.version_a_id, wizard.version_b_id)
            else:
                wizard.comparison_html = False

    def action_swap(self):
        """Swap the two compared versions and reopen the wizard."""
        self.ensure_one()
        self.write({'version_a_id': self.version_b_id.id, 'version_b_id': self.version_a_id.id})
        return {
            'name': _("Compare Versions"),
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'new',
        }
