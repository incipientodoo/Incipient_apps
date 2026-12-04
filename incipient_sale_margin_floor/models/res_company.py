from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    margin_floor_enabled = fields.Boolean(
        string='Margin Floor Approval', default=True,
        help='Quotations with a line below its minimum margin need a sales manager approval before confirmation.')

    def write(self, vals):
        """Re-check the company's open quotation lines when the margin floor approval is switched on or off."""
        changed = self.filtered(lambda c: 'margin_floor_enabled' in vals
                                and c.margin_floor_enabled != bool(vals['margin_floor_enabled']))
        res = super().write(vals)
        if changed:
            self.env['sale.order.line']._margin_floor_refresh_open_lines([('company_id', 'in', changed.ids)])
        return res
