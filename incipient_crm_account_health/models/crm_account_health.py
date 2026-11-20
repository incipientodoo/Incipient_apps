from collections import defaultdict

from dateutil.relativedelta import relativedelta
from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import AccessError
from odoo.tools import float_round, format_amount

BANDS = [('at_risk', 'At risk'), ('watch', 'Watch'), ('healthy', 'Healthy')]
BAND_RANK = {'healthy': 2, 'watch': 1, 'at_risk': 0}
FACTORS = [
    ('frequency', 'Order Rhythm'),
    ('spend', 'Spend Trend'),
    ('overdue', 'Overdue Invoices'),
    ('tickets', 'Support Tickets'),
]


class CrmAccountHealth(models.Model):
    _name = 'crm.account.health'
    _description = 'Account Health'
    _order = 'score, revenue_at_risk desc, id'
    _rec_name = 'partner_id'

    partner_id = fields.Many2one('res.partner', string='Customer', required=True, index=True, ondelete='cascade',
                                 domain="[('parent_id', '=', False)]")
    company_id = fields.Many2one('res.company', required=True, index=True,
                                 default=lambda self: self.env.company)
    currency_id = fields.Many2one(related='company_id.currency_id')
    user_id = fields.Many2one('res.users', string='Account Manager', index=True,
                              help="The customer's salesperson, else the salesperson of the latest order, "
                                   "else the leader of its sales team.")
    active = fields.Boolean(default=True)
    state = fields.Selection([
        ('scored', 'Scored'),
        ('insufficient', 'Not enough history'),
        ('inactive', 'No recent sales'),
    ], string='Status', required=True, default='scored', index=True)
    score = fields.Integer('Health Score', aggregator='avg')
    band = fields.Selection(BANDS, index=True, group_expand=True)
    previous_score = fields.Integer(aggregator=False)
    previous_band = fields.Selection(BANDS)
    score_change = fields.Integer('Change', aggregator=False,
                                  help='Score difference with the previous calculation.')
    trend = fields.Selection([('up', 'Improving'), ('stable', 'Stable'), ('down', 'Declining'), ('new', 'New')],
                             default='new')
    last_computed = fields.Datetime('Last Calculated', readonly=True)
    main_reasons = fields.Text(readonly=True)

    order_count = fields.Integer('Orders (look-back)')
    last_order_date = fields.Date('Last Order')
    days_since_last_order = fields.Integer(aggregator='avg')
    avg_order_interval = fields.Float('Usual Order Interval (days)', digits=(16, 1), aggregator='avg')
    spend_current = fields.Monetary('Spend (recent period)')
    spend_previous = fields.Monetary('Spend (comparison period)')
    overdue_amount = fields.Monetary()
    overdue_days = fields.Integer('Days Overdue (oldest)', aggregator='max')
    open_ticket_count = fields.Integer('Open Tickets')
    complaint_count = fields.Integer('Open Complaints')
    revenue_12m = fields.Monetary('Revenue (look-back)')
    revenue_at_risk = fields.Monetary('Revenue at Risk', compute='_compute_revenue_at_risk', store=True,
                                      help='Look-back revenue of customers in the Watch or At risk band.')

    history_ids = fields.One2many('crm.account.health.history', 'health_id')
    last_history_id = fields.Many2one('crm.account.health.history', string='Last Calculation', readonly=True)
    factor_ids = fields.One2many(related='last_history_id.factor_ids', string='Factor Breakdown')
    history_count = fields.Integer(compute='_compute_history_count')

    _partner_company_uniq = models.Constraint(
        'UNIQUE(partner_id, company_id)', 'A customer can only have one health record per company.')

    @api.depends('state', 'band', 'revenue_12m')
    def _compute_revenue_at_risk(self):
        """Count the look-back revenue as at risk only for scored customers in the Watch or At risk band."""
        for health in self:
            at_risk = health.state == 'scored' and health.band in ('watch', 'at_risk')
            health.revenue_at_risk = health.revenue_12m if at_risk else 0.0

    def _compute_history_count(self):
        """Count the stored health calculations of each record for the History smart button."""
        counts = dict(self.env['crm.account.health.history']._read_group(
            [('health_id', 'in', self.ids)], ['health_id'], ['__count']))
        for health in self:
            health.history_count = counts.get(health, 0)

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def action_recompute(self):
        """Recalculate the health of the selected customers, per company, after checking read access."""
        self.check_access('read')
        for company, records in self.grouped('company_id').items():
            self._compute_health_scores(company, records.partner_id)
        return True

    def action_recompute_all(self):
        """Recalculate every customer of the allowed companies, whatever records are selected."""
        if not self.env.user.has_group('sales_team.group_sale_manager'):
            raise AccessError(_('Only sales administrators can recalculate every customer.'))
        self._compute_health_scores(self.env.companies)
        return {'type': 'ir.actions.client', 'tag': 'soft_reload'}

    def action_view_history(self):
        """Open the calculation history of this customer's health."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Health History: %s', self.partner_id.display_name),
            'res_model': 'crm.account.health.history',
            'view_mode': 'list,graph,form',
            'domain': [('health_id', '=', self.id)],
            'context': {'create': False},
        }

    def action_open_partner(self):
        """Open the customer form of this health record."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'res.partner',
            'res_id': self.partner_id.id,
            'view_mode': 'form',
        }

    @api.model
    def _cron_compute_health(self):
        """Scheduled action: recalculate the health of every customer in every company."""
        Company = self.env['res.company']
        # every company is scored; prefetch the health settings the calculation reads for each of them
        health_settings = [fname for fname in Company._fields if fname.startswith('health_')]
        self._compute_health_scores(Company.search_fetch([], health_settings))

    # ------------------------------------------------------------------
    # Calculation
    # ------------------------------------------------------------------

    @api.model
    def _health_helpdesk_available(self):
        """Return True when Helpdesk is installed, so the support tickets factor can be used."""
        return 'helpdesk.ticket' in self.env

    @api.model
    def _band_for_score(self, score, company):
        """Return the health band of ``score`` according to the company's Healthy and Watch thresholds."""
        if score >= company.health_band_healthy:
            return 'healthy'
        if score >= company.health_band_watch:
            return 'watch'
        return 'at_risk'

    @api.model
    def _compute_health_scores(self, companies, partners=None):
        """Score the commercial partners with confirmed sales in each company's look-back window.

        :param companies: res.company recordset to score
        :param partners: optional res.partner recordset limiting the calculation to these customers
        """
        Health = self.sudo()  # no group may create health records; the scoring engine writes them for everyone
        for company in companies:
            Health.with_company(company)._compute_company_health(company, partners)
        return True

    def _compute_company_health(self, company, partners=None):
        """Score every customer of ``company`` with sales in the look-back window and mark the others inactive."""
        today = fields.Date.context_today(self)
        start = today - relativedelta(months=company.health_lookback_months)
        commercial = partners.commercial_partner_id if partners else None

        orders_by_partner = self._health_fetch_orders(company, start, today, commercial)
        seasonal_partners = self.env['res.partner'].browse(
            [p.id for p in orders_by_partner if p.health_seasonal])
        last_year = self._health_fetch_last_year_spend(company, today, seasonal_partners)
        candidates = self.env['res.partner'].browse([p.id for p in orders_by_partner])
        overdue = self._health_fetch_overdue(company, today, candidates)
        tickets = self._health_fetch_tickets(company, candidates)

        existing = self.with_context(active_test=False).search([('company_id', '=', company.id)] + (
            [('partner_id', 'in', commercial.ids)] if commercial is not None else []))
        existing_by_partner = {health.partner_id: health for health in existing}

        for partner, orders in orders_by_partner.items():
            health = existing_by_partner.pop(partner, None) or self.create(
                {'partner_id': partner.id, 'company_id': company.id})
            values = self._health_evaluate(company, today, partner, orders, last_year.get(partner),
                                           overdue.get(partner), tickets.get(partner))
            health._health_apply(values)

        # Customers without sales in the look-back window are no longer scored.
        stale = self.browse([h.id for h in existing_by_partner.values() if h.state != 'inactive' or not h.active])
        if stale:
            stale.write({'state': 'inactive', 'active': True, 'band': False, 'trend': 'new',
                         'score_change': 0, 'last_computed': fields.Datetime.now(), 'order_count': 0,
                         'revenue_12m': 0.0, 'main_reasons': _('No confirmed sales in the look-back window.')})

    def _health_fetch_orders(self, company, start, today, commercial=None):
        """Return the confirmed orders of the look-back window per commercial partner, amounts in company currency."""
        domain = [('state', '=', 'sale'), ('company_id', '=', company.id),
                  ('date_order', '>=', fields.Datetime.to_datetime(start)),
                  ('date_order', '<', fields.Datetime.to_datetime(today + relativedelta(days=1)))]
        if commercial is not None:
            domain.append(('partner_id', 'child_of', commercial.ids))
        orders = self.env['sale.order'].search_fetch(
            domain, ['partner_id', 'date_order', 'amount_untaxed', 'currency_id', 'user_id', 'team_id'],
            order='date_order')
        result = defaultdict(list)
        for order in orders:
            result[order.partner_id.commercial_partner_id].append({
                'date': order.date_order.date(),
                'amount': self._health_to_company_currency(order, company),
                'user': order.user_id,
                'team': order.team_id,
            })
        return result

    def _health_fetch_last_year_spend(self, company, today, partners):
        """Return the spend of seasonal customers in the same spend period one year ago, per commercial partner."""
        if not partners:
            return {}
        period = company.health_spend_period_days
        end = today - relativedelta(years=1)
        begin = end - relativedelta(days=period)
        orders = self.env['sale.order'].search_fetch([
            ('state', '=', 'sale'), ('company_id', '=', company.id), ('partner_id', 'child_of', partners.ids),
            ('date_order', '>=', fields.Datetime.to_datetime(begin + relativedelta(days=1))),
            ('date_order', '<', fields.Datetime.to_datetime(end + relativedelta(days=1))),
        ], ['partner_id', 'date_order', 'amount_untaxed', 'currency_id'])
        spend = defaultdict(float)
        for order in orders:
            spend[order.partner_id.commercial_partner_id] += self._health_to_company_currency(order, company)
        return spend

    def _health_to_company_currency(self, order, company):
        """Return the untaxed amount of ``order`` converted to the company currency at the order date."""
        if order.currency_id == company.currency_id:
            return order.amount_untaxed
        return order.currency_id._convert(order.amount_untaxed, company.currency_id, company, order.date_order.date())

    def _health_fetch_overdue(self, company, today, partners):
        """Return the overdue customer invoice amount and oldest due date per commercial partner."""
        if not partners or not company.health_use_overdue:
            return {}
        groups = self.env['account.move']._read_group([
            ('move_type', '=', 'out_invoice'), ('state', '=', 'posted'), ('company_id', '=', company.id),
            ('payment_state', 'in', ('not_paid', 'partial')), ('invoice_date_due', '<', today),
            ('commercial_partner_id', 'in', partners.ids),
        ], ['commercial_partner_id'], ['amount_residual_signed:sum', 'invoice_date_due:min'])
        return {partner: {'amount': amount, 'oldest_due': oldest} for partner, amount, oldest in groups if amount > 0}

    def _health_fetch_tickets(self, company, partners):
        """Return the open Helpdesk ticket and complaint counts per commercial partner, when tickets are scored."""
        if not partners or not company.health_use_tickets or not self._health_helpdesk_available():
            return {}
        complaint_tags = {
            tag.strip().lower() for tag in (company.health_complaint_tags or '').split(',') if tag.strip()
        }
        tickets = self.env['helpdesk.ticket'].search_fetch([
            ('partner_id', 'child_of', partners.ids), ('stage_id.fold', '=', False),
            ('company_id', 'in', [company.id, False]),
        ], ['partner_id', 'tag_ids'])
        result = defaultdict(lambda: {'open': 0, 'complaints': 0})
        for ticket in tickets:
            counts = result[ticket.partner_id.commercial_partner_id]
            counts['open'] += 1
            if complaint_tags & {name.lower() for name in ticket.tag_ids.mapped('name')}:
                counts['complaints'] += 1
        return result

    def _health_account_manager(self, partner, orders):
        """Return the account manager: customer salesperson, else latest order salesperson, else its team leader."""
        if partner.user_id:
            return partner.user_id
        latest = orders[-1]
        return latest['user'] or latest['team'].user_id

    def _health_evaluate(self, company, today, partner, orders, last_year_spend, overdue, tickets):
        """Return the values of one calculation: the factor breakdown, score and band for ``partner``."""
        currency = company.currency_id
        revenue = sum(order['amount'] for order in orders)
        dates = [order['date'] for order in orders]
        values = {
            'user_id': self._health_account_manager(partner, orders).id,
            'order_count': len(orders),
            'revenue_12m': revenue,
            'last_order_date': dates[-1],
            'days_since_last_order': (today - dates[-1]).days,
            'avg_order_interval': 0.0,
            'spend_current': 0.0,
            'spend_previous': 0.0,
            'overdue_amount': overdue['amount'] if overdue else 0.0,
            'overdue_days': (today - overdue['oldest_due']).days if overdue else 0,
            'open_ticket_count': tickets['open'] if tickets else 0,
            'complaint_count': tickets['complaints'] if tickets else 0,
            'factors': [],
        }
        if len(orders) < company.health_min_orders:
            values.update(state='insufficient', score=0, band=False)
            return values

        factors = values['factors']
        weight_of = {
            'frequency': company.health_use_frequency and company.health_weight_frequency,
            'spend': company.health_use_spend and company.health_weight_spend,
            'overdue': company.health_use_overdue and company.health_weight_overdue,
            'tickets': (company.health_use_tickets and self._health_helpdesk_available()
                        and company.health_weight_tickets),
        }

        # Order rhythm: days since the last order compared with the customer's average interval.
        avg_interval = max((dates[-1] - dates[0]).days / (len(dates) - 1), 1.0)
        values['avg_order_interval'] = avg_interval
        if weight_of['frequency']:
            ratio = values['days_since_last_order'] / avg_interval
            max_ratio = company.health_frequency_max_ratio
            subscore = 100.0 if ratio <= 1 else max(0.0, 100.0 * (max_ratio - ratio) / (max_ratio - 1))
            factors.append({
                'factor': 'frequency', 'subscore': subscore, 'weight': weight_of['frequency'],
                'value_display': _('Last order %(days)s days ago, usually every %(interval)s days',
                                   days=values['days_since_last_order'], interval=round(avg_interval, 1)),
            })

        # Spend trend: recent period compared with the previous one (or the same period last year).
        period = company.health_spend_period_days
        recent_start = today - relativedelta(days=period)
        previous_start = recent_start - relativedelta(days=period)
        current = sum(o['amount'] for o in orders if o['date'] > recent_start)
        if partner.health_seasonal:
            previous, compared = last_year_spend or 0.0, _('the same period last year')
        else:
            previous = sum(o['amount'] for o in orders if previous_start < o['date'] <= recent_start)
            compared = _('the previous %s days', period)
        values.update(spend_current=current, spend_previous=previous)
        if weight_of['spend'] and (previous or current):
            change = (current - previous) / previous * 100 if previous else 100.0
            subscore = 100.0 * (1 - min(max(-change / 100, 0.0), 1.0))
            factors.append({
                'factor': 'spend', 'subscore': subscore, 'weight': weight_of['spend'],
                'value_display': _('%(current)s in the last %(period)s days vs %(previous)s in %(compared)s '
                                   '(%(change)s%%)', current=format_amount(self.env, current, currency),
                                   period=period, previous=format_amount(self.env, previous, currency),
                                   compared=compared, change=f'{change:+.0f}'),
            })

        # Overdue invoices: overdue amount as a share of revenue, and how late the oldest one is.
        if weight_of['overdue']:
            if overdue:
                share = overdue['amount'] / revenue * 100 if revenue else company.health_overdue_share_limit
                amount_part = min(share / company.health_overdue_share_limit, 1.0)
                days_part = min(values['overdue_days'] / company.health_overdue_days_limit, 1.0)
                subscore = 100.0 * (1 - 0.5 * amount_part - 0.5 * days_part)
                display = _('%(amount)s overdue, oldest %(days)s days late',
                            amount=format_amount(self.env, overdue['amount'], currency), days=values['overdue_days'])
            else:
                subscore, display = 100.0, _('No overdue invoices')
            factors.append({'factor': 'overdue', 'subscore': subscore, 'weight': weight_of['overdue'],
                            'value_display': display})

        # Support tickets (only when Helpdesk is installed): complaints count twice.
        if weight_of['tickets']:
            open_count, complaints = values['open_ticket_count'], values['complaint_count']
            subscore = 100.0 * (1 - min((open_count + complaints) / company.health_ticket_limit, 1.0))
            factors.append({
                'factor': 'tickets', 'subscore': subscore, 'weight': weight_of['tickets'],
                'value_display': _('%(open)s open tickets, of which %(complaints)s complaints',
                                   open=open_count, complaints=complaints) if open_count else _('No open tickets'),
            })

        # Rebalance the weights over the factors that apply and add up the contributions.
        total_weight = sum(factor['weight'] for factor in factors)
        if not total_weight:
            values.update(state='insufficient', score=0, band=False)
            return values
        for factor in factors:
            share = factor['weight'] / total_weight
            factor.update(effective_weight=share * 100, contribution=factor['subscore'] * share,
                          points_lost=(100 - factor['subscore']) * share)
        score = int(float_round(sum(factor['contribution'] for factor in factors), precision_digits=0))
        values.update(state='scored', score=score, band=self._band_for_score(score, company))
        return values

    def _health_apply(self, values):
        """Store one calculation on the record, add it to the history and alert the account manager."""
        self.ensure_one()
        factors = values.pop('factors')
        was_scored = self.state == 'scored' and self.last_computed and self.band
        previous_score, previous_band = (self.score, self.band) if was_scored else (0, False)
        scored = values['state'] == 'scored'
        if scored and was_scored:
            change = values['score'] - previous_score
            trend = 'up' if change > 0 else 'down' if change < 0 else 'stable'
        else:
            change, trend = 0, 'new'
        reasons = self._health_reasons(factors)
        if values['state'] == 'insufficient':
            reasons = _('Only %(count)s confirmed orders in the look-back window (%(min)s needed).',
                        count=values['order_count'], min=self.company_id.health_min_orders)
        history = self.env['crm.account.health.history'].create({
            'health_id': self.id,
            'state': values['state'],
            'score': values['score'],
            'band': values['band'],
            'score_change': change,
            'main_reasons': reasons,
            'factor_ids': [fields.Command.create({
                key: factor[key] for key in ('factor', 'subscore', 'weight', 'effective_weight', 'contribution',
                                             'points_lost', 'value_display')}) for factor in factors],
        })
        self.write(dict(values, active=True, previous_score=previous_score, previous_band=previous_band,
                        score_change=change, trend=trend, main_reasons=reasons, last_history_id=history.id,
                        last_computed=fields.Datetime.now()))
        if scored and self._health_needs_alert(was_scored, previous_score, previous_band):
            history.alert_sent = self._health_alert(factors, previous_score, previous_band)

    def _health_reasons(self, factors, limit=3):
        """Return the factors that cost the most points, as one readable line each, for the main reasons."""
        lost = sorted((f for f in factors if f['points_lost'] >= 0.5), key=lambda f: f['points_lost'], reverse=True)
        labels = dict(self.env['crm.account.health.factor']._fields['factor']._description_selection(self.env))
        lines = []
        for factor in lost[:limit]:
            lines.append(_('%(factor)s: %(detail)s (-%(points)s pts)', factor=labels[factor['factor']],
                           detail=factor['value_display'], points=round(factor['points_lost'])))
        return '\n'.join(lines)

    def _health_needs_alert(self, was_scored, previous_score, previous_band):
        """Return True when a new score should alert the account manager: a band drop or a large point drop."""
        self.ensure_one()
        if not was_scored:
            return self.band == 'at_risk'
        return (BAND_RANK[self.band] < BAND_RANK[previous_band]
                or previous_score - self.score >= self.company_id.health_alert_drop)

    def _health_alert(self, factors, previous_score, previous_band):
        """Schedule (or refresh) the review activity of the account manager. Return True when one was sent."""
        self.ensure_one()
        if not self.user_id:
            return False
        bands = dict(self._fields['band']._description_selection(self.env))
        partner = self.partner_id
        if previous_band == self.band:
            summary = _('Account health fell %(points)s points: %(old_score)s → %(score)s (%(band)s)',
                        points=previous_score - self.score, old_score=previous_score, score=self.score,
                        band=bands[self.band])
        elif previous_band:
            summary = _('Account health dropped: %(old)s → %(new)s (%(old_score)s → %(score)s)',
                        old=bands[previous_band], new=bands[self.band], old_score=previous_score, score=self.score)
        else:
            summary = _('Account health: %(band)s (%(score)s)', band=bands[self.band], score=self.score)
        reasons = (self.main_reasons or '').splitlines()
        note = Markup('<p>%s</p><ul>%s</ul><p>%s</p>') % (
            _('Main reasons:'),
            Markup('').join(Markup('<li>%s</li>') % escape(reason) for reason in reasons),
            _('Review the customer, contact them and log the outcome when marking this activity done.'))
        activity_type = self.env.ref('incipient_crm_account_health.mail_activity_type_account_health')
        deadline = fields.Date.context_today(self) + relativedelta(days=activity_type.delay_count or 0)
        open_activity = partner.activity_ids.filtered(
            lambda a: a.activity_type_id == activity_type and a.user_id == self.user_id)[:1]
        if open_activity:
            open_activity.write({'summary': summary, 'note': note, 'date_deadline': deadline})
        else:
            partner.activity_schedule(
                'incipient_crm_account_health.mail_activity_type_account_health',
                date_deadline=deadline, summary=summary, note=note, user_id=self.user_id.id)
        return True
