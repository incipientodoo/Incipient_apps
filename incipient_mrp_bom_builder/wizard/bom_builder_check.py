from odoo import _, fields, models


class BomBuilderCheck(models.TransientModel):
    """Coverage check: which option combinations would not get a complete BoM."""
    _name = 'bom.builder.check'
    _description = 'BoM Builder Coverage Check'

    product_tmpl_ids = fields.Many2many('product.template', string='Products', required=True)
    line_ids = fields.One2many('bom.builder.check.line', 'check_id', string='Gaps', readonly=True)
    combination_count = fields.Integer(readonly=True)
    gap_count = fields.Integer(readonly=True)
    result = fields.Char(readonly=True)

    def action_run(self):
        self.ensure_one()
        batch_model = self.env['bom.builder.batch']
        lines, combos = [], 0
        for template in self.product_tmpl_ids:
            combos += len(batch_model._combinations(template))
            for slot, values in batch_model._coverage_gaps(template):
                lines.append((0, 0, {
                    'product_tmpl_id': template.id,
                    'slot_id': slot.id,
                    'combination': ', '.join(values.mapped('display_name')) or _('(no options)'),
                }))
        self.line_ids = [(5, 0, 0)] + lines
        self.combination_count = combos
        self.gap_count = len(lines)
        self.result = (_('Complete: every combination has every required slot.') if not lines
                       else _('%(n)s gaps found.', n=len(lines)))
        return {'type': 'ir.actions.act_window', 'res_model': self._name,
                'res_id': self.id, 'view_mode': 'form', 'target': 'new'}

    def action_create_batch(self):
        self.ensure_one()
        batch = self.env['bom.builder.batch'].create({
            'name': _('Batch %s', fields.Datetime.now()),
            'product_tmpl_ids': [(6, 0, self.product_tmpl_ids.ids)],
        })
        return {'type': 'ir.actions.act_window', 'res_model': 'bom.builder.batch',
                'res_id': batch.id, 'view_mode': 'form'}


class BomBuilderCheckLine(models.TransientModel):
    _name = 'bom.builder.check.line'
    _description = 'BoM Builder Coverage Gap'

    check_id = fields.Many2one('bom.builder.check', required=True, ondelete='cascade')
    product_tmpl_id = fields.Many2one('product.template', string='Product', readonly=True)
    slot_id = fields.Many2one('bom.builder.slot', string='Missing slot', readonly=True)
    combination = fields.Char(readonly=True)
