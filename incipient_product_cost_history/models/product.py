from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import float_compare

COST_MANAGER_GROUP = 'incipient_product_cost_history.group_product_cost_manager'

# Context keys set by the operations that change costs (see stock_move.py, stock_landed_cost.py, ...):
#   cost_history_cause   one of the COST_CAUSES keys, or 'stock_move' (resolved per product from the moves)
#   cost_history_source  'model,id' of the document behind the change
#   cost_history_moves   ids of the stock moves being valued
#   cost_history_note    short description stored on the line
#   cost_change_reason   reason given by the user for a manual change


def cost_history_context(env, cause, source=None, moves=None, note=None):
    """Context values describing a cost change, or {} when an outer operation already described it."""
    if env.context.get('cost_history_cause'):
        return {}
    ctx = {'cost_history_cause': cause}
    if source:
        ctx['cost_history_source'] = '%s,%s' % (source._name, source.id)
    if moves:
        ctx['cost_history_moves'] = list(moves.ids)
    if note:
        ctx['cost_history_note'] = note
    return ctx


class ProductCostHistoryMixin(models.AbstractModel):
    """Fields shared by the product template and variant forms."""
    _name = 'product.cost.history.mixin'
    _description = 'Product Cost History Fields'

    cost_history_ids = fields.One2many(
        'product.cost.history', compute='_compute_cost_history_ids', string='Cost History')
    cost_history_count = fields.Integer(compute='_compute_cost_history_ids', string='Cost Changes')
    cost_change_reason = fields.Char(
        string='Cost Change Reason', compute='_compute_cost_change_reason', readonly=False,
        help='Why the cost is changed by hand. Stored on the cost history line.')
    cost_history_reason_required = fields.Boolean(compute='_compute_cost_history_settings')
    can_edit_cost = fields.Boolean(compute='_compute_cost_history_settings')

    def _cost_history_domain(self):
        raise NotImplementedError()

    @api.depends_context('company')
    def _compute_cost_history_ids(self):
        History = self.env['product.cost.history']
        for record in self:
            if not record.id:
                record.cost_history_ids = History
                record.cost_history_count = 0
                continue
            lines = History.search(record._cost_history_domain() + [('company_id', '=', self.env.company.id)])
            record.cost_history_ids = lines
            record.cost_history_count = len(lines)

    def _compute_cost_change_reason(self):
        self.cost_change_reason = False

    @api.depends_context('company', 'uid')
    def _compute_cost_history_settings(self):
        required = self.env.company.cost_history_reason_required
        can_edit = self.env.user.has_group(COST_MANAGER_GROUP)
        for record in self:
            record.cost_history_reason_required = required
            record.can_edit_cost = can_edit

    def get_cost_history_chart_data(self):
        """Cost changes of the current company, oldest first, for the cost-over-time chart."""
        self.ensure_one()
        lines = self.env['product.cost.history'].search(
            self._cost_history_domain() + [('company_id', '=', self.env.company.id)], order='date asc, id asc')
        return lines.read(['date', 'product_id', 'old_cost', 'new_cost', 'cause'])

    def action_open_cost_history(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'incipient_product_cost_history.action_product_cost_history')
        action['domain'] = self._cost_history_domain() + [('company_id', '=', self.env.company.id)]
        action['context'] = {}
        action['name'] = self.env._('Cost History: %s', self.display_name)
        return action

    def action_open_cost_at_date(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'incipient_product_cost_history.action_product_cost_at_date')
        product = self if self._name == 'product.product' else self.product_variant_ids[:1]
        action['context'] = {
            'default_product_tmpl_id': product.product_tmpl_id.id,
            'default_product_id': product.id,
        }
        return action


class ProductTemplate(models.Model):
    _name = 'product.template'
    _inherit = ['product.template', 'product.cost.history.mixin']

    def _cost_history_domain(self):
        return [('product_tmpl_id', '=', self.id)]

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            vals.pop('cost_change_reason', None)
        # The template sets the cost on its first variant after creating it: that is the initial cost.
        ctx = cost_history_context(
            self.env, 'import' if self.env.context.get('import_file') else 'other', note=self.env._('Initial cost'))
        templates = super(ProductTemplate, self.with_context(**ctx)).create(vals_list)
        return templates.with_env(self.env)

    def write(self, vals):
        if 'cost_change_reason' in vals:
            reason = vals.pop('cost_change_reason')
            if reason and 'standard_price' in vals:
                self = self.with_context(cost_change_reason=reason)
        if 'lot_valuated' in vals and not self.env.context.get('cost_history_cause'):
            self = self.with_context(**cost_history_context(
                self.env, 'other', note=self.env._('Lot valuation changed')))
        return super().write(vals)


class ProductProduct(models.Model):
    _name = 'product.product'
    _inherit = ['product.product', 'product.cost.history.mixin']

    def _cost_history_domain(self):
        return [('product_id', '=', self.id)]

    # ------------------------------------------------------------------ ORM hooks
    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            vals.pop('cost_change_reason', None)
        products = super().create(vals_list)
        initial = products.filtered(lambda p: p.standard_price)
        if initial:
            cause = self.env.context.get('cost_history_cause') or (
                'import' if self.env.context.get('import_file') else 'other')
            note = self.env.context.get('cost_history_note') or self.env._('Initial cost')
            self.env['product.cost.history'].sudo().create([
                self.env['product.cost.history']._prepare_line(
                    product, self.env.company, 0.0, product.standard_price, cause, note=note)
                for product in initial
            ])
        return products

    def write(self, vals):
        reason = vals.pop('cost_change_reason', None) if 'cost_change_reason' in vals else None
        if 'standard_price' not in vals or not self:
            return super().write(vals)
        reason = reason or self.env.context.get('cost_change_reason')
        company = self.env.company
        old_costs = {product.id: product.standard_price for product in self}
        cause = self._cost_history_cause()
        if cause in ('manual', 'import'):
            self._cost_history_check_manual(vals['standard_price'], old_costs, cause, reason)
        ctx = {'cost_history_cause': cause} if not self.env.context.get('cost_history_cause') else {}
        res = super(ProductProduct, self.with_context(**ctx)).write(vals)
        self.with_company(company)._cost_history_log(old_costs, cause, reason)
        return res

    # ------------------------------------------------------------------ helpers
    def _cost_history_cause(self):
        ctx = self.env.context
        if ctx.get('cost_history_cause'):
            return ctx['cost_history_cause']
        if ctx.get('import_file'):
            return 'import'
        if ctx.get('disable_auto_revaluation'):
            # Cost recomputed by Odoo without a known operation (e.g. a valuation recompute).
            return 'other'
        return 'manual'

    def _cost_history_check_manual(self, new_cost, old_costs, cause, reason):
        precision = self.env['decimal.precision'].precision_get('Product Price')
        changed = self.filtered(
            lambda p: float_compare(old_costs[p.id], new_cost or 0.0, precision_digits=precision) != 0)
        if not changed or self.env.su:
            return
        if not self.env.user.has_group(COST_MANAGER_GROUP):
            raise AccessError(self.env._(
                'Only members of the "Product Cost Manager" group can change the cost of a product by hand '
                '(%(products)s).', products=', '.join(changed[:5].mapped('display_name'))))
        if cause == 'manual' and self.env.company.cost_history_reason_required and not (reason or '').strip():
            raise UserError(self.env._(
                'Please enter a reason for the cost change of %(products)s in the "Cost Change Reason" field.',
                products=', '.join(changed[:5].mapped('display_name'))))

    def _cost_history_log(self, old_costs, cause, reason=None):
        """Create a history line for every product of ``self`` whose cost differs from ``old_costs``."""
        precision = self.env['decimal.precision'].precision_get('Product Price')
        History = self.env['product.cost.history']
        company = self.env.company
        ctx = self.env.context
        fixed_source = False
        if ctx.get('cost_history_source'):
            model, res_id = ctx['cost_history_source'].split(',')
            fixed_source = self.env[model].browse(int(res_id)).exists()
        moves = self.env['stock.move'].browse(ctx.get('cost_history_moves') or [])
        vals_list = []
        for product in self:
            old_cost = old_costs.get(product.id, 0.0)
            new_cost = product.standard_price
            if float_compare(old_cost, new_cost, precision_digits=precision) == 0:
                continue
            line_cause, source, note, line_reason = cause, fixed_source, ctx.get('cost_history_note'), reason
            product_moves = moves.filtered(lambda m: m.product_id == product)
            if cause == 'stock_move':
                line_cause, source, note = product._cost_history_from_moves(product_moves)
            elif cause == 'revaluation':
                adjustment = self.env['product.value'].sudo().search([
                    ('move_id', 'in', product_moves.ids)], order='id desc', limit=1) if product_moves else False
                if adjustment:
                    source = adjustment
                    line_reason = line_reason or adjustment.description
                elif product_moves:
                    source = product._cost_history_move_document(product_moves[:1])
            elif not source and product_moves:
                source = product._cost_history_move_document(product_moves[:1])
            vals_list.append(History._prepare_line(
                product, company, old_cost, new_cost, line_cause, source=source, reason=line_reason, note=note))
        if vals_list:
            History.sudo().create(vals_list)

    def _cost_history_move_document(self, move):
        """The business document behind a stock move."""
        if move.picking_id:
            return move.picking_id
        production = move.production_id or move.raw_material_production_id
        if production:
            return production
        if move.scrap_id:
            return move.scrap_id
        return move

    def _cost_history_from_moves(self, moves):
        """(cause, source, note) of a cost change caused by validating or correcting ``moves``."""
        _ = self.env._
        incoming = moves.filtered(lambda m: m.is_in or m.is_dropship)
        if incoming:
            move = incoming[:1]
            if move.production_id:
                note = _('Manufacturing output')
            elif move.is_inventory:
                note = _('Inventory adjustment')
            elif move.origin_returned_move_id:
                note = _('Return')
            elif move.is_dropship:
                note = _('Dropship')
            else:
                note = _('Vendor receipt')
            return 'receipt', self._cost_history_move_document(move), note
        if moves:
            move = moves[:1]
            note = _('Scrap') if move.scrap_id else _('Delivery')
            return 'other', self._cost_history_move_document(move), note
        return 'other', False, _('Stock valuation update')

    # ------------------------------------------------------------------ cost sources
    def _set_price_from_bom(self, boms_to_recompute=False):
        bom = self.env['mrp.bom']._bom_find(self)[self] or self.env['mrp.bom'].search(
            [('byproduct_ids.product_id', '=', self.id)], order='sequence, product_id, id', limit=1)
        ctx = cost_history_context(self.env, 'bom', source=bom or None, note=self.env._('Computed from the BoM'))
        return super(ProductProduct, self.with_context(**ctx))._set_price_from_bom(boms_to_recompute)

    # ------------------------------------------------------------------ cost at date
    def get_cost_at_date(self, at_datetime, company=None):
        """Cost of the variant valid at ``at_datetime`` for ``company`` (default: current company)."""
        self.ensure_one()
        cost, _line = self.env['product.cost.history']._get_line_at_date(
            self, at_datetime, company or self.env.company)
        return cost


class ProductCategory(models.Model):
    _inherit = 'product.category'

    def write(self, vals):
        if 'property_cost_method' in vals:
            labels = dict(self._fields['property_cost_method']._description_selection(self.env))
            self = self.with_context(**cost_history_context(
                self.env, 'other', source=self[:1] if len(self) == 1 else None,
                note=self.env._('Costing method changed to %s', labels.get(vals['property_cost_method'], ''))))
        return super().write(vals)
