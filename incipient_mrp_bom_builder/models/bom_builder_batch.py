import itertools
import logging

from odoo import _, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

XMLID_MODULE = '__bom_builder__'
MAX_COMBINATIONS = 20000


class BomBuilderBatch(models.Model):
    """One generation run: what it created or updated, and a log."""
    _name = 'bom.builder.batch'
    _description = 'BoM Builder Load Batch'
    _inherit = ['mail.thread']
    _order = 'id desc'

    name = fields.Char(required=True, default=lambda self: _('New'), copy=False)
    state = fields.Selection(
        [('draft', 'Draft'), ('done', 'Generated'), ('undone', 'Undone')],
        default='draft', tracking=True)
    product_tmpl_ids = fields.Many2many('product.template', string='Products')
    created_count = fields.Integer(readonly=True)
    updated_count = fields.Integer(readonly=True)
    skipped_count = fields.Integer(readonly=True)
    bom_ids = fields.Many2many('mrp.bom', string='BoMs created', readonly=True)
    log = fields.Text(readonly=True)

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _combinations(template):
        """Every option combination of a template, as sets of
        product.attribute.value ids (only attributes that have values)."""
        lines = template.attribute_line_ids.filtered('value_ids')
        if not lines:
            return [set()]
        groups = [line.value_ids.ids for line in lines]
        total = 1
        for g in groups:
            total *= len(g)
        if total > MAX_COMBINATIONS:
            raise UserError(_('%(product)s has %(n)s combinations, more than %(max)s.',
                              product=template.display_name, n=total, max=MAX_COMBINATIONS))
        return [set(c) for c in itertools.product(*groups)]

    def _coverage_gaps(self, template):
        """List of (slot, combination value records) with no matching rule."""
        rules = self.env['bom.builder.rule'].search([('product_tmpl_id', '=', template.id)])
        slots = self.env['bom.builder.slot'].search([('required', '=', True)])
        gaps = []
        for combo in self._combinations(template):
            for slot in slots:
                if not any(r._matches(combo) for r in rules if r.slot_id == slot):
                    gaps.append((slot, self.env['product.attribute.value'].browse(sorted(combo))))
        return gaps

    def _ptav(self, template, values):
        """product.attribute.value -> product.template.attribute.value of the template."""
        return self.env['product.template.attribute.value'].search([
            ('product_tmpl_id', '=', template.id),
            ('product_attribute_value_id', 'in', values.ids),
        ])

    def _ref(self, record_name):
        return self.env['ir.model.data'].search(
            [('module', '=', XMLID_MODULE), ('name', '=', record_name)], limit=1)

    def _upsert(self, model, record_name, vals):
        """Create or update the record behind a stable reference.
        Returns (record, 'created' | 'updated' | 'skipped')."""
        imd = self._ref(record_name)
        record = imd and self.env[model].browse(imd.res_id).exists()
        if record:
            changed = {}
            for key, value in vals.items():
                field = record._fields[key]
                if field.type == 'many2many':
                    if set(value[0][2]) != set(record[key].ids):
                        changed[key] = value
                elif field.type == 'many2one':
                    if record[key].id != value:
                        changed[key] = value
                elif record[key] != value:
                    changed[key] = value
            if not changed:
                return record, 'skipped'
            record.write(changed)
            return record, 'updated'
        record = self.env[model].create(vals)
        if imd:
            imd.res_id = record.id
        else:
            self.env['ir.model.data'].create({
                'module': XMLID_MODULE, 'name': record_name,
                'model': model, 'res_id': record.id, 'noupdate': True})
        return record, 'created'

    # ------------------------------------------------------------------ actions
    def action_generate(self):
        """Generate or update one BoM per (product, BoM type) from the rules."""
        for batch in self:
            if batch.state != 'draft':
                raise UserError(_('Only a draft batch can be generated.'))
            log, counts = [], {'created': 0, 'updated': 0, 'skipped': 0}
            new_boms = self.env['mrp.bom']
            for template in batch.product_tmpl_ids:
                rules = self.env['bom.builder.rule'].search([('product_tmpl_id', '=', template.id)])
                for bom_type in set(rules.mapped('bom_type')):
                    bom_key = 'bom_%s_%s' % (template.id, bom_type)
                    bom, status = self._upsert('mrp.bom', bom_key, {
                        'product_tmpl_id': template.id,
                        'type': bom_type,
                        'product_qty': 1.0,
                    })
                    counts[status] += 1
                    if status == 'created':
                        new_boms |= bom
                    for rule in rules.filtered(lambda r: r.bom_type == bom_type):
                        ptav = self._ptav(template, rule.attribute_value_ids)
                        _line, line_status = self._upsert(
                            'mrp.bom.line', 'line_%s_%s' % (bom.id, rule.id), {
                                'bom_id': bom.id,
                                'product_id': rule.component_id.id,
                                'product_qty': rule.product_qty,
                                'product_uom_id': rule.product_uom_id.id,
                                'bom_product_template_attribute_value_ids': [(6, 0, ptav.ids)],
                            })
                        counts[line_status] += 1
                gaps = self._coverage_gaps(template)
                log.append(_('%(product)s: %(n)s coverage gaps', product=template.display_name,
                             n=len(gaps)))
            batch.write({
                'state': 'done',
                'created_count': counts['created'],
                'updated_count': counts['updated'],
                'skipped_count': counts['skipped'],
                'bom_ids': [(4, b.id) for b in new_boms],
                'log': '\n'.join(log),
            })
        return True

    def action_undo(self):
        """Archive the BoMs this batch created. Earlier records stay unchanged."""
        for batch in self:
            if batch.state != 'done':
                raise UserError(_('Only a generated batch can be undone.'))
            batch.bom_ids.write({'active': False})
            batch.state = 'undone'
        return True
