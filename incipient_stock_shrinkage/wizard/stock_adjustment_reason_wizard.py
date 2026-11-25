from odoo import api, fields, models
from odoo.exceptions import UserError


class StockAdjustmentReasonWizard(models.TransientModel):
    _name = 'stock.adjustment.reason.wizard'
    _description = 'Inventory Adjustment Reasons'

    line_ids = fields.One2many('stock.adjustment.reason.wizard.line', 'wizard_id', string='Differences')
    quant_ids = fields.Many2many('stock.quant', string='Quants to Apply')
    reason_id = fields.Many2one(
        'stock.adjustment.reason', string='Reason for All Lines',
        help='Set this reason on every line at once; you can still change single lines.')
    counting_date = fields.Datetime(string='Accounting Date')
    inventory_name = fields.Char(string='Inventory Reference')
    company_id = fields.Many2one('res.company', default=lambda self: self.env.company)

    @api.model
    def _open_for_quants(self, quants, date=None):
        ctx = self.env.context
        wizard = self.create({
            'quant_ids': [fields.Command.set(quants.ids)],
            'counting_date': date or ctx.get('counting_date') or False,
            'inventory_name': ctx.get('inventory_name') or False,
            'line_ids': [fields.Command.create({
                'quant_id': quant.id,
                'reason_id': quant.adjustment_reason_id.id,
                'note': quant.adjustment_note,
            }) for quant in quants if quant._adjustment_has_difference()],
        })
        return {
            'name': self.env._('Adjustment Reasons'),
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': wizard.id,
            'view_mode': 'form',
            'views': [(self.env.ref('incipient_stock_shrinkage.stock_adjustment_reason_wizard_form').id, 'form')],
            'target': 'new',
            'context': dict({key: value for key, value in ctx.items() if not key.startswith('default_')},
                            dialog_size='extra-large'),
        }

    @api.onchange('reason_id')
    def _onchange_reason_id(self):
        if self.reason_id:
            for line in self.line_ids:
                if self.reason_id._allows_quantity(line.difference):
                    line.reason_id = self.reason_id

    def action_apply(self):
        self.ensure_one()
        missing = self.line_ids.filtered(lambda line: not line.reason_id)
        if missing:
            raise UserError(self.env._('Select a reason for every line:\n%s', '\n'.join(
                '- %s' % line.product_id.display_name for line in missing)))
        missing_note = self.line_ids.filtered(lambda line: line.reason_id.note_required and not line.note)
        if missing_note:
            raise UserError(self.env._('Add a note to the lines whose reason requires one:\n%s', '\n'.join(
                '- %s (%s)' % (line.product_id.display_name, line.reason_id.name) for line in missing_note)))
        for line in self.line_ids:
            line.quant_id.with_context(inventory_mode=True).write({
                'adjustment_reason_id': line.reason_id.id,
                'adjustment_note': line.note or False,
            })
        ctx = {}
        if self.inventory_name:
            ctx['inventory_name'] = self.inventory_name
        if self.counting_date:
            ctx['counting_date'] = self.counting_date
        quants = self.quant_ids.exists()
        return quants.with_context(**ctx).action_apply_inventory(self.counting_date or None)


class StockAdjustmentReasonWizardLine(models.TransientModel):
    _name = 'stock.adjustment.reason.wizard.line'
    _description = 'Inventory Adjustment Reason Line'

    wizard_id = fields.Many2one('stock.adjustment.reason.wizard', required=True, ondelete='cascade')
    quant_id = fields.Many2one('stock.quant', required=True, ondelete='cascade')
    company_id = fields.Many2one(related='quant_id.company_id')
    currency_id = fields.Many2one(related='quant_id.currency_id')
    product_id = fields.Many2one(related='quant_id.product_id')
    location_id = fields.Many2one(related='quant_id.location_id')
    lot_id = fields.Many2one(related='quant_id.lot_id')
    uom_id = fields.Many2one(related='quant_id.product_uom_id')
    quantity = fields.Float(related='quant_id.quantity', string='On Hand')
    inventory_quantity = fields.Float(related='quant_id.inventory_quantity', string='Counted')
    difference = fields.Float(related='quant_id.inventory_diff_quantity', string='Difference')
    value = fields.Monetary(related='quant_id.adjustment_value', string='Value')
    needs_approval = fields.Boolean(related='quant_id.adjustment_needs_approval')
    direction = fields.Selection(
        [('loss', 'loss'), ('gain', 'gain')], compute='_compute_direction')
    reason_id = fields.Many2one(
        'stock.adjustment.reason',
        domain="[('direction', 'in', ('both', direction)), '|', ('company_id', '=', False), "
               "('company_id', '=', company_id)]")
    note = fields.Char()

    @api.depends('difference')
    def _compute_direction(self):
        for line in self:
            line.direction = 'gain' if line.difference > 0 else 'loss'
