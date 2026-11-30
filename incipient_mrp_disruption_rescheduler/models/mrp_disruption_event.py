import logging

from odoo import Command, api, fields, models
from odoo.tools import format_datetime

from .reschedule_engine import DisruptionRescheduleEngine

_logger = logging.getLogger(__name__)

EVENT_TYPES = [
    ('late_po', 'Late PO'),
    ('maintenance', 'Maintenance'),
    ('scrap', 'Scrap'),
    ('short_receipt', 'Short Receipt'),
]
# An event that keeps failing is left aside after this many attempts.
MAX_ATTEMPTS = 3


class MrpDisruptionEvent(models.Model):
    _name = 'mrp.disruption.event'
    _description = 'Manufacturing Disruption'
    _inherit = ['mail.thread']
    _order = 'detected_date desc, id desc'
    _check_company_auto = True

    name = fields.Char(string='Reference', required=True, readonly=True, copy=False, default='New')
    detected_date = fields.Datetime(string='Detected On', required=True, readonly=True,
                                    default=fields.Datetime.now)
    event_type = fields.Selection(EVENT_TYPES, required=True, readonly=True, tracking=True)
    state = fields.Selection([
        ('new', 'New'),
        ('no_impact', 'No Impact'),
        ('proposed', 'Proposed'),
        ('closed', 'Closed'),
    ], required=True, default='new', readonly=True, tracking=True, index=True)
    company_id = fields.Many2one('res.company', required=True, readonly=True,
                                 default=lambda self: self.env.company, index=True)
    description = fields.Char(string='Event', required=True, readonly=True)
    source_document = fields.Char(readonly=True)
    source_model = fields.Char(readonly=True)
    source_res_id = fields.Many2oneReference(string='Source Record', model_field='source_model', readonly=True)
    source_key = fields.Char(readonly=True, index=True, copy=False,
                             help='Identifies the source record, so that a pending event is updated instead '
                                  'of duplicated when the same source changes again.')
    dedup_key = fields.Char(readonly=True, index=True, copy=False)
    product_id = fields.Many2one('product.product', readonly=True, index='btree_not_null')
    workcenter_id = fields.Many2one('mrp.workcenter', string='Work Center', readonly=True, index='btree_not_null')
    subject = fields.Char(string='Product / Work Center', compute='_compute_subject', store=True)
    purchase_line_id = fields.Many2one('purchase.order.line', string='Purchase Order Line', readonly=True,
                                       index='btree_not_null')
    maintenance_request_id = fields.Many2one('maintenance.request', readonly=True,
                                             index='btree_not_null')
    scrap_id = fields.Many2one('stock.scrap', string='Scrap Order', readonly=True, index='btree_not_null')
    picking_id = fields.Many2one('stock.picking', string='Receipt', readonly=True, index='btree_not_null')
    date_old = fields.Datetime(string='Previous Date', readonly=True)
    date_new = fields.Datetime(string='New Date', readonly=True)
    downtime_start = fields.Datetime(string='Downtime From', readonly=True)
    downtime_end = fields.Datetime(string='Downtime To', readonly=True)
    quantity = fields.Float(digits='Product Unit', readonly=True)
    uom_id = fields.Many2one('uom.uom', string='Unit', readonly=True)
    proposal_id = fields.Many2one('mrp.reschedule.proposal', string='Reschedule Proposal', readonly=True,
                                  index='btree_not_null', copy=False)
    proposal_state = fields.Selection(related='proposal_id.state', string='Proposal State')
    processed_date = fields.Datetime(string='Analysed On', readonly=True, copy=False)
    impact_note = fields.Text(string='Analysis', readonly=True, copy=False)
    error_message = fields.Text(string='Processing Error', readonly=True, copy=False)
    attempt_count = fields.Integer(string='Failed Attempts', readonly=True, copy=False)

    _dedup_key_uniq = models.Constraint(
        'UNIQUE(dedup_key, company_id)',
        'This disruption has already been recorded.',
    )

    @api.depends('product_id', 'workcenter_id')
    def _compute_subject(self):
        """Show the affected work center, or else the affected product, as the subject of the event."""
        for event in self:
            event.subject = event.workcenter_id.display_name or event.product_id.display_name or False

    @api.model_create_multi
    def create(self, vals_list):
        """Number new disruption events from their sequence."""
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('mrp.disruption.event') or 'New'
        return super().create(vals_list)

    # ------------------------------------------------------------------
    # Registration (called from the detection hooks)
    # ------------------------------------------------------------------

    @api.model
    def _register_disruption(self, vals, source_key, variant):
        """Record a disruption detected by a business document.

        Nothing is recorded when the event type is disabled for the company or when the very
        same change was already recorded. A still pending event of the same source is updated
        instead of creating a second one, keeping its original previous date.
        Never raises: a detection problem must not block the business operation.
        """
        Event = self.sudo()  # detected from purchase/stock/maintenance documents by users without MRP access
        try:
            company = self.env['res.company'].browse(vals['company_id'])
            if not company._disruption_type_enabled(vals['event_type']):
                return Event
            dedup_key = f'{source_key}|{variant}'
            if Event.search_count([('dedup_key', '=', dedup_key), ('company_id', '=', company.id)], limit=1):
                return Event
            with self.env.cr.savepoint():
                pending = Event.search([
                    ('source_key', '=', source_key),
                    ('company_id', '=', company.id),
                    ('state', '=', 'new'),
                ], limit=1)
                if pending:
                    update = dict(vals, dedup_key=dedup_key, detected_date=fields.Datetime.now(),
                                  error_message=False, attempt_count=0)
                    if pending.date_old:
                        update.pop('date_old', None)
                    pending.write(update)
                    return pending
                return Event.create(dict(vals, source_key=source_key, dedup_key=dedup_key))
        except Exception:
            _logger.exception('Could not register the disruption %s', source_key)
            return Event

    @api.model
    def _format_date(self, date, with_time=False, company=None):
        """Format a date (optionally with time) in the user's or company's timezone for event messages."""
        company = company or self.env.company
        tz = self.env.context.get('tz') or self.env.user.tz or company.partner_id.tz or 'UTC'
        return format_datetime(self.env, date, tz=tz, dt_format='d MMM HH:mm' if with_time else 'd MMM')

    # ------------------------------------------------------------------
    # Navigation
    # ------------------------------------------------------------------

    def action_open_source(self):
        """Open the business document that raised the disruption, if any."""
        self.ensure_one()
        if not self.source_model or not self.source_res_id:
            return False
        return {
            'type': 'ir.actions.act_window',
            'res_model': self.source_model,
            'res_id': self.source_res_id,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'current',
        }

    def action_open_proposal(self):
        """Open the reschedule proposal created for this disruption."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'mrp.reschedule.proposal',
            'res_id': self.proposal_id.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'current',
        }

    # ------------------------------------------------------------------
    # Analysis (scheduled job)
    # ------------------------------------------------------------------

    @api.model
    def _cron_process_disruptions(self, limit=200):
        """Scheduled job (every 15 minutes): analyse the pending disruptions."""
        self._process_pending_disruptions(limit=limit, commit=True)

    @api.model
    def _process_pending_disruptions(self, limit=200, commit=False):
        """Analyse the pending disruptions: find the affected manufacturing orders, propose
        new dates or close the event as having no impact. Events that affect the same
        manufacturing orders are analysed together and give one consistent proposal."""
        events = self.search([
            ('state', '=', 'new'),
            ('attempt_count', '<', MAX_ATTEMPTS),
        ], order='detected_date, id', limit=limit)
        remaining = len(events)
        for company in events.company_id:
            company_events = events.filtered(lambda e: e.company_id == company)
            for group, productions in self.with_company(company)._group_disruptions(company_events):
                group._process_disruptions(productions)
                remaining -= len(group)
                if commit:
                    self.env['ir.cron']._commit_progress(len(group), remaining=remaining)

    def _group_disruptions(self, events):
        """Split ``events`` into groups that share affected manufacturing orders.

        :return: list of (events, candidate manufacturing orders)
        """
        groups = []
        for event in events:
            try:
                with self.env.cr.savepoint():
                    productions = event._get_candidate_productions()
            except Exception as error:  # noqa: BLE001 - the event is flagged and the others continue
                event._record_failure(error)
                continue
            merged_events, merged_productions = event, productions
            for other in list(groups):
                if productions and other[1] & productions:
                    merged_events |= other[0]
                    merged_productions |= other[1]
                    groups.remove(other)
            groups.append((merged_events, merged_productions))
        return [(group.sorted(lambda e: (e.detected_date, e.id)), productions) for group, productions in groups]

    def _get_candidate_productions(self):
        """Confirmed manufacturing orders that may be affected by the event."""
        self.ensure_one()
        Production = self.env['mrp.production']
        if not self.company_id._disruption_type_enabled(self.event_type):
            return Production
        domain = [('company_id', '=', self.company_id.id), ('state', '=', 'confirmed')]
        if self.event_type == 'maintenance':
            if not self.workcenter_id or not self.downtime_end:
                return Production
            return Production.search(domain + [
                ('date_start', '<', self.downtime_end),
                ('workorder_ids', 'any', [
                    ('workcenter_id', '=', self.workcenter_id.id),
                    ('state', 'in', ('blocked', 'ready')),
                ]),
            ])
        if not self.product_id:
            return Production
        return Production.search(domain + [
            ('move_raw_ids', 'any', [
                ('product_id', '=', self.product_id.id),
                ('state', 'not in', ('done', 'cancel')),
            ]),
        ])

    def _record_failure(self, error):
        """Log a failed analysis and count the attempt on the events, keeping the error for the user."""
        _logger.exception('Disruption analysis failed for %s', self.mapped('name'))
        self.env.invalidate_all()
        for event in self:
            event.write({
                'attempt_count': event.attempt_count + 1,
                'error_message': str(error),
            })

    def _process_disruptions(self, productions):
        """Analyse a group of events of one company that share affected orders."""
        disabled = self.filtered(lambda e: not e.company_id._disruption_type_enabled(e.event_type))
        disabled.write({
            'state': 'no_impact',
            'processed_date': fields.Datetime.now(),
            'impact_note': self.env._('This event type is disabled in the Manufacturing settings.'),
            'error_message': False,
        })
        events = self - disabled
        if not events:
            return
        try:
            with self.env.cr.savepoint():
                events._analyse(productions)
        except Exception as error:  # noqa: BLE001 - the group is flagged and the next groups continue
            events._record_failure(error)

    def _analyse(self, productions):
        """Run the reschedule engine for the events and create a proposal, or close them as no impact.

        Open proposals on the same manufacturing orders are recalculated together with the new
        events and superseded by the new proposal, unless one already covers the same dates.
        """
        _ = self.env._
        company = self.company_id
        now = fields.Datetime.now()
        if not productions:
            self.write({
                'state': 'no_impact',
                'processed_date': now,
                'error_message': False,
                'impact_note': _('No confirmed manufacturing order depends on this component or work center.'),
            })
            return
        Proposal = self.env['mrp.reschedule.proposal']
        open_proposals = Proposal.search([
            ('company_id', '=', company.id),
            ('state', '=', 'open'),
            ('production_line_ids.production_id', 'in', productions.ids),
        ])
        productions |= open_proposals.production_line_ids.production_id
        result = DisruptionRescheduleEngine(self.env, company).run(productions)
        if not result['productions']:
            self.write({
                'state': 'no_impact',
                'processed_date': now,
                'error_message': False,
                'impact_note': _(
                    'Analysed %(count)s manufacturing order(s): none is delayed by %(hours)s hours or more '
                    '(stock on hand, other supply or free capacity absorbs the disruption).',
                    count=len(productions), hours=company.disruption_min_delay),
            })
            return
        covering = open_proposals._covering(result)
        if covering:
            self.write({
                'state': 'no_impact',
                'processed_date': now,
                'error_message': False,
                'impact_note': _('No additional delay: the open proposal %s already covers the affected '
                                 'manufacturing orders with the same dates.', covering.name),
            })
            return
        primary = self[-1]
        all_events = self | open_proposals.event_ids
        proposal = Proposal.create({
            'company_id': company.id,
            'event_id': primary.id,
            'event_ids': [Command.set(all_events.ids)],
            'description': primary.description,
            'production_line_ids': [Command.create(self._prepare_production_line(res))
                                    for res in result['productions']],
            'sale_line_ids': [Command.create(self._prepare_sale_line(res)) for res in result['sales']],
        })
        if open_proposals:
            open_proposals.write({'state': 'superseded', 'superseded_by_id': proposal.id})
            for old in open_proposals:
                old.message_post(body=_('Superseded by %s, calculated with the later disruptions.',
                                        proposal._get_html_link()))
        all_events.write({
            'state': 'proposed',
            'proposal_id': proposal.id,
            'processed_date': now,
            'error_message': False,
        })
        self.write({'impact_note': _(
            '%(mos)s manufacturing order(s) delayed, %(sos)s sales order(s) at risk.',
            mos=len(result['productions']), sos=len(result['sales']))})
        for event in self:
            event.message_post(body=_('Reschedule proposal %s created.', proposal._get_html_link()))

    @api.model
    def _prepare_production_line(self, res):
        """Proposal line values for a delayed manufacturing order and its moved work orders."""
        production = res['production']
        return {
            'production_id': production.id,
            'product_id': production.product_id.id,
            'date_start_current': res['current_start'],
            'date_finished_current': res['current_finish'],
            'date_start_new': res['new_start'],
            'date_finished_new': res['new_finish'],
            'delay_hours': res['delay_hours'],
            'reason': res['reason'],
            'workorder_line_ids': [Command.create({
                'workorder_id': slot['workorder'].id,
                'workcenter_id': slot['workcenter'].id,
                'date_start_current': slot['current_start'],
                'date_finished_current': slot['current_finish'],
                'date_start_new': slot['new_start'],
                'date_finished_new': slot['new_finish'],
            }) for slot in res['workorders']],
        }

    @api.model
    def _prepare_sale_line(self, res):
        """Proposal line values for a sales order whose committed date is put at risk."""
        order = res['order']
        return {
            'order_id': order.id,
            'partner_id': order.partner_id.id,
            'user_id': order.user_id.id,
            'commitment_date': res['committed_date'],
            'expected_date_new': res['new_date'],
            'days_late': res['days_late'],
            'production_ids': [Command.set(res['productions'].ids)],
        }
