from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class SaleBlanketScheduleWizard(models.TransientModel):
    _name = 'sale.blanket.schedule.wizard'
    _description = 'Generate Agreement Release Schedule'

    agreement_id = fields.Many2one('sale.blanket.order', required=True, ondelete='cascade')
    line_ids = fields.Many2many(
        'sale.blanket.order.line', string="Products", required=True,
        compute='_compute_line_ids', store=True, readonly=False, precompute=True,
        domain="[('agreement_id', '=', agreement_id)]")
    frequency = fields.Selection([('weekly', 'Weekly'), ('monthly', 'Monthly')], default='monthly', required=True)
    interval = fields.Integer(string="Every", default=1, required=True)
    date_from = fields.Date(string="First Release", required=True, compute='_compute_dates', store=True,
                            precompute=True, readonly=False)
    date_to = fields.Date(string="Last Release Before", required=True, compute='_compute_dates', store=True,
                          precompute=True, readonly=False)
    quantity_mode = fields.Selection([
        ('split', 'Split the quantity to schedule evenly'),
        ('fixed', 'Fixed quantity per release'),
    ], string="Quantity", default='split', required=True)
    quantity = fields.Float(string="Quantity per Release", digits='Product Unit',
                            help="Releases stop once the quantity to schedule is reached; the last one gets the rest.")
    replace_existing = fields.Boolean(
        string="Replace Open Releases", default=True,
        help="Delete the scheduled (not yet released) lines of the selected products before generating.")
    release_count = fields.Integer(compute='_compute_preview', string="Releases per Product")
    preview = fields.Html(compute='_compute_preview')

    @api.depends('agreement_id')
    def _compute_line_ids(self):
        for wizard in self:
            wizard.line_ids = wizard.agreement_id.line_ids

    @api.depends('agreement_id')
    def _compute_dates(self):
        for wizard in self:
            wizard.date_from = wizard.agreement_id.date_start
            wizard.date_to = wizard.agreement_id.date_end

    def _get_dates(self):
        self.ensure_one()
        if self.interval < 1:
            raise UserError(_("The frequency interval must be at least 1."))
        if not (self.date_from and self.date_to) or self.date_to < self.date_from:
            return []
        step = relativedelta(weeks=self.interval) if self.frequency == 'weekly' else relativedelta(months=self.interval)
        dates, index = [], 0
        while True:
            date = self.date_from + step * index
            if date > self.date_to or len(dates) >= 1000:
                break
            dates.append(date)
            index += 1
        return dates

    def _to_schedule(self, line):
        """Quantity of `line` still to plan: committed minus released and kept open releases."""
        kept = line.schedule_ids.filtered(lambda s: s.state in ('to_approve', 'rejected')
                                          or (s.state == 'scheduled' and not self.replace_existing))
        unreleased_kept = sum(kept.filtered(lambda s: s.state != 'rejected').mapped('quantity'))
        return max(line.committed_qty - line.released_qty - unreleased_kept, 0.0)

    def _split(self, line, dates):
        total = self._to_schedule(line)
        uom = line.product_uom_id
        if not dates or uom.compare(total, 0.0) <= 0:
            return []
        if self.quantity_mode == 'fixed':
            if self.quantity <= 0:
                raise UserError(_("Enter the quantity per release."))
            result, left = [], total
            for date in dates:
                if uom.compare(left, 0.0) <= 0:
                    break
                qty = min(self.quantity, left)
                result.append((date, qty))
                left -= qty
            return result
        base = uom.round(total / len(dates))
        result = [(date, base) for date in dates[:-1]]
        result.append((dates[-1], uom.round(total - base * (len(dates) - 1))))
        return [(d, q) for d, q in result if uom.compare(q, 0.0) > 0]

    @api.depends('frequency', 'interval', 'date_from', 'date_to', 'quantity_mode', 'quantity', 'line_ids',
                 'replace_existing')
    def _compute_preview(self):
        for wizard in self:
            try:
                dates = wizard._get_dates()
            except UserError:
                dates = []
            wizard.release_count = len(dates)
            rows = []
            for line in wizard.line_ids:
                try:
                    plan = wizard._split(line, dates)
                except UserError:
                    plan = []
                if plan:
                    rows.append('<tr><td>%s</td><td class="text-end">%s</td><td class="text-end">%s</td>'
                                '<td>%s → %s</td></tr>' % (
                                    line.product_id.display_name, len(plan),
                                    '%g' % plan[0][1], plan[0][0], plan[-1][0]))
            wizard.preview = rows and (
                '<table class="table table-sm mb-0"><thead><tr><th>Product</th><th class="text-end">Releases</th>'
                '<th class="text-end">Qty / release</th><th>Dates</th></tr></thead><tbody>%s</tbody></table>'
                % ''.join(rows)) or False

    def action_generate(self):
        self.ensure_one()
        agreement = self.agreement_id
        if agreement.state not in ('draft', 'confirmed'):
            raise UserError(_("Release schedules can only be generated for draft or confirmed agreements."))
        if self.date_from < agreement.date_start or self.date_to > agreement.date_end:
            raise UserError(_("Release dates must stay within the agreement validity (%(start)s - %(end)s).",
                              start=agreement.date_start, end=agreement.date_end))
        dates = self._get_dates()
        if not dates:
            raise UserError(_("No release date falls between %(start)s and %(end)s.",
                              start=self.date_from, end=self.date_to))
        if self.replace_existing:
            agreement.schedule_ids.filtered(
                lambda s: s.state == 'scheduled' and s.agreement_line_id in self.line_ids).unlink()
        values = []
        for line in self.line_ids:
            for date, qty in self._split(line, dates):
                values.append({'agreement_id': agreement.id, 'agreement_line_id': line.id,
                               'date': date, 'quantity': qty})
        if not values:
            raise UserError(_("Nothing to schedule: the committed quantity is already released or scheduled."))
        schedules = self.env['sale.blanket.order.schedule'].create(values)
        frequencies = dict(self._fields['frequency']._description_selection(self.env))
        agreement.message_post(body=_(
            "%(count)s release(s) generated (%(frequency)s, %(start)s - %(end)s).",
            count=len(schedules), frequency=frequencies[self.frequency],
            start=self.date_from, end=self.date_to))
        return {'type': 'ir.actions.act_window_close'}
