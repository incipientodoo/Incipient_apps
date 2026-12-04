from markupsafe import Markup

from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_compare

# Order line fields whose change on a confirmed order is a commercial change (FR-08).
GUARDED_LINE_FIELDS = {
    'product_id', 'product_template_id', 'product_uom_qty', 'product_uom_id', 'price_unit', 'discount', 'tax_ids',
}


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    version_ids = fields.One2many('sale.order.version', 'order_id', string="Versions", copy=False)
    version_count = fields.Integer(compute='_compute_version_count')
    current_version_id = fields.Many2one('sale.order.version', compute='_compute_current_version_id')
    current_version_number = fields.Integer(string="Version", default=1, copy=False, readonly=True)
    version_base_name = fields.Char(string="Base Order Number", copy=False, readonly=True,
                                    help="Order number without the version suffix.")
    accepted_version_id = fields.Many2one('sale.order.version', copy=False, readonly=True)
    confirmed_version_id = fields.Many2one('sale.order.version', string="Confirmed From", copy=False,
                                           readonly=True)
    confirmed_from_label = fields.Char(compute='_compute_confirmed_from_label')
    amendment_in_progress = fields.Boolean(copy=False, readonly=True)
    amendment_reason = fields.Text(compute='_compute_current_version_id')

    @api.depends('version_ids')
    def _compute_version_count(self):
        """Count the versions of the order for the smart button."""
        for order in self:
            order.version_count = len(order.version_ids)

    @api.depends('version_ids.is_current', 'version_ids.reason')
    def _compute_current_version_id(self):
        """Find the live version of the order and expose its reason as the amendment reason."""
        for order in self:
            order.current_version_id = order.version_ids.filtered('is_current')[:1]
            order.amendment_reason = order.current_version_id.reason

    @api.depends('confirmed_version_id')
    def _compute_confirmed_from_label(self):
        """Build the "Confirmed from Rev N" label of the version the order was confirmed from."""
        for order in self:
            order.confirmed_from_label = order.confirmed_version_id and _(
                "Confirmed from %s", order.confirmed_version_id.display_name) or False

    # ------------------------------------------------------------------ ORM

    def write(self, vals):
        """Block commercial line changes on confirmed orders outside an amendment, and record a portal signature as
        acceptance of the current version."""
        if 'order_line' in vals and not self.env.context.get('sale_version_skip_guard'):
            confirmed = self.filtered(lambda order: order.state == 'sale' and not order.amendment_in_progress)
            if confirmed and confirmed._version_commands_change_lines(vals['order_line']):
                raise UserError(_(
                    "%(orders)s is confirmed: products, quantities, prices, discounts and taxes can only be "
                    "changed with \"Amend Order\", which records the reason and the differences.",
                    orders=", ".join(confirmed.mapped('name'))))
        res = super().write(vals)
        if vals.get('signature'):
            self.filtered(lambda order: order.state in ('draft', 'sent'))._version_record_acceptance('signature')
        return res

    def _version_commands_change_lines(self, commands):
        """Whether one2many commands on ``order_line`` change the commercial content of the order."""
        line_ids = [
            command[1] for command in commands
            if isinstance(command, (list, tuple))
            and command[0] in (Command.DELETE, Command.UNLINK, Command.UPDATE)
        ]
        lines_by_id = {line.id: line for line in self.env['sale.order.line'].browse(line_ids)}
        for command in commands:
            if not isinstance(command, (list, tuple)):
                continue
            operation = command[0]
            if operation == Command.CREATE:
                vals = command[2] or {}
                if not vals.get('display_type') and not vals.get('is_downpayment'):
                    return True
            elif operation in (Command.DELETE, Command.UNLINK):
                line = lines_by_id[command[1]].exists()
                if line and not line.display_type and not line.is_downpayment:
                    return True
            elif operation in (Command.CLEAR, Command.SET):
                return True
            elif operation == Command.UPDATE:
                line = lines_by_id[command[1]]
                if not line.display_type and not line.is_downpayment \
                        and self._version_line_vals_differ(line, command[2] or {}):
                    return True
        return False

    @api.model
    def _version_line_vals_differ(self, line, vals):
        """Return whether `vals` change a guarded commercial field (product, quantity, price, taxes...) of `line`."""
        for field_name in GUARDED_LINE_FIELDS.intersection(vals):
            value = vals[field_name]
            field = line._fields[field_name]
            if field.type == 'many2one':
                if (value or False) != line[field_name].id:
                    return True
            elif field.type == 'many2many':
                new_ids = set(line[field_name].ids)
                for tax_command in value:
                    if tax_command[0] == Command.SET:
                        new_ids = set(tax_command[2])
                    elif tax_command[0] == Command.LINK:
                        new_ids.add(tax_command[1])
                    elif tax_command[0] in (Command.UNLINK, Command.DELETE):
                        new_ids.discard(tax_command[1])
                    elif tax_command[0] == Command.CLEAR:
                        new_ids = set()
                    else:
                        return True
                if new_ids != set(line[field_name].ids):
                    return True
            elif float_compare(value or 0.0, line[field_name], precision_digits=6) != 0:
                return True
        return False

    # ------------------------------------------------------------------ versions

    def _version_ensure_initial(self):
        """Create the Rev 1 record of orders that have no version yet."""
        for order in self.filtered(lambda order: not order.version_ids):
            self.env['sale.order.version'].sudo().create({  # versions are read-only for users
                'order_id': order.id,
                'version_number': 1,
                'name': order.name,
                'kind': 'version',
                'reason': _("Initial version"),
                'user_id': order.create_uid.id or self.env.user.id,
                'date': order.create_date or fields.Datetime.now(),
                'is_current': True,
            })
            order.write({'version_base_name': order.name, 'current_version_number': 1})

    def _version_next_number(self):
        """Return the next version number of the order; numbers are never reused."""
        self.ensure_one()
        # Search in sudo: numbers are never reused, whatever the user can see (BR-02).
        last = self.env['sale.order.version'].sudo().search(  # ignore record rules: numbers are never reused
            [('order_id', '=', self.id)], order='version_number desc', limit=1)
        return last.version_number + 1

    def _create_new_version(self, reason, reason_category=False):
        """Freeze the current version and continue on a new one (FR-01, FR-02)."""
        self.ensure_one()
        if self.state not in ('draft', 'sent'):
            raise UserError(_("A new version can only be created on a quotation (draft or sent)."))
        if not (reason or '').strip():
            raise UserError(_("Enter the reason for the new version."))
        self._version_ensure_initial()
        previous = self.current_version_id
        previous._freeze()
        previous._store_change_summary()
        number = self._version_next_number()
        name = '%s%s%s' % (self.version_base_name or self.name, self.company_id.sale_version_suffix or '', number)
        version = self.env['sale.order.version'].sudo().create({  # versions are read-only for users
            'order_id': self.id,
            'version_number': number,
            'name': name,
            'kind': 'version',
            'reason': reason.strip(),
            'reason_category_id': reason_category and reason_category.id,
            'user_id': self.env.user.id,
            'is_current': True,
        })
        # The new version is a fresh quotation: any signature belonged to the previous one.
        self.write({
            'name': name,
            'current_version_number': number,
            'state': 'draft',
            'signature': False,
            'signed_by': False,
            'signed_on': False,
        })
        self.message_post(body=Markup("<p>%s</p><p><b>%s</b> %s</p>") % (
            _("New version %(new)s created from %(old)s (%(ref)s is now read-only).",
              new=version.display_name, old=previous.display_name, ref=previous.name),
            _("Reason:"), reason.strip()))
        return version

    def _start_amendment(self, reason, reason_category=False):
        """Freeze the confirmed order and allow changing its lines with a reason (FR-08)."""
        self.ensure_one()
        if self.state != 'sale':
            raise UserError(_("Only confirmed orders can be amended."))
        if self.locked:
            raise UserError(_("This order is locked. Unlock it before amending it."))
        if self.amendment_in_progress:
            raise UserError(_("An amendment is already in progress on this order."))
        if not (reason or '').strip():
            raise UserError(_("Enter the reason for the amendment."))
        self._version_ensure_initial()
        previous = self.current_version_id
        previous._freeze()
        previous._store_change_summary()
        number = self._version_next_number()
        version = self.env['sale.order.version'].sudo().create({  # versions are read-only for users
            'order_id': self.id,
            'version_number': number,
            'name': self.name,
            'kind': 'amendment',
            'reason': reason.strip(),
            'reason_category_id': reason_category and reason_category.id,
            'user_id': self.env.user.id,
            'is_current': True,
        })
        self.write({'amendment_in_progress': True, 'current_version_number': number})
        self.message_post(body=Markup("<p>%s</p><p><b>%s</b> %s</p>") % (
            _("Amendment %(new)s started: the order lines can now be changed.", new=version.display_name),
            _("Reason:"), reason.strip()))
        return version

    def action_finish_amendment(self):
        """Close the amendment in progress: store its differences and post them in the chatter."""
        for order in self.filtered('amendment_in_progress'):
            version = order.current_version_id
            summary = version._store_change_summary()
            order.amendment_in_progress = False
            order.message_post(body=Markup("<p>%s</p>%s") % (
                _("Amendment %(version)s recorded. Reason: %(reason)s",
                  version=version.display_name, reason=version.reason),
                summary or ''))
        return True

    def _version_record_acceptance(self, method):
        """Record the current version as the one the customer accepted (FR-06)."""
        for order in self:
            order._version_ensure_initial()
            version = order.current_version_id
            if version.is_accepted:
                continue
            accepted_by = order.signed_by if method == 'signature' and order.signed_by else (
                order.partner_id.name if method == 'payment' else self.env.user.name)
            version.sudo().with_context(sale_version_write=True).write({  # versions are read-only for users
                'is_accepted': True,
                'acceptance_method': method,
                'accepted_on': fields.Datetime.now(),
                'accepted_by': accepted_by,
            })
            order.accepted_version_id = version
            order.message_post(body=_(
                "%(version)s (%(ref)s) accepted: %(method)s by %(who)s.",
                version=version.display_name, ref=version.name,
                method=dict(version._fields['acceptance_method']._description_selection(self.env))[method],
                who=accepted_by))

    def action_confirm(self):
        """Record the version the order is confirmed from, and its payment or manual acceptance if missing."""
        quotations = self.filtered(lambda order: order.state in ('draft', 'sent'))
        res = super().action_confirm()
        for order in quotations.filtered(lambda order: order.state == 'sale'):
            order._version_ensure_initial()
            if not order.current_version_id.is_accepted:
                paid = order.sudo().transaction_ids.filtered(  # salesmen cannot read payment transactions
                    lambda tx: tx.state in ('authorized', 'done'))
                order._version_record_acceptance('payment' if paid else 'manual')
            order.confirmed_version_id = order.current_version_id
        return res

    # ------------------------------------------------------------------ actions

    def _version_wizard_action(self, mode):
        """Return the action opening the version wizard in `mode` (new version or amendment)."""
        self.ensure_one()
        return {
            'name': _("New Version") if mode == 'version' else _("Amend Order"),
            'type': 'ir.actions.act_window',
            'res_model': 'sale.order.version.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_order_id': self.id, 'default_mode': mode},
        }

    def action_open_new_version_wizard(self):
        """Open the wizard creating a new version of the quotation."""
        self.ensure_one()
        if self.state not in ('draft', 'sent'):
            raise UserError(_("A new version can only be created on a quotation (draft or sent)."))
        return self._version_wizard_action('version')

    def action_open_amend_wizard(self):
        """Open the wizard starting an amendment of the confirmed order."""
        self.ensure_one()
        if self.state != 'sale' or self.locked or self.amendment_in_progress:
            raise UserError(_("Only confirmed, unlocked orders without an amendment in progress can be amended."))
        return self._version_wizard_action('amendment')

    def action_open_version_compare(self, version_a=None):
        """Open the comparison of `version_a` (default: the previous version) with the current version."""
        self.ensure_one()
        self._version_ensure_initial()
        current = self.current_version_id
        version_a = version_a or current._get_previous_version() or current
        return {
            'name': _("Compare Versions"),
            'type': 'ir.actions.act_window',
            'res_model': 'sale.order.version.compare',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_order_id': self.id,
                'default_version_a_id': version_a.id,
                'default_version_b_id': current.id,
            },
        }

    def action_view_versions(self):
        """Open the version history of the order."""
        self.ensure_one()
        self._version_ensure_initial()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'incipient_sale_order_versioning.action_sale_order_version')
        action['domain'] = [('order_id', '=', self.id)]
        action['context'] = {'create': False}
        return action
