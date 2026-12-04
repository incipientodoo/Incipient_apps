from odoo import api, fields, models

MARGIN_FLOOR_SOURCE = [
    ('category', 'Product Category'),
    ('pricelist', 'Pricelist Override'),
    ('customer', 'Customer Override'),
]

APPROVAL_STATE = [
    ('pending', 'Waiting Approval'),
    ('approved', 'Approved'),
    ('rejected', 'Rejected'),
    ('cleared', 'Cleared by Change'),
    ('cancelled', 'Cancelled'),
]


class SaleMarginApprovalReason(models.Model):
    _name = 'sale.margin.approval.reason'
    _description = 'Margin Exception Reason'
    _order = 'sequence, id'

    sequence = fields.Integer(default=10)
    name = fields.Char(string='Reason', required=True, translate=True)
    description = fields.Text(translate=True)
    active = fields.Boolean(default=True)

    _name_uniq = models.Constraint('UNIQUE(name)', 'This margin exception reason already exists.')


class SaleMarginApproval(models.Model):
    _name = 'sale.margin.approval'
    _inherit = ['mail.thread']
    _description = 'Margin Exception Approval'
    _order = 'request_date desc, id desc'
    _check_company_auto = True

    name = fields.Char(string='Reference', required=True, readonly=True, copy=False, default='/')
    order_id = fields.Many2one(
        'sale.order', string='Quotation', required=True, readonly=True, index=True, ondelete='cascade')
    company_id = fields.Many2one(related='order_id.company_id', store=True, index=True)
    company_currency_id = fields.Many2one(related='company_id.currency_id', string='Company Currency')
    partner_id = fields.Many2one(
        'res.partner', string='Customer', readonly=True, index=True,
        help='Commercial partner of the quotation.')
    salesperson_id = fields.Many2one('res.users', readonly=True, index=True)
    team_id = fields.Many2one('crm.team', string='Sales Team', readonly=True)
    requested_by_id = fields.Many2one('res.users', readonly=True)
    request_date = fields.Datetime(string='Requested On', readonly=True, default=fields.Datetime.now)
    reason_id = fields.Many2one('sale.margin.approval.reason', readonly=True, index=True)
    request_note = fields.Text(string='Justification', readonly=True)
    state = fields.Selection(APPROVAL_STATE, string='Status', required=True, readonly=True, default='pending',
                             index=True)
    approver_id = fields.Many2one('res.users', string='Decided By', readonly=True)
    decision_date = fields.Datetime(string='Decided On', readonly=True)
    decision_comment = fields.Text(string='Manager Comment', readonly=True)
    cleared_date = fields.Datetime(string='Cleared On', readonly=True)
    cleared_note = fields.Text(string='Clearing Details', readonly=True)
    line_ids = fields.One2many('sale.margin.approval.line', 'approval_id', string='Lines Below Floor', readonly=True)
    amount_untaxed = fields.Monetary(
        string='Untaxed Amount', currency_field='company_currency_id', readonly=True,
        help='Untaxed amount of the quotation in company currency when the request was last decided.')
    lowest_margin = fields.Float(
        string='Lowest Margin (%)', digits=(16, 2), compute='_compute_line_totals', store=True, aggregator='min')
    shortfall_amount = fields.Monetary(
        string='Margin Shortfall', currency_field='company_currency_id', compute='_compute_line_totals',
        store=True, help='Margin missing to reach the floor on the flagged lines, in company currency.')
    line_count = fields.Integer(string='Flagged Lines', compute='_compute_line_totals', store=True)

    @api.depends('line_ids.margin_percent', 'line_ids.shortfall_amount')
    def _compute_line_totals(self):
        """Summarise the flagged-line snapshot: lowest margin, total margin shortfall and number of lines."""
        for approval in self:
            lines = approval.line_ids
            approval.lowest_margin = min(lines.mapped('margin_percent')) if lines else 0.0
            approval.shortfall_amount = sum(lines.mapped('shortfall_amount'))
            approval.line_count = len(lines)

    @api.model_create_multi
    def create(self, vals_list):
        """Number new margin approvals from their sequence."""
        for vals in vals_list:
            if vals.get('name', '/') == '/':
                vals['name'] = self.env['ir.sequence'].next_by_code('sale.margin.approval') or '/'
        return super().create(vals_list)

    def action_open_order(self):
        """Open the quotation this margin approval belongs to."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'sale.order',
            'res_id': self.order_id.id,
            'view_mode': 'form',
        }

    @api.model
    def _margin_floor_create(self, vals):
        """Create an approval from the approval flow; its history is logged by the flow itself."""
        return self.sudo().with_context(  # salesmen have read-only access to margin approvals
            mail_create_nolog=True, mail_create_nosubscribe=True).create(vals)

    def action_review(self):
        """Open the review wizard of the quotation so a sales manager can approve or reject the exception."""
        self.ensure_one()
        return self.order_id.action_margin_open_review()

    def _snapshot_lines(self, order_lines):
        """Replace the flagged-line snapshot with the current values of `order_lines`."""
        self.ensure_one()
        commands = [fields.Command.clear()]
        for line in order_lines:
            unit_price, unit_cost = line._margin_floor_company_amounts()
            commands.append(fields.Command.create({
                'order_line_id': line.id,
                'product_id': line.product_id.id,
                'categ_id': line.product_id.categ_id.id,
                'quantity': line.product_uom_qty,
                'uom_id': line.product_uom_id.id,
                'unit_price': unit_price,
                'unit_cost': unit_cost,
                'margin_percent': line._margin_floor_margin(),
                'floor_percent': line.margin_floor,
                'floor_source': line.margin_floor_source,
                'status': line.margin_floor_status,
            }))
        self.line_ids = commands


class SaleMarginApprovalLine(models.Model):
    _name = 'sale.margin.approval.line'
    _description = 'Margin Exception Line'
    _order = 'approval_id, id'

    approval_id = fields.Many2one(
        'sale.margin.approval', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='approval_id.company_id', store=True)
    company_currency_id = fields.Many2one(related='approval_id.company_currency_id')
    order_line_id = fields.Many2one('sale.order.line', ondelete='set null', index='btree_not_null')
    product_id = fields.Many2one('product.product', readonly=True)
    categ_id = fields.Many2one('product.category', string='Product Category', readonly=True)
    quantity = fields.Float(digits='Product Unit', readonly=True)
    uom_id = fields.Many2one('uom.uom', string='Unit', readonly=True)
    unit_price = fields.Monetary(
        string='Net Unit Price', currency_field='company_currency_id', readonly=True,
        help='Unit price after discount, without taxes, in company currency.')
    unit_cost = fields.Monetary(currency_field='company_currency_id', readonly=True)
    margin_percent = fields.Float(string='Margin (%)', digits=(16, 2), readonly=True, aggregator='avg')
    floor_percent = fields.Float(string='Minimum Margin (%)', digits=(16, 2), readonly=True, aggregator='avg')
    floor_source = fields.Selection(MARGIN_FLOOR_SOURCE, string='Floor From', readonly=True)
    status = fields.Selection([
        ('below', 'Below Floor'),
        ('cost_missing', 'Cost Missing'),
    ], string='Issue', readonly=True)
    shortfall_amount = fields.Monetary(
        string='Margin Shortfall', currency_field='company_currency_id', compute='_compute_shortfall_amount',
        store=True, help='Margin missing to reach the floor: quantity x (price x floor - (price - cost)).')

    @api.depends('quantity', 'unit_price', 'unit_cost', 'floor_percent', 'status')
    def _compute_shortfall_amount(self):
        """Compute the margin missing to reach the floor on a below-floor line, in company currency."""
        for line in self:
            if line.status != 'below':
                line.shortfall_amount = 0.0
                continue
            required = line.unit_price * line.floor_percent / 100.0
            actual = line.unit_price - line.unit_cost
            line.shortfall_amount = max(required - actual, 0.0) * line.quantity
