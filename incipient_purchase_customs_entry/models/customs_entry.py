from collections import defaultdict

from markupsafe import Markup

from odoo import Command, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare, float_is_zero, format_amount

ENTRY_TYPES = [
    ('01', '01 - Consumption (free and dutiable)'),
    ('02', '02 - Consumption - Quota/Visa'),
    ('03', '03 - Consumption - AD/CVD'),
    ('06', '06 - Consumption - Foreign Trade Zone'),
    ('11', '11 - Informal - Free and Dutiable'),
    ('21', '21 - Warehouse'),
    ('23', '23 - Temporary Importation Bond'),
    ('other', 'Other'),
]

REFUND_STATUS = [
    ('not_claimed', 'Not Claimed'),
    ('claimed', 'Claimed'),
    ('received', 'Received'),
]

# Fields that stay editable on confirmed and cancelled entries (refund follow-up and free notes).
POST_CONFIRM_FIELDS = {
    'refund_status', 'refund_claim_date', 'refund_claim_reference', 'refund_received_date',
    'refund_received_amount', 'refund_note', 'note', 'user_id', 'message_main_attachment_id',
    'activity_ids', 'message_follower_ids', 'message_ids',
}


class CustomsEntry(models.Model):
    _name = 'incipient.customs.entry'
    _description = 'US Customs Entry'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'entry_date desc, id desc'
    _check_company_auto = True

    name = fields.Char(
        string='Entry Number', required=True, tracking=True, copy=False,
        help="CBP entry number from the entry summary (CBP Form 7501), e.g. ABC-1234567-8.")
    entry_type = fields.Selection(ENTRY_TYPES, default='01', required=True, tracking=True)
    entry_date = fields.Date(
        required=True, default=fields.Date.context_today, tracking=True,
        help="Entry date of the entry summary. Used for the landed cost, currency conversion and reports.")
    state = fields.Selection(
        [('draft', 'Draft'), ('confirmed', 'Confirmed'), ('cancel', 'Cancelled')],
        default='draft', required=True, readonly=True, copy=False, tracking=True)
    company_id = fields.Many2one(
        'res.company', required=True, default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one(
        'res.currency', required=True, default=lambda self: self._default_currency(), tracking=True,
        help="Currency of the amounts on the entry summary (normally USD).")
    company_currency_id = fields.Many2one(related='company_id.currency_id', string='Company Currency')
    user_id = fields.Many2one('res.users', string='Responsible', default=lambda self: self.env.user, tracking=True)
    port_id = fields.Many2one('incipient.customs.port', string='Port of Entry', tracking=True)
    importer_id = fields.Many2one(
        'res.partner', string='Importer of Record', tracking=True,
        default=lambda self: self.env.company.partner_id)
    importer_number = fields.Char(string='Importer Number', help="IRS/EIN or CBP-assigned importer number.")
    broker_id = fields.Many2one('res.partner', string='Customs Broker', tracking=True)
    picking_ids = fields.Many2many(
        'stock.picking', 'incipient_customs_entry_picking_rel', 'entry_id', 'picking_id', string='Receipts',
        check_company=True,
        domain="[('picking_type_code', '=', 'incoming'), ('state', '=', 'done')]",
        help="Receipts covered by this entry. Landed costs are applied to their receipt moves.")
    purchase_ids = fields.Many2many(
        'purchase.order', string='Purchase Orders', compute='_compute_purchase_ids',
        search='_search_purchase_ids')
    broker_bill_id = fields.Many2one(
        'account.move', string='Broker Bill', check_company=True, tracking=True, copy=False,
        domain="[('move_type', '=', 'in_invoice'), ('state', '!=', 'cancel')]",
        help="The broker's vendor bill for this entry. Confirmation warns when its amount differs from the entry total.")
    line_ids = fields.One2many('incipient.customs.entry.line', 'entry_id', string='Entry Lines', copy=True)
    fee_ids = fields.One2many('incipient.customs.entry.fee', 'entry_id', string='Fees', copy=True)
    duty_ids = fields.One2many('incipient.customs.entry.duty', 'entry_id', string='Duties')
    line_count = fields.Integer(compute='_compute_amounts', store=True)

    amount_entered = fields.Monetary(string='Entered Value', compute='_compute_amounts', store=True)
    amount_duty = fields.Monetary(string='Total Duty', compute='_compute_amounts', store=True, tracking=True)
    amount_fees = fields.Monetary(string='Total Fees', compute='_compute_amounts', store=True)
    amount_total = fields.Monetary(
        string='Entry Total', compute='_compute_amounts', store=True,
        help="Duties of all layers plus entry fees.")
    amount_refund_eligible = fields.Monetary(
        string='Refund-Eligible Duty', compute='_compute_amounts', store=True,
        help="Duty of the layers flagged as refund-eligible.")
    has_refund_eligible = fields.Boolean(compute='_compute_amounts', store=True)
    layer_summary = fields.Html(compute='_compute_layer_summary', sanitize=False)

    bill_amount = fields.Monetary(
        string='Broker Bill Amount', compute='_compute_bill_amount',
        help="Total of the broker bill's landed-cost lines (duty and fee products) converted to the entry "
             "currency, or the bill's untaxed total when it has no landed-cost lines.")
    bill_difference = fields.Monetary(string='Difference vs Bill', compute='_compute_bill_amount')
    bill_mismatch = fields.Boolean(compute='_compute_bill_amount')
    bill_mismatch_message = fields.Char(compute='_compute_bill_amount')

    landed_cost_id = fields.Many2one('stock.landed.cost', string='Landed Cost', readonly=True, copy=False)
    landed_cost_state = fields.Selection(related='landed_cost_id.state', string='Landed Cost Status')

    refund_status = fields.Selection(
        REFUND_STATUS, default='not_claimed', required=True, tracking=True, copy=False)
    refund_claim_date = fields.Date(tracking=True, copy=False)
    refund_claim_reference = fields.Char(string='Claim Reference', tracking=True, copy=False,
                                         help="Post Summary Correction / protest / claim number.")
    refund_received_date = fields.Date(tracking=True, copy=False)
    refund_received_amount = fields.Monetary(tracking=True, copy=False)
    refund_note = fields.Text(string='Refund Notes', copy=False)

    replaced_entry_id = fields.Many2one(
        'incipient.customs.entry', string='Re-created From', readonly=True, copy=False, index='btree_not_null',
        help="Cancelled entry this entry was re-created from.")
    replacement_ids = fields.One2many('incipient.customs.entry', 'replaced_entry_id', string='Re-created As')
    note = fields.Html(string='Notes')

    @api.model
    def _default_currency(self):
        usd = self.env.ref('base.USD', raise_if_not_found=False)
        if usd and usd.active:
            return usd
        return self.env.company.currency_id

    # ------------------------------------------------------------------ computes
    @api.depends('picking_ids.move_ids.purchase_line_id.order_id')
    def _compute_purchase_ids(self):
        for entry in self:
            entry.purchase_ids = entry.picking_ids.move_ids.purchase_line_id.order_id

    def _search_purchase_ids(self, operator, value):
        if operator not in ('in', 'any'):
            return NotImplemented
        orders = self.env['purchase.order'].browse(value) if operator == 'in' else \
            self.env['purchase.order'].search(value)
        return [('picking_ids', 'in', orders.picking_ids.ids)]

    @api.depends('line_ids.entered_value', 'line_ids.duty_total', 'fee_ids.amount',
                 'line_ids.duty_ids.amount', 'line_ids.duty_ids.refund_eligible')
    def _compute_amounts(self):
        for entry in self:
            duty = sum(entry.line_ids.mapped('duty_total'))
            fees = sum(entry.fee_ids.mapped('amount'))
            eligible = sum(entry.line_ids.duty_ids.filtered('refund_eligible').mapped('amount'))
            entry.line_count = len(entry.line_ids)
            entry.amount_entered = sum(entry.line_ids.mapped('entered_value'))
            entry.amount_duty = duty
            entry.amount_fees = fees
            entry.amount_total = duty + fees
            entry.amount_refund_eligible = eligible
            entry.has_refund_eligible = not entry.currency_id.is_zero(eligible)

    @api.depends('line_ids.duty_ids.amount', 'line_ids.duty_ids.layer_id', 'fee_ids.amount', 'currency_id')
    def _compute_layer_summary(self):
        for entry in self:
            totals = defaultdict(float)
            layers = self.env['incipient.customs.duty.layer']
            for duty in entry.line_ids.duty_ids:
                totals[duty.layer_id] += duty.amount
                layers |= duty.layer_id
            if not layers and not entry.fee_ids:
                entry.layer_summary = False
                continue
            rows = []
            for layer in layers.sorted(lambda layer: (layer.sequence, layer.id)):
                badge = Markup(' <span class="badge text-bg-warning">%s</span>') % self.env._('Refund eligible') \
                    if layer.refund_eligible else ''
                rows.append(Markup('<tr><td>%s%s</td><td class="text-end">%s</td></tr>') % (
                    layer.name, badge, format_amount(self.env, totals[layer], entry.currency_id)))
            fee_totals = defaultdict(float)
            for fee in entry.fee_ids:
                fee_totals[fee.fee_type_id] += fee.amount
            for fee_type, amount in fee_totals.items():
                rows.append(Markup('<tr><td>%s <span class="text-muted">(%s)</span></td>'
                                   '<td class="text-end">%s</td></tr>') % (
                    fee_type.name, self.env._('fee'), format_amount(self.env, amount, entry.currency_id)))
            rows.append(Markup('<tr class="fw-bold border-top"><td>%s</td><td class="text-end">%s</td></tr>') % (
                self.env._('Entry total'), format_amount(self.env, entry.amount_total, entry.currency_id)))
            entry.layer_summary = Markup(
                '<table class="table table-sm o_customs_layer_summary" style="max-width:560px">'
                '<thead><tr><th>%s</th><th class="text-end">%s</th></tr></thead><tbody>%s</tbody></table>') % (
                self.env._('Duty layer / fee'), self.env._('Amount'), Markup('').join(rows))

    @api.depends('broker_bill_id', 'broker_bill_id.amount_untaxed', 'broker_bill_id.invoice_line_ids.price_subtotal',
                 'amount_total', 'currency_id', 'company_id.customs_bill_tolerance')
    def _compute_bill_amount(self):
        for entry in self:
            bill = entry.broker_bill_id
            if not bill:
                entry.bill_amount = 0.0
                entry.bill_difference = 0.0
                entry.bill_mismatch = False
                entry.bill_mismatch_message = False
                continue
            amount = entry._get_bill_amount()
            entry.bill_amount = amount
            entry.bill_difference = entry.amount_total - amount
            tolerance = entry.company_id.currency_id._convert(
                entry.company_id.customs_bill_tolerance, entry.currency_id, entry.company_id,
                entry.entry_date or fields.Date.context_today(entry))
            entry.bill_mismatch = float_compare(
                abs(entry.bill_difference), tolerance, precision_rounding=entry.currency_id.rounding) > 0
            entry.bill_mismatch_message = self.env._(
                "The entry total %(total)s is %(diff)s %(direction)s the broker bill %(bill)s.",
                total=format_amount(self.env, entry.amount_total, entry.currency_id),
                diff=format_amount(self.env, abs(entry.bill_difference), entry.currency_id),
                direction=self.env._('below') if entry.bill_difference < 0 else self.env._('above'),
                bill=format_amount(self.env, amount, entry.currency_id)) if entry.bill_mismatch else False

    def _get_bill_amount(self):
        """Amount of the broker bill comparable with the entry total, in the entry currency."""
        self.ensure_one()
        bill = self.broker_bill_id.sudo()
        lines = bill.invoice_line_ids.filtered(lambda line: line.display_type == 'product')
        landed_lines = lines.filtered(lambda line: line.product_id.landed_cost_ok)
        amount = sum((landed_lines or lines).mapped('price_subtotal'))
        if bill.currency_id and bill.currency_id != self.currency_id:
            amount = bill.currency_id._convert(
                amount, self.currency_id, self.company_id,
                bill.invoice_date or bill.date or fields.Date.context_today(self))
        return amount

    # ------------------------------------------------------------------ constraints / ORM
    @api.constrains('name', 'company_id', 'state')
    def _check_unique_entry_number(self):
        for entry in self.filtered(lambda e: e.state != 'cancel'):
            duplicate = self.search([
                ('id', '!=', entry.id), ('name', '=', entry.name), ('company_id', '=', entry.company_id.id),
                ('state', '!=', 'cancel')], limit=1)
            if duplicate:
                raise ValidationError(self.env._(
                    "Entry number %(number)s is already used by another active customs entry. Cancel that entry "
                    "first if this one replaces it.", number=entry.name))

    @api.constrains('refund_received_amount')
    def _check_refund_amount(self):
        for entry in self:
            if entry.refund_received_amount < 0:
                raise ValidationError(self.env._("The refund received amount cannot be negative."))

    def write(self, vals):
        locked_fields = set(vals) - POST_CONFIRM_FIELDS - {'state', 'landed_cost_id'}
        if locked_fields and not self.env.context.get('customs_entry_force_write'):
            locked = self.filtered(lambda e: e.state != 'draft')
            if locked:
                raise UserError(self.env._(
                    "Confirmed or cancelled customs entries cannot be changed (%(entries)s). Cancel the entry and "
                    "re-create it to record a correction; the history is kept.",
                    entries=', '.join(locked.mapped('name'))))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_confirmed(self):
        for entry in self:
            if entry.state == 'confirmed':
                raise UserError(self.env._(
                    "Confirmed customs entry %(number)s cannot be deleted. Cancel it instead.", number=entry.name))
            if entry.landed_cost_id.sudo().state == 'done':
                raise UserError(self.env._(
                    "Customs entry %(number)s has a validated landed cost and cannot be deleted.", number=entry.name))

    def copy_data(self, default=None):
        vals_list = super().copy_data(default=default)
        for entry, vals in zip(self, vals_list):
            vals.setdefault('name', entry.name if entry.state == 'cancel' else self.env._('%s (copy)', entry.name))
            vals.setdefault('picking_ids', [Command.set(entry.picking_ids.ids)])
        return vals_list

    @api.onchange('picking_ids')
    def _onchange_picking_ids(self):
        for line in self.line_ids.filtered(lambda line: not line.move_id):
            line.move_id = line._find_receipt_move(self.picking_ids)

    # ------------------------------------------------------------------ fee allocation
    def _get_fee_allocation(self):
        """Allocate every entry fee to the lines by entered value (BR-03).

        :return: {fee record: {line record: amount in entry currency}}; rounding differences go to the line
                 with the largest entered value so the allocation always sums to the fee amount.
        """
        self.ensure_one()
        result = {}
        lines = self.line_ids
        total_value = sum(lines.mapped('entered_value'))
        for fee in self.fee_ids:
            allocation = {}
            if not lines:
                result[fee] = allocation
                continue
            if float_is_zero(total_value, precision_rounding=self.currency_id.rounding):
                share = self.currency_id.round(fee.amount / len(lines))
                allocation = {line: share for line in lines}
            else:
                allocation = {line: self.currency_id.round(fee.amount * line.entered_value / total_value)
                              for line in lines}
            difference = self.currency_id.round(fee.amount - sum(allocation.values()))
            if not self.currency_id.is_zero(difference):
                biggest = max(lines, key=lambda line: (line.entered_value, line.id or 0))
                allocation[biggest] += difference
            result[fee] = allocation
        return result

    # ------------------------------------------------------------------ actions
    def action_load_from_receipts(self):
        """Create one entry line per receipt move line (product and lot) of the linked receipts that is
        not on the entry yet, with HTS code, origin, quantity and the purchase value as entered value."""
        self.ensure_one()
        if self.state != 'draft':
            raise UserError(self.env._("Lines can only be loaded on draft entries."))
        if not self.picking_ids:
            raise UserError(self.env._("Link at least one receipt to the entry first."))
        existing = {(line.move_id.id, line.lot_id.id) for line in self.line_ids}
        values = []
        sequence = max(self.line_ids.mapped('sequence') or [0])
        for move in self.picking_ids.move_ids.filtered(lambda m: m.state == 'done' and m.product_id.is_storable):
            groups = defaultdict(float)
            for move_line in move.move_line_ids:
                groups[move_line.lot_id] += move_line.quantity_product_uom
            for lot, qty in groups.items():
                if (move.id, lot.id) in existing or float_is_zero(qty, precision_rounding=move.product_id.uom_id.rounding):
                    continue
                sequence += 1
                product = move.product_id
                country = lot.customs_origin_country_id or product.product_tmpl_id._get_customs_origin_country()
                values.append({
                    'entry_id': self.id,
                    'sequence': sequence,
                    'line_number': str(sequence),
                    'product_id': product.id,
                    'lot_id': lot.id,
                    'move_id': move.id,
                    'quantity': qty,
                    'hts_code': product.hts_code,
                    'country_id': country.id,
                    'entered_value': self._get_move_purchase_value(move, qty),
                })
        if not values:
            raise UserError(self.env._("All receipt lines of the linked receipts are already on the entry."))
        self.env['incipient.customs.entry.line'].create(values)
        return True

    def _get_move_purchase_value(self, move, qty):
        """Purchase value of ``qty`` (product UoM) of ``move`` in the entry currency."""
        po_line = move.purchase_line_id
        if not po_line:
            return 0.0
        price_unit = po_line.price_unit_discounted
        price_unit = po_line.product_uom_id._compute_price(price_unit, move.product_id.uom_id)
        return po_line.currency_id._convert(
            price_unit * qty, self.currency_id, self.company_id, self.entry_date or fields.Date.context_today(self))

    def action_open_import(self):
        self.ensure_one()
        if self.state != 'draft':
            raise UserError(self.env._("Lines can only be imported on draft entries."))
        return {
            'name': self.env._('Import Broker Entry Summary'),
            'type': 'ir.actions.act_window',
            'res_model': 'incipient.customs.entry.import',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_entry_id': self.id},
        }

    def _check_ready_to_confirm(self):
        """BR-01 and the technical prerequisites of the landed cost. Raises a UserError naming every
        missing field per line."""
        for entry in self:
            if entry.state != 'draft':
                raise UserError(self.env._("Only draft customs entries can be confirmed."))
            if not entry.line_ids:
                raise UserError(self.env._("Customs entry %(number)s has no lines.", number=entry.name))
            if not entry.picking_ids:
                raise UserError(self.env._(
                    "Link the receipts covered by customs entry %(number)s before confirming it.", number=entry.name))
            problems = []
            for line in entry.line_ids.sorted('sequence'):
                missing = []
                if not line.hts_code:
                    missing.append(self.env._('HTS code'))
                if not line.country_id:
                    missing.append(self.env._('country of origin'))
                if float_compare(line.quantity, 0.0, precision_rounding=line.product_uom_id.rounding or 0.01) <= 0:
                    missing.append(self.env._('quantity'))
                if float_compare(line.entered_value, 0.0, precision_rounding=entry.currency_id.rounding) <= 0:
                    missing.append(self.env._('entered value'))
                if not line.move_id:
                    missing.append(self.env._('receipt move (the product/lot is not on a linked receipt)'))
                if missing:
                    problems.append(self.env._(
                        "Line %(line)s (%(product)s): missing %(fields)s",
                        line=line.line_number or line.sequence, product=line.product_id.display_name,
                        fields=', '.join(missing)))
            if problems:
                raise UserError(self.env._(
                    "Customs entry %(number)s cannot be confirmed:\n%(problems)s",
                    number=entry.name, problems='\n'.join(problems)))
            not_valuated = entry.line_ids.product_id.filtered(lambda p: p.cost_method not in ('fifo', 'average'))
            if not_valuated:
                raise UserError(self.env._(
                    "Landed costs only apply to products costed in FIFO or Average Cost (AVCO). Change the costing "
                    "method of the category of: %(products)s", products=', '.join(not_valuated.mapped('display_name'))))
            layers = entry.line_ids.duty_ids.filtered(lambda d: not d.currency_id.is_zero(d.amount)).layer_id
            missing_products = [layer.name for layer in layers if not layer.product_id] + \
                [fee.fee_type_id.name for fee in entry.fee_ids if not fee.fee_type_id.product_id]
            if missing_products:
                raise UserError(self.env._(
                    "Set a landed cost product on these duty layers / fee types (Purchase > Configuration): %s",
                    ', '.join(missing_products)))
            if entry.currency_id.is_zero(entry.amount_total):
                raise UserError(self.env._(
                    "Customs entry %(number)s has no duty and no fees to record.", number=entry.name))

    def action_confirm(self):
        self._check_ready_to_confirm()
        if not self.env.context.get('customs_skip_bill_check'):
            mismatched = self.filtered('bill_mismatch')
            if mismatched:
                return mismatched[0]._action_open_bill_mismatch_wizard()
        for entry in self:
            entry._create_landed_cost()
            entry.with_context(customs_entry_force_write=True).write({'state': 'confirmed'})
            if entry.bill_mismatch:
                entry.message_post(body=self.env._(
                    "Confirmed although the entry total %(entry)s differs from the broker bill %(bill)s "
                    "(difference %(diff)s).",
                    entry=format_amount(self.env, entry.amount_total, entry.currency_id),
                    bill=format_amount(self.env, entry.bill_amount, entry.currency_id),
                    diff=format_amount(self.env, entry.bill_difference, entry.currency_id)))
            if entry.company_id.customs_auto_validate_landed_cost:
                entry.landed_cost_id.sudo().button_validate()
        return True

    def _action_open_bill_mismatch_wizard(self):
        self.ensure_one()
        return {
            'name': self.env._('Broker Bill Difference'),
            'type': 'ir.actions.act_window',
            'res_model': 'incipient.customs.confirm.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_entry_id': self.id},
        }

    def _get_landed_cost_allocation(self):
        """Exact landed cost per (cost product, label) and receipt move, in company currency.

        :return: (cost_lines, allocation) where cost_lines is an ordered dict
                 {(product, label): total} and allocation is {(product, label): {move: amount}}.
        """
        self.ensure_one()
        company_currency = self.company_id.currency_id
        date = self.entry_date or fields.Date.context_today(self)

        def to_company(amount):
            return self.currency_id._convert(amount, company_currency, self.company_id, date)

        allocation = defaultdict(lambda: defaultdict(float))
        for line in self.line_ids:
            for duty in line.duty_ids.filtered(lambda d: not d.currency_id.is_zero(d.amount)):
                key = (duty.layer_id.product_id, self.env._('%(layer)s - Entry %(entry)s',
                                                            layer=duty.layer_id.name, entry=self.name))
                allocation[key][line.move_id] += to_company(duty.amount)
        for fee, per_line in self._get_fee_allocation().items():
            key = (fee.fee_type_id.product_id, self.env._('%(fee)s - Entry %(entry)s',
                                                          fee=fee.fee_type_id.name, entry=self.name))
            for line, amount in per_line.items():
                allocation[key][line.move_id] += to_company(amount)
        cost_lines = {key: company_currency.round(sum(per_move.values())) for key, per_move in allocation.items()}
        return cost_lines, allocation

    def _create_landed_cost(self):
        self.ensure_one()
        cost_lines, allocation = self._get_landed_cost_allocation()
        moves = self.line_ids.move_id
        landed_cost = self.env['stock.landed.cost'].sudo().create({
            'date': self.entry_date,
            'target_model': 'picking',
            'picking_ids': [Command.set(moves.picking_id.ids)],
            'vendor_bill_id': self.broker_bill_id.id,
            'company_id': self.company_id.id,
            'customs_entry_id': self.id,
            'cost_lines': [Command.create({
                'name': label,
                'product_id': product.id,
                'price_unit': amount,
                'split_method': 'equal',
                'account_id': product.product_tmpl_id.get_product_accounts()['expense'].id,
            }) for (product, label), amount in cost_lines.items()],
        })
        landed_cost.compute_landed_cost()
        self.with_context(customs_entry_force_write=True).landed_cost_id = landed_cost
        self.message_post(body=Markup('%s <a href="#" data-oe-model="stock.landed.cost" data-oe-id="%s">%s</a>') % (
            self.env._('Landed cost created:'), landed_cost.id, landed_cost.name))
        return landed_cost

    def _prepare_adjustment_lines(self, landed_cost):
        """Valuation adjustment lines putting exactly each line's own duties and allocated fees on its
        receipt move (AC-03), used instead of the standard split methods."""
        self.ensure_one()
        __, allocation = self._get_landed_cost_allocation()
        company_currency = self.company_id.currency_id
        values = []
        for cost_line in landed_cost.cost_lines:
            per_move = allocation.get((cost_line.product_id, cost_line.name))
            if per_move is None:
                continue
            rounded = {move: company_currency.round(amount) for move, amount in per_move.items()}
            difference = company_currency.round(cost_line.price_unit - sum(rounded.values()))
            if not company_currency.is_zero(difference) and rounded:
                biggest = max(rounded, key=lambda move: rounded[move])
                rounded[biggest] += difference
            for move, amount in rounded.items():
                qty = move.product_uom._compute_quantity(move.quantity, move.product_id.uom_id)
                values.append({
                    'cost_id': landed_cost.id,
                    'cost_line_id': cost_line.id,
                    'move_id': move.id,
                    'product_id': move.product_id.id,
                    'quantity': qty,
                    'former_cost': move._get_value(),
                    'weight': move.product_id.weight * qty,
                    'volume': move.product_id.volume * qty,
                    'additional_landed_cost': amount,
                })
        return values

    def action_cancel(self):
        for entry in self:
            if entry.state == 'cancel':
                continue
            if entry.landed_cost_id.sudo().state == 'done':
                raise UserError(self.env._(
                    "Customs entry %(number)s cannot be cancelled because its landed cost %(cost)s is already "
                    "validated and has updated the product costs.", number=entry.name,
                    cost=entry.landed_cost_id.sudo().name))
            if entry.landed_cost_id.sudo().state == 'draft':
                entry.landed_cost_id.sudo().with_context(customs_entry_cancel=True).button_cancel()
            entry.with_context(customs_entry_force_write=True).write({'state': 'cancel'})
        return True

    def action_recreate(self):
        """Re-create a cancelled entry as a new draft (BR-04), keeping the cancelled one as history."""
        self.ensure_one()
        if self.state != 'cancel':
            raise UserError(self.env._("Only cancelled entries can be re-created."))
        new_entry = self.copy({'replaced_entry_id': self.id, 'broker_bill_id': self.broker_bill_id.id})
        self.message_post(body=Markup('%s <a href="#" data-oe-model="%s" data-oe-id="%s">%s</a>') % (
            self.env._('Re-created as'), new_entry._name, new_entry.id, new_entry.display_name))
        return new_entry._get_formview_action()

    def _get_formview_action(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
        }

    def action_mark_refund_claimed(self):
        for entry in self:
            entry._check_refund_eligible()
            entry.write({
                'refund_status': 'claimed',
                'refund_claim_date': entry.refund_claim_date or fields.Date.context_today(entry),
            })
        return True

    def action_mark_refund_received(self):
        for entry in self:
            entry._check_refund_eligible()
            entry.write({
                'refund_status': 'received',
                'refund_claim_date': entry.refund_claim_date or fields.Date.context_today(entry),
                'refund_received_date': entry.refund_received_date or fields.Date.context_today(entry),
                'refund_received_amount': entry.refund_received_amount or entry.amount_refund_eligible,
            })
        return True

    def action_reset_refund_status(self):
        self.write({'refund_status': 'not_claimed', 'refund_received_date': False, 'refund_received_amount': 0.0})
        return True

    def _check_refund_eligible(self):
        self.ensure_one()
        if self.state != 'confirmed':
            raise UserError(self.env._(
                "Only confirmed customs entries can be claimed for a refund (%(number)s).", number=self.name))
        if not self.has_refund_eligible:
            raise UserError(self.env._(
                "Customs entry %(number)s has no refund-eligible duty.", number=self.name))

    def action_view_landed_cost(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'stock.landed.cost',
            'res_id': self.landed_cost_id.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
        }

    def action_view_receipts(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('stock.action_picking_tree_all')
        action['domain'] = [('id', 'in', self.picking_ids.ids)]
        action['context'] = {'create': False}
        if len(self.picking_ids) == 1:
            action.update(view_mode='form', views=[(False, 'form')], res_id=self.picking_ids.id)
        return action

    def action_view_purchases(self):
        self.ensure_one()
        orders = self.purchase_ids
        action = self.env['ir.actions.act_window']._for_xml_id('purchase.purchase_form_action')
        action['domain'] = [('id', 'in', orders.ids)]
        action['context'] = {'create': False}
        if len(orders) == 1:
            action.update(view_mode='form', views=[(False, 'form')], res_id=orders.id)
        return action

    def action_view_broker_bill(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'account.move',
            'res_id': self.broker_bill_id.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
        }

    def action_view_replacement(self):
        self.ensure_one()
        return self.replacement_ids[:1]._get_formview_action()
