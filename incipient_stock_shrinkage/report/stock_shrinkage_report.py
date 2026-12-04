from datetime import datetime, time, timedelta

import pytz

from odoo import api, fields, models, tools
from odoo.tools import SQL, date_utils

ADJUSTMENT_DIRECTION = [('loss', 'Loss'), ('gain', 'Gain')]


class StockShrinkageReport(models.Model):
    _name = 'stock.shrinkage.report'
    _description = 'Shrinkage Analysis'
    _auto = False
    _order = 'date desc, id desc'
    _rec_name = 'reference'
    _depends = {
        'stock.move': [
            'date', 'reference', 'company_id', 'product_id', 'product_qty', 'value', 'state', 'is_inventory',
            'location_id', 'location_dest_id', 'create_uid', 'adjustment_direction', 'adjustment_reason_id',
            'adjustment_note', 'adjustment_counted_by_id', 'adjustment_applied_by_id', 'adjustment_approved_by_id',
            'adjustment_approval_id',
        ],
        'product.product': ['product_tmpl_id'],
        'product.template': ['categ_id', 'uom_id'],
        'stock.location': ['warehouse_id'],
        'res.company': ['currency_id'],
    }

    date = fields.Datetime(readonly=True)
    reference = fields.Char(readonly=True)
    move_id = fields.Many2one('stock.move', readonly=True)
    company_id = fields.Many2one('res.company', readonly=True)
    currency_id = fields.Many2one('res.currency', readonly=True)
    product_id = fields.Many2one('product.product', readonly=True)
    product_tmpl_id = fields.Many2one('product.template', string='Product Template', readonly=True)
    categ_id = fields.Many2one('product.category', string='Product Category', readonly=True)
    location_id = fields.Many2one('stock.location', readonly=True)
    warehouse_id = fields.Many2one('stock.warehouse', readonly=True)
    loss_location_id = fields.Many2one('stock.location', readonly=True)
    reason_id = fields.Many2one('stock.adjustment.reason', readonly=True)
    note = fields.Char(readonly=True)
    counted_by_id = fields.Many2one('res.users', readonly=True)
    applied_by_id = fields.Many2one('res.users', readonly=True)
    approved_by_id = fields.Many2one('res.users', readonly=True)
    approval_id = fields.Many2one('stock.adjustment.approval', string='Approval Request', readonly=True)
    direction = fields.Selection(ADJUSTMENT_DIRECTION, string='Type', readonly=True)
    uom_id = fields.Many2one('uom.uom', string='Unit', readonly=True)
    quantity = fields.Float(digits='Product Unit', readonly=True,
                            help='Signed quantity: negative for a loss, positive for a gain.')
    loss_quantity = fields.Float(string='Lost Quantity', digits='Product Unit', readonly=True)
    gain_quantity = fields.Float(string='Found Quantity', digits='Product Unit', readonly=True)
    loss_value = fields.Monetary(readonly=True, currency_field='currency_id')
    gain_value = fields.Monetary(readonly=True, currency_field='currency_id')
    net_value = fields.Monetary(
        readonly=True, currency_field='currency_id',
        help='Gains minus losses: negative when more stock was lost than found.')
    adjustment_count = fields.Integer(string='# Adjustments', readonly=True)

    @property
    def _table_query(self):
        return SQL("""
            SELECT m.id AS id,
                   m.id AS move_id,
                   m.date AS date,
                   m.reference AS reference,
                   m.company_id AS company_id,
                   c.currency_id AS currency_id,
                   m.product_id AS product_id,
                   pp.product_tmpl_id AS product_tmpl_id,
                   pt.categ_id AS categ_id,
                   loc.id AS location_id,
                   loc.warehouse_id AS warehouse_id,
                   CASE WHEN m.adjustment_direction = 'loss' THEN m.location_dest_id ELSE m.location_id END
                       AS loss_location_id,
                   m.adjustment_reason_id AS reason_id,
                   m.adjustment_note AS note,
                   m.adjustment_counted_by_id AS counted_by_id,
                   COALESCE(m.adjustment_applied_by_id, m.create_uid) AS applied_by_id,
                   m.adjustment_approved_by_id AS approved_by_id,
                   m.adjustment_approval_id AS approval_id,
                   m.adjustment_direction AS direction,
                   pt.uom_id AS uom_id,
                   CASE WHEN m.adjustment_direction = 'loss' THEN -m.product_qty ELSE m.product_qty END AS quantity,
                   CASE WHEN m.adjustment_direction = 'loss' THEN m.product_qty ELSE 0 END AS loss_quantity,
                   CASE WHEN m.adjustment_direction = 'gain' THEN m.product_qty ELSE 0 END AS gain_quantity,
                   CASE WHEN m.adjustment_direction = 'loss' THEN ABS(COALESCE(m.value, 0)) ELSE 0 END AS loss_value,
                   CASE WHEN m.adjustment_direction = 'gain' THEN ABS(COALESCE(m.value, 0)) ELSE 0 END AS gain_value,
                   CASE WHEN m.adjustment_direction = 'loss' THEN -ABS(COALESCE(m.value, 0))
                        ELSE ABS(COALESCE(m.value, 0)) END AS net_value,
                   1 AS adjustment_count
              FROM stock_move m
              JOIN res_company c ON c.id = m.company_id
              JOIN product_product pp ON pp.id = m.product_id
              JOIN product_template pt ON pt.id = pp.product_tmpl_id
              JOIN stock_location loc
                ON loc.id = CASE WHEN m.adjustment_direction = 'loss' THEN m.location_id ELSE m.location_dest_id END
             WHERE m.state = 'done'
               AND m.is_inventory
               AND m.adjustment_direction IS NOT NULL
        """)

    # ------------------------------------------------------------------
    # Dashboard
    # ------------------------------------------------------------------

    @api.model
    def _dashboard_bounds(self, date_from, date_to):
        """Return the UTC datetimes of the start and the end of the period, in the user's timezone."""
        tz = pytz.timezone(self.env.user.tz or self.env.context.get('tz') or 'UTC')
        date_from = fields.Date.to_date(date_from)
        date_to = fields.Date.to_date(date_to)

        def to_utc(day, at):
            return tz.localize(datetime.combine(day, at)).astimezone(pytz.utc).replace(tzinfo=None)

        start = to_utc(date_from, time.min)
        end = to_utc(date_to, time.max.replace(microsecond=0))
        return start, end

    @api.model
    def _inventory_value_at(self, company, at_datetime):
        """Value of the stock of `company` at `at_datetime`, from Odoo's own valuation."""
        # archived products can still hold stock, so they count in the inventory value
        products = self.env['product.product'].with_company(company).with_context(
            allowed_company_ids=[company.id], active_test=False).search([
                ('is_storable', '=', True),
                ('company_id', 'in', [False, company.id]),
            ])
        if not products:
            return 0.0
        return sum(products.with_context(to_date=at_datetime).mapped('total_value'))

    @api.model
    def _group_rows(self, domain, groupby, limit=None):
        rows = []
        groups = self._read_group(
            domain, [groupby], ['loss_value:sum', 'gain_value:sum', 'net_value:sum', '__count'],
            order='loss_value:sum desc')
        for record, loss, gain, net, count in groups:
            rows.append({
                'id': record.id if record else False,
                'name': record.display_name if record else self.env._('Undefined'),
                'field': groupby,
                'loss': loss,
                'gain': gain,
                'net': net,
                'count': count,
            })
        if limit:
            rows = rows[:limit]
        return rows

    @api.model
    def get_dashboard_data(self, date_from=False, date_to=False):
        company = self.env.company
        today = fields.Date.context_today(self)
        date_from = fields.Date.to_date(date_from) if date_from else date_utils.start_of(today, 'month')
        date_to = fields.Date.to_date(date_to) if date_to else date_utils.end_of(today, 'month')
        if date_to < date_from:
            date_from, date_to = date_to, date_from
        start, end = self._dashboard_bounds(date_from, date_to)
        domain = [('company_id', '=', company.id), ('date', '>=', start), ('date', '<=', end)]

        [[loss, gain, net, count]] = self._read_group(
            domain, [], ['loss_value:sum', 'gain_value:sum', 'net_value:sum', '__count'])
        loss, gain, net = loss or 0.0, gain or 0.0, net or 0.0

        # FR-08: average inventory value of the period = mean of the opening value and of the value at each
        # month end of the period (for a single month: (opening + closing) / 2).
        now = fields.Datetime.now()
        points = [start - timedelta(seconds=1)]
        month_end = date_utils.end_of(date_from, 'month')
        while month_end < date_to:
            points.append(min(self._dashboard_bounds(month_end, month_end)[1], now))
            month_end = date_utils.end_of(month_end + timedelta(days=1), 'month')
        points.append(min(end, now))
        values = [self._inventory_value_at(company, point) for point in points]
        opening, closing = values[0], values[-1]
        average = sum(values) / len(values)
        shrinkage_rate = (loss / average * 100.0) if average else 0.0
        net_rate = (-net / average * 100.0) if average else 0.0

        pending = self.env['stock.adjustment.approval'].search_read(
            [('company_id', '=', company.id), ('state', '=', 'to_approve')], ['total_value'])

        trend = []
        for month_date, loss_m, gain_m in self._read_group(
                domain, ['date:month'], ['loss_value:sum', 'gain_value:sum'], order='date:month'):
            trend.append({
                'label': tools.format_date(self.env, month_date, date_format='MMM yyyy'),
                'loss': loss_m, 'gain': gain_m,
            })

        currency = company.currency_id
        return {
            'date_from': fields.Date.to_string(date_from),
            'date_to': fields.Date.to_string(date_to),
            'company': company.display_name,
            'currency': {
                'symbol': currency.symbol,
                'position': currency.position,
                'digits': currency.decimal_places,
            },
            'kpi': {
                'loss': loss,
                'gain': gain,
                'net': net,
                'count': count,
                'opening_value': opening,
                'value_points': len(values),
                'closing_value': closing,
                'average_value': average,
                'shrinkage_rate': shrinkage_rate,
                'net_rate': net_rate,
                'pending_count': len(pending),
                'pending_value': sum(p['total_value'] for p in pending),
            },
            'domain': [('company_id', '=', company.id), ('date', '>=', fields.Datetime.to_string(start)),
                       ('date', '<=', fields.Datetime.to_string(end))],
            'by_reason': self._group_rows(domain, 'reason_id'),
            'by_location': self._group_rows(domain, 'location_id', limit=10),
            'by_product': self._group_rows(domain, 'product_id', limit=10),
            'by_category': self._group_rows(domain, 'categ_id', limit=10),
            'by_user': self._group_rows(domain, 'applied_by_id', limit=10),
            'by_counter': self._group_rows(domain, 'counted_by_id', limit=10),
            'trend': trend,
        }
