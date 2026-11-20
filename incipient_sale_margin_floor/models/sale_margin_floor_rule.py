from collections import defaultdict

from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.fields import Domain


class SaleMarginFloorRule(models.Model):
    _name = 'sale.margin.floor.rule'
    _description = 'Minimum Margin Override'
    _order = 'applies_to, sequence, id'
    _check_company_auto = True

    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    applies_to = fields.Selection([
        ('customer', 'Customer'),
        ('pricelist', 'Pricelist'),
    ], required=True, default='customer',
        help='Customer overrides take precedence over pricelist overrides, which take precedence over the '
             'product category floor.')
    partner_id = fields.Many2one(
        'res.partner', string='Customer', index=True, check_company=True,
        domain="[('parent_id', '=', False)]",
        help='Applies to quotations of this customer and of its contacts.')
    pricelist_id = fields.Many2one('product.pricelist', index=True, check_company=True)
    categ_id = fields.Many2one(
        'product.category', string='Product Category',
        help='Limit the override to this category and its sub-categories. Leave empty for all products.')
    min_margin = fields.Float(string='Minimum Margin (%)', digits=(16, 2), required=True)
    company_id = fields.Many2one(
        'res.company', default=lambda self: self.env.company,
        help='Leave empty to apply the override in all companies.')
    note = fields.Char()

    _check_min_margin = models.Constraint(
        'CHECK(min_margin >= -100 AND min_margin < 100)',
        'The minimum margin must be at least -100% and below 100%.',
    )

    @api.depends('applies_to', 'partner_id', 'pricelist_id', 'categ_id', 'min_margin')
    def _compute_display_name(self):
        """Display the override as its customer or pricelist, optional category and minimum margin."""
        for rule in self:
            target = rule.partner_id if rule.applies_to == 'customer' else rule.pricelist_id
            name = target.display_name or self.env._('New Override')
            if rule.categ_id:
                name = f'{name} / {rule.categ_id.display_name}'
            rule.display_name = f'{name}: {rule.min_margin:g}%'

    @api.onchange('applies_to')
    def _onchange_applies_to(self):
        """Clear the target not used by the override type (pricelist for customers, customer for pricelists)."""
        if self.applies_to == 'customer':
            self.pricelist_id = False
        else:
            self.partner_id = False

    @api.constrains('applies_to', 'partner_id', 'pricelist_id', 'categ_id', 'company_id', 'active')
    def _check_target(self):
        """Ensure each override has exactly the target its type needs and no active duplicate exists."""
        # Fetch the possible duplicates of all active overrides at once, grouped by target.
        active_rules = self.filtered('active')
        rules_by_target = defaultdict(set)
        if active_rules:
            candidates = self.search([
                ('applies_to', 'in', list(set(active_rules.mapped('applies_to')))),
                ('partner_id', 'in', active_rules.partner_id.ids + [False]),
                ('pricelist_id', 'in', active_rules.pricelist_id.ids + [False]),
                ('categ_id', 'in', active_rules.categ_id.ids + [False]),
                ('company_id', 'in', active_rules.company_id.ids + [False]),
            ])
            for candidate in candidates:
                rules_by_target[candidate._margin_floor_target_key()].add(candidate.id)
        for rule in self:
            if rule.applies_to == 'customer' and (not rule.partner_id or rule.pricelist_id):
                raise ValidationError(self.env._('A customer override needs a customer and no pricelist.'))
            if rule.applies_to == 'pricelist' and (not rule.pricelist_id or rule.partner_id):
                raise ValidationError(self.env._('A pricelist override needs a pricelist and no customer.'))
            if not rule.active:
                continue
            if rules_by_target[rule._margin_floor_target_key()] - {rule.id}:
                raise ValidationError(self.env._(
                    'There is already a minimum margin override for %s.', rule.display_name.rsplit(':', 1)[0]))

    def _margin_floor_target_key(self):
        """Return the values identifying the target of this override, used to detect duplicates."""
        self.ensure_one()
        return (self.applies_to, self.partner_id.id, self.pricelist_id.id, self.categ_id.id, self.company_id.id)

    @api.model
    def _margin_floor_rules_for(self, partner, pricelist, company):
        """Active overrides that may apply to a quotation of `partner` with `pricelist` in `company`."""
        target = []
        if partner:
            target.append([('applies_to', '=', 'customer'), ('partner_id', '=', partner.commercial_partner_id.id)])
        if pricelist:
            target.append([('applies_to', '=', 'pricelist'), ('pricelist_id', '=', pricelist.id)])
        if not target:
            return self.browse()
        domain = Domain.OR(target) & Domain('company_id', 'in', [False, company.id])
        return self.sudo().search(domain)  # the floor applies whatever the user's access to overrides

    def _margin_floor_matches(self, categ):
        """Return the specificity of this rule for a product category, or -1 when it does not apply."""
        self.ensure_one()
        if not self.categ_id:
            return 0
        if categ and (categ.parent_path or '').startswith(self.categ_id.parent_path or '-'):
            return (self.categ_id.parent_path or '').count('/')
        return -1

    def _margin_floor_refresh(self):
        """Re-check the open quotation lines of the customers and pricelists targeted by these overrides."""
        lines = self.env['sale.order.line']
        domain = Domain.OR(
            [[('order_id.partner_id', 'child_of', rule.partner_id.id)] if rule.applies_to == 'customer'
             else [('order_id.pricelist_id', '=', rule.pricelist_id.id)] for rule in self])
        if domain.is_false():
            return
        lines._margin_floor_refresh_open_lines(domain)

    @api.model_create_multi
    def create(self, vals_list):
        """Re-check the open quotations affected by the new overrides."""
        rules = super().create(vals_list)
        rules._margin_floor_refresh()
        return rules

    def write(self, vals):
        """Re-check the open quotations affected by the overrides, before and after the change of target."""
        self._margin_floor_refresh()
        res = super().write(vals)
        self._margin_floor_refresh()
        return res

    def unlink(self):
        """Re-check the open quotations that the deleted overrides applied to."""
        rules = self.exists()
        targets = [(r.applies_to, r.partner_id.id, r.pricelist_id.id) for r in rules]
        res = super().unlink()
        domain = Domain.OR(
            [[('order_id.partner_id', 'child_of', partner_id)] if applies_to == 'customer'
             else [('order_id.pricelist_id', '=', pricelist_id)] for applies_to, partner_id, pricelist_id in targets])
        if not domain.is_false():
            self.env['sale.order.line']._margin_floor_refresh_open_lines(domain)
        return res
