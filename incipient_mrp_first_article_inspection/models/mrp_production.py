from odoo import api, fields, models


class MrpProduction(models.Model):
    _inherit = 'mrp.production'

    fai_required = fields.Boolean(related='product_id.product_tmpl_id.fai_required', string='Requires FAI')
    fai_id = fields.Many2one('mrp.fai', string='First-Article Inspection', copy=False, readonly=True,
                             index='btree_not_null', check_company=True,
                             help='Inspection covering the product revision produced by this order.')
    fai_revision = fields.Char(string='FAI Revision', copy=False, readonly=True,
                               help='Drawing revision of the product when the order was confirmed.')
    fai_state = fields.Selection(related='fai_id.state', string='FAI Status', tracking=False)
    fai_is_first = fields.Boolean(compute='_compute_fai_is_first', string='First Article',
                                  help='This order produces the first article of its product revision.')
    fai_missing_revision = fields.Boolean(string='FAI Revision Missing', copy=False, readonly=True,
                                          help='The product requires an FAI but had no drawing revision when the '
                                               'order was confirmed.')
    fai_check_visible = fields.Boolean(compute='_compute_fai_check_visible')

    @api.depends('fai_id.production_id')
    def _compute_fai_is_first(self):
        for production in self:
            production.fai_is_first = bool(production.fai_id) and production.fai_id.production_id == production

    @api.depends('fai_required', 'fai_id.state', 'state')
    def _compute_fai_check_visible(self):
        for production in self:
            production.fai_check_visible = (
                production.fai_required
                and production.state in ('confirmed', 'progress', 'to_close')
                and (not production.fai_id or production.fai_id.state == 'cancel')
            )

    def action_confirm(self):
        res = super().action_confirm()
        self._fai_process(notify=True)
        return res

    def _fai_process(self, notify=False):
        """Link confirmed orders of FAI products to the inspection of their current revision, creating it
        for the first order of a new part or revision (FR-02 to FR-05). Orders whose product has no
        revision are flagged and reported (AC-05).
        """
        missing = self.browse()
        Fai = self.env['mrp.fai']
        for production in self.sorted('id'):
            if (production.state not in ('confirmed', 'progress', 'to_close')
                    or not production.product_id.product_tmpl_id.fai_required
                    or (production.fai_id and production.fai_id.state != 'cancel')):
                continue
            revision = (production.product_id.product_tmpl_id.drawing_revision or '').strip()
            if not revision:
                if not production.fai_missing_revision:
                    missing |= production
                continue
            fai = Fai._find_or_create_for_production(production, revision)
            production.write({'fai_id': fai.id, 'fai_revision': revision, 'fai_missing_revision': False})
            production.activity_unlink(['incipient_mrp_first_article_inspection.mail_activity_type_fai_revision'])
            if fai.production_id == production:
                production.message_post(body=self.env._(
                    'First article of %(product)s revision %(rev)s: inspection %(fai)s created.',
                    product=production.product_id.display_name, rev=revision, fai=fai.name))
        if missing:
            missing._fai_warn_missing_revision(notify=notify)
        return True

    def _fai_warn_missing_revision(self, notify=False):
        self.write({'fai_missing_revision': True})
        activity_type = self.env.ref('incipient_mrp_first_article_inspection.mail_activity_type_fai_revision',
                                     raise_if_not_found=False)
        for production in self:
            message = self.env._(
                '%(product)s requires a first-article inspection but has no drawing revision. Set the revision '
                'on the product: the inspection is then created for this order.',
                product=production.product_id.display_name)
            production.message_post(body=message)
            if production.company_id.fai_schedule_activity:
                production.activity_unlink(
                    ['incipient_mrp_first_article_inspection.mail_activity_type_fai_revision'])
                production.activity_schedule(
                    activity_type_id=activity_type.id if activity_type else False,
                    summary=self.env._('Set the drawing revision of %(product)s',
                                       product=production.product_id.display_name),
                    note=message,
                    user_id=(production.user_id or self.env.user).id,
                )
        if notify:
            self.env.user._bus_send('simple_notification', {
                'type': 'warning',
                'title': self.env._('Drawing revision missing'),
                'message': self.env._(
                    'No first-article inspection was created for %(orders)s: the product drawing revision is '
                    'missing (%(products)s).',
                    orders=', '.join(self.mapped('name')),
                    products=', '.join(self.product_id.mapped('display_name'))),
                'sticky': True,
            })

    def action_fai_check(self):
        """Re-run the FAI check, e.g. after the drawing revision was set or the FAI was cancelled."""
        self.write({'fai_missing_revision': False})
        self._fai_process(notify=True)
        return True

    def action_view_fai(self):
        self.ensure_one()
        return self.fai_id._get_formview_action()
