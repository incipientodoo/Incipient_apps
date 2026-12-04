from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class MrpProduction(models.Model):
    _inherit = 'mrp.production'

    substitution_ids = fields.One2many('mrp.substitution', 'production_id', string='Substitutions')
    substitution_count = fields.Integer(compute='_compute_substitution_stats', string='Substitution Count')
    substitution_pending_count = fields.Integer(compute='_compute_substitution_stats',
                                                string='Substitutions To Approve')
    substitution_cost_difference = fields.Monetary(
        compute='_compute_substitution_stats', string='Substitution Cost Impact',
        currency_field='substitution_currency_id',
        help='Total cost impact of the completed substitutions of this order.')
    substitution_currency_id = fields.Many2one(related='company_id.currency_id', string='Substitution Currency')
    substitution_can_substitute = fields.Boolean(compute='_compute_substitution_alert')
    substitution_alert = fields.Html(compute='_compute_substitution_alert', sanitize=False)

    @api.depends('substitution_ids.state', 'substitution_ids.cost_difference')
    def _compute_substitution_stats(self):
        for production in self:
            subs = production.substitution_ids
            production.substitution_count = len(subs)
            production.substitution_pending_count = len(subs.filtered(lambda s: s.state == 'to_approve'))
            production.substitution_cost_difference = sum(
                subs.filtered(lambda s: s.state == 'done').mapped('cost_difference'))

    @api.depends('state', 'move_raw_ids.substitution_shortage_qty', 'move_raw_ids.substitution_can_substitute')
    def _compute_substitution_alert(self):
        for production in self:
            moves = production.move_raw_ids.filtered('substitution_can_substitute')
            production.substitution_can_substitute = bool(moves)
            items = []
            for move in moves.filtered('substitution_shortage_qty'):
                alternate = move.substitution_suggested_alternate_id
                if alternate:
                    hint = Markup('%s <b>%s</b> %s') % (
                        _('suggested approved alternate:'), alternate.product_id.display_name,
                        _('(priority %(prio)s, ratio %(ratio)s)', prio=alternate.priority,
                          ratio=alternate.conversion_ratio))
                else:
                    hint = _('no approved alternate has free stock')
                items.append(Markup('<li><b>%s</b>: %s, %s</li>') % (
                    move.product_id.display_name,
                    _('short by %(qty)s %(uom)s', qty=move.substitution_shortage_qty, uom=move.product_uom.name),
                    hint))
            production.substitution_alert = (
                Markup('<ul class="mb-0">%s</ul>') % Markup().join(items) if items else False
            )

    def action_confirm(self):
        res = super().action_confirm()
        self._substitution_notify_shortages()
        return res

    def _substitution_notify_shortages(self):
        """AC-01: on confirmation, suggest the highest-priority available alternate for each short component."""
        for production in self:
            lines = []
            for move in production.move_raw_ids.filtered(lambda m: m.substitution_can_substitute):
                shortage = move.substitution_shortage_qty
                if not shortage:
                    continue
                alternate = move.substitution_suggested_alternate_id
                lines.append(Markup('<li>%s</li>') % (
                    _('%(component)s is short by %(qty)s %(uom)s: suggested alternate %(alt)s '
                      '(priority %(prio)s, ratio %(ratio)s).',
                      component=move.product_id.display_name, qty=shortage, uom=move.product_uom.name,
                      alt=alternate.product_id.display_name, prio=alternate.priority,
                      ratio=alternate.conversion_ratio) if alternate else
                    _('%(component)s is short by %(qty)s %(uom)s and no approved alternate has free stock.',
                      component=move.product_id.display_name, qty=shortage, uom=move.product_uom.name)))
            if lines:
                production.message_post(body=Markup('<b>%s</b><ul>%s</ul>') % (
                    _('Component shortage'), Markup().join(lines)))

    def _get_consumption_issues(self):
        """The BoM consumption check must expect the substitute instead of the replaced original quantity."""
        return super(MrpProduction, self.with_context(incipient_substitution_expected=True))._get_consumption_issues()

    def _get_moves_raw_values(self):
        values = super()._get_moves_raw_values()
        if not self.env.context.get('incipient_substitution_expected'):
            return values
        Uom = self.env['uom.uom']
        for production in self:
            subs = production.substitution_ids.filtered(lambda s: s.state == 'done' and s.production_qty)
            for sub in subs:
                factor = production.product_qty / sub.production_qty
                for vals in values:
                    if (vals.get('raw_material_production_id') == production.id
                            and vals.get('bom_line_id') == sub.bom_line_id.id):
                        uom = Uom.browse(vals['product_uom'])
                        replaced = sub.original_uom_id._compute_quantity(sub.original_qty * factor, uom, round=False)
                        vals['product_uom_qty'] = max(vals['product_uom_qty'] - replaced, 0.0)
                        break
                values.append({
                    'raw_material_production_id': production.id,
                    'bom_line_id': False,
                    'product_id': sub.substitute_product_id.id,
                    'product_uom': sub.substitute_uom_id.id,
                    'product_uom_qty': sub.substitute_qty * factor,
                })
        return values

    def button_mark_done(self):
        pending = self.substitution_ids.filtered(lambda s: s.state == 'to_approve')
        if pending:
            raise UserError(_(
                'Substitution %(subs)s is waiting for approval. Approve, reject or cancel it before producing.',
                subs=', '.join(pending.mapped('name'))))
        return super().button_mark_done()

    def action_cancel(self):
        res = super().action_cancel()
        pending = self.substitution_ids.filtered(lambda s: s.state == 'to_approve')
        if pending:
            pending.sudo().write({'state': 'cancel'})  # cancel regardless of ACL
            pending.sudo().activity_unlink(  # clear approvers' activities
                ['incipient_mrp_recipe_substitution.mail_activity_type_substitution_approval'])
        return res

    def action_open_substitution_wizard(self):
        self.ensure_one()
        if self.state not in ('confirmed', 'progress', 'to_close'):
            raise UserError(_('Confirm the manufacturing order before substituting a component.'))
        context = {'default_production_id': self.id}
        if self.env.context.get('default_move_id'):
            context['default_move_id'] = self.env.context['default_move_id']
        return {
            'type': 'ir.actions.act_window',
            'name': _('Substitute Component'),
            'res_model': 'mrp.substitution.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': context,
        }

    def action_view_substitutions(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'incipient_mrp_recipe_substitution.action_mrp_substitution')
        action.update({
            'domain': [('production_id', '=', self.id)],
            'context': {'create': False, 'search_default_production_id': False},
        })
        return action
