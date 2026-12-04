from odoo import Command, fields, models
from odoo.exceptions import UserError


class StockLandedCost(models.Model):
    _inherit = 'stock.landed.cost'

    customs_entry_id = fields.Many2one(
        'incipient.customs.entry', string='Customs Entry', readonly=True, copy=False, index='btree_not_null')

    def compute_landed_cost(self):
        """Landed costs created by a customs entry keep the exact per-line allocation of the entry
        (each move gets its own duties and allocated fees) instead of the standard split methods."""
        customs_costs = self.filtered('customs_entry_id')
        result = super(StockLandedCost, self - customs_costs).compute_landed_cost() if self - customs_costs else True
        for cost in customs_costs:
            cost.valuation_adjustment_lines.unlink()
            values = cost.customs_entry_id._prepare_adjustment_lines(cost)
            cost.write({'valuation_adjustment_lines': [Command.create(vals) for vals in values]})
        return result

    def button_cancel(self):
        if not self.env.context.get('customs_entry_cancel'):
            linked = self.filtered(lambda c: c.customs_entry_id.state == 'confirmed')
            if linked:
                raise UserError(self.env._(
                    "Landed cost %(cost)s belongs to customs entry %(entry)s. Cancel the customs entry instead.",
                    cost=', '.join(linked.mapped('name')), entry=', '.join(linked.customs_entry_id.mapped('name'))))
        return super().button_cancel()

    def action_view_customs_entry(self):
        self.ensure_one()
        return self.customs_entry_id._get_formview_action()


class CustomsEntry(models.Model):
    _inherit = 'incipient.customs.entry'

    def _get_customs_entries_action(self, context=None):
        action = self.env['ir.actions.act_window']._for_xml_id(
            'incipient_purchase_customs_entry.action_customs_entry')
        action['domain'] = [('id', 'in', self.ids)]
        action['context'] = dict(context or {})
        if len(self) == 1:
            action.update(view_mode='form', views=[(False, 'form')], res_id=self.id)
        return action
