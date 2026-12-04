from collections import defaultdict
from datetime import datetime, time, timedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.fields import Command, Domain

FORECAST_STATES = ('scheduled', 'to_approve', 'quotation')


class SaleBlanketOrderSchedule(models.Model):
    _name = 'sale.blanket.order.schedule'
    _description = 'Sales Agreement Release'
    _order = 'date, agreement_id, id'
    _rec_name = 'date'
    _check_company_auto = True

    agreement_id = fields.Many2one('sale.blanket.order', string="Agreement", required=True, ondelete='cascade',
                                   index=True)
    agreement_line_id = fields.Many2one(
        'sale.blanket.order.line', string="Agreement Product", required=True, ondelete='cascade', index=True,
        domain="[('agreement_id', '=', agreement_id)]")
    company_id = fields.Many2one(related='agreement_id.company_id', store=True, index=True)
    partner_id = fields.Many2one(related='agreement_id.partner_id', store=True, string="Customer")
    user_id = fields.Many2one(related='agreement_id.user_id', store=True, string="Salesperson")
    warehouse_id = fields.Many2one(related='agreement_id.warehouse_id', store=True, string="Warehouse")
    agreement_state = fields.Selection(related='agreement_id.state', store=True, string="Agreement Status")
    product_id = fields.Many2one(related='agreement_line_id.product_id', store=True, index=True, string="Product")
    product_uom_id = fields.Many2one(related='agreement_line_id.product_uom_id', string="Unit")
    price_unit = fields.Float(related='agreement_line_id.price_unit', string="Agreed Price")
    currency_id = fields.Many2one(related='agreement_id.currency_id')
    date = fields.Date(string="Release Date", required=True, index=True)
    quantity = fields.Float(string="Quantity", digits='Product Unit', required=True)
    note = fields.Char(string="Note")

    approval_state = fields.Selection([
        ('none', 'Not Required'),
        ('to_approve', 'To Approve'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
    ], default='none', required=True, copy=False)
    approval_reason = fields.Char(string="Approval Note", copy=False)
    cancelled = fields.Boolean(copy=False)
    sale_line_id = fields.Many2one('sale.order.line', string="Order Line", copy=False, index='btree_not_null',
                                   ondelete='set null', readonly=True)
    sale_order_id = fields.Many2one(related='sale_line_id.order_id', store=True, string="Sales Order")
    sale_state = fields.Selection(related='sale_line_id.state', string="Order Status")
    state = fields.Selection([
        ('scheduled', 'Scheduled'),
        ('to_approve', 'Waiting Approval'),
        ('rejected', 'Rejected'),
        ('quotation', 'Quotation'),
        ('ordered', 'Sales Order'),
        ('cancelled', 'Cancelled'),
    ], compute='_compute_state', store=True, index=True, string="Status")
    forecast_qty = fields.Float(
        compute='_compute_forecast_qty', store=True, digits='Product Unit', string="Forecast Demand",
        help="Quantity of this release still passed to planning as forecast demand: the release is not "
             "yet a confirmed sales order and is not covered by normal orders consuming the agreement.")
    forecast_product_qty = fields.Float(
        compute='_compute_forecast_qty', store=True, digits='Product Unit', string="Forecast (Product Unit)")
    is_overdue = fields.Boolean(compute='_compute_is_overdue', search='_search_is_overdue', string="Overdue")

    # ------------------------------------------------------------------ Computes

    @api.depends('cancelled', 'approval_state', 'sale_line_id', 'sale_line_id.state')
    def _compute_state(self):
        for schedule in self:
            sale_state = schedule.sale_line_id.state
            if schedule.cancelled:
                schedule.state = 'cancelled'
            elif schedule.sale_line_id and sale_state != 'cancel':
                schedule.state = 'quotation' if sale_state in ('draft', 'sent') else 'ordered'
            elif schedule.approval_state == 'to_approve':
                schedule.state = 'to_approve'
            elif schedule.approval_state == 'rejected':
                schedule.state = 'rejected'
            else:
                schedule.state = 'scheduled'

    @api.depends('state', 'quantity', 'date', 'agreement_id.state', 'agreement_line_id.normal_order_qty',
                 'agreement_line_id.product_uom_id', 'agreement_line_id.schedule_ids.state',
                 'agreement_line_id.schedule_ids.quantity', 'agreement_line_id.schedule_ids.date')
    def _compute_forecast_qty(self):
        for schedule in self:
            line = schedule.agreement_line_id
            if (schedule.agreement_id.state != 'confirmed' or schedule.state not in FORECAST_STATES
                    or not line):
                schedule.forecast_qty = schedule.forecast_product_qty = 0.0
                continue
            # Normal orders consuming the agreement cover the earliest open releases first (BR-07).
            covered = line.normal_order_qty
            forecast = 0.0
            for sibling in line.schedule_ids.filtered(lambda s: s.state in FORECAST_STATES).sorted(
                    lambda s: (s.date, s.id or 0)):
                take = min(max(covered, 0.0), sibling.quantity)
                covered -= take
                if sibling == schedule:
                    forecast = sibling.quantity - take
                    break
            schedule.forecast_qty = forecast
            schedule.forecast_product_qty = line.product_uom_id._compute_quantity(
                forecast, line.product_id.uom_id, round=False) if forecast else 0.0

    def _compute_is_overdue(self):
        today = fields.Date.context_today(self)
        for schedule in self:
            schedule.is_overdue = schedule.state in ('scheduled', 'to_approve') and schedule.date < today

    def _search_is_overdue(self, operator, value):
        if operator not in ('in', 'not in'):
            return NotImplemented
        domain = Domain([('state', 'in', ('scheduled', 'to_approve')),
                         ('date', '<', fields.Date.context_today(self))])
        return domain if (operator == 'in') == (True in value) else ~domain

    @api.depends('date', 'product_id', 'quantity')
    def _compute_display_name(self):
        for schedule in self:
            schedule.display_name = '%s - %s (%s)' % (
                schedule.date or '', schedule.product_id.display_name or '', schedule.quantity)

    # ------------------------------------------------------------------ Constraints / CRUD

    @api.constrains('date', 'quantity', 'agreement_line_id', 'agreement_id')
    def _check_schedule(self):
        for schedule in self:
            agreement = schedule.agreement_id
            if schedule.agreement_line_id.agreement_id != agreement:
                raise ValidationError(_("The release product must belong to the same agreement."))
            if schedule.quantity <= 0:
                raise ValidationError(_("Release quantities must be greater than zero."))
            if not (agreement.date_start <= schedule.date <= agreement.date_end):
                raise ValidationError(_(
                    "Release date %(date)s is outside the agreement validity (%(start)s - %(end)s).",
                    date=schedule.date, start=agreement.date_start, end=agreement.date_end))

    @api.model_create_multi
    def create(self, vals_list):
        agreements = self.env['sale.blanket.order'].browse(
            [vals['agreement_id'] for vals in vals_list if vals.get('agreement_id')])
        if any(agreement.state in ('expired', 'closed') for agreement in agreements):
            raise UserError(_("Releases cannot be added to an expired or closed agreement."))
        schedules = super().create(vals_list)
        self._refresh_orderpoints(schedules.product_id)
        return schedules

    def write(self, vals):
        locked = {'date', 'quantity', 'agreement_line_id', 'agreement_id'} & vals.keys()
        if locked and any(s.state in ('quotation', 'ordered', 'cancelled') for s in self):
            raise UserError(_("Released or cancelled releases cannot be changed; edit the sales order instead."))
        products = self.product_id
        res = super().write(vals)
        if locked or {'cancelled', 'approval_state', 'sale_line_id'} & vals.keys():
            self._refresh_orderpoints(products | self.product_id)
        return res

    @api.ondelete(at_uninstall=False)
    def _unlink_except_released(self):
        if any(s.state in ('quotation', 'ordered') for s in self):
            raise UserError(_("Released schedule lines cannot be deleted; cancel the sales order first."))

    def unlink(self):
        products = self.product_id
        res = super().unlink()
        self._refresh_orderpoints(products)
        return res

    # ------------------------------------------------------------------ Release

    def _check_release_allowed(self, states=('scheduled',)):
        self.agreement_id._check_can_release()
        for schedule in self:
            if schedule.state not in states:
                raise UserError(_("Release %(release)s is %(state)s and cannot be released.",
                                  release=schedule.display_name,
                                  state=dict(self._fields['state']._description_selection(self.env))[schedule.state]))
            if schedule.date > schedule.agreement_id.date_end:
                raise UserError(_("Release %s is dated after the agreement end date.", schedule.display_name))

    def _get_over_release(self):
        """Releases that would take the agreement line beyond its remaining committed quantity (FR-05)."""
        over = self.browse()
        for line, schedules in self.grouped('agreement_line_id').items():
            remaining = line.remaining_qty
            rounding = line.product_uom_id
            for schedule in schedules.sorted(lambda s: (s.date, s.id)):
                if rounding.compare(schedule.quantity, remaining) > 0:
                    over |= schedule
                else:
                    remaining -= schedule.quantity
        return over

    def action_release(self):
        """Button: release the selected scheduled lines as quotations at the agreed price."""
        schedules = self.filtered(lambda s: s.state == 'scheduled') if len(self) > 1 else self
        if not schedules:
            raise UserError(_("Select at least one scheduled release."))
        schedules._check_release_allowed()
        over = schedules._get_over_release()
        if over:
            wizard = self.env['sale.blanket.release.wizard'].create({
                'schedule_ids': [Command.set(schedules.ids)],
                'over_schedule_ids': [Command.set(over.ids)],
            })
            return {
                'name': _("Release Exceeds Remaining Quantity"),
                'type': 'ir.actions.act_window',
                'res_model': 'sale.blanket.release.wizard',
                'res_id': wizard.id,
                'view_mode': 'form',
                'target': 'new',
            }
        orders = schedules._create_release_orders()
        return orders._blanket_open_action()

    def _release(self):
        """Release without user interaction (scheduled job): over-releases wait for manager approval."""
        self._check_release_allowed()
        over = self._get_over_release()
        if over:
            over._request_approval(_("Automatic release exceeds the remaining committed quantity."))
        return (self - over)._create_release_orders()

    def _request_approval(self, reason=False):
        self.write({'approval_state': 'to_approve', 'approval_reason': reason or False})
        for agreement, schedules in self.grouped('agreement_id').items():
            details = Markup('').join(
                Markup('<li>%s: %s %s on %s (remaining %s)</li>') % (
                    s.product_id.display_name, s.quantity, s.product_uom_id.name, s.date,
                    s.agreement_line_id.remaining_qty)
                for s in schedules)
            note = Markup('%s<ul>%s</ul>') % (
                _("Release(s) exceed the remaining committed quantity and need sales manager approval:"), details)
            if reason:
                note += Markup('<p>%s</p>') % _("Reason: %s", reason)
            agreement.message_post(body=note)
            agreement._schedule_manager_activity(_("Approve over-release"), note)

    def action_approve_release(self):
        self.agreement_id._check_manager(_("approve a release above the committed quantity"))
        schedules = self.filtered(lambda s: s.state == 'to_approve')
        if not schedules:
            raise UserError(_("Select releases waiting for approval."))
        schedules._check_release_allowed(states=('to_approve',))
        schedules.write({'approval_state': 'approved'})
        orders = schedules._create_release_orders()
        for agreement in schedules.agreement_id:
            agreement.message_post(body=_("Over-release approved by %s.", self.env.user.name))
            agreement.activity_feedback(['mail.mail_activity_data_todo'], feedback=_("Over-release approved"))
        return orders._blanket_open_action()

    def action_reject_release(self):
        self.agreement_id._check_manager(_("reject a release"))
        schedules = self.filtered(lambda s: s.state == 'to_approve')
        if not schedules:
            raise UserError(_("Select releases waiting for approval."))
        schedules.write({'approval_state': 'rejected'})
        for agreement in schedules.agreement_id:
            agreement.message_post(body=_("Over-release rejected by %s.", self.env.user.name))
            agreement.activity_feedback(['mail.mail_activity_data_todo'], feedback=_("Over-release rejected"))
        return True

    def action_reset(self):
        schedules = self.filtered(lambda s: s.state == 'rejected')
        schedules.write({'approval_state': 'none', 'approval_reason': False})
        return True

    def _prepare_release_order_values(self, agreement, date):
        values = {
            'partner_id': agreement.partner_id.id,
            'company_id': agreement.company_id.id,
            'user_id': agreement.user_id.id,
            'team_id': agreement.team_id.id,
            'client_order_ref': agreement.client_order_ref,
            'origin': agreement.name,
            'warehouse_id': agreement.warehouse_id.id,
            'commitment_date': datetime.combine(date, time(12, 0)),
            'order_line': [Command.create(schedule._prepare_release_line_values()) for schedule in self],
        }
        if agreement.pricelist_id:
            values['pricelist_id'] = agreement.pricelist_id.id
        if agreement.payment_term_id:
            values['payment_term_id'] = agreement.payment_term_id.id
        return values

    def _prepare_release_line_values(self):
        self.ensure_one()
        line = self.agreement_line_id
        return {
            'product_id': line.product_id.id,
            'product_uom_qty': self.quantity,
            'product_uom_id': line.product_uom_id.id,
            'blanket_line_id': line.id,
            'blanket_schedule_id': self.id,
        }

    def _create_release_orders(self):
        """One quotation per agreement and release date, at the agreed price (BR-01, BR-05)."""
        orders = self.env['sale.order']
        groups = defaultdict(lambda: self.browse())
        for schedule in self.sorted(lambda s: (s.date, s.id)):
            groups[(schedule.agreement_id, schedule.date)] |= schedule
        for (agreement, date), schedules in groups.items():
            order = self.env['sale.order'].with_company(agreement.company_id).create(
                schedules._prepare_release_order_values(agreement, date))
            for sale_line in order.order_line:
                sale_line.blanket_schedule_id.sale_line_id = sale_line
            order.message_post_with_source(
                'mail.message_origin_link', render_values={'self': order, 'origin': agreement},
                subtype_xmlid='mail.mt_note')
            agreement.message_post(body=_("Release quotation %(order)s created for %(date)s.",
                                          order=order._get_html_link(), date=date))
            orders |= order
        return orders

    # ------------------------------------------------------------------ Planning

    @api.model
    def _get_horizon_end(self, company=None):
        """Last day of the planning horizon: a 90-day horizon on 1 Jan covers 1 Jan - 31 Mar."""
        company = company or self.env.company
        return fields.Date.context_today(self) + timedelta(days=max(company.blanket_planning_horizon, 1) - 1)

    @api.model
    def _get_forecast_demand(self, products, date_to=None):
        """Forecast demand per (product, warehouse) from unreleased releases up to `date_to` (FR-06)."""
        if not products:
            return {}
        domain = [('product_id', 'in', products.ids), ('forecast_product_qty', '>', 0),
                  ('agreement_state', '=', 'confirmed')]
        if date_to:
            domain.append(('date', '<=', date_to))
        result = defaultdict(float)
        for product, warehouse, qty in self.sudo()._read_group(  # sudo: cross-user demand
                domain, ['product_id', 'warehouse_id'], ['forecast_product_qty:sum']):
            result[(product.id, warehouse.id)] += qty
        return result

    @api.model
    def _refresh_orderpoints(self, products):
        """Recompute the stored quantity to order of the reordering rules of `products`."""
        products = products.filtered(lambda p: p.is_storable)
        if not products:
            return
        orderpoints = self.env['stock.warehouse.orderpoint'].sudo().search(  # sudo: cross-user orderpoints
            [('product_id', 'in', products.ids)])
        if orderpoints:
            self.env.add_to_compute(orderpoints._fields['qty_to_order_computed'], orderpoints)

    @api.model
    def action_open_forecast(self):
        """Forecast demand inside the company planning horizon."""
        action = self.env['ir.actions.act_window']._for_xml_id(
            'incipient_sale_blanket_order.action_sale_blanket_order_forecast')
        horizon_end = self._get_horizon_end()
        action['domain'] = [('forecast_qty', '>', 0), ('agreement_state', '=', 'confirmed'),
                            ('date', '<=', fields.Date.to_string(horizon_end))]
        action['display_name'] = _("Agreement Forecast Demand (until %s)", horizon_end)
        return action

    def action_open_order(self):
        self.ensure_one()
        return self.sale_order_id._blanket_open_action()
