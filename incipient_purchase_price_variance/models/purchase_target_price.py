from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import float_compare, format_date

PPV_STATUS = [
    ('no_target', 'No Target Price'),
    ('uom_mismatch', 'Unit Mismatch'),
    ('favourable', 'Favourable'),
    ('on_target', 'On Target'),
    ('unfavourable', 'Unfavourable'),
]


class PurchaseTargetPrice(models.Model):
    _name = 'purchase.target.price'
    _description = 'Purchase Target Price'
    _order = 'product_id, date_from desc, partner_id'
    _check_company_auto = True

    product_id = fields.Many2one(
        'product.product', required=True, index=True, ondelete='cascade',
        domain="[('purchase_ok', '=', True)]", check_company=True)
    product_tmpl_id = fields.Many2one(related='product_id.product_tmpl_id', store=True, index=True)
    categ_id = fields.Many2one(related='product_id.categ_id', string='Product Category', store=True)
    partner_id = fields.Many2one(
        'res.partner', string='Vendor', index=True, check_company=True,
        help='Leave empty for a target that applies to all vendors. A vendor-specific target takes '
             'precedence over a general one.')
    company_id = fields.Many2one(
        'res.company', required=True, index=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(
        'res.currency', required=True,
        default=lambda self: self.env.company.currency_id)
    uom_id = fields.Many2one(
        'uom.uom', string='Unit', required=True, compute='_compute_uom_id', store=True, readonly=False,
        precompute=True, help='Unit of measure the target price is expressed in. Purchase prices are '
                              'converted to this unit before the comparison.')
    price = fields.Float(string='Target Price', required=True, min_display_digits='Product Price')
    company_currency_id = fields.Many2one(related='company_id.currency_id', string='Company Currency')
    company_price = fields.Float(
        string='Target Price (Company Currency)', min_display_digits='Product Price', compute='_compute_company_price',
        store=True, help='Target price converted to the company currency at the rate of the valid-from date.')
    date_from = fields.Date(string='Valid From', required=True, default=fields.Date.context_today)
    date_to = fields.Date(string='Valid To', required=True)
    note = fields.Char(string='Notes')
    active = fields.Boolean(default=True)

    _check_dates = models.Constraint(
        'CHECK(date_to >= date_from)',
        'The valid-to date of a target price cannot be before its valid-from date.',
    )
    _check_price = models.Constraint(
        'CHECK(price > 0)',
        'A target price must be greater than zero.',
    )

    @api.depends('product_id')
    def _compute_uom_id(self):
        """Default the target unit to the product unit."""
        for target in self:
            if target.product_id and not target.uom_id:
                target.uom_id = target.product_id.uom_id

    @api.depends('price', 'currency_id', 'company_id', 'date_from')
    def _compute_company_price(self):
        """Convert the target price to the company currency at the rate of the valid-from date."""
        for target in self:
            if not (target.currency_id and target.company_id):
                target.company_price = target.price
                continue
            target.company_price = target.currency_id._convert(
                target.price, target.company_id.currency_id, target.company_id,
                target.date_from or fields.Date.context_today(target), round=False)

    @api.depends('product_id', 'price', 'currency_id', 'uom_id', 'date_from', 'date_to', 'partner_id')
    def _compute_display_name(self):
        """Show the product, price per unit, validity period and vendor of the target."""
        for target in self:
            if not target.product_id:
                target.display_name = self.env._('New Target Price')
                continue
            price = target.currency_id.format(target.price) if target.currency_id else target.price
            name = f'{target.product_id.display_name}: {price} / {target.uom_id.name or ""}'
            if target.date_from and target.date_to:
                name += f' ({format_date(self.env, target.date_from)} - {format_date(self.env, target.date_to)})'
            if target.partner_id:
                name += f' - {target.partner_id.display_name}'
            target.display_name = name

    @api.constrains('product_id', 'uom_id')
    def _check_uom(self):
        """Ensure the target unit can be converted to the product unit."""
        for target in self:
            if not target.product_id.uom_id._has_common_reference(target.uom_id):
                raise ValidationError(self.env._(
                    'The unit %(unit)s of the target price for %(product)s cannot be converted to the '
                    'product unit %(product_unit)s.',
                    unit=target.uom_id.name, product=target.product_id.display_name,
                    product_unit=target.product_id.uom_id.name))

    @api.constrains('product_id', 'partner_id', 'company_id', 'date_from', 'date_to', 'active')
    def _check_overlap(self):
        """Prevent two active targets for the same product, vendor and company from overlapping in time."""
        targets = self.filtered('active')
        if not targets:
            return
        candidates = self.search([
            ('product_id', 'in', targets.product_id.ids),
            ('company_id', 'in', targets.company_id.ids),
            ('date_from', '<=', max(targets.mapped('date_to'))),
            ('date_to', '>=', min(targets.mapped('date_from'))),
        ])
        for target in targets:
            overlap = candidates.filtered(
                lambda other, target=target: other.id != target.id
                and other.product_id == target.product_id
                and other.partner_id == target.partner_id
                and other.company_id == target.company_id
                and other.date_from <= target.date_to
                and other.date_to >= target.date_from)[:1]
            if overlap:
                raise ValidationError(self.env._(
                    'The target price period of %(product)s%(vendor)s overlaps with %(other)s. '
                    'Only one target can be valid on a given date for the same product and vendor.',
                    product=target.product_id.display_name,
                    vendor=self.env._(' for %s', target.partner_id.display_name) if target.partner_id else '',
                    other=overlap.display_name))

    @api.model_create_multi
    def create(self, vals_list):
        """Refresh the variance of open RFQs and draft bills for the products of the new targets."""
        targets = super().create(vals_list)
        targets._ppv_refresh_open_documents()
        return targets

    def write(self, vals):
        """Refresh the variance of open RFQs and draft bills for the old and new products of the targets."""
        products = self.product_id
        res = super().write(vals)
        self._ppv_refresh_open_documents(products | self.product_id)
        return res

    def unlink(self):
        """Refresh the variance of open RFQs and draft bills for the products of the deleted targets."""
        products = self.product_id
        res = super().unlink()
        self.browse()._ppv_refresh_open_documents(products)
        return res

    def _ppv_refresh_open_documents(self, products=None):
        """Recompute the variance of documents that are still open (RFQs, orders waiting for
        approval and draft bills) so they use the current targets. Confirmed orders and posted
        bills keep the variance recorded when they were confirmed or posted."""
        products = products if products is not None else self.product_id
        if not products:
            return
        po_lines = self.env['purchase.order.line'].sudo().search([  # lines of orders the user may not read
            ('product_id', 'in', products.ids), ('state', 'in', ('draft', 'sent', 'to approve'))])
        po_lines._ppv_recompute()
        bill_lines = self.env['account.move.line'].sudo().search([  # draft bills the user may not read
            ('product_id', 'in', products.ids), ('parent_state', '=', 'draft'),
            ('move_id.move_type', 'in', ('in_invoice', 'in_refund'))])
        bill_lines._ppv_recompute()

    @api.model
    def _ppv_find(self, product, date, partner=None, company=None):
        """Return the target valid on ``date``; a vendor-specific target wins over a general one."""
        if not product or not date:
            return self.browse()
        company = company or self.env.company
        vendor = partner.commercial_partner_id if partner else self.env['res.partner']
        targets = self.sudo().search([  # lines are computed for users without target access
            ('product_id', '=', product.id),
            ('company_id', '=', company.id),
            ('partner_id', 'in', [vendor.id or False, False]),
            ('date_from', '<=', date),
            ('date_to', '>=', date),
        ])
        return (targets.filtered('partner_id') or targets)[:1].with_env(self.env)

    def _ppv_compare(self, product, price_unit, currency, uom, quantity, date, company):
        """Compare a purchase unit price with the target ``self`` (may be empty).

        Following BR-01 everything is expressed in the company currency and in the unit of
        measure of the target (the product unit when there is no target).
        """
        company_currency = company.currency_id
        date = date or fields.Date.context_today(self)
        line_uom = uom or product.uom_id
        base_uom = self.uom_id or product.uom_id
        actual = currency._convert(price_unit, company_currency, company, date, round=False) \
            if currency and currency != company_currency else price_unit
        values = {
            'target': self.browse(),
            'uom': line_uom,
            'qty': quantity,
            'actual': actual,
            'target_price': 0.0,
            'variance': 0.0,
            'variance_total': 0.0,
            'percent': 0.0,
            'status': 'no_target',
        }
        if line_uom and base_uom and line_uom != base_uom:
            if not line_uom._has_common_reference(base_uom):
                values['status'] = 'uom_mismatch' if self else 'no_target'
                return values
            actual = line_uom._compute_price(actual, base_uom)
            quantity = line_uom._compute_quantity(quantity, base_uom, round=False)
        values.update(uom=base_uom, qty=quantity, actual=actual)
        if not self:
            return values
        target_price = self.currency_id._convert(self.price, company_currency, company, date, round=False) \
            if self.currency_id != company_currency else self.price
        variance = actual - target_price
        # Unit prices of bulk materials often have more decimals than the displayed precision.
        compare = float_compare(variance, 0.0, precision_digits=6)
        values.update(
            target=self,
            target_price=target_price,
            variance=variance,
            variance_total=company_currency.round(variance * quantity),
            percent=variance / target_price * 100.0 if target_price else 0.0,
            status='unfavourable' if compare > 0 else 'favourable' if compare < 0 else 'on_target',
        )
        return values

    @api.model
    def get_import_templates(self):
        """Offer the Excel template for importing target prices."""
        return [{
            'label': self.env._('Import Template for Target Prices'),
            'template': '/incipient_purchase_price_variance/static/xls/purchase_target_price_template.xlsx',
        }]
