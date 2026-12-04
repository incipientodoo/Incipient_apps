from odoo import api, fields, models
from odoo.tools import float_compare, float_is_zero
from odoo.tools.sql import column_exists

MATCH_STATES = [
    ('none', 'Not Matched'),
    ('matched', 'Matched'),
    ('exception', 'Exception'),
]

MATCH_VALUE_FIELDS = [
    'match_ordered_qty', 'match_received_qty', 'match_prev_billed_qty', 'match_bill_qty', 'match_po_uom_id',
    'match_po_currency_id', 'match_po_price', 'match_bill_price', 'match_qty_variance', 'match_price_variance',
    'match_price_variance_pct', 'match_not_received_qty', 'match_over_billed_qty', 'match_label',
]

LINE_MATCH_FIELDS = {'quantity', 'price_unit', 'discount', 'product_uom_id', 'purchase_line_id', 'product_id'}

EMPTY_VALUES = {
    'applicable': False, 'ordered': 0.0, 'received': 0.0, 'prev_billed': 0.0, 'bill_qty': 0.0,
    'po_uom': None, 'po_currency': None, 'po_price': 0.0, 'bill_price': 0.0, 'qty_variance': 0.0,
    'price_variance': 0.0, 'price_variance_pct': 0.0, 'not_received': 0.0, 'over_billed': 0.0,
    'exceptions': {}, 'accepted': [], 'state': 'none', 'label': '', 'bill_on_ordered': False,
}


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    def _auto_init(self):
        # Create the stored status column upfront so installing on a large database does not evaluate every
        # journal item; the open vendor bills are evaluated by the post-init hook instead.
        if not column_exists(self.env.cr, 'account_move_line', 'match_state'):
            self.env.cr.execute("ALTER TABLE account_move_line ADD COLUMN match_state VARCHAR DEFAULT 'none'")
            self.env.cr.execute("ALTER TABLE account_move_line ALTER COLUMN match_state DROP DEFAULT")
        return super()._auto_init()

    match_state = fields.Selection(
        MATCH_STATES, string='Match Status', compute='_compute_match_state', store=True, copy=False,
        help='Three-way match of this vendor bill line against its purchase order line and receipts.')
    # Variances accepted by an approver (or covered by a credit note); a line stays matched as long as its
    # current variance does not exceed the accepted one.
    match_accepted_price_variance = fields.Float(
        string='Accepted Price Variance / Unit', digits='Product Price', copy=False, readonly=True)
    match_accepted_not_received_qty = fields.Float(
        string='Accepted Quantity Not Received', digits='Product Unit', copy=False, readonly=True)
    match_accepted_over_billed_qty = fields.Float(
        string='Accepted Over-billed Quantity', digits='Product Unit', copy=False, readonly=True)

    match_ordered_qty = fields.Float(string='Ordered', digits='Product Unit', compute='_compute_match_values')
    match_received_qty = fields.Float(string='Received', digits='Product Unit', compute='_compute_match_values')
    match_prev_billed_qty = fields.Float(
        string='Previously Billed', digits='Product Unit', compute='_compute_match_values',
        help='Quantity of this purchase order line on other posted vendor bills, minus credit notes.')
    match_bill_qty = fields.Float(
        string='This Bill', digits='Product Unit', compute='_compute_match_values',
        help='Quantity of this line in the unit of the purchase order line.')
    match_po_uom_id = fields.Many2one('uom.uom', string='PO Unit', compute='_compute_match_values')
    match_po_currency_id = fields.Many2one('res.currency', string='PO Currency', compute='_compute_match_values')
    match_po_price = fields.Monetary(
        string='PO Unit Price', currency_field='match_po_currency_id', compute='_compute_match_values',
        help='Purchase order unit price after discount.')
    match_bill_price = fields.Monetary(
        string='Bill Unit Price', currency_field='match_po_currency_id', compute='_compute_match_values',
        help='Bill unit price after discount, in the currency and unit of the purchase order line.')
    match_qty_variance = fields.Float(
        string='Qty Variance', digits='Product Unit', compute='_compute_match_values',
        help='Billed quantity minus the quantity received and not yet billed (ordered and not yet billed for '
             'products billed on ordered quantities). Positive: billed more than allowed.')
    match_price_variance = fields.Monetary(
        string='Price Variance / Unit', currency_field='match_po_currency_id', compute='_compute_match_values')
    match_price_variance_pct = fields.Float(
        string='Price Variance %', digits=(16, 2), compute='_compute_match_values')
    match_not_received_qty = fields.Float(
        string='Not Received', digits='Product Unit', compute='_compute_match_values')
    match_over_billed_qty = fields.Float(
        string='Over-billed', digits='Product Unit', compute='_compute_match_values')
    match_label = fields.Char(string='Match Result', compute='_compute_match_values')

    # ------------------------------------------------------------------
    # Matching
    # ------------------------------------------------------------------

    def _match_is_candidate(self):
        """Vendor bill product lines linked to a purchase order line take part in the match."""
        self.ensure_one()
        move = self.move_id
        return (move.move_type == 'in_invoice' and move.state != 'cancel' and self.display_type == 'product'
                and bool(self.purchase_line_id) and bool(self.company_id))

    def _match_prev_billed(self, po_line, po_uom):
        """Quantity of the PO line on other posted bills (credit notes deducted), in the PO line unit.

        Lines of this bill and credit notes reversing this bill are left out: the bill is compared with
        what was billed before it, and credit notes on this bill resolve its own exceptions instead.
        """
        move_id = self.move_id._origin.id or self.move_id.id
        prev = 0.0
        for other in po_line.invoice_lines:
            other_move = other.move_id
            if other_move.state != 'posted' or (other_move._origin.id or other_move.id) == move_id:
                continue
            if other_move.reversed_entry_id and other_move.reversed_entry_id.id == move_id:
                continue
            if other_move.move_type == 'in_invoice':
                sign = 1
            elif other_move.move_type == 'in_refund':
                sign = -1
            else:
                continue
            prev += sign * other.product_uom_id._compute_quantity(other.quantity, po_uom, round=False)
        return prev

    @api.model
    def _match_within(self, value, base, tol_type, tol_pct, tol_amount, precision):
        """Whether a positive variance stays within the tolerance (limits are inclusive)."""
        if float_compare(value, 0.0, precision_digits=precision) <= 0:
            return True
        pct = (value / base * 100.0) if base else 100.0
        pct_ok = float_compare(pct, tol_pct, precision_digits=4) <= 0
        amount_ok = float_compare(value, tol_amount, precision_digits=precision) <= 0
        if tol_type == 'percent':
            return pct_ok
        if tol_type == 'amount':
            return amount_ok
        return pct_ok and amount_ok

    def _match_values(self):
        """Compare each vendor bill line with its PO line and receipts.

        :return: dict {line: values} with quantities in the PO line unit and prices in the PO currency
        """
        result = {}
        qty_digits = self.env['decimal.precision'].precision_get('Product Unit')
        for line in self:
            if not line._match_is_candidate():
                result[line] = dict(EMPTY_VALUES)
                continue
            move = line.move_id
            po_line = line.purchase_line_id
            company = line.company_id
            po_uom = po_line.product_uom_id or po_line.product_id.uom_id
            bill_uom = line.product_uom_id or po_uom
            po_currency = po_line.currency_id or company.currency_id
            bill_currency = line.currency_id or company.currency_id
            date = move.invoice_date or move.date or fields.Date.context_today(line)
            tol = move.partner_id._match_tolerances(company)
            price_digits = max(po_currency.decimal_places, self.env['decimal.precision'].precision_get('Product Price'))

            ordered = po_line.product_qty
            received = po_line.qty_received
            prev_billed = line._match_prev_billed(po_line, po_uom)
            bill_qty = bill_uom._compute_quantity(line.quantity, po_uom, round=False)
            # Products billed "On ordered quantities" may be billed before receipt (as in Odoo's
            # account_3way_match): only quantities beyond the ordered quantity are an exception.
            bill_on_ordered = po_line.product_id.purchase_method == 'purchase'
            available = (ordered if bill_on_ordered else received) - prev_billed
            qty_variance = bill_qty - available

            po_price = po_line.price_unit * (1 - (po_line.discount or 0.0) / 100.0)
            bill_price = line.price_unit * (1 - (line.discount or 0.0) / 100.0)
            bill_price = bill_uom._compute_price(bill_price, po_uom)
            if bill_currency != po_currency:
                bill_price = bill_currency._convert(bill_price, po_currency, company, date, round=False)
            price_variance = bill_price - po_price
            if float_is_zero(price_variance, precision_digits=price_digits):
                price_variance = 0.0
            price_variance_pct = (price_variance / po_price * 100.0) if po_price else (100.0 if price_variance > 0 else 0.0)

            over_billed = max(0.0, prev_billed + bill_qty - ordered)
            not_received = 0.0 if bill_on_ordered else max(0.0, max(0.0, qty_variance) - over_billed)
            if float_is_zero(over_billed, precision_digits=qty_digits):
                over_billed = 0.0
            if float_is_zero(not_received, precision_digits=qty_digits):
                not_received = 0.0

            tol_amount = tol['match_price_tolerance_amount']
            if tol_amount and company.currency_id != po_currency:
                tol_amount = company.currency_id._convert(tol_amount, po_currency, company, date, round=False)

            exceptions = {}
            accepted = []
            # Price above PO (cheaper bills never raise an exception).
            if not line._match_within(price_variance, po_price, tol['match_price_tolerance_type'],
                                      tol['match_price_tolerance_pct'], tol_amount, price_digits):
                if float_compare(price_variance, line.match_accepted_price_variance, precision_digits=price_digits) > 0:
                    exceptions['price'] = price_variance * bill_qty
                else:
                    accepted.append('price')
            qty_args = (ordered, tol['match_qty_tolerance_type'], tol['match_qty_tolerance_pct'],
                        tol['match_qty_tolerance_qty'], qty_digits)
            if not line._match_within(not_received, *qty_args):
                if float_compare(not_received, line.match_accepted_not_received_qty, precision_digits=qty_digits) > 0:
                    exceptions['not_received'] = not_received * bill_price
                else:
                    accepted.append('not_received')
            if not line._match_within(over_billed, *qty_args):
                if float_compare(over_billed, line.match_accepted_over_billed_qty, precision_digits=qty_digits) > 0:
                    exceptions['over_billed'] = over_billed * bill_price
                else:
                    accepted.append('over_billed')

            result[line] = {
                'applicable': True,
                'ordered': ordered,
                'received': received,
                'prev_billed': prev_billed,
                'bill_qty': bill_qty,
                'po_uom': po_uom,
                'po_currency': po_currency,
                'po_price': po_price,
                'bill_price': bill_price,
                'qty_variance': qty_variance,
                'price_variance': price_variance,
                'price_variance_pct': price_variance_pct,
                'not_received': not_received,
                'over_billed': over_billed,
                'bill_on_ordered': bill_on_ordered,
                # amounts at risk per exception type, in PO currency
                'exceptions': exceptions,
                'accepted': accepted,
                'state': 'exception' if exceptions else 'matched',
                'date': date,
            }
            result[line]['label'] = line._match_label(result[line])
        return result

    def _match_type_texts(self, values):
        """Short text per exception type, e.g. {'not_received': '10 Units not received'}."""
        self.ensure_one()
        env = self.env
        uom_name = values['po_uom'].name if values['po_uom'] else ''
        qty_fmt = lambda q: ('%g' % round(q, 4))
        texts = {}
        if 'not_received' in values['exceptions']:
            texts['not_received'] = env._('%(qty)s %(uom)s not received', qty=qty_fmt(values['not_received']), uom=uom_name)
        if 'over_billed' in values['exceptions']:
            texts['over_billed'] = env._('%(qty)s %(uom)s over-billed', qty=qty_fmt(values['over_billed']), uom=uom_name)
        if 'price' in values['exceptions']:
            texts['price'] = env._('Price +%(amount)s/unit (%(pct).2f%%)',
                                   amount=values['po_currency'].format(values['price_variance']),
                                   pct=values['price_variance_pct'])
        return texts

    def _match_label(self, values):
        """Short human readable result, e.g. '10 not received · Price +0.50/unit (5.00%)'."""
        self.ensure_one()
        if not values['applicable']:
            return ''
        texts = self._match_type_texts(values)
        if texts:
            return ' · '.join(texts[t] for t in ('not_received', 'over_billed', 'price') if t in texts)
        if values['accepted']:
            return self.env._('Matched (variance accepted)')
        return self.env._('Matched')

    @api.depends(
        'move_id.move_type', 'move_id.state', 'move_id.partner_id', 'move_id.invoice_date', 'move_id.date',
        'display_type', 'quantity', 'price_unit', 'discount', 'product_uom_id', 'currency_id', 'company_id',
        'purchase_line_id', 'purchase_line_id.qty_received', 'purchase_line_id.qty_invoiced',
        'purchase_line_id.product_qty', 'purchase_line_id.price_unit', 'purchase_line_id.discount',
        'purchase_line_id.product_uom_id', 'purchase_line_id.invoice_lines.move_id.state',
        'purchase_line_id.invoice_lines.quantity', 'purchase_line_id.product_id.purchase_method',
        'match_accepted_price_variance', 'match_accepted_not_received_qty', 'match_accepted_over_billed_qty')
    def _compute_match_state(self):
        values = self._match_values()
        for line in self:
            line.match_state = values[line]['state']

    @api.depends(
        'move_id.move_type', 'move_id.state', 'move_id.partner_id', 'move_id.invoice_date', 'display_type',
        'quantity', 'price_unit', 'discount', 'product_uom_id', 'currency_id', 'purchase_line_id',
        'match_accepted_price_variance', 'match_accepted_not_received_qty', 'match_accepted_over_billed_qty')
    def _compute_match_values(self):
        values = self._match_values()
        for line in self:
            vals = values[line]
            line.update({
                'match_ordered_qty': vals['ordered'],
                'match_received_qty': vals['received'],
                'match_prev_billed_qty': vals['prev_billed'],
                'match_bill_qty': vals['bill_qty'],
                'match_po_uom_id': vals['po_uom'].id if vals['po_uom'] else False,
                'match_po_currency_id': vals['po_currency'].id if vals['po_currency'] else False,
                'match_po_price': vals['po_price'],
                'match_bill_price': vals['bill_price'],
                'match_qty_variance': vals['qty_variance'],
                'match_price_variance': vals['price_variance'],
                'match_price_variance_pct': vals['price_variance_pct'],
                'match_not_received_qty': vals['not_received'],
                'match_over_billed_qty': vals['over_billed'],
                'match_label': vals['label'],
            })

    def write(self, vals):
        res = super().write(vals)
        ctx = self.env.context
        if (not ctx.get('match_sync_running') and not ctx.get('match_skip_line_sync')
                and LINE_MATCH_FIELDS.intersection(vals)):
            bills = self.move_id.filtered(lambda m: m.move_type == 'in_invoice')
            if bills:
                bills._match_related_bills()._match_sync('bill')
        return res

    def action_register_payment(self, ctx=None):
        """Refuse to pay bills in three-way match exception when the company blocks their payment."""
        self.move_id._match_check_payment_allowed()
        return super().action_register_payment(ctx=ctx)

    def _match_accept(self, exception_types):
        """Accept the current variances of the given exception types on these lines."""
        values = self._match_values()
        for line in self:
            vals = values[line]
            if not vals['applicable']:
                continue
            update = {}
            if 'price' in exception_types:
                update['match_accepted_price_variance'] = max(vals['price_variance'], line.match_accepted_price_variance)
            if 'not_received' in exception_types:
                update['match_accepted_not_received_qty'] = max(vals['not_received'], line.match_accepted_not_received_qty)
            if 'over_billed' in exception_types:
                update['match_accepted_over_billed_qty'] = max(vals['over_billed'], line.match_accepted_over_billed_qty)
            if update:
                line.sudo().with_context(match_sync_running=True).write(update)
