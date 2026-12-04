from datetime import datetime, time

from odoo import _, api, fields, models
from odoo.tools.safe_eval import safe_eval


class StockWarehouseOrderpoint(models.Model):
    _inherit = 'stock.warehouse.orderpoint'

    blanket_forecast_qty = fields.Float(
        string="Agreement Forecast", compute='_compute_blanket_forecast_qty', digits='Product Unit',
        help="Unreleased sales agreement releases inside the planning horizon, deducted from the forecast "
             "of this reordering rule. They are replaced by the real demand once the release order is confirmed.")

    def _blanket_applies(self):
        """Agreement demand is planned in the warehouse stock location (or a parent of it)."""
        self.ensure_one()
        stock_location = self.warehouse_id.lot_stock_id
        return bool(stock_location and self.location_id
                    and (stock_location == self.location_id
                         or stock_location.parent_path.startswith(self.location_id.parent_path)))

    def _blanket_horizon_end(self):
        """Planning horizon end when this rule's product is sold under a confirmed agreement, else False."""
        self.ensure_one()
        if not self.product_id or not self.warehouse_id:
            return False
        has_agreement = self.env['sale.blanket.order.line'].sudo().search_count([  # sudo: any user may open orderpoints
            ('product_id', '=', self.product_id.id), ('state', '=', 'confirmed'),
            ('agreement_id.warehouse_id', '=', self.warehouse_id.id)], limit=1)
        if not has_agreement or not self._blanket_applies():
            return False
        return self.env['sale.blanket.order.schedule'].with_company(self.company_id)._get_horizon_end(self.company_id)

    def _get_product_context(self):
        """Look at real demand over the same planning horizon as the agreement forecast, so that a release
        turning into a confirmed order moves demand from forecast to order without changing the total."""
        context = super()._get_product_context()
        horizon_end = self._blanket_horizon_end()
        if horizon_end:
            horizon_dt = datetime.combine(horizon_end, time.max)
            if not context.get('to_date') or horizon_dt > context['to_date']:
                context = dict(context, to_date=horizon_dt)
        return context

    def _get_blanket_forecast(self):
        result = dict.fromkeys(self.ids, 0.0)
        orderpoints = self.filtered(lambda op: op.product_id and op.warehouse_id)
        if not orderpoints:
            return result
        Schedule = self.env['sale.blanket.order.schedule']
        for company, company_orderpoints in orderpoints.grouped('company_id').items():
            demand = Schedule.with_company(company)._get_forecast_demand(
                company_orderpoints.product_id, Schedule._get_horizon_end(company))
            for orderpoint in company_orderpoints:
                qty = demand.get((orderpoint.product_id.id, orderpoint.warehouse_id.id), 0.0)
                if qty and orderpoint._blanket_applies():
                    result[orderpoint.id] = orderpoint.product_id.uom_id._compute_quantity(
                        qty, orderpoint.product_uom, round=False)
        return result

    @api.depends('product_id', 'location_id', 'warehouse_id')
    def _compute_blanket_forecast_qty(self):
        forecast = self._get_blanket_forecast() if self.ids else {}
        for orderpoint in self:
            orderpoint.blanket_forecast_qty = forecast.get(orderpoint.id, 0.0)

    def _quantity_in_progress(self):
        """Agreement forecast is future outgoing demand: it lowers the quantity in progress (FR-06)."""
        res = super()._quantity_in_progress()
        for orderpoint_id, qty in self._get_blanket_forecast().items():
            if qty:
                res[orderpoint_id] = res.get(orderpoint_id, 0.0) - qty
        return res

    def _get_orderpoint_action(self):
        """Also propose replenishment for agreement products without a reordering rule."""
        action = super()._get_orderpoint_action()
        self._create_blanket_orderpoints()
        return action

    @api.model
    def _create_blanket_orderpoints(self):
        Schedule = self.env['sale.blanket.order.schedule']
        values_list = []
        for company in self.env.companies:
            horizon_end = Schedule._get_horizon_end(company)
            schedules = Schedule.sudo().search([  # sudo: cross-user schedules
                ('company_id', '=', company.id), ('forecast_product_qty', '>', 0),
                ('agreement_state', '=', 'confirmed'), ('date', '<=', horizon_end),
            ])
            products = schedules.product_id.filtered(lambda p: p.is_storable)
            if not products:
                continue
            demand = Schedule.with_company(company)._get_forecast_demand(products, horizon_end)
            existing = self.with_context(active_test=False).search_fetch(
                [('product_id', 'in', products.ids), ('company_id', '=', company.id)],
                ['product_id', 'location_id', 'warehouse_id'])
            covered = {(op.product_id.id, op.warehouse_id.id) for op in existing}
            for (product_id, warehouse_id), qty in demand.items():
                if (product_id, warehouse_id) in covered or not warehouse_id:
                    continue
                warehouse = self.env['stock.warehouse'].browse(warehouse_id)
                product = self.env['product.product'].browse(product_id)
                available = product.with_context(
                    location=warehouse.lot_stock_id.id,
                    to_date=datetime.combine(horizon_end, time.max)).virtual_available
                in_progress = product._get_quantity_in_progress(location_ids=warehouse.lot_stock_id.ids)[0]
                available += in_progress.get((product.id, warehouse.lot_stock_id.id), 0.0)
                if product.uom_id.compare(available - qty, 0.0) >= 0:
                    continue
                values = self._get_orderpoint_values(product.id, warehouse.lot_stock_id.id)
                values.update({
                    'name': _('Replenishment Report'),
                    'warehouse_id': warehouse.id,
                    'company_id': company.id,
                })
                values_list.append(values)
        if values_list:
            self.env['stock.warehouse.orderpoint'].with_user(self.env.ref('base.user_root')).create(values_list)

    def action_view_blanket_forecast(self):
        self.ensure_one()
        action = self.env['sale.blanket.order.schedule'].action_open_forecast()
        action['domain'] = list(action['domain']) + [
            ('product_id', '=', self.product_id.id), ('warehouse_id', '=', self.warehouse_id.id)]
        action['context'] = dict(safe_eval(action.get('context') or '{}'), create=False) \
            if isinstance(action.get('context'), str) else dict(action.get('context') or {}, create=False)
        return action
