from odoo import fields, models


class PurchaseOtifDateLog(models.Model):
    _name = 'purchase.otif.date.log'
    _description = 'Purchase Line Date Change Log'
    _order = 'create_date desc, id desc'
    _rec_name = 'line_id'

    line_id = fields.Many2one('purchase.order.line', string='Purchase Line', required=True, index=True,
                              ondelete='cascade', readonly=True)
    order_id = fields.Many2one(related='line_id.order_id', store=True, index=True)
    partner_id = fields.Many2one(related='line_id.otif_vendor_id', string='Vendor', store=True)
    product_id = fields.Many2one(related='line_id.product_id', store=True)
    company_id = fields.Many2one(related='line_id.company_id', store=True)
    date_type = fields.Selection(
        [('expected', 'Expected Date'), ('confirmed', 'Confirmed Date')],
        string='Changed Date', required=True, default='expected', readonly=True)
    old_date = fields.Date(readonly=True)
    new_date = fields.Date(readonly=True)
    shift_days = fields.Integer(string='Shift (days)', readonly=True,
                                help='New date minus old date; positive values push the delivery out.')
    confirmed_date = fields.Date(string='Confirmed Date at Change', readonly=True)
    user_id = fields.Many2one('res.users', string='Changed By', required=True, readonly=True,
                              default=lambda self: self.env.user)
    change_date = fields.Datetime(string='Changed On', required=True, readonly=True, default=fields.Datetime.now)
    reason_id = fields.Many2one('purchase.otif.change.reason', readonly=True)
    supplier_caused = fields.Boolean(related='reason_id.supplier_caused', store=True)
    reason = fields.Text(string='Details', required=True, readonly=True)
