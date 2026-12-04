import statistics
from collections import defaultdict
from datetime import datetime, time, timedelta

import pytz
from dateutil.relativedelta import relativedelta
from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import AccessError
from odoo.fields import Command, Domain
from odoo.tools import float_round, format_date
from odoo.tools.float_utils import float_compare

from .res_company import FOLLOWUP_TYPES

# Coefficient of variation of the order intervals (standard deviation / average).
HIGH_CONFIDENCE_MAX = 0.25
MEDIUM_CONFIDENCE_MAX = 0.5


class SaleReorderPrediction(models.Model):
    _name = 'sale.reorder.prediction'
    _description = 'Reorder Prediction'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'expected_date, id'

    partner_id = fields.Many2one('res.partner', 'Customer', required=True, readonly=True, index=True,
                                 ondelete='cascade')
    product_id = fields.Many2one('product.product', required=True, readonly=True, index=True,
                                 ondelete='cascade')
    product_tmpl_id = fields.Many2one(related='product_id.product_tmpl_id')
    categ_id = fields.Many2one(related='product_id.categ_id', string='Product Category', store=True)
    uom_id = fields.Many2one(related='product_id.uom_id', string='Unit')
    company_id = fields.Many2one('res.company', required=True, readonly=True, index=True)
    user_id = fields.Many2one(
        'res.users', 'Salesperson', readonly=True, index=True, tracking=True,
        help="Receives the follow-ups: the customer's salesperson, else the leader of the sales team of the "
             'last order, else the default follow-up user of the company.')
    team_id = fields.Many2one('crm.team', 'Sales Team', readonly=True)

    order_count = fields.Integer('Orders', readonly=True,
                                 help='Order days of this product for this customer in the history window.')
    first_order_date = fields.Date('First Order', readonly=True)
    last_order_date = fields.Date('Last Order', readonly=True)
    last_order_id = fields.Many2one('sale.order', 'Last Sales Order', readonly=True)
    avg_interval = fields.Integer('Average Interval (Days)', readonly=True,
                                  help='Average number of days between orders, rounded to whole days.')
    interval_deviation = fields.Integer('Interval Deviation (Days)', readonly=True,
                                        help='Standard deviation of the intervals between orders, '
                                             'rounded to whole days.')
    interval_variation = fields.Float('Interval Variation (%)', digits=(16, 0), readonly=True,
                                      help='Standard deviation of the intervals divided by their average.')
    confidence = fields.Selection(
        [('high', 'High'), ('medium', 'Medium'), ('low', 'Low')], readonly=True,
        help='High: intervals vary by 25% or less. Medium: up to 50%. Low: irregular buyer.')
    usual_qty = fields.Float('Usual Quantity', digits='Product Unit', readonly=True,
                             help='Average quantity per order, rounded to whole units when the customer always '
                                  'orders whole units.')
    expected_date = fields.Date('Expected Order', readonly=True, index=True,
                                help='Last order date plus the average interval.')
    followup_date = fields.Date('Follow-up On', readonly=True, index=True,
                                help='Expected order date minus the follow-up lead time.')
    overdue_date = fields.Date('Overdue After', readonly=True, index=True,
                               help='Expected order date plus the overdue tolerance.')
    days_overdue = fields.Integer(compute='_compute_overdue')
    is_overdue = fields.Boolean('Overdue', compute='_compute_overdue', search='_search_is_overdue')

    state = fields.Selection(
        [('waiting', 'Waiting'), ('followup', 'Follow-up Created'), ('dismissed', 'Dismissed')],
        'Status', default='waiting', required=True, readonly=True, tracking=True,
        help='Waiting: no follow-up yet for the expected order. Follow-up Created: the salesperson was prompted. '
             'Dismissed: the salesperson recorded why the customer will not reorder this time. '
             'The status starts again from Waiting when the customer orders.')
    is_excluded = fields.Boolean('Excluded', readonly=True, index=True,
                                 help='Excluded on this line, on the customer, the product or its category.')
    manual_excluded = fields.Boolean('Excluded Manually', readonly=True, tracking=True)
    followup_type = fields.Selection(FOLLOWUP_TYPES, 'Follow-up Type', readonly=True)
    followup_created_on = fields.Date('Follow-up Created On', readonly=True)
    lead_id = fields.Many2one('crm.lead', 'Follow-up Opportunity', readonly=True, index='btree_not_null')
    sale_order_id = fields.Many2one('sale.order', 'Follow-up Quotation', readonly=True, index='btree_not_null')
    dismiss_reason_id = fields.Many2one('sale.reorder.dismiss.reason', readonly=True, tracking=True)
    dismiss_note = fields.Text(readonly=True)
    order_line_ids = fields.Many2many('sale.order.line', string='Order History', compute='_compute_order_line_ids')

    _partner_product_company_uniq = models.Constraint(
        'UNIQUE(partner_id, product_id, company_id)',
        'There is already a reorder prediction for this customer and product.',
    )

    @api.depends('partner_id', 'product_id')
    def _compute_display_name(self):
        """ Name the prediction after its customer and product. """
        for prediction in self:
            prediction.display_name = f'{prediction.partner_id.name} - {prediction.product_id.display_name}'

    @api.depends('overdue_date', 'expected_date', 'state', 'is_excluded')
    def _compute_overdue(self):
        """ Flag predictions past their overdue date that are neither dismissed nor excluded, with the days late. """
        today = fields.Date.context_today(self)
        for prediction in self:
            overdue = bool(prediction.overdue_date and prediction.overdue_date < today
                           and prediction.state != 'dismissed' and not prediction.is_excluded)
            prediction.is_overdue = overdue
            prediction.days_overdue = (today - prediction.expected_date).days if overdue else 0

    def _search_is_overdue(self, operator, value):
        """ Search the predictions that are (or are not) overdue, for the overdue list and filter. """
        if operator != 'in':
            return NotImplemented
        overdue = Domain([
            ('overdue_date', '<', fields.Date.context_today(self)),
            ('state', '!=', 'dismissed'),
            ('is_excluded', '=', False),
        ])
        return overdue if True in value else ~overdue

    def _compute_order_line_ids(self):
        """ List the confirmed order lines of this customer and product since the first order of the history. """
        with_history = self.filtered('first_order_date')
        (self - with_history).order_line_ids = False
        if not with_history:
            return
        start_dates = {
            prediction: datetime.combine(prediction.first_order_date, time.min) - timedelta(days=1)
            for prediction in with_history
        }
        # One search for all the predictions, then split the lines per prediction (same order as the search).
        lines = self.env['sale.order.line'].search(Domain.OR(
            Domain([
                ('company_id', '=', prediction.company_id.id),
                ('order_partner_id', 'child_of', prediction.partner_id.id),
                ('product_id', '=', prediction.product_id.id),
                ('state', '=', 'sale'),
                ('order_id.date_order', '>=', start_date),
            ])
            for prediction, start_date in start_dates.items()
        ), order='order_id desc')
        for prediction, start_date in start_dates.items():
            prediction.order_line_ids = lines.filtered(
                lambda line: prediction._matches_order_line(line) and line.order_id.date_order >= start_date)

    def _matches_order_line(self, line):
        """ Return whether ``line`` is of this prediction's company, product and customer (or one of its
        contacts, like the ``child_of`` operator). """
        self.ensure_one()
        if line.company_id != self.company_id or line.product_id != self.product_id:
            return False
        # Walk up the contact's parents, like ``child_of`` which resolves the hierarchy as superuser.
        partner = line.order_partner_id.sudo()  # only parent_id is read, to compare with the prediction's customer
        while partner:
            if partner.id == self.partner_id.id:
                return True
            partner = partner.parent_id
        return False

    # ------------------------------------------------------------------
    # Prediction
    # ------------------------------------------------------------------

    @api.model
    def _cron_reorder_prediction(self):
        """ Scheduled action: recalculate all predictions, then create the follow-ups that are due. """
        self._recompute_predictions()
        self._create_due_followups()

    @api.model
    def _recompute_predictions(self, company=None, partners=None, products=None):
        """ Learn the buying rhythm of every customer and product pair from the confirmed sales of the history
        window. Limited to the given company, customers (commercial entities) and products when given. """
        companies = company or self.env['res.company'].search([('active', '=', True)])
        for comp in companies:
            self._recompute_company(comp, partners, products)

    def _order_local_date(self, order):
        """ Return the date of ``order`` in the salesperson's (else the user's) timezone. """
        tz = order.user_id.tz or self.env.user.tz or 'UTC'
        return pytz.utc.localize(order.date_order).astimezone(pytz.timezone(tz)).date()

    def _recompute_company(self, company, partners=None, products=None):
        """ Recalculate the predictions of one company, removing pairs that no longer have enough orders. """
        today = fields.Date.context_today(self)
        start = today - relativedelta(months=company.reorder_history_months)
        scope = Domain('company_id', '=', company.id)
        if partners:
            scope &= Domain('partner_id', 'in', partners.commercial_partner_id.ids)
        if products:
            scope &= Domain('product_id', 'in', products.ids)
        line_domain = Domain([
            ('company_id', '=', company.id),
            ('state', '=', 'sale'),
            ('display_type', '=', False),
            ('is_downpayment', '=', False),
            ('product_id', '!=', False),
            ('order_id.date_order', '>=', datetime.combine(start, time.min) - timedelta(days=1)),
        ])
        if partners:
            line_domain &= Domain('order_partner_id', 'child_of', partners.commercial_partner_id.ids)
        if products:
            line_domain &= Domain('product_id', 'in', products.ids)
        lines = self.env['sale.order.line'].search(line_domain, order='order_id')

        # (customer, product) -> {order day: [quantity, last order of that day]}
        history = defaultdict(dict)
        for line in lines:
            if not line._is_reorder_line():
                continue
            order = line.order_id
            day = self._order_local_date(order)
            if day < start or day > today:
                continue
            qty = line.product_uom_id._compute_quantity(line.product_uom_qty, line.product_id.uom_id, round=False)
            if line.product_id.uom_id.compare(qty, 0) <= 0:
                continue
            day_data = history[order.partner_id.commercial_partner_id, line.product_id].setdefault(day, [0.0, order])
            day_data[0] += qty
            if order.date_order >= day_data[1].date_order:
                day_data[1] = order

        existing = {(p.partner_id, p.product_id): p for p in self.search(scope)}
        to_remove = self.browse()
        touched = self.browse()
        no_prediction = self.browse()
        for key, days in history.items():
            prediction = existing.pop(key, no_prediction)
            if len(days) < company.reorder_min_orders:
                to_remove |= prediction
                continue
            vals = self._prepare_prediction_values(company, *key, days)
            if prediction:
                prediction._apply_new_values(vals)
            else:
                prediction = self.with_context(mail_create_nolog=True).create(vals)
            touched |= prediction
        to_remove |= self.browse([p.id for p in existing.values()])
        to_remove.unlink()
        touched._update_exclusion()

    def _prepare_prediction_values(self, company, partner, product, days):
        """ Return the prediction values of a customer and product pair from its order days. """
        dates = sorted(days)
        intervals = [(later - earlier).days for earlier, later in zip(dates, dates[1:])]
        average = statistics.fmean(intervals)
        deviation = statistics.pstdev(intervals)
        variation = deviation / average if average else 0.0
        if variation <= HIGH_CONFIDENCE_MAX:
            confidence = 'high'
        elif variation <= MEDIUM_CONFIDENCE_MAX:
            confidence = 'medium'
        else:
            confidence = 'low'
        avg_days = int(float_round(average, precision_digits=0))
        expected = dates[-1] + timedelta(days=avg_days)
        last_order = days[dates[-1]][1]
        user, team = self._get_responsible(company, partner, last_order)
        return {
            'partner_id': partner.id,
            'product_id': product.id,
            'company_id': company.id,
            'user_id': user.id,
            'team_id': team.id,
            'order_count': len(dates),
            'first_order_date': dates[0],
            'last_order_date': dates[-1],
            'last_order_id': last_order.id,
            'avg_interval': avg_days,
            'interval_deviation': int(float_round(deviation, precision_digits=0)),
            'interval_variation': variation * 100,
            'confidence': confidence,
            'usual_qty': self._usual_quantity(product, [qty for qty, _order in days.values()]),
            'expected_date': expected,
            'followup_date': expected - timedelta(days=company.reorder_lead_days),
            'overdue_date': expected + timedelta(days=company.reorder_tolerance_days),
        }

    def _usual_quantity(self, product, quantities):
        """ Average quantity per order, in whole units when the customer always orders whole units. """
        average = sum(quantities) / len(quantities)
        if all(product.uom_id.is_zero(qty - round(qty)) for qty in quantities):
            return max(1.0, float_round(average, precision_digits=0))
        return product.uom_id.round(average)

    def _get_responsible(self, company, partner, last_order):
        """ BR-03: the customer's salesperson, else the leader of the sales team of the last order, else the
        company's default user. """
        team = last_order.team_id or partner.user_id.sale_team_id
        for user in (partner.user_id, team.user_id, company.reorder_default_user_id):
            if user and user.active and not user.share:
                return user, team
        return self.env['res.users'], team

    def _apply_new_values(self, vals):
        """ Update the prediction. A newer last order starts a new cycle: the previous follow-up is closed and
        no follow-up is created for the order the customer already placed (FR-06). """
        self.ensure_one()
        new_last = vals['last_order_date']
        new_cycle = self.last_order_date and new_last > self.last_order_date
        if new_cycle:
            vals.update(state='waiting', followup_type=False, followup_created_on=False, lead_id=False,
                        sale_order_id=False, dismiss_reason_id=False, dismiss_note=False)
            order = self.env['sale.order'].browse(vals['last_order_id'])
            self._close_followup_activities(_('The customer ordered again on %(date)s (%(order)s).',
                                              date=format_date(self.env, new_last), order=order.name))
        changed = {name: value for name, value in vals.items() if self._value_differs(name, value)}
        if changed:
            self.write(changed)
        if new_cycle:
            self.message_post(body=_(
                'The customer ordered again on %(date)s (%(order)s). Next expected order: %(expected)s, '
                'usually %(qty)s %(uom)s.',
                date=format_date(self.env, new_last), order=self.last_order_id.name,
                expected=format_date(self.env, self.expected_date), qty=self._qty_display(), uom=self.uom_id.name))

    def _value_differs(self, name, value):
        """ Return True when ``value`` differs from the stored value of field ``name``, to write only real changes. """
        field = self._fields[name]
        current = self[name]
        if field.type == 'many2one':
            return current.id != (value or False)
        if field.type == 'float':
            return float_compare(current or 0.0, value or 0.0, precision_digits=4) != 0
        return current != value

    def _update_exclusion(self):
        """ Recompute whether each prediction is excluded by itself, its customer, product or category. """
        for prediction in self:
            excluded = (prediction.manual_excluded or prediction.partner_id.reorder_excluded
                        or prediction.product_id.reorder_excluded or prediction.categ_id._is_reorder_excluded())
            if prediction.is_excluded != excluded:
                prediction.is_excluded = excluded

    def _close_followup_activities(self, feedback):
        """ Mark the open reorder activities of these predictions as done with ``feedback``. """
        activity_type = self.env.ref('incipient_crm_reorder_prediction.mail_activity_type_reorder',
                                     raise_if_not_found=False)
        activities = self.sudo().activity_ids.filtered(  # activities may be assigned to other users
            lambda a: a.activity_type_id == activity_type)
        if activities:
            activities.action_feedback(feedback=feedback)

    # ------------------------------------------------------------------
    # Follow-ups
    # ------------------------------------------------------------------

    @api.model
    def _create_due_followups(self, company=None):
        """ Create the follow-ups that are due, grouped per follow-up type, customer and responsible user. """
        today = fields.Date.context_today(self)
        companies = company or self.env['res.company'].search([('active', '=', True)])
        no_prediction = self.browse()
        due_per_company = self.search([
            ('company_id', 'in', companies.ids),
            ('state', '=', 'waiting'),
            ('is_excluded', '=', False),
            ('followup_date', '<=', today),
            ('overdue_date', '>=', today),
            ('user_id', '!=', False),
        ]).grouped('company_id')
        for comp in companies:
            predictions = due_per_company.get(comp, no_prediction)
            if comp.reorder_skip_low_confidence:
                predictions = predictions.filtered(lambda p: p.confidence != 'low')
            predictions = predictions._link_open_quotations()
            groups = defaultdict(lambda: no_prediction)
            for prediction in predictions:
                followup_type = prediction.partner_id.reorder_followup_type or comp.reorder_followup_type
                groups[followup_type, prediction.partner_id, prediction.user_id] |= prediction
            for (followup_type, _partner, _user), group in groups.items():
                if followup_type == 'activity':
                    for prediction in group:
                        prediction._create_followup_activity()
                elif followup_type == 'opportunity':
                    group._create_followup_opportunity()
                else:
                    group._create_followup_quotation()
                group.write({'state': 'followup', 'followup_type': followup_type, 'followup_created_on': today})

    def _link_open_quotations(self):
        """ Skip the pairs a quotation is already being prepared for since the last order. Returns the others. """
        remaining = self.browse()
        since = {prediction: datetime.combine(prediction.last_order_date, time.min) for prediction in self}
        # One search for all the predictions, newest line first, then take each prediction's first match.
        open_lines = self.env['sale.order.line'].search(Domain.OR(
            Domain([
                ('company_id', '=', prediction.company_id.id),
                ('order_partner_id', 'child_of', prediction.partner_id.id),
                ('product_id', '=', prediction.product_id.id),
                ('state', 'in', ('draft', 'sent')),
                ('order_id.date_order', '>=', since_date),
            ])
            for prediction, since_date in since.items()
        ), order='id desc') if self else self.env['sale.order.line']
        for prediction in self:
            line = next((
                open_line for open_line in open_lines
                if prediction._matches_order_line(open_line) and open_line.order_id.date_order >= since[prediction]
            ), self.env['sale.order.line'])
            if not line:
                remaining |= prediction
                continue
            prediction.write({'state': 'followup', 'followup_type': 'quotation', 'sale_order_id': line.order_id.id,
                              'followup_created_on': fields.Date.context_today(self)})
            prediction.message_post(body=_('Quotation %(order)s already covers this reorder: no new follow-up.',
                                           order=line.order_id._get_html_link()))
        return remaining

    def _qty_display(self):
        """ Return the usual quantity without trailing zeros, for summaries and notes. """
        self.ensure_one()
        return f'{self.usual_qty:,.2f}'.rstrip('0').rstrip('.')

    def _followup_summary(self):
        """ Return the follow-up summary: product and usual quantity. """
        self.ensure_one()
        return _('Reorder: %(product)s (%(qty)s %(uom)s)',
                 product=self.product_id.display_name, qty=self._qty_display(), uom=self.uom_id.name)

    def _followup_note(self):
        """ Return an HTML table of the products the customer is expected to reorder, for follow-up notes. """
        rows = Markup('').join(Markup(
            '<tr><td>%s</td><td style="text-align:right">%s %s</td><td>%s</td><td>%s</td></tr>') % (
                prediction.product_id.display_name, prediction._qty_display(), prediction.uom_id.name,
                format_date(self.env, prediction.expected_date),
                _('every %(days)s days', days=prediction.avg_interval),
        ) for prediction in self)
        intro = _('%(customer)s is expected to reorder soon:', customer=self[:1].partner_id.name)
        return Markup(
            '<p>%s</p><table class="table table-sm"><thead><tr><th>%s</th><th style="text-align:right">%s</th>'
            '<th>%s</th><th>%s</th></tr></thead><tbody>%s</tbody></table>'
        ) % (intro, _('Product'), _('Usual Quantity'), _('Expected Order'), _('Rhythm'), rows)

    def _create_followup_activity(self):
        """ Schedule a reorder activity on the prediction for the responsible user. """
        self.ensure_one()
        self.activity_schedule(
            'incipient_crm_reorder_prediction.mail_activity_type_reorder',
            date_deadline=fields.Date.context_today(self),
            summary=self._followup_summary(),
            note=self._followup_note(),
            user_id=self.user_id.id,
        )

    def _expected_amount(self, prediction):
        """ Return the expected revenue of ``prediction``: usual quantity at the customer's pricelist price. """
        company = prediction.company_id
        pricelist = prediction.partner_id.with_company(company).property_product_pricelist
        if not pricelist:
            return prediction.product_id.lst_price * prediction.usual_qty
        price = pricelist._get_product_price(prediction.product_id, prediction.usual_qty)
        return pricelist.currency_id._convert(price * prediction.usual_qty, company.currency_id, company,
                                              fields.Date.context_today(self))

    def _create_followup_opportunity(self):
        """ Create one follow-up opportunity for these predictions of a customer, with a reorder activity. """
        first = self[:1]
        name = (self._followup_summary() if len(self) == 1
                else _('Reorder: %(count)s products', count=len(self)))
        lead_vals = {
            'name': f'{name} - {first.partner_id.name}',
            'type': 'opportunity',
            'partner_id': first.partner_id.id,
            'user_id': first.user_id.id,
            'company_id': first.company_id.id,
            'expected_revenue': sum(self._expected_amount(p) for p in self),
            'date_deadline': min(self.mapped('expected_date')),
            'description': self._followup_note(),
        }
        if first.team_id:
            lead_vals['team_id'] = first.team_id.id
        lead = self.env['crm.lead'].with_company(first.company_id).create(lead_vals)
        self.lead_id = lead
        lead.activity_schedule(
            'incipient_crm_reorder_prediction.mail_activity_type_reorder',
            date_deadline=fields.Date.context_today(self),
            summary=name, note=self._followup_note(), user_id=first.user_id.id)
        for prediction in self:
            prediction.message_post(body=_('Follow-up opportunity created: %(lead)s', lead=lead._get_html_link()))
        return lead

    def _prepare_quotation_values(self):
        """ Return the values of a quotation for these predictions' products at their usual quantities. """
        first = self[:1]
        vals = {
            'partner_id': first.partner_id.id,
            'user_id': first.user_id.id,
            'company_id': first.company_id.id,
            'origin': _('Reorder Prediction'),
            'order_line': [Command.create({'product_id': p.product_id.id, 'product_uom_qty': p.usual_qty})
                           for p in self],
        }
        if first.team_id:
            vals['team_id'] = first.team_id.id
        return vals

    def _create_followup_quotation(self):
        """ Create one draft follow-up quotation for these predictions of a customer, with a reorder activity. """
        first = self[:1]
        order = self.env['sale.order'].with_company(first.company_id).create(self._prepare_quotation_values())
        self.sale_order_id = order
        order.activity_schedule(
            'incipient_crm_reorder_prediction.mail_activity_type_reorder',
            date_deadline=fields.Date.context_today(self),
            summary=self._followup_summary() if len(self) == 1 else _('Reorder: %(count)s products',
                                                                      count=len(self)),
            note=self._followup_note(), user_id=first.user_id.id)
        order.message_post(body=self._followup_note())
        for prediction in self:
            prediction.message_post(body=_('Draft quotation created: %(order)s', order=order._get_html_link()))
        return order

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def action_run_now(self):
        """ Recalculate all predictions and create the due follow-ups now (sales administrators only). """
        if not self.env.user.has_group('sales_team.group_sale_manager'):
            raise AccessError(_('Only sales administrators can update all reorder predictions.'))
        self.env['sale.reorder.prediction'].sudo()._cron_reorder_prediction()  # managers only (checked above)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'type': 'success',
                'message': _('Predictions updated and due follow-ups created.'),
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }

    def action_create_quotation(self):
        """ Turn the follow-up into a quotation for this product at the usual quantity. """
        self.ensure_one()
        order = self.sale_order_id
        if not order or order.state not in ('draft', 'sent'):
            order = self.env['sale.order'].with_company(self.company_id).create(self._prepare_quotation_values())
            if self.lead_id:
                order.opportunity_id = self.lead_id
            followup_vals = {'sale_order_id': order.id,
                             'followup_created_on': self.followup_created_on or fields.Date.context_today(self)}
            self.sudo().write(followup_vals)  # readonly workflow fields; the prediction was read under record rules
            if self.state == 'waiting':
                self.sudo().write({'state': 'followup', 'followup_type': 'quotation'})  # readonly workflow fields
            self.message_post(body=_('Quotation created: %(order)s', order=order._get_html_link()))
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'sale.order',
            'res_id': order.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
        }

    def action_dismiss(self):
        """ Open the wizard to dismiss the selected reorders with a reason. """
        return {
            'type': 'ir.actions.act_window',
            'name': _('Dismiss Reorder'),
            'res_model': 'sale.reorder.dismiss',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_prediction_ids': self.ids},
        }

    def action_reopen(self):
        """ Put dismissed predictions back to waiting for the next follow-up. """
        self.sudo().write({  # readonly workflow fields, only changed through this button
            'state': 'waiting', 'dismiss_reason_id': False, 'dismiss_note': False,
            'followup_type': False, 'followup_created_on': False})

    def action_exclude(self):
        """ Exclude these predictions manually and close their open reorder activities. """
        self.sudo().write({'manual_excluded': True})  # readonly field, only changed through this button
        self._update_exclusion()
        self._close_followup_activities(_('Excluded from reorder prediction.'))

    def action_include(self):
        """ Include manually excluded predictions again. """
        self.sudo().write({'manual_excluded': False})  # readonly field, only changed through this button
        self._update_exclusion()

    def action_view_orders(self):
        """ Open the confirmed orders this prediction learnt from. """
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Orders of %s', self.display_name),
            'res_model': 'sale.order',
            'view_mode': 'list,form',
            'domain': [('id', 'in', self.order_line_ids.order_id.ids)],
            'context': {'create': False},
        }

    def action_view_lead(self):
        """ Open the follow-up opportunity of this prediction. """
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'res_model': 'crm.lead', 'res_id': self.lead_id.id,
            'view_mode': 'form', 'views': [(False, 'form')],
        }

    def action_view_quotation(self):
        """ Open the follow-up quotation of this prediction. """
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'res_model': 'sale.order', 'res_id': self.sale_order_id.id,
            'view_mode': 'form', 'views': [(False, 'form')],
        }
