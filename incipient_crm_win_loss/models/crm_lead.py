from odoo import _, api, fields, models
from odoo.exceptions import UserError

# Context key for technical callers (imports, migrations) that close opportunities without a reason.
SKIP_REASON_CHECK = 'win_loss_skip_reason_check'
STATUS_FIELDS = ('active', 'stage_id', 'probability')
# Preference order when several quotations are linked: confirmed order, open quotation, cancelled quotation.
ORDER_STATE_PRIORITY = {'sale': 0, 'draft': 1, 'sent': 1, 'cancel': 2}


class CrmLead(models.Model):
    _inherit = 'crm.lead'

    competitor_line_ids = fields.One2many('crm.lead.competitor', 'lead_id', string='Competitors', copy=True)
    competitor_count = fields.Integer('# Competitors', compute='_compute_competitor_count')
    win_reason_id = fields.Many2one('crm.win.reason', index=True, ondelete='restrict',
                                    tracking=72, copy=False)
    lost_competitor_id = fields.Many2one(
        'crm.competitor', string='Lost To', index=True, ondelete='restrict', tracking=73, copy=False,
        help='Competitor that won this opportunity, when known.')
    product_categ_id = fields.Many2one('product.category', string='Product Category', index=True, tracking=True,
                                       help='Main product category of the opportunity, used in win/loss reporting.')

    win_loss_currency_id = fields.Many2one('res.currency', string='Reporting Currency',
                                           compute='_compute_win_loss_currency_id', store=True)
    win_loss_amount = fields.Monetary(
        'Our Price', currency_field='win_loss_currency_id', compute='_compute_win_loss_amount', store=True,
        help='Our price used for the price gap: the untaxed total of the linked quotation, or the expected '
             'revenue when no quotation is linked.')
    win_loss_amount_source = fields.Selection(
        [('expected_revenue', 'Expected Revenue'), ('quotation', 'Quotation')], string='Our Price Based On',
        compute='_compute_win_loss_amount', store=True)
    win_loss_order_id = fields.Many2one(
        'sale.order', string='Quotation Used', compute='_compute_win_loss_amount', store=True,
        help='Quotation whose untaxed total is used as our price in the price gap.')
    winning_competitor_price = fields.Monetary(
        "Winning Competitor's Price", currency_field='win_loss_currency_id',
        compute='_compute_price_gap', store=True)
    has_price_gap = fields.Boolean('Price Gap Known', compute='_compute_price_gap', store=True)
    price_gap = fields.Monetary(
        currency_field='win_loss_currency_id', compute='_compute_price_gap', store=True,
        help="Our price minus the winning competitor's price on a lost opportunity. "
             'Positive: we were more expensive.')
    price_gap_percent = fields.Float('Price Gap (%)', digits=(16, 1), compute='_compute_price_gap', store=True,
                                     help='Price gap as a percentage of our price.')

    @api.depends('competitor_line_ids')
    def _compute_competitor_count(self):
        """Count the competitors recorded on the opportunity."""
        for lead in self:
            lead.competitor_count = len(lead.competitor_line_ids)

    @api.depends('company_id')
    def _compute_win_loss_currency_id(self):
        """Use the company currency (or the current company's) to report prices and gaps."""
        for lead in self:
            lead.win_loss_currency_id = (lead.company_id or self.env.company).currency_id

    def _get_win_loss_order(self):
        """Return the linked quotation whose total is our price: confirmed first, then open, then cancelled, the most
        recent one in each group.
        """
        self.ensure_one()
        orders = self.order_ids.filtered(lambda o: o.state in ORDER_STATE_PRIORITY)
        if not orders:
            return orders
        # In onchanges the orders are new records: sort on the id of the record they stand for.
        return min(orders, key=lambda o: (ORDER_STATE_PRIORITY[o.state],
                                          -(o.date_order or fields.Datetime.now()).timestamp(), -(o._origin.id or 0)))

    @api.depends('expected_revenue', 'win_loss_currency_id', 'order_ids.state', 'order_ids.amount_untaxed',
                 'order_ids.currency_id', 'order_ids.date_order', 'order_ids.company_id')
    def _compute_win_loss_amount(self):
        """Set our price from the preferred linked quotation's untaxed total (converted to the reporting currency), or
        from the expected revenue when there is none.
        """
        for lead in self:
            order = lead._get_win_loss_order()
            lead.win_loss_order_id = order
            if order:
                lead.win_loss_amount = order.currency_id._convert(
                    order.amount_untaxed, lead.win_loss_currency_id, order.company_id,
                    (order.date_order or fields.Datetime.now()).date())
                lead.win_loss_amount_source = 'quotation'
            else:
                lead.win_loss_amount = lead.expected_revenue
                lead.win_loss_amount_source = 'expected_revenue'

    @api.depends('won_status', 'lost_competitor_id', 'win_loss_amount',
                 'competitor_line_ids.competitor_id', 'competitor_line_ids.price_company')
    def _compute_price_gap(self):
        """On a lost opportunity, compare our price with the winning competitor's quoted price, in amount and
        percentage.
        """
        for lead in self:
            line = lead.lost_competitor_id and lead.competitor_line_ids.filtered(
                lambda line: line.competitor_id == lead.lost_competitor_id)[:1]
            known = bool(lead.won_status == 'lost' and line and line.price_company and lead.win_loss_amount)
            lead.has_price_gap = known
            lead.winning_competitor_price = line.price_company if known else 0.0
            lead.price_gap = lead.win_loss_amount - line.price_company if known else 0.0
            lead.price_gap_percent = lead.price_gap / lead.win_loss_amount * 100 if known else 0.0

    # ------------------------------------------------------------
    # Mandatory win / loss reason (BR-01)
    # ------------------------------------------------------------

    def write(self, vals):
        """Clear stale win/loss reasons and require a reason when the write wins or loses an opportunity."""
        status_changing = any(fname in vals for fname in STATUS_FIELDS)
        old_status = {lead.id: lead.won_status for lead in self} if status_changing else {}
        res = super().write(vals)
        if status_changing:
            self._win_loss_after_status_change(old_status)
        return res

    def _win_loss_after_status_change(self, old_status):
        """Clear reasons that no longer apply, then enforce a reason on newly closed opportunities."""
        self.filtered(lambda lead: lead.won_status != 'won' and lead.win_reason_id).write({'win_reason_id': False})
        self.filtered(lambda lead: lead.won_status != 'lost' and lead.lost_competitor_id).write(
            {'lost_competitor_id': False})
        if self.env.context.get(SKIP_REASON_CHECK):
            return
        newly = self.filtered(lambda lead: lead.type == 'opportunity' and lead.won_status != old_status.get(lead.id))
        missing_win = newly.filtered(lambda lead: lead.won_status == 'won' and not lead.win_reason_id)
        if missing_win:
            raise UserError(_(
                'A win reason is required to mark an opportunity as won (%(names)s).\n'
                'Open the opportunity and use the "Won" button to select one.',
                names=', '.join(missing_win.mapped('name'))))
        missing_loss = newly.filtered(lambda lead: lead.won_status == 'lost' and not lead.lost_reason_id)
        if missing_loss:
            raise UserError(_(
                'A loss reason is required to mark an opportunity as lost (%(names)s).\n'
                'Use the "Lost" button to select one.',
                names=', '.join(missing_loss.mapped('name'))))

    def action_set_lost(self, **additional_values):
        """Require a loss reason on opportunities before archiving them as lost."""
        # Lost = archive, then write the reason: check the reason up front and skip the check in between.
        if not self.env.context.get(SKIP_REASON_CHECK) and not additional_values.get('lost_reason_id'):
            missing = self.filtered(lambda lead: lead.type == 'opportunity' and not lead.lost_reason_id)
            if missing:
                raise UserError(_(
                    'A loss reason is required to mark an opportunity as lost (%(names)s).',
                    names=', '.join(missing.mapped('name'))))
        return super(CrmLead, self.with_context(**{SKIP_REASON_CHECK: True})).action_set_lost(**additional_values)

    def action_set_won_rainbowman(self):
        """Open the win reason wizard instead of marking an opportunity won without a reason."""
        self.ensure_one()
        if self.type == 'opportunity' and not self.win_reason_id and not self.env.context.get(SKIP_REASON_CHECK):
            return self.action_open_win_wizard()
        return super().action_set_won_rainbowman()

    def action_open_win_wizard(self):
        """Open the Mark Won dialog to pick the win reason of these opportunities."""
        return {
            'type': 'ir.actions.act_window',
            'name': _('Mark Won'),
            'res_model': 'crm.lead.win',
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
            'context': {'default_lead_ids': self.ids, 'dialog_size': 'medium'},
        }
