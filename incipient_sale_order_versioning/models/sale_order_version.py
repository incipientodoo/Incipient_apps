import re

from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Domain
from odoo.tools import float_compare, formatLang

# Line values compared between two versions, with the precision used for float values.
COMPARED_FIELDS = ('product', 'product_uom_qty', 'uom', 'price_unit', 'discount', 'taxes')
FLOAT_DIGITS = {'product_uom_qty': 4, 'price_unit': 6, 'discount': 4}


class SaleOrderVersion(models.Model):
    _name = 'sale.order.version'
    _description = "Sales Order Version"
    _order = 'order_id, version_number desc'

    order_id = fields.Many2one('sale.order', required=True, readonly=True,
                               index=True, ondelete='cascade')
    company_id = fields.Many2one(related='order_id.company_id', store=True, index=True)
    order_user_id = fields.Many2one(related='order_id.user_id', string="Salesperson", store=True)
    version_number = fields.Integer(string="Version", required=True, readonly=True)
    name = fields.Char(string="Reference", required=True, readonly=True,
                       help="Order number of this version, e.g. S00012-R2.")
    kind = fields.Selection(string="Type", selection=[
        ('version', "Quotation"),
        ('amendment', "Amendment"),
    ], required=True, default='version', readonly=True)
    reason = fields.Text(required=True, readonly=True)
    reason_category_id = fields.Many2one('sale.order.version.reason', readonly=True)
    user_id = fields.Many2one('res.users', string="Author", required=True, readonly=True,
                              default=lambda self: self.env.user)
    date = fields.Datetime(required=True, readonly=True, default=fields.Datetime.now)
    is_current = fields.Boolean(string="Current", readonly=True, default=True,
                                help="The current version is the live order itself; older versions are frozen.")
    state = fields.Selection([
        ('current', "Current"),
        ('amending', "Amendment in progress"),
        ('superseded', "Superseded"),
    ], compute='_compute_state')

    # Acceptance (FR-06)
    is_accepted = fields.Boolean(string="Accepted", readonly=True)
    acceptance_method = fields.Selection([
        ('signature', "Portal signature"),
        ('payment', "Online payment"),
        ('manual', "Manual confirmation"),
    ], readonly=True)
    accepted_on = fields.Datetime(readonly=True)
    accepted_by = fields.Char(readonly=True)

    # Snapshot of the order when the version was frozen.
    partner_id = fields.Many2one('res.partner', string="Customer", readonly=True)
    pricelist_id = fields.Many2one('product.pricelist', readonly=True)
    payment_term_id = fields.Many2one('account.payment.term', readonly=True)
    validity_date = fields.Date(string="Expiration", readonly=True)
    note = fields.Html(string="Terms and Conditions", readonly=True)
    currency_id = fields.Many2one('res.currency', readonly=True)
    snapshot_amount_untaxed = fields.Monetary(currency_field='currency_id', readonly=True)
    snapshot_amount_tax = fields.Monetary(currency_field='currency_id', readonly=True)
    snapshot_amount_total = fields.Monetary(currency_field='currency_id', readonly=True)
    line_ids = fields.One2many('sale.order.version.line', 'version_id', string="Lines", readonly=True)
    change_summary = fields.Html(sanitize=False, readonly=True,
                                 help="Differences with the previous version.")

    amount_untaxed = fields.Monetary(string="Untaxed Amount", compute='_compute_amounts',
                                     currency_field='display_currency_id')
    amount_tax = fields.Monetary(string="Taxes", compute='_compute_amounts',
                                 currency_field='display_currency_id')
    amount_total = fields.Monetary(string="Total", compute='_compute_amounts',
                                   currency_field='display_currency_id')
    display_currency_id = fields.Many2one('res.currency', compute='_compute_amounts')

    _version_unique = models.Constraint(
        'UNIQUE(order_id, version_number)',
        "Version numbers are never reused on an order.",
    )

    @api.depends('version_number')
    def _compute_display_name(self):
        """Display versions as "Rev N"."""
        for version in self:
            version.display_name = _("Rev %s", version.version_number)

    @api.model
    def _search_display_name(self, operator, value):
        """Also find versions by their "Rev N" label or number."""
        # Versions are displayed as "Rev 2": also find them by "Rev 2", "rev2" or "2".
        domain = super()._search_display_name(operator, value)
        match = isinstance(value, str) and operator in ('ilike', '=', '=ilike') and re.fullmatch(
            r'\s*(?:rev\.?\s*)?(\d+)\s*', value, re.IGNORECASE)
        if match:
            domain = Domain.OR([domain, Domain('version_number', '=', int(match.group(1)))])
        return domain

    @api.depends('is_current', 'kind', 'order_id.amendment_in_progress')
    def _compute_state(self):
        """Set the version status: current, amendment in progress or superseded."""
        for version in self:
            if not version.is_current:
                version.state = 'superseded'
            elif version.kind == 'amendment' and version.order_id.amendment_in_progress:
                version.state = 'amending'
            else:
                version.state = 'current'

    @api.depends('is_current', 'snapshot_amount_total', 'order_id.amount_total', 'order_id.currency_id')
    def _compute_amounts(self):
        """Show the live order amounts for the current version and the snapshot amounts for frozen ones."""
        for version in self:
            if version.is_current:
                order = version.order_id
                version.display_currency_id = order.currency_id
                version.amount_untaxed = order.amount_untaxed
                version.amount_tax = order.amount_tax
                version.amount_total = order.amount_total
            else:
                version.display_currency_id = version.currency_id
                version.amount_untaxed = version.snapshot_amount_untaxed
                version.amount_tax = version.snapshot_amount_tax
                version.amount_total = version.snapshot_amount_total

    # ------------------------------------------------------------------ protection (AC-06)

    def write(self, vals):
        """Keep versions read-only; only the versioning flow can write them."""
        if not self.env.context.get('sale_version_write'):
            raise UserError(_("Order versions are read-only. Only the current version of the order can be changed."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_never(self):
        """Prevent deleting versions, which are the audit trail of the order."""
        if not self.env.context.get('sale_version_write'):
            raise UserError(_("Order versions cannot be deleted: they are the audit trail of the order."))

    # ------------------------------------------------------------------ snapshot

    @api.model
    def _line_values_from_order_line(self, line):
        """Return the comparable values of a live order line, in the same shape as a snapshot line."""
        return {
            'key': line.id,
            'sequence': line.sequence,
            'display_type': line.display_type or False,
            'name': line.name,
            'product': line.product_id,
            'product_uom_qty': line.product_uom_qty,
            'uom': line.product_uom_id,
            'price_unit': line.price_unit,
            'discount': line.discount,
            'taxes': line.tax_ids,
            'price_subtotal': line.price_subtotal,
            'price_total': line.price_total,
        }

    def _get_line_values(self):
        """Lines of this version as dicts: the live order lines for the current version, else the snapshot."""
        self.ensure_one()
        if self.is_current:
            lines = self.order_id.order_line.filtered(lambda line: not line.is_downpayment)
            return [self._line_values_from_order_line(line) for line in lines]
        return [{
            'key': line.source_line_id or 'snapshot-%s' % line.id,
            'sequence': line.sequence,
            'display_type': line.display_type or False,
            'name': line.name,
            'product': line.product_id,
            'product_uom_qty': line.product_uom_qty,
            'uom': line.product_uom_id,
            'price_unit': line.price_unit,
            'discount': line.discount,
            'taxes': line.tax_ids,
            'price_subtotal': line.price_subtotal,
            'price_total': line.price_total,
        } for line in self.line_ids]

    def _get_totals(self):
        """Return the untaxed, tax and total amounts of the version for the comparison."""
        self.ensure_one()
        return {
            'amount_untaxed': self.amount_untaxed,
            'amount_tax': self.amount_tax,
            'amount_total': self.amount_total,
        }

    def _freeze(self):
        """Store the order as it is now in this (current) version and make it read-only."""
        for version in self.filtered('is_current'):
            order = version.order_id
            line_commands = [Command.create({
                'sequence': line.sequence,
                'display_type': line.display_type,
                'name': line.name,
                'product_id': line.product_id.id,
                'product_uom_qty': line.product_uom_qty,
                'product_uom_id': line.product_uom_id.id,
                'price_unit': line.price_unit,
                'discount': line.discount,
                'tax_ids': [Command.set(line.tax_ids.ids)],
                'price_subtotal': line.price_subtotal,
                'price_tax': line.price_tax,
                'price_total': line.price_total,
                'source_line_id': line.id,
            }) for line in order.order_line.filtered(lambda line: not line.is_downpayment)]
            version.sudo().with_context(sale_version_write=True).write({  # versions are read-only for users
                'is_current': False,
                'partner_id': order.partner_id.id,
                'pricelist_id': order.pricelist_id.id,
                'payment_term_id': order.payment_term_id.id,
                'validity_date': order.validity_date,
                'note': order.note,
                'currency_id': order.currency_id.id,
                'snapshot_amount_untaxed': order.amount_untaxed,
                'snapshot_amount_tax': order.amount_tax,
                'snapshot_amount_total': order.amount_total,
                'line_ids': line_commands,
            })

    def _get_previous_version(self):
        """Return the version just before this one on the same order."""
        self.ensure_one()
        return self.search([
            ('order_id', '=', self.order_id.id),
            ('version_number', '<', self.version_number),
        ], order='version_number desc', limit=1)

    def _store_change_summary(self):
        """Store the differences with the previous version on each version; return them."""
        for version in self:
            previous = version._get_previous_version()
            if previous:
                version.sudo().with_context(  # salesmen have read-only access to versions
                    sale_version_write=True).change_summary = \
                    self._render_comparison(previous, version)
        return self.change_summary

    # ------------------------------------------------------------------ comparison (FR-04)

    @api.model
    def _values_differ(self, field, value_a, value_b):
        """Return whether two values of a compared line field differ, with a tolerance for float fields."""
        if field in FLOAT_DIGITS:
            return float_compare(value_a, value_b, precision_digits=FLOAT_DIGITS[field]) != 0
        return value_a != value_b

    @api.model
    def _compare(self, version_a, version_b):
        """Differences between two versions of the same order.

        :return: dict with ``rows`` (one per added, removed or changed product line), ``totals``
                 (untaxed, taxes and total of both versions with the difference) and ``has_changes``.
        """
        lines_a = {vals['key']: vals for vals in version_a._get_line_values() if not vals['display_type']}
        lines_b = {vals['key']: vals for vals in version_b._get_line_values() if not vals['display_type']}
        keys = list(lines_b) + [key for key in lines_a if key not in lines_b]
        rows = []
        for key in keys:
            line_a, line_b = lines_a.get(key), lines_b.get(key)
            if line_a and line_b:
                changed = [field for field in COMPARED_FIELDS
                           if self._values_differ(field, line_a[field], line_b[field])]
                if not changed and not self._values_differ('price_unit', line_a['price_subtotal'],
                                                           line_b['price_subtotal']):
                    continue
                status = 'changed'
            else:
                changed = []
                status = 'added' if line_b else 'removed'
            rows.append({'status': status, 'changed': changed, 'a': line_a, 'b': line_b,
                         'label': (line_b or line_a)['product'].display_name or (line_b or line_a)['name']})
        totals_a, totals_b = version_a._get_totals(), version_b._get_totals()
        totals = [{
            'label': label,
            'a': totals_a[key],
            'b': totals_b[key],
            'difference': totals_b[key] - totals_a[key],
        } for key, label in (('amount_untaxed', _("Untaxed Amount")),
                             ('amount_tax', _("Taxes")),
                             ('amount_total', _("Total")))]
        currency = version_b.display_currency_id
        has_changes = bool(rows) or any(not currency.is_zero(total['difference']) for total in totals)
        return {'rows': rows, 'totals': totals, 'has_changes': has_changes, 'currency': currency}

    @api.model
    def _format_comparison_cells(self, row, currency):
        """Display values of a comparison row: per column the old value, the new value and whether it changed."""
        def fmt(line, column):
            """Format the value of `column` for one side of the comparison row."""
            if not line:
                return ''
            if column == 'product':
                return line['product'].display_name or line['name'] or ''
            if column == 'product_uom_qty':
                return '%s %s' % (formatLang(self.env, line['product_uom_qty'], digits=2), line['uom'].name or '')
            if column == 'price_unit':
                return formatLang(self.env, line['price_unit'], currency_obj=currency)
            if column == 'discount':
                return '%s %%' % formatLang(self.env, line['discount'], digits=2)
            if column == 'taxes':
                return ', '.join(line['taxes'].mapped('name'))
            return formatLang(self.env, line['price_subtotal'], currency_obj=currency)

        cells = []
        for column in ('product', 'product_uom_qty', 'price_unit', 'discount', 'taxes', 'price_subtotal'):
            changed = row['status'] == 'changed' and (
                column in row['changed'] or (column == 'product_uom_qty' and 'uom' in row['changed'])
                or (column == 'price_subtotal' and self._values_differ(
                    'price_unit', row['a']['price_subtotal'], row['b']['price_subtotal'])))
            cells.append({
                'column': column,
                'old': fmt(row['a'], column),
                'new': fmt(row['b'], column),
                'changed': changed,
                'numeric': column not in ('product', 'taxes'),
            })
        return cells

    @api.model
    def _render_comparison(self, version_a, version_b):
        """Render the HTML comparison table of two versions, with formatted values and total differences."""
        values = self._compare(version_a, version_b)
        currency = values['currency']
        for row in values['rows']:
            row['cells'] = self._format_comparison_cells(row, currency)
        for total in values['totals']:
            total.update(
                a_display=formatLang(self.env, total['a'], currency_obj=currency),
                b_display=formatLang(self.env, total['b'], currency_obj=currency),
                difference_display=('+' if total['difference'] > 0 else '-' if total['difference'] < 0 else '')
                + formatLang(self.env, abs(total['difference']), currency_obj=currency),
                changed=not currency.is_zero(total['difference']),
            )
        values.update(version_a=version_a, version_b=version_b)
        return self.env['ir.qweb']._render('incipient_sale_order_versioning.version_comparison', values)

    # ------------------------------------------------------------------ actions

    def action_compare_with_current(self):
        """Open the comparison of this version with the current version of the order."""
        self.ensure_one()
        return self.order_id.action_open_version_compare(version_a=self)

    def action_print(self):
        """Print the selected versions as they were quoted."""
        return self.env.ref('incipient_sale_order_versioning.action_report_sale_order_version').report_action(self)

    def action_open_order(self):
        """Open the sales order of this version."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'sale.order',
            'res_id': self.order_id.id,
            'view_mode': 'form',
        }


class SaleOrderVersionLine(models.Model):
    _name = 'sale.order.version.line'
    _description = "Sales Order Version Line"
    _order = 'version_id, sequence, id'

    version_id = fields.Many2one('sale.order.version', required=True, index=True, ondelete='cascade')
    company_id = fields.Many2one(related='version_id.company_id', store=True)
    currency_id = fields.Many2one(related='version_id.currency_id')
    sequence = fields.Integer()
    display_type = fields.Selection([('line_section', "Section"), ('line_subsection', "Subsection"),
                                     ('line_note', "Note")])
    name = fields.Text(string="Description")
    product_id = fields.Many2one('product.product')
    product_uom_qty = fields.Float(string="Quantity", digits='Product Unit')
    product_uom_id = fields.Many2one('uom.uom', string="Unit")
    price_unit = fields.Float(string="Unit Price", min_display_digits='Product Price')
    discount = fields.Float(string="Discount (%)", digits='Discount')
    tax_ids = fields.Many2many('account.tax', 'sale_order_version_line_tax_rel', 'line_id', 'tax_id',
                               string="Taxes")
    price_subtotal = fields.Monetary(string="Amount", currency_field='currency_id')
    price_tax = fields.Float(string="Tax")
    price_total = fields.Monetary(string="Total", currency_field='currency_id')
    source_line_id = fields.Integer(string="Order Line ID",
                                    help="ID of the order line this snapshot line was taken from, "
                                         "used to match lines between versions.")

    def write(self, vals):
        """Keep version lines read-only; only the versioning flow can write them."""
        if not self.env.context.get('sale_version_write'):
            raise UserError(_("Order versions are read-only. Only the current version of the order can be changed."))
        return super().write(vals)
