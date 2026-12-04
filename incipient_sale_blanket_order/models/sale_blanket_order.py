from datetime import timedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class SaleBlanketOrder(models.Model):
    _name = 'sale.blanket.order'
    _description = 'Sales Agreement'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'date_start desc, id desc'
    _check_company_auto = True

    name = fields.Char(string="Reference", required=True, copy=False, readonly=True, index='trigram',
                       default=lambda self: _('New'))
    state = fields.Selection([
        ('draft', 'Draft'),
        ('confirmed', 'Confirmed'),
        ('expired', 'Expired'),
        ('closed', 'Closed'),
    ], string="Status", default='draft', required=True, copy=False, index=True, tracking=True)
    company_id = fields.Many2one('res.company', required=True, index=True, default=lambda self: self.env.company)
    partner_id = fields.Many2one(
        'res.partner', string="Customer", required=True, index=True, tracking=True, check_company=True,
        domain="[('type', '!=', 'private')]")
    commercial_partner_id = fields.Many2one(related='partner_id.commercial_partner_id', store=True, index=True)
    client_order_ref = fields.Char(string="Customer Reference", copy=False,
                                   help="Customer's agreement or blanket PO number, copied to every release.")
    user_id = fields.Many2one('res.users', string="Salesperson", tracking=True, index=True,
                              default=lambda self: self.env.user,
                              domain="[('share', '=', False), ('company_ids', '=', company_id)]")
    team_id = fields.Many2one('crm.team', string="Sales Team", check_company=True,
                              compute='_compute_team_id', store=True, readonly=False, precompute=True)
    pricelist_id = fields.Many2one(
        'product.pricelist', string="Pricelist", check_company=True,
        compute='_compute_pricelist_id', store=True, readonly=False, precompute=True,
        help="Gives the agreement currency and is set on every release order.")
    currency_id = fields.Many2one('res.currency', compute='_compute_currency_id', store=True, precompute=True)
    payment_term_id = fields.Many2one(
        'account.payment.term', string="Payment Terms", check_company=True,
        compute='_compute_payment_term_id', store=True, readonly=False, precompute=True)
    warehouse_id = fields.Many2one(
        'stock.warehouse', string="Warehouse", required=True, check_company=True,
        default=lambda self: self._default_warehouse_id(),
        help="Warehouse delivering the releases; forecast demand is planned in this warehouse.")
    date_start = fields.Date(string="Start Date", required=True, default=fields.Date.context_today, tracking=True)
    date_end = fields.Date(string="End Date", required=True, tracking=True,
                           default=lambda self: fields.Date.context_today(self) + timedelta(days=364))
    auto_release = fields.Boolean(
        string="Automatic Release", default=lambda self: self.env.company.blanket_auto_release, tracking=True,
        help="A scheduled job creates the release quotation a number of days before each release date.")
    release_lead_days = fields.Integer(
        string="Release Lead Days", default=lambda self: self.env.company.blanket_release_lead_days,
        help="Automatic release creates the quotation this many days before the release date.")
    note = fields.Html(string="Terms and Conditions")

    line_ids = fields.One2many('sale.blanket.order.line', 'agreement_id', string="Products", copy=True)
    schedule_ids = fields.One2many('sale.blanket.order.schedule', 'agreement_id', string="Release Schedule")
    sale_line_ids = fields.One2many('sale.order.line', 'blanket_order_id', string="Order Lines")
    sale_order_ids = fields.One2many('sale.order', 'blanket_order_id', string="Sales Orders")
    sale_order_count = fields.Integer(compute='_compute_sale_order_count')

    amount_committed = fields.Monetary(compute='_compute_amounts', store=True, string="Committed Amount")
    amount_released = fields.Monetary(compute='_compute_amounts', store=True, string="Released Amount")
    amount_remaining = fields.Monetary(compute='_compute_amounts', store=True, string="Remaining Amount")
    committed_qty = fields.Float(compute='_compute_amounts', store=True, digits='Product Unit')
    released_qty = fields.Float(compute='_compute_amounts', store=True, digits='Product Unit')
    delivered_qty = fields.Float(compute='_compute_amounts', store=True, digits='Product Unit')
    remaining_qty = fields.Float(compute='_compute_amounts', store=True, digits='Product Unit')
    released_percent = fields.Float(compute='_compute_amounts', store=True, aggregator='avg',
                                    string="Released %")
    delivered_percent = fields.Float(compute='_compute_amounts', store=True, aggregator='avg',
                                     string="Delivered %")

    release_count = fields.Integer(compute='_compute_release_stats')
    overdue_release_count = fields.Integer(compute='_compute_release_stats', string="Overdue Releases")
    approval_release_count = fields.Integer(compute='_compute_release_stats', string="Releases to Approve")
    next_release_date = fields.Date(compute='_compute_release_stats', string="Next Release")

    extension_date_end = fields.Date(string="Requested End Date", copy=False, tracking=True)
    extension_reason = fields.Text(string="Extension Reason", copy=False)
    extension_user_id = fields.Many2one('res.users', string="Extension Requested By", copy=False)
    is_sale_manager = fields.Boolean(compute='_compute_is_sale_manager')

    _date_check = models.Constraint('CHECK (date_end >= date_start)',
                                    "The agreement end date must be on or after its start date.")

    @api.model
    def _default_warehouse_id(self):
        return self.env['stock.warehouse'].search([('company_id', '=', self.env.company.id)], limit=1)

    @api.depends('user_id', 'company_id')
    def _compute_team_id(self):
        for agreement in self:
            if not agreement.user_id:
                continue
            crm_team = self.env['crm.team'].with_context(default_team_id=agreement.team_id.id)
            agreement.team_id = crm_team._get_default_team_id(
                user_id=agreement.user_id.id, domain=[('company_id', 'in', [agreement.company_id.id, False])])

    @api.depends('partner_id', 'company_id')
    def _compute_pricelist_id(self):
        for agreement in self:
            if agreement.state != 'draft' and agreement.pricelist_id:
                continue
            partner = agreement.partner_id.with_company(agreement.company_id)
            agreement.pricelist_id = partner.property_product_pricelist if partner else False

    @api.depends('pricelist_id', 'company_id')
    def _compute_currency_id(self):
        for agreement in self:
            agreement.currency_id = agreement.pricelist_id.currency_id or agreement.company_id.currency_id

    @api.depends('partner_id', 'company_id')
    def _compute_payment_term_id(self):
        for agreement in self:
            partner = agreement.partner_id.with_company(agreement.company_id)
            agreement.payment_term_id = partner.property_payment_term_id

    @api.depends('sale_order_ids')
    def _compute_sale_order_count(self):
        for agreement in self:
            agreement.sale_order_count = len(agreement.sale_order_ids)

    @api.depends('line_ids.committed_qty', 'line_ids.released_qty', 'line_ids.delivered_qty',
                 'line_ids.remaining_qty', 'line_ids.price_unit', 'line_ids.amount_committed',
                 'line_ids.amount_released')
    def _compute_amounts(self):
        for agreement in self:
            lines = agreement.line_ids
            agreement.amount_committed = sum(lines.mapped('amount_committed'))
            agreement.amount_released = sum(lines.mapped('amount_released'))
            agreement.amount_remaining = agreement.amount_committed - agreement.amount_released
            agreement.committed_qty = sum(lines.mapped('committed_qty'))
            agreement.released_qty = sum(lines.mapped('released_qty'))
            agreement.delivered_qty = sum(lines.mapped('delivered_qty'))
            agreement.remaining_qty = sum(lines.mapped('remaining_qty'))
            committed = agreement.committed_qty
            agreement.released_percent = committed and 100.0 * agreement.released_qty / committed
            agreement.delivered_percent = committed and 100.0 * agreement.delivered_qty / committed

    @api.depends('schedule_ids.state', 'schedule_ids.date')
    def _compute_release_stats(self):
        today = fields.Date.context_today(self)
        for agreement in self:
            schedules = agreement.schedule_ids
            open_schedules = schedules.filtered(lambda s: s.state in ('scheduled', 'to_approve'))
            agreement.release_count = len(schedules)
            agreement.overdue_release_count = len(open_schedules.filtered(lambda s: s.date < today))
            agreement.approval_release_count = len(schedules.filtered(lambda s: s.state == 'to_approve'))
            agreement.next_release_date = min(open_schedules.mapped('date'), default=False)

    def _compute_is_sale_manager(self):
        is_manager = self.env.user.has_group('sales_team.group_sale_manager')
        for agreement in self:
            agreement.is_sale_manager = is_manager

    # ------------------------------------------------------------------ CRUD

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                company = self.env['res.company'].browse(vals.get('company_id')) or self.env.company
                vals['name'] = self.env['ir.sequence'].with_company(company).next_by_code(
                    'sale.blanket.order') or _('New')
        return super().create(vals_list)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_draft(self):
        if any(agreement.state != 'draft' for agreement in self):
            raise UserError(_("Only draft agreements can be deleted. Close the agreement instead."))

    def write(self, vals):
        products = self.line_ids.product_id
        res = super().write(vals)
        if {'state', 'warehouse_id', 'date_end'} & vals.keys():
            self.schedule_ids._compute_forecast_qty()
            self.env['sale.blanket.order.schedule']._refresh_orderpoints(products | self.line_ids.product_id)
        return res

    @api.constrains('line_ids', 'state')
    def _check_lines(self):
        for agreement in self.filtered(lambda a: a.state == 'confirmed'):
            if not agreement.line_ids:
                raise ValidationError(_("Agreement %s needs at least one product.", agreement.name))

    # ------------------------------------------------------------------ Actions

    def action_confirm(self):
        today = fields.Date.context_today(self)
        for agreement in self:
            if agreement.state != 'draft':
                raise UserError(_("Only draft agreements can be confirmed."))
            if not agreement.line_ids:
                raise UserError(_("Add at least one product with its committed quantity before confirming."))
            if any(line.committed_qty <= 0 for line in agreement.line_ids):
                raise UserError(_("Every product of the agreement needs a committed quantity greater than zero."))
            if agreement.date_end < today:
                raise UserError(_("The end date of %s is in the past; an expired agreement cannot be confirmed.",
                                  agreement.name))
        self.write({'state': 'confirmed'})
        return True

    def action_draft(self):
        for agreement in self:
            if agreement.state != 'confirmed':
                raise UserError(_("Only confirmed agreements can be reset to draft."))
            if agreement.sale_line_ids.filtered(lambda line: line.state != 'cancel'):
                raise UserError(_("%s already has sales orders; it cannot go back to draft.", agreement.name))
        self.schedule_ids.filtered(lambda s: s.state == 'to_approve').approval_state = 'none'
        self.write({'state': 'draft'})
        return True

    def action_close(self):
        for agreement in self:
            if agreement.state not in ('confirmed', 'expired'):
                raise UserError(_("Only confirmed or expired agreements can be closed."))
        for agreement in self:
            open_schedules = agreement.schedule_ids.filtered(
                lambda s: s.state in ('scheduled', 'to_approve', 'rejected'))
            open_schedules.write({'cancelled': True})
            agreement.message_post(body=_(
                "Agreement closed with %(remaining)s remaining of %(committed)s committed; "
                "%(count)s unreleased schedule line(s) cancelled.",
                remaining=agreement.remaining_qty, committed=agreement.committed_qty, count=len(open_schedules)))
        self.write({'state': 'closed', 'extension_date_end': False, 'extension_reason': False,
                    'extension_user_id': False})
        self.activity_unlink(['mail.mail_activity_data_todo'])
        return True

    def action_generate_schedule(self):
        self.ensure_one()
        if self.state not in ('draft', 'confirmed'):
            raise UserError(_("Release schedules can only be generated for draft or confirmed agreements."))
        return {
            'name': _("Generate Release Schedule"),
            'type': 'ir.actions.act_window',
            'res_model': 'sale.blanket.schedule.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_agreement_id': self.id},
        }

    def action_release_due(self):
        """Release every open schedule line due within the release lead days."""
        self.ensure_one()
        self._check_can_release()
        limit = fields.Date.context_today(self) + timedelta(days=self.release_lead_days)
        due = self.schedule_ids.filtered(lambda s: s.state == 'scheduled' and s.date <= limit)
        if not due:
            raise UserError(_("No scheduled release is due on or before %s.", limit))
        return due.action_release()

    def action_request_extension(self):
        self.ensure_one()
        if self.state not in ('confirmed', 'expired'):
            raise UserError(_("Only confirmed or expired agreements can be extended."))
        return {
            'name': _("Extend Agreement"),
            'type': 'ir.actions.act_window',
            'res_model': 'sale.blanket.extension.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_agreement_id': self.id},
        }

    def _apply_extension(self, date_end, reason):
        for agreement in self:
            old_end = agreement.date_end
            agreement.write({
                'date_end': date_end,
                'state': 'confirmed' if agreement.state == 'expired' else agreement.state,
                'extension_date_end': False, 'extension_reason': False, 'extension_user_id': False,
            })
            agreement.message_post(body=_(
                "Agreement extended from %(old)s to %(new)s by %(user)s. Reason: %(reason)s",
                old=old_end, new=date_end, user=self.env.user.name, reason=reason or '-'))
        self.activity_feedback(['mail.mail_activity_data_todo'], feedback=_("Extension approved"))

    def action_approve_extension(self):
        self._check_manager(_("approve an agreement extension"))
        for agreement in self:
            if not agreement.extension_date_end:
                raise UserError(_("%s has no pending extension request.", agreement.name))
            agreement._apply_extension(agreement.extension_date_end, agreement.extension_reason)
        return True

    def action_reject_extension(self):
        self._check_manager(_("reject an agreement extension"))
        for agreement in self:
            agreement.message_post(body=_("Extension to %(date)s rejected by %(user)s.",
                                          date=agreement.extension_date_end, user=self.env.user.name))
        self.write({'extension_date_end': False, 'extension_reason': False, 'extension_user_id': False})
        self.activity_feedback(['mail.mail_activity_data_todo'], feedback=_("Extension rejected"))
        return True

    def action_view_sale_orders(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('sale.action_orders')
        action.update({
            'name': _("Orders of %s", self.name),
            'domain': [('blanket_order_id', '=', self.id)],
            'context': {'create': False},
        })
        return action

    def action_view_schedule(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'incipient_sale_blanket_order.action_sale_blanket_order_schedule')
        action.update({
            'name': _("Releases of %s", self.name),
            'domain': [('agreement_id', '=', self.id)],
            'context': {'default_agreement_id': self.id, 'search_default_group_state': 0},
        })
        return action

    # ------------------------------------------------------------------ Helpers

    def _check_manager(self, what):
        if not self.env.user.has_group('sales_team.group_sale_manager'):
            raise UserError(_("Only a sales manager can %s.", what))

    def _check_can_release(self):
        today = fields.Date.context_today(self)
        for agreement in self:
            if agreement.state == 'closed':
                raise UserError(_("Agreement %s is closed: no new release can be created.", agreement.name))
            if agreement.state == 'expired' or (agreement.state == 'confirmed' and agreement.date_end < today):
                raise UserError(_(
                    "Agreement %(name)s expired on %(end)s: no new release can be created. "
                    "Request an extension or close it.", name=agreement.name, end=agreement.date_end))
            if agreement.state != 'confirmed':
                raise UserError(_("Agreement %s must be confirmed before releases can be created.", agreement.name))

    def _manager_users(self):
        group = self.env.ref('sales_team.group_sale_manager')
        users = group.sudo().all_user_ids  # sudo: salespeople cannot read companies
        return users.filtered(lambda u: not u.share and self.company_id in u.company_ids)

    def _schedule_manager_activity(self, summary, note):
        for agreement in self:
            managers = agreement._manager_users() or self.env.user
            for manager in managers[:5]:
                agreement.activity_schedule('mail.mail_activity_data_todo', summary=summary, note=note,
                                            user_id=manager.id)

    # ------------------------------------------------------------------ Crons

    @api.model
    def _cron_expire_agreements(self):
        today = fields.Date.context_today(self)
        agreements = self.search([('state', '=', 'confirmed'), ('date_end', '<', today)])
        for agreement in agreements:
            agreement.state = 'expired'
            lines = Markup('').join(
                Markup('<li>%s: %s %s remaining of %s</li>') % (line.product_id.display_name, line.remaining_qty,
                                                                 line.product_uom_id.name, line.committed_qty)
                for line in agreement.line_ids if line.remaining_qty > 0)
            note = Markup('<p>%s</p>') % _("Agreement expired on %(date)s. Close it or request an extension.",
                                           date=agreement.date_end)
            if lines:
                note += Markup('<ul>%s</ul>') % lines
            agreement.message_post(body=note, subtype_xmlid='mail.mt_note')
            if agreement.remaining_qty > 0:
                agreement.activity_schedule(
                    'mail.mail_activity_data_todo', summary=_("Agreement expired with open quantity"),
                    note=note, user_id=(agreement.user_id or self.env.user).id)
        return True

    @api.model
    def _cron_auto_release(self):
        today = fields.Date.context_today(self)
        agreements = self.search([('state', '=', 'confirmed'), ('auto_release', '=', True),
                                  ('date_end', '>=', today)])
        for agreement in agreements:
            limit = today + timedelta(days=agreement.release_lead_days)
            due = agreement.schedule_ids.filtered(lambda s: s.state == 'scheduled' and s.date <= limit)
            if due:
                due.with_context(blanket_auto_release=True)._release()
        # The planning horizon moves every day: refresh the reordering rules of agreement products.
        products = self.env['sale.blanket.order.schedule'].search([('forecast_qty', '>', 0)]).product_id
        self.env['sale.blanket.order.schedule']._refresh_orderpoints(products)
        return True

    # ------------------------------------------------------------------ Dashboard

    @api.model
    def get_dashboard_data(self):
        today = fields.Date.context_today(self)
        company = self.env.company
        Schedule = self.env['sale.blanket.order.schedule']
        horizon_end = Schedule._get_horizon_end(company)
        active = self.search([('state', '=', 'confirmed')])
        currency = company.currency_id

        def amount(agreement, value):
            return agreement.currency_id._convert(value, currency, company, today)

        upcoming = Schedule.search([('state', 'in', ('scheduled', 'to_approve')), ('date', '>=', today),
                                    ('date', '<=', today + timedelta(days=30)),
                                    ('agreement_id.state', '=', 'confirmed')], order='date, id', limit=50)
        overdue = Schedule.search([('state', 'in', ('scheduled', 'to_approve')), ('date', '<', today),
                                   ('agreement_id.state', 'in', ('confirmed', 'expired'))], order='date, id', limit=50)
        to_approve = Schedule.search_count([('state', '=', 'to_approve')])
        forecast = Schedule.search([('forecast_qty', '>', 0), ('date', '<=', horizon_end)])
        expiring = self.search([('state', '=', 'confirmed'), ('date_end', '<=', today + timedelta(days=30))])
        expired_open = self.search([('state', '=', 'expired'), ('remaining_qty', '>', 0)])

        def schedule_row(schedule):
            return {
                'id': schedule.id, 'agreement_id': schedule.agreement_id.id,
                'agreement': schedule.agreement_id.name, 'partner': schedule.partner_id.display_name,
                'product': schedule.product_id.display_name, 'date': fields.Date.to_string(schedule.date),
                'quantity': schedule.quantity, 'uom': schedule.product_uom_id.name,
                'state': schedule.state, 'days': (schedule.date - today).days,
            }

        balances = []
        for agreement in active.sorted(lambda a: a.date_end)[:15]:
            balances.append({
                'id': agreement.id, 'name': agreement.name, 'partner': agreement.partner_id.display_name,
                'date_end': fields.Date.to_string(agreement.date_end),
                'committed': agreement.committed_qty, 'released': agreement.released_qty,
                'delivered': agreement.delivered_qty, 'remaining': agreement.remaining_qty,
                'released_percent': agreement.released_percent, 'delivered_percent': agreement.delivered_percent,
                'overdue': agreement.overdue_release_count,
            })
        return {
            'currency': {'symbol': currency.symbol, 'position': currency.position,
                         'digits': currency.decimal_places},
            'horizon': company.blanket_planning_horizon,
            'horizon_end': fields.Date.to_string(horizon_end),
            'expiring_limit': fields.Date.to_string(today + timedelta(days=30)),
            'kpi': {
                'active_count': len(active),
                'committed_amount': sum(amount(a, a.amount_committed) for a in active),
                'released_amount': sum(amount(a, a.amount_released) for a in active),
                'remaining_amount': sum(amount(a, a.amount_remaining) for a in active),
                'committed_qty': sum(active.mapped('committed_qty')),
                'released_qty': sum(active.mapped('released_qty')),
                'delivered_qty': sum(active.mapped('delivered_qty')),
                'remaining_qty': sum(active.mapped('remaining_qty')),
                'upcoming_count': len(upcoming),
                'overdue_count': len(overdue),
                'to_approve_count': to_approve,
                'forecast_qty': sum(forecast.mapped('forecast_product_qty')),
                'forecast_count': len(forecast),
                'expiring_count': len(expiring),
                'expired_open_count': len(expired_open),
            },
            'balances': balances,
            'upcoming': [schedule_row(s) for s in upcoming[:10]],
            'overdue': [schedule_row(s) for s in overdue[:10]],
        }
