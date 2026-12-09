from odoo import _, api, fields, models


class SaleOrderDeliveryAddress(models.Model):
    """One row per (sales order, delivery address): what goes there, at what cost, and how far it shipped."""
    _name = 'sale.order.delivery.address'
    _description = 'Sales Order Delivery Address Summary'
    _auto = False
    _order = 'order_id, sequence, id'
    _rec_name = 'partner_id'
    _depends = {
        'sale.order': ['partner_id', 'user_id', 'company_id', 'currency_id'],
        'sale.order.line': [
            'order_id', 'delivery_address_id', 'display_type', 'is_downpayment', 'is_delivery', 'sequence',
            'price_subtotal', 'product_uom_qty', 'qty_delivered',
        ],
    }

    order_id = fields.Many2one('sale.order', string='Order', readonly=True)
    partner_id = fields.Many2one('res.partner', string='Delivery Address', readonly=True)
    customer_id = fields.Many2one('res.partner', string='Customer', readonly=True)
    user_id = fields.Many2one('res.users', string='Salesperson', readonly=True)
    company_id = fields.Many2one('res.company', string='Company', readonly=True)
    currency_id = fields.Many2one('res.currency', readonly=True)
    order_state = fields.Selection(related='order_id.state', string='Order Status')
    sequence = fields.Integer(readonly=True)
    line_count = fields.Integer(string='Lines', readonly=True)
    amount_untaxed = fields.Monetary(string='Untaxed Amount', readonly=True)
    shipping_amount = fields.Monetary(string='Shipping Cost', readonly=True)
    product_uom_qty = fields.Float(string='Ordered Qty', digits='Product Unit', readonly=True)
    qty_delivered = fields.Float(string='Delivered Qty', digits='Product Unit', readonly=True)
    address_text = fields.Char(string='Address', compute='_compute_address_text')
    picking_ids = fields.Many2many('stock.picking', string='Deliveries', compute='_compute_deliveries')
    delivery_status = fields.Selection([
        ('quotation', 'Quotation'),
        ('none', 'Nothing to ship'),
        ('waiting', 'Waiting'),
        ('ready', 'Ready'),
        ('partial', 'Partially delivered'),
        ('done', 'Delivered'),
        ('cancel', 'Cancelled'),
    ], string='Delivery Status', compute='_compute_deliveries')

    @property
    def _table_query(self):
        return """
            SELECT MIN(l.id) AS id,
                   l.order_id AS order_id,
                   l.delivery_address_id AS partner_id,
                   so.partner_id AS customer_id,
                   so.user_id AS user_id,
                   so.company_id AS company_id,
                   so.currency_id AS currency_id,
                   MIN(l.sequence) AS sequence,
                   COUNT(l.id) FILTER (WHERE NOT COALESCE(l.is_delivery, FALSE)) AS line_count,
                   COALESCE(SUM(l.price_subtotal) FILTER (WHERE NOT COALESCE(l.is_delivery, FALSE)), 0)
                       AS amount_untaxed,
                   COALESCE(SUM(l.price_subtotal) FILTER (WHERE COALESCE(l.is_delivery, FALSE)), 0)
                       AS shipping_amount,
                   COALESCE(SUM(l.product_uom_qty) FILTER (WHERE NOT COALESCE(l.is_delivery, FALSE)), 0)
                       AS product_uom_qty,
                   COALESCE(SUM(l.qty_delivered) FILTER (WHERE NOT COALESCE(l.is_delivery, FALSE)), 0)
                       AS qty_delivered
              FROM sale_order_line l
              JOIN sale_order so ON so.id = l.order_id
             WHERE l.display_type IS NULL
               AND NOT COALESCE(l.is_downpayment, FALSE)
               AND l.delivery_address_id IS NOT NULL
          GROUP BY l.order_id, l.delivery_address_id, so.partner_id, so.user_id, so.company_id, so.currency_id
        """

    @api.depends('partner_id')
    def _compute_address_text(self):
        for row in self:
            if not row.partner_id:
                row.address_text = False
                continue
            parts = row.partner_id._display_address(without_company=True).split('\n')
            row.address_text = ', '.join(part.strip() for part in parts if part.strip())

    @api.depends('order_id', 'partner_id')
    def _compute_deliveries(self):
        for row in self:
            order = row.order_id.sudo()
            lines = order.order_line.filtered(
                lambda l, p=row.partner_id: l.delivery_address_id == p and not l.display_type and not l.is_delivery)
            pickings = lines.move_ids.picking_id.filtered(lambda p: p.picking_type_code == 'outgoing')
            row.picking_ids = [fields.Command.set(pickings.ids)]
            live = pickings.filtered(lambda p: p.state != 'cancel')
            if order.state in ('draft', 'sent'):
                status = 'quotation'
            elif order.state == 'cancel':
                status = 'cancel'
            elif not pickings:
                status = 'none'
            elif not live:
                status = 'cancel'
            elif all(p.state == 'done' for p in live):
                status = 'done'
            elif any(p.state == 'done' for p in live):
                status = 'partial'
            elif any(p.state == 'assigned' for p in live):
                status = 'ready'
            else:
                status = 'waiting'
            row.delivery_status = status

    def action_open_deliveries(self):
        self.ensure_one()
        pickings = self.picking_ids
        action = self.env['ir.actions.act_window']._for_xml_id('stock.action_picking_tree_all')
        action['name'] = _("Deliveries to %s", self.partner_id.display_name)
        action['context'] = {'create': False}
        if len(pickings) == 1:
            action.update(views=[(False, 'form')], res_id=pickings.id, view_mode='form')
        else:
            action['domain'] = [('id', 'in', pickings.ids)]
        return action
