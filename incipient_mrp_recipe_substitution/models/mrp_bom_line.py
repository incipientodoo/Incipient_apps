from odoo import _, fields, models


class MrpBomLine(models.Model):
    _inherit = 'mrp.bom.line'

    alternate_ids = fields.One2many('mrp.bom.line.alternate', 'bom_line_id', string='Approved Alternates')
    alternate_count = fields.Integer(compute='_compute_alternate_count', string='Alternates')

    def _compute_alternate_count(self):
        for line in self:
            line.alternate_count = len(line.alternate_ids)

    def action_open_alternates(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Approved Alternates: %s', self.product_id.display_name),
            'res_model': 'mrp.bom.line',
            'res_id': self.id,
            'view_mode': 'form',
            'views': [(self.env.ref('incipient_mrp_recipe_substitution.mrp_bom_line_alternates_form').id, 'form')],
            'target': 'new',
            'context': {'dialog_size': 'extra-large'},
        }
