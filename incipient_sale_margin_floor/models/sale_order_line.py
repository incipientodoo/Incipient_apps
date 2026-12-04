from odoo import api, fields, models
from odoo.exceptions import AccessError
from odoo.fields import Domain
from odoo.tools import float_compare

from .sale_margin_approval import MARGIN_FLOOR_SOURCE

MARGIN_FLOOR_STATUS = [
    ('na', 'No Floor'),
    ('ok', 'Above Floor'),
    ('below', 'Below Floor'),
    ('cost_missing', 'Cost Missing'),
]
# Margins are compared in percent; the tolerance only absorbs float noise, so a line exactly at the floor passes.
MARGIN_PRECISION = 6

PROTECTED_FIELDS = {'margin_floor_approved', 'margin_floor_approved_percent'}


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    margin_floor = fields.Float(
        string='Min. Margin (%)', digits=(16, 2), compute='_compute_margin_floor', store=True, aggregator='avg',
        help='Minimum margin that applies to this line: customer override, else pricelist override, '
             'else product category floor.')
    margin_floor_source = fields.Selection(
        MARGIN_FLOOR_SOURCE, string='Floor From', compute='_compute_margin_floor', store=True)
    margin_floor_rule_id = fields.Many2one(
        'sale.margin.floor.rule', string='Floor Override', compute='_compute_margin_floor', store=True)
    margin_floor_status = fields.Selection(
        MARGIN_FLOOR_STATUS, string='Margin Check', compute='_compute_margin_floor', store=True, index=True)
    margin_floor_approved = fields.Boolean(
        string='Margin Exception Approved', copy=False, readonly=True,
        help='Set when a sales manager approved the quotation while this line was below its floor.')
    # Full precision: it is compared with Odoo's Margin (%), which is stored unrounded.
    margin_floor_approved_percent = fields.Float(
        string='Approved Margin (%)', copy=False, readonly=True,
        help='Line margin at approval. The approval is cleared if the margin falls below it.')
    margin_floor_covered = fields.Boolean(
        string='Covered by Approval', compute='_compute_margin_floor_covered',
        help='Below its floor, but covered by the approval of the quotation.')

    @api.depends('margin_floor_status', 'margin_percent', 'margin_floor_approved',
                 'margin_floor_approved_percent')
    def _compute_margin_floor_covered(self):
        """Flag lines below their floor that are still covered by the quotation's approval."""
        for line in self:
            line.margin_floor_covered = line._margin_floor_needs_approval() and line._margin_floor_is_covered()

    @api.depends('product_id', 'product_uom_qty', 'margin_percent', 'purchase_price', 'display_type',
                 'is_downpayment', 'company_id', 'order_id.partner_id', 'order_id.pricelist_id')
    def _compute_margin_floor(self):
        """Resolve the minimum margin of each line and its check status (no floor, ok, below, cost missing)."""
        rules_cache = {}
        for line in self:
            values = {
                'margin_floor': 0.0,
                'margin_floor_source': False,
                'margin_floor_rule_id': False,
                'margin_floor_status': 'na',
            }
            order = line.order_id
            company = line.company_id or order.company_id or self.env.company
            product = line.product_id
            if (company.margin_floor_enabled and product and not line.display_type and not line.is_downpayment
                    and product.type != 'combo' and line.product_uom_qty > 0):
                key = (order.partner_id.commercial_partner_id.id, order.pricelist_id.id, company.id)
                if key not in rules_cache:
                    rules_cache[key] = self.env['sale.margin.floor.rule']._margin_floor_rules_for(
                        order.partner_id, order.pricelist_id, company)
                floor, source, rule = line._margin_floor_resolve(rules_cache[key])
                cost = line.purchase_price
                if source and not (product.type == 'service' and not cost):
                    values.update(margin_floor=floor, margin_floor_source=source, margin_floor_rule_id=rule.id)
                    if not cost:
                        values['margin_floor_status'] = 'cost_missing'
                    elif float_compare(line._margin_floor_margin(), floor,
                                       precision_digits=MARGIN_PRECISION) < 0:
                        values['margin_floor_status'] = 'below'
                    else:
                        values['margin_floor_status'] = 'ok'
            line.update(values)

    def _margin_floor_margin(self):
        """Line margin in percent, from Odoo's Margin (%) (BR-01: (price - cost) / price, untaxed, after discount)."""
        self.ensure_one()
        return self.margin_percent * 100.0

    def _margin_floor_company_amounts(self):
        """Net unit price and unit cost of the line in company currency, for the approval snapshot."""
        self.ensure_one()
        rate = self.order_id.currency_rate or 1.0
        return self.price_reduce_taxexcl / rate, self.purchase_price / rate

    def _margin_floor_default_cost(self, standard_price):
        """Line cost Odoo computes for a product cost (same conversion as sale_margin)."""
        self.ensure_one()
        product = self.product_id.with_company(self.company_id)
        cost = product.uom_id._compute_price(standard_price, self.product_uom_id)
        return self._convert_to_sol_currency(cost, product.cost_currency_id)

    def _margin_floor_resolve(self, rules):
        """Return (floor, source, rule) for this line: customer override > pricelist override > category (BR-02)."""
        self.ensure_one()
        categ = self.product_id.categ_id
        no_rule = rules.browse()
        for applies_to in ('customer', 'pricelist'):
            best, best_depth = no_rule, -1
            for rule in rules.filtered(lambda r: r.applies_to == applies_to):
                depth = rule._margin_floor_matches(categ)
                if depth < 0:
                    continue
                if depth > best_depth or (depth == best_depth and rule.company_id and not best.company_id):
                    best, best_depth = rule, depth
            if best:
                return best.min_margin, applies_to, best
        source_categ = categ._margin_floor_source_category() if categ else categ
        if source_categ:
            return source_categ.margin_floor, 'category', rules.browse()
        return 0.0, False, rules.browse()

    def _margin_floor_needs_approval(self):
        """Return whether the line is below its floor or has no cost, so it needs a manager approval."""
        self.ensure_one()
        return self.margin_floor_status in ('below', 'cost_missing')

    def _margin_floor_is_covered(self):
        """Whether an approval given earlier still covers this line: its margin did not fall since (FR-08)."""
        self.ensure_one()
        return self.margin_floor_approved and float_compare(
            self._margin_floor_margin(), self.margin_floor_approved_percent,
            precision_digits=MARGIN_PRECISION) >= 0

    @api.model
    def _margin_floor_refresh_open_lines(self, domain):
        """Recompute the margin check of open quotation lines matching `domain` after a policy or cost change,
        then clear approvals whose margin fell. Confirmed orders keep the values they were confirmed with."""
        lines = self.sudo().with_context(active_test=False).search(  # lines of all salespeople must follow the policy
            Domain.AND([domain, [('state', 'in', ('draft', 'sent'))]]))
        if not lines:
            return
        for field_name in ('margin_floor', 'margin_floor_source', 'margin_floor_rule_id', 'margin_floor_status'):
            self.env.add_to_compute(self._fields[field_name], lines)
        # A forced recompute does not cascade to dependent fields: mark the order approval state as well.
        orders = lines.order_id
        self.env.add_to_compute(orders._fields['margin_approval_state'], orders)
        lines.flush_recordset()
        orders.flush_recordset(['margin_approval_state'])
        orders._margin_floor_sync_approval()

    def _margin_floor_check_protected(self, vals):
        """Prevent users from setting the approved-margin fields outside the approval flow."""
        if PROTECTED_FIELDS & set(vals) and not self.env.su:
            raise AccessError(self.env._('The approved margin of a quotation line can only be set by an approval.'))

    @api.model_create_multi
    def create(self, vals_list):
        """Protect the approval fields and clear approvals when a new line falls below its floor."""
        for vals in vals_list:
            self._margin_floor_check_protected(vals)
        lines = super().create(vals_list)
        lines.order_id._margin_floor_sync_approval()
        return lines

    def write(self, vals):
        """Protect the approval fields and clear approvals when a line change lowers its margin."""
        self._margin_floor_check_protected(vals)
        res = super().write(vals)
        self.order_id._margin_floor_sync_approval()
        return res
