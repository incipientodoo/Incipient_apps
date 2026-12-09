from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_compare, float_is_zero

COST_CAUSES = [
    ('receipt', 'Receipt'),
    ('landed_cost', 'Landed Cost'),
    ('manual', 'Manual Change'),
    ('revaluation', 'Revaluation'),
    ('bom', 'BoM Cost Computation'),
    ('import', 'Import'),
    ('other', 'Other'),
]

# Documents a cost history line can point to, in the order they are offered in the reference field.
SOURCE_MODELS = [
    'stock.picking',
    'stock.landed.cost',
    'product.value',
    'mrp.bom',
    'mrp.production',
    'stock.scrap',
    'account.move',
    'purchase.order',
    'product.category',
    'stock.move',
]


class ProductCostHistory(models.Model):
    _name = 'product.cost.history'
    _description = 'Product Cost History'
    _order = 'date desc, id desc'

    date = fields.Datetime(string='Date', required=True, readonly=True, index=True, default=fields.Datetime.now)
    product_id = fields.Many2one(
        'product.product', string='Product', required=True, readonly=True, index=True, ondelete='cascade')
    product_tmpl_id = fields.Many2one(
        'product.template', string='Product Template', related='product_id.product_tmpl_id',
        store=True, index=True)
    categ_id = fields.Many2one(
        'product.category', string='Product Category', readonly=True, index=True,
        help='Category of the product when the cost changed.')
    company_id = fields.Many2one('res.company', string='Company', required=True, readonly=True, index=True)
    currency_id = fields.Many2one('res.currency', related='company_id.currency_id', string='Currency')
    uom_id = fields.Many2one('uom.uom', string='Unit', readonly=True, help='Unit of measure the cost is expressed in.')
    cost_method = fields.Selection(
        [('standard', 'Standard Price'), ('fifo', 'First In First Out (FIFO)'), ('average', 'Average Cost (AVCO)')],
        string='Costing Method', readonly=True)
    old_cost = fields.Float(string='Old Cost', digits='Product Price', readonly=True, aggregator=False)
    new_cost = fields.Float(string='New Cost', digits='Product Price', readonly=True, aggregator=False)
    change_amount = fields.Float(string='Change', digits='Product Price', readonly=True)
    change_percent = fields.Float(
        string='Change %', digits=(16, 2), readonly=True, aggregator='avg',
        help='Change relative to the old cost. Empty (0) when the old cost was zero.')
    cause = fields.Selection(COST_CAUSES, string='Cause', required=True, readonly=True, index=True)
    source_ref = fields.Reference(selection='_selection_source_ref', string='Source Document', readonly=True)
    source_name = fields.Char(string='Source', readonly=True, index='trigram')
    source_accessible = fields.Boolean(
        compute='_compute_source_accessible', help='The current user may open the source document.')
    user_id = fields.Many2one('res.users', string='User', readonly=True, index=True)
    reason = fields.Char(string='Reason', readonly=True)
    note = fields.Char(string='Details', readonly=True)
    is_flagged = fields.Boolean(
        string='Flagged', readonly=True, index=True,
        help='The change is larger than the alert threshold of the company.')
    flag_threshold = fields.Float(string='Alert Threshold (%)', readonly=True)

    @api.model
    def _selection_source_ref(self):
        models_by_name = {m.model: m.name for m in self.env['ir.model'].sudo().search([('model', 'in', SOURCE_MODELS)])}
        return [(model, models_by_name[model]) for model in SOURCE_MODELS if model in models_by_name]

    @api.depends('source_ref')
    @api.depends_context('uid')
    def _compute_source_accessible(self):
        for line in self:
            source = line.source_ref
            line.source_accessible = bool(source) and bool(source.exists()) and source.has_access('read')

    @api.depends('product_id', 'date')
    def _compute_display_name(self):
        for line in self:
            date = fields.Datetime.context_timestamp(line, line.date) if line.date else False
            line.display_name = '%s - %s' % (
                line.product_id.display_name or '', date.strftime('%Y-%m-%d %H:%M') if date else '')

    # ------------------------------------------------------------------ protection
    def write(self, vals):
        raise UserError(self.env._('Cost history lines cannot be changed.'))

    @api.ondelete(at_uninstall=False)
    def _unlink_never(self):
        raise UserError(self.env._('Cost history lines cannot be deleted.'))

    # ------------------------------------------------------------------ creation
    @api.model
    def _prepare_line(self, product, company, old_cost, new_cost, cause, source=None, reason=False, note=False):
        """Values of one history line. ``source`` is a record (or False)."""
        precision = self.env['decimal.precision'].precision_get('Product Price')
        change = new_cost - old_cost
        percent = 0.0
        if not float_is_zero(old_cost, precision_digits=precision):
            percent = change / abs(old_cost) * 100.0
        threshold = company.cost_history_threshold
        flagged = bool(threshold) and not float_is_zero(old_cost, precision_digits=precision) \
            and float_compare(abs(percent), threshold, precision_digits=2) > 0
        product = product.with_company(company)
        return {
            'product_id': product.id,
            'categ_id': product.categ_id.id,
            'company_id': company.id,
            'uom_id': product.uom_id.id,
            'cost_method': product.cost_method,
            'old_cost': old_cost,
            'new_cost': new_cost,
            'change_amount': change,
            'change_percent': percent,
            'cause': cause,
            'source_ref': '%s,%s' % (source._name, source.id) if source else False,
            'source_name': self._source_label(source) if source else False,
            'user_id': self.env.uid,
            'reason': reason or False,
            'note': note or False,
            'is_flagged': flagged,
            'flag_threshold': threshold,
        }

    @api.model
    def _source_label(self, source):
        if source._name == 'product.value':
            move = source.move_id
            document = move.picking_id or move.production_id or move.raw_material_production_id
            name = document.display_name if document else (move.reference or source.lot_id.display_name or '')
            return self.env._('%s (valuation adjustment)', name)
        return source.display_name

    # ------------------------------------------------------------------ actions
    def action_open_source(self):
        self.ensure_one()
        source = self.source_ref
        if not source or not source.exists():
            raise UserError(self.env._('The source document of this cost change is not available any more.'))
        if not source.has_access('read'):
            raise UserError(self.env._('You are not allowed to open %s.', self.source_name or source.display_name))
        return {
            'type': 'ir.actions.act_window',
            'res_model': source._name,
            'res_id': source.id,
            'views': [(False, 'form')],
            'target': 'current',
        }

    def action_open_product(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'product.product',
            'res_id': self.product_id.id,
            'views': [(False, 'form')],
            'target': 'current',
        }

    @api.model
    def _get_line_at_date(self, product, at_datetime, company):
        """The history line that sets the cost valid at ``at_datetime``.

        Returns ``(cost, line)``: the new cost of the last change on or before the moment, else the old cost of
        the first change after it, else the current cost (``line`` is then empty).
        """
        domain = [('product_id', '=', product.id), ('company_id', '=', company.id)]
        line = self.search(domain + [('date', '<=', at_datetime)], order='date desc, id desc', limit=1)
        if line:
            return line.new_cost, line
        line = self.search(domain + [('date', '>', at_datetime)], order='date asc, id asc', limit=1)
        if line:
            return line.old_cost, line
        return product.with_company(company).standard_price, self.browse()
