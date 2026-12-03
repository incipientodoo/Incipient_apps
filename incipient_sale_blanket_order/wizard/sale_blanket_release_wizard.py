from odoo import _, api, fields, models


class SaleBlanketReleaseWizard(models.TransientModel):
    _name = 'sale.blanket.release.wizard'
    _description = 'Agreement Over-Release Warning'

    schedule_ids = fields.Many2many('sale.blanket.order.schedule', 'sale_blanket_release_wizard_all_rel',
                                    string="Releases")
    over_schedule_ids = fields.Many2many('sale.blanket.order.schedule', 'sale_blanket_release_wizard_over_rel',
                                         string="Releases Above Remaining")
    is_sale_manager = fields.Boolean(compute='_compute_is_sale_manager')
    has_other_releases = fields.Boolean(compute='_compute_has_other_releases')
    reason = fields.Char(string="Reason", help="Why the customer needs more than the committed quantity.")

    def _compute_is_sale_manager(self):
        is_manager = self.env.user.has_group('sales_team.group_sale_manager')
        for wizard in self:
            wizard.is_sale_manager = is_manager

    @api.depends('schedule_ids', 'over_schedule_ids')
    def _compute_has_other_releases(self):
        for wizard in self:
            wizard.has_other_releases = bool(wizard.schedule_ids - wizard.over_schedule_ids)

    def action_release_anyway(self):
        """Sales manager: release everything, above the committed quantity included."""
        self.ensure_one()
        self.schedule_ids.agreement_id._check_manager(_("release above the committed quantity"))
        self.schedule_ids._check_release_allowed()
        self.over_schedule_ids.write({'approval_state': 'approved', 'approval_reason': self.reason})
        orders = self.schedule_ids._create_release_orders()
        for agreement in self.over_schedule_ids.agreement_id:
            agreement.message_post(body=_("Over-release approved by %(user)s. Reason: %(reason)s",
                                          user=self.env.user.name, reason=self.reason or '-'))
        return orders._blanket_open_action()

    def action_request_approval(self):
        """Salesperson: hold the releases above the remaining quantity for a sales manager."""
        self.ensure_one()
        self.schedule_ids._check_release_allowed()
        self.over_schedule_ids._request_approval(self.reason)
        others = self.schedule_ids - self.over_schedule_ids
        if others:
            return others._create_release_orders()._blanket_open_action()
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'type': 'warning',
                'message': _("Approval requested from the sales managers."),
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }

    def action_release_within(self):
        """Release only the lines that fit in the remaining quantity."""
        self.ensure_one()
        others = self.schedule_ids - self.over_schedule_ids
        if not others:
            return {'type': 'ir.actions.act_window_close'}
        others._check_release_allowed()
        return others._create_release_orders()._blanket_open_action()
