from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import LockError, UserError

from .reschedule_engine import TOLERANCE, format_delay


class MrpRescheduleProposal(models.Model):
    _name = 'mrp.reschedule.proposal'
    _description = 'Reschedule Proposal'
    _inherit = ['mail.thread']
    _order = 'id desc'
    _check_company_auto = True

    name = fields.Char(string='Proposal', required=True, readonly=True, copy=False, default='New')
    state = fields.Selection([
        ('open', 'Open'),
        ('accepted', 'Accepted'),
        ('rejected', 'Rejected'),
        ('superseded', 'Superseded'),
    ], required=True, default='open', readonly=True, tracking=True, index=True)
    company_id = fields.Many2one('res.company', required=True, readonly=True,
                                 default=lambda self: self.env.company, index=True)
    event_id = fields.Many2one('mrp.disruption.event', string='Disruption', readonly=True, check_company=True)
    event_type = fields.Selection(string='Event Type', related='event_id.event_type', store=True)
    event_ids = fields.Many2many('mrp.disruption.event', string='Disruptions', readonly=True, check_company=True)
    description = fields.Char(string='Event', readonly=True)
    production_line_ids = fields.One2many('mrp.reschedule.proposal.production', 'proposal_id',
                                          string='Manufacturing Orders', readonly=True)
    workorder_line_ids = fields.One2many('mrp.reschedule.proposal.workorder', 'proposal_id',
                                         string='Work Orders', readonly=True)
    sale_line_ids = fields.One2many('mrp.reschedule.proposal.sale', 'proposal_id',
                                    string='Sales Orders at Risk', readonly=True)
    production_count = fields.Integer(string='# MOs', compute='_compute_counts', store=True)
    sale_count = fields.Integer(string='# SOs at Risk', compute='_compute_counts', store=True)
    max_delay_hours = fields.Float(string='Largest Delay (Hours)', compute='_compute_counts', store=True)
    max_delay_display = fields.Char(string='Largest Delay', compute='_compute_counts', store=True)
    decided_by_id = fields.Many2one('res.users', readonly=True, copy=False)
    decided_date = fields.Datetime(string='Decided On', readonly=True, copy=False)
    rejection_reason = fields.Text(readonly=True, copy=False)
    superseded_by_id = fields.Many2one('mrp.reschedule.proposal', readonly=True,
                                       copy=False, index='btree_not_null')
    supersedes_ids = fields.One2many('mrp.reschedule.proposal', 'superseded_by_id')

    @api.depends('production_line_ids.delay_hours', 'sale_line_ids')
    def _compute_counts(self):
        """Count the delayed manufacturing orders and sales orders at risk and find the largest delay."""
        for proposal in self:
            proposal.production_count = len(proposal.production_line_ids)
            proposal.sale_count = len(proposal.sale_line_ids)
            proposal.max_delay_hours = max(proposal.production_line_ids.mapped('delay_hours'), default=0.0)
            proposal.max_delay_display = format_delay(proposal.max_delay_hours)

    @api.model_create_multi
    def create(self, vals_list):
        """Number new reschedule proposals from their sequence."""
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('mrp.reschedule.proposal') or 'New'
        return super().create(vals_list)

    def _covering(self, result):
        """The open proposal among ``self`` that already proposes exactly the dates of the
        engine ``result``, so that a new disruption that changes nothing does not duplicate it."""
        new_dates = {res['production'].id: (res['new_start'], res['new_finish']) for res in result['productions']}
        for proposal in self.filtered(lambda p: p.state == 'open'):
            lines = proposal.production_line_ids
            if set(lines.production_id.ids) != set(new_dates):
                continue
            if all(abs(line.date_start_new - new_dates[line.production_id.id][0]) <= TOLERANCE
                   and abs(line.date_finished_new - new_dates[line.production_id.id][1]) <= TOLERANCE
                   for line in lines):
                return proposal
        return self.browse()

    # ------------------------------------------------------------------
    # Decisions
    # ------------------------------------------------------------------

    def _lock_open(self):
        """Lock the proposal row and check that nobody decided it in the meantime."""
        self.ensure_one()
        try:
            self.lock_for_update()
        except LockError:
            raise UserError(self.env._(
                'Proposal %s is being processed by another user. Please try again in a moment.', self.name))
        self.invalidate_recordset(['state'])
        if self.state != 'open':
            raise UserError(self.env._(
                'Proposal %(name)s is already %(state)s.', name=self.name,
                state=dict(self._fields['state']._description_selection(self.env))[self.state]))

    def action_accept(self):
        """Apply the proposed dates to the manufacturing orders, flag the sales orders at risk and close
        the disruptions; refused when the proposal was already decided or is outdated.
        """
        self.check_access('write')
        for proposal in self:
            proposal._lock_open()
            proposal._check_productions_unchanged()
            proposal._apply_production_dates()
            proposal._notify_sales()
            proposal.write({
                'state': 'accepted',
                'decided_by_id': self.env.uid,
                'decided_date': fields.Datetime.now(),
            })
            proposal._close_events()
            proposal.message_post(body=self.env._(
                'Accepted by %(user)s: %(mos)s manufacturing order(s) rescheduled, %(sos)s sales order(s) '
                'flagged at risk.', user=self.env.user.name, mos=proposal.production_count,
                sos=proposal.sale_count))
        return True

    def action_open_reject_wizard(self):
        """Open the wizard asking for the reason before rejecting the proposal."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Reject Proposal'),
            'res_model': 'mrp.reschedule.reject.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_proposal_id': self.id},
        }

    def _action_reject(self, reason=False):
        """Reject the proposal without changing any date, log the reason and close its disruptions."""
        self.check_access('write')
        for proposal in self:
            proposal._lock_open()
            proposal.write({
                'state': 'rejected',
                'rejection_reason': reason,
                'decided_by_id': self.env.uid,
                'decided_date': fields.Datetime.now(),
            })
            proposal._close_events()
            body = self.env._('Rejected by %s. No date was changed.', self.env.user.name)
            if reason:
                body = Markup('%s<br/>%s') % (body, self.env._('Reason: %s', reason))
            proposal.message_post(body=body)
        return True

    def _close_events(self):
        """Close the disruptions handled by this proposal and log the decision on each of them."""
        events = self.event_ids.filtered(lambda e: e.proposal_id == self)
        events.write({'state': 'closed'})
        state = dict(self._fields['state']._description_selection(self.env))[self.state]
        for event in events:
            event.message_post(body=self.env._('Proposal %(proposal)s: %(state)s.',
                                               proposal=self._get_html_link(), state=state))

    def _check_productions_unchanged(self):
        """Refuse to apply dates calculated for a situation that no longer exists."""
        changed = []
        for line in self.production_line_ids:
            production = line.production_id
            if production.state != 'confirmed':
                changed.append(self.env._('%(mo)s is no longer confirmed (%(state)s)', mo=production.name,
                                          state=production.state))
            elif (abs(production.date_start - line.date_start_current) > TOLERANCE
                  or abs((production.date_finished or production.date_start) - line.date_finished_current) > TOLERANCE):
                changed.append(self.env._('%s was rescheduled since the proposal was made', production.name))
        if changed:
            raise UserError(self.env._(
                'This proposal is outdated and cannot be accepted:\n%s\n\nReject it; the next disruption '
                'on these orders will produce a new proposal.', '\n'.join(f'• {c}' for c in changed)))

    def _apply_production_dates(self):
        """Move the work orders and manufacturing orders to the proposed dates and log it on each order."""
        for line in self.production_line_ids:
            production = line.production_id
            for wo_line in line.workorder_line_ids.filtered('moved'):
                # The work order dates are stored and their inverse moves the planned slot (leave).
                wo_line.workorder_id.with_context(bypass_duration_calculation=True).write({
                    'date_start': wo_line.date_start_new,
                    'date_finished': wo_line.date_finished_new,
                })
            production.with_context(force_date=True).write({
                'date_start': line.date_start_new,
                'date_finished': line.date_finished_new,
            })
            production.message_post(body=self.env._(
                'Rescheduled by proposal %(proposal)s: %(start)s → %(finish)s (delay %(delay)s).',
                proposal=self._get_html_link(), start=line._format(line.date_start_new),
                finish=line._format(line.date_finished_new), delay=line.delay_display))

    def _notify_sales(self):
        """Flag the sales orders at risk and notify their salesperson, once per order."""
        activity_type = self.env.ref('incipient_mrp_disruption_rescheduler.mail_activity_type_delivery_risk',
                                     raise_if_not_found=False)
        reason = '; '.join(self.event_ids.sorted('detected_date').mapped('description')) or self.description
        for line in self.sale_line_ids.filtered(lambda sale_line: not sale_line.notified):
            order = line.order_id.sudo()  # planners may lack sales rights; flags the order, notifies its salesperson
            message = self.env._(
                'Delivery at risk: %(order)s — expected %(new)s (committed %(old)s). Reason: %(reason)s.',
                order=order.name, new=line._format(line.expected_date_new, with_time=False),
                old=line._format(line.commitment_date, with_time=False), reason=reason)
            latest = max(order.delivery_risk_date or line.expected_date_new, line.expected_date_new)
            order.write({
                'delivery_at_risk': True,
                'delivery_risk_date': latest,
                'delivery_risk_reason': reason,
            })
            if order.user_id and activity_type:
                order.activity_schedule(
                    activity_type_id=activity_type.id,
                    summary=self.env._('Delivery at risk'),
                    note=message,
                    user_id=order.user_id.id,
                    date_deadline=fields.Date.context_today(self),
                )
            order.message_post(body=message, subtype_xmlid='mail.mt_note')
            line.notified = True


class MrpRescheduleProposalProduction(models.Model):
    _name = 'mrp.reschedule.proposal.production'
    _description = 'Reschedule Proposal: Manufacturing Order'
    _order = 'date_start_current, id'

    proposal_id = fields.Many2one('mrp.reschedule.proposal', required=True,
                                  ondelete='cascade', index=True)
    company_id = fields.Many2one(related='proposal_id.company_id', store=True, index=True)
    production_id = fields.Many2one('mrp.production', string='MO', required=True, ondelete='cascade',
                                    index=True)
    product_id = fields.Many2one('product.product', required=True)
    date_start_current = fields.Datetime(string='Current Start', required=True)
    date_finished_current = fields.Datetime(string='Current Finish', required=True)
    date_start_new = fields.Datetime(string='New Start', required=True)
    date_finished_new = fields.Datetime(string='New Finish', required=True)
    delay_hours = fields.Float(string='Delay (Hours)')
    delay_display = fields.Char(string='Delay', compute='_compute_delay_display')
    reason = fields.Text()
    workorder_line_ids = fields.One2many('mrp.reschedule.proposal.workorder', 'production_line_id',
                                         string='Work Orders')

    @api.depends('delay_hours')
    def _compute_delay_display(self):
        """Show the delay of the manufacturing order in a readable form ('3d 4h')."""
        for line in self:
            line.delay_display = format_delay(line.delay_hours)

    def _format(self, date, with_time=True):
        """Format a date in the user's or company's timezone for proposal messages."""
        return self.env['mrp.disruption.event']._format_date(date, with_time=with_time,
                                                              company=self.company_id)


class MrpRescheduleProposalWorkorder(models.Model):
    _name = 'mrp.reschedule.proposal.workorder'
    _description = 'Reschedule Proposal: Work Order'
    _order = 'date_start_current, id'

    production_line_id = fields.Many2one('mrp.reschedule.proposal.production', string='MO Line', required=True,
                                         ondelete='cascade', index=True)
    proposal_id = fields.Many2one(related='production_line_id.proposal_id', store=True, index=True)
    company_id = fields.Many2one(related='production_line_id.company_id', store=True)
    production_id = fields.Many2one(related='production_line_id.production_id', string='MO')
    workorder_id = fields.Many2one('mrp.workorder', string='Work Order', required=True, ondelete='cascade')
    workcenter_id = fields.Many2one('mrp.workcenter', string='Work Center', required=True)
    date_start_current = fields.Datetime(string='Current Start')
    date_finished_current = fields.Datetime(string='Current Finish')
    date_start_new = fields.Datetime(string='New Start')
    date_finished_new = fields.Datetime(string='New Finish')
    moved = fields.Boolean(compute='_compute_moved')

    @api.depends('date_start_current', 'date_start_new', 'date_finished_current', 'date_finished_new')
    def _compute_moved(self):
        """Flag the work orders whose proposed slot differs from their current one."""
        for line in self:
            line.moved = (line.date_start_current != line.date_start_new
                          or line.date_finished_current != line.date_finished_new)


class MrpRescheduleProposalSale(models.Model):
    _name = 'mrp.reschedule.proposal.sale'
    _description = 'Reschedule Proposal: Sales Order at Risk'
    _order = 'days_late desc, id'

    proposal_id = fields.Many2one('mrp.reschedule.proposal', required=True,
                                  ondelete='cascade', index=True)
    company_id = fields.Many2one(related='proposal_id.company_id', store=True, index=True)
    order_id = fields.Many2one('sale.order', string='Sales Order', required=True, ondelete='cascade', index=True)
    partner_id = fields.Many2one('res.partner', string='Customer')
    user_id = fields.Many2one('res.users', string='Salesperson')
    commitment_date = fields.Datetime(string='Committed Date')
    expected_date_new = fields.Datetime(string='New Expected Date')
    days_late = fields.Integer()
    production_ids = fields.Many2many('mrp.production', string='Delayed MOs')
    notified = fields.Boolean(string='Salesperson Notified', readonly=True, copy=False)

    _proposal_order_uniq = models.Constraint(
        'UNIQUE(proposal_id, order_id)',
        'A sales order can only be listed once per proposal.',
    )

    def _format(self, date, with_time=True):
        """Format a date in the user's or company's timezone for sales order risk messages."""
        return self.env['mrp.disruption.event']._format_date(date, with_time=with_time,
                                                              company=self.company_id)
