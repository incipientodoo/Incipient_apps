from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import plaintext2html

FAI_STATES = [
    ('open', 'To Inspect'),
    ('passed', 'Passed'),
    ('failed', 'Failed'),
    ('cancel', 'Cancelled'),
]
# States in which an FAI covers its product revision (BR-02: one per product per revision).
ACTIVE_STATES = ('open', 'passed')
# Fields that make up the inspection evidence: frozen once an outcome is recorded.
LOCKED_FIELDS = {'check_ids', 'notes', 'attachment_ids', 'product_tmpl_id', 'product_id', 'revision',
                 'production_id', 'inspector_id', 'date_inspected', 'failure_reason'}


class MrpFai(models.Model):
    _name = 'mrp.fai'
    _description = 'First-Article Inspection'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'id desc'
    _check_company_auto = True

    name = fields.Char(string='Reference', required=True, copy=False, readonly=True, default='New', index='trigram')
    product_tmpl_id = fields.Many2one('product.template', string='Product', required=True, index=True,
                                      tracking=True, check_company=True, domain=[('fai_required', '=', True)])
    product_id = fields.Many2one('product.product', string='Product Variant', check_company=True,
                                 domain="[('product_tmpl_id', '=', product_tmpl_id)]",
                                 help='Variant produced by the first manufacturing order.')
    revision = fields.Char(string='Drawing Revision', required=True, tracking=True)
    production_id = fields.Many2one('mrp.production', string='First Manufacturing Order', index='btree_not_null',
                                    check_company=True, tracking=True,
                                    help='Manufacturing order that produces the first article.')
    production_ids = fields.One2many('mrp.production', 'fai_id', string='Manufacturing Orders',
                                     help='Manufacturing orders covered by this inspection.')
    production_count = fields.Integer(compute='_compute_production_count')
    company_id = fields.Many2one('res.company', required=True, index=True, default=lambda self: self.env.company)
    state = fields.Selection(FAI_STATES, string='Status', required=True, default='open', copy=False,
                             tracking=True, index=True)
    attempt = fields.Integer(string='Attempt', default=1, readonly=True, copy=False,
                             help='Inspection attempt for this product revision (a new attempt follows a failure).')
    user_id = fields.Many2one('res.users', string='Assigned Inspector', tracking=True,
                              domain="[('share', '=', False)]")
    inspector_id = fields.Many2one('res.users', string='Inspected By', readonly=True, copy=False, tracking=True)
    date_inspected = fields.Datetime(string='Inspection Date', readonly=True, copy=False, tracking=True)
    team_id = fields.Many2one('quality.alert.team', string='Quality Team', check_company=True,
                              default=lambda self: self._default_team_id(),
                              help='Team of the inspection checks and of the quality alert raised on failure.')
    check_ids = fields.One2many('quality.check', 'fai_id', string='Inspection Results', copy=False,
                                help='One quality check per characteristic of the product.')
    alert_ids = fields.One2many('quality.alert', 'fai_id', string='Quality Alerts', copy=False)
    alert_count = fields.Integer(compute='_compute_alert_count')
    notes = fields.Html(string='Inspection Notes')
    failure_reason = fields.Text(string='Failure Reason', readonly=True, copy=False)
    attachment_ids = fields.Many2many('ir.attachment', 'mrp_fai_ir_attachment_rel', 'fai_id', 'attachment_id',
                                      string='Evidence Files', copy=False,
                                      help='Drawings, measurement reports, photos and other evidence.')
    line_count = fields.Integer(compute='_compute_line_stats')
    line_done_count = fields.Integer(compute='_compute_line_stats')
    line_failed_count = fields.Integer(compute='_compute_line_stats')
    progress = fields.Float(string='Progress', compute='_compute_line_stats')
    is_current_revision = fields.Boolean(compute='_compute_is_current_revision',
                                         help='The FAI revision is the product\'s current drawing revision.')

    _unique_active_revision = models.UniqueIndex(
        "(product_tmpl_id, revision) WHERE state IN ('open', 'passed')",
        "A product revision can only have one open or passed first-article inspection.",
    )

    # ------------------------------------------------------------------
    # Computes
    # ------------------------------------------------------------------

    @api.depends('production_ids')
    def _compute_production_count(self):
        for fai in self:
            fai.production_count = len(fai.production_ids)

    @api.depends('check_ids.quality_state')
    def _compute_line_stats(self):
        for fai in self:
            fai.line_count = len(fai.check_ids)
            fai.line_done_count = len(fai.check_ids.filtered(lambda check: check.quality_state != 'none'))
            fai.line_failed_count = len(fai.check_ids.filtered(lambda check: check.quality_state == 'fail'))
            fai.progress = fai.line_count and 100.0 * fai.line_done_count / fai.line_count

    @api.depends('alert_ids')
    def _compute_alert_count(self):
        for fai in self:
            fai.alert_count = len(fai.alert_ids)

    def _default_team_id(self):
        company_id = self.env.context.get('default_company_id', self.env.company.id)
        Team = self.env['quality.alert.team']
        return Team.search(Team._check_company_domain(company_id), limit=1)

    @api.depends('revision', 'product_tmpl_id.drawing_revision')
    def _compute_is_current_revision(self):
        for fai in self:
            fai.is_current_revision = (fai.revision or '') == (fai.product_tmpl_id.drawing_revision or '').strip()

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('revision'):
                vals['revision'] = vals['revision'].strip()
            if vals.get('name', 'New') == 'New':
                company = self.env['res.company'].browse(vals.get('company_id')) or self.env.company
                vals['name'] = self.env['ir.sequence'].with_company(company).next_by_code('mrp.fai') or 'New'
        fais = super().create(vals_list)
        fais._link_attachments()
        return fais

    def write(self, vals):
        if LOCKED_FIELDS & set(vals) and not self.env.context.get('fai_force_write'):
            locked = self.filtered(lambda fai: fai.state != 'open')
            if locked:
                raise UserError(self.env._(
                    'The inspection %(names)s already has an outcome. Reset it to "To Inspect" before changing '
                    'its results.', names=', '.join(locked.mapped('name'))))
        if vals.get('revision'):
            vals['revision'] = vals['revision'].strip()
        res = super().write(vals)
        if 'attachment_ids' in vals:
            self._link_attachments()
        return res

    @api.ondelete(at_uninstall=False)
    def _unlink_except_evidence(self):
        if any(fai.state != 'cancel' for fai in self):
            raise UserError(self.env._('Only cancelled first-article inspections can be deleted; inspections '
                                       'are kept as audit evidence.'))

    def _check_lines_editable(self):
        if self.env.context.get('fai_force_write'):
            return
        locked = self.filtered(lambda fai: fai.state != 'open')
        if locked:
            raise UserError(self.env._(
                'The inspection %(names)s already has an outcome. Reset it to "To Inspect" before changing its '
                'results.', names=', '.join(locked.mapped('name'))))

    def _link_attachments(self):
        """Attach the evidence files uploaded through the form to their FAI so access follows the record."""
        for fai in self:
            orphans = fai.attachment_ids.filtered(lambda a: not a.res_id or a.res_model != self._name)
            if orphans:
                orphans.sudo().write({'res_model': self._name, 'res_id': fai.id})  # attach orphan attachments

    @api.constrains('product_tmpl_id', 'production_id')
    def _check_production_product(self):
        for fai in self:
            if fai.production_id and fai.production_id.product_id.product_tmpl_id != fai.product_tmpl_id:
                raise ValidationError(self.env._(
                    'The manufacturing order %(mo)s does not produce %(product)s.',
                    mo=fai.production_id.name, product=fai.product_tmpl_id.display_name))

    @api.onchange('product_tmpl_id')
    def _onchange_product_tmpl_id(self):
        for fai in self:
            if fai.product_tmpl_id:
                fai.revision = fai.product_tmpl_id.drawing_revision
                if fai.product_tmpl_id.product_variant_count == 1:
                    fai.product_id = fai.product_tmpl_id.product_variant_id
                fai.check_ids = [fields.Command.clear()] + fai._prepare_check_commands()

    # ------------------------------------------------------------------
    # Creation from manufacturing orders
    # ------------------------------------------------------------------

    @api.model
    def _get_active_fai(self, product_tmpl, revision):
        """Return the open or passed FAI covering ``product_tmpl`` at ``revision`` (sudo), if any."""
        return self.sudo().with_context(active_test=False).search([  # FAI lookup is not user-scoped
            ('product_tmpl_id', '=', product_tmpl.id),
            ('revision', '=', revision),
            ('state', 'in', ACTIVE_STATES),
        ], order='id desc', limit=1)

    @api.model
    def _lock_product_templates(self, product_tmpls):
        """Serialize FAI creation per product so that two manufacturing orders confirmed at the same time
        create a single FAI. A concurrent transaction fails to get the lock (NOWAIT) and Odoo retries the
        request, which then finds the FAI created here.
        """
        self.env.cr.execute(
            "SELECT id FROM product_template WHERE id IN %s FOR UPDATE NOWAIT", [tuple(product_tmpls.ids)])

    @api.model
    def _prepare_vals_from_production(self, production, revision):
        product_tmpl = production.product_id.product_tmpl_id
        company = production.company_id
        failed = self.sudo().search_count([  # count regardless of record rules
            ('product_tmpl_id', '=', product_tmpl.id), ('revision', '=', revision), ('state', '=', 'failed')])
        return {
            'product_tmpl_id': product_tmpl.id,
            'product_id': production.product_id.id,
            'revision': revision,
            'production_id': production.id,
            'company_id': company.id,
            'attempt': failed + 1,
            'user_id': (company.fai_inspector_id or production.user_id or self.env.user).id,
            'check_ids': self._prepare_check_commands(product_tmpl, production.product_id, company),
        }

    def _prepare_check_commands(self, product_tmpl=None, product=None, company=None, team=None):
        """Commands creating one quality check per FAI characteristic (control point) of the product."""
        product_tmpl = product_tmpl or self.product_tmpl_id
        product = product or self.product_id or product_tmpl.product_variant_id
        company = company or self.company_id or self.env.company
        team = team or self.team_id or self.with_company(company)._default_team_id()
        points = product_tmpl.sudo().with_context(active_test=True).fai_point_ids  # read points regardless of rights
        return [fields.Command.create(point._prepare_fai_check_vals(product, team, company)) for point in points]

    @api.model
    def _find_or_create_for_production(self, production, revision):
        """Return the FAI covering ``production`` at ``revision``, creating it when the product has not
        been inspected at that revision yet (FR-02 to FR-05). Runs as superuser: manufacturing users
        confirm orders without having FAI create rights.
        """
        product_tmpl = production.product_id.product_tmpl_id
        fai = self._get_active_fai(product_tmpl, revision)
        if fai:
            if fai.state == 'open' and (not fai.production_id or fai.production_id.state == 'cancel'):
                # The first order was cancelled before the inspection: the next order carries the first article.
                old = fai.production_id
                fai.with_context(fai_force_write=True).write({
                    'production_id': production.id, 'product_id': production.product_id.id})
                fai.message_post(body=self.env._(
                    'First manufacturing order changed from %(old)s to %(new)s.',
                    old=old.name or '-', new=production.name))
            return fai
        self._lock_product_templates(product_tmpl)
        fai = self.sudo().create(self._prepare_vals_from_production(production, revision))  # users lack create access
        # Writing on the product makes any concurrent transaction that read the product before us fail to
        # lock it with a serialization error, so its request is retried and finds this FAI.
        product_tmpl.sudo().fai_last_id = fai  # users lack write access on product
        fai.message_post_with_source(
            'mail.message_origin_link',
            render_values={'self': fai, 'origin': production},
            subtype_xmlid='mail.mt_note',
        )
        fai._schedule_inspection_activity()
        return fai

    def _schedule_inspection_activity(self):
        activity_type = self.env.ref('incipient_mrp_first_article_inspection.mail_activity_type_fai',
                                     raise_if_not_found=False)
        for fai in self.filtered(lambda f: f.company_id.fai_schedule_activity and f.user_id):
            fai.activity_schedule(
                activity_type_id=activity_type.id if activity_type else False,
                summary=self.env._('First-article inspection %(product)s rev %(rev)s',
                                   product=fai.product_tmpl_id.display_name, rev=fai.revision),
                user_id=fai.user_id.id,
                date_deadline=(fai.production_id.date_start or fields.Datetime.now()).date(),
            )

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def _check_can_record_outcome(self):
        self.check_access('write')
        for fai in self:
            if fai.state != 'open':
                raise UserError(self.env._('%(name)s is not waiting for inspection.', name=fai.name))

    def action_pass(self):
        """Record a pass outcome (AC-04): every characteristic must be inspected and within its limits."""
        self._check_can_record_outcome()
        for fai in self:
            failed = fai.check_ids.filtered(lambda check: check.quality_state == 'fail')
            if failed:
                raise UserError(self.env._(
                    '%(name)s cannot pass: these characteristics are out of specification: %(lines)s. '
                    'Fail the inspection instead.', name=fai.name, lines=', '.join(failed.mapped('title'))))
            missing = fai.check_ids.filtered(lambda check: check.quality_state == 'none')
            if missing:
                raise UserError(self.env._(
                    'Record a result for every characteristic before passing %(name)s. Missing: %(lines)s',
                    name=fai.name, lines=', '.join(missing.mapped('title'))))
        self.with_context(fai_force_write=True).write({
            'state': 'passed',
            'inspector_id': self.env.user.id,
            'date_inspected': fields.Datetime.now(),
        })
        self._close_activities(self.env._('Inspection passed.'))
        for fai in self:
            for production in fai.production_ids:
                production.message_post(body=self.env._(
                    'First-article inspection %(name)s passed for revision %(rev)s.', name=fai.name, rev=fai.revision))
        return True

    def action_open_fail_wizard(self):
        self._check_can_record_outcome()
        return {
            'name': self.env._('Fail Inspection'),
            'type': 'ir.actions.act_window',
            'res_model': 'mrp.fai.fail.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_fai_id': self.id},
        }

    def _action_fail(self, reason):
        self._check_can_record_outcome()
        self.with_context(fai_force_write=True).write({
            'state': 'failed',
            'inspector_id': self.env.user.id,
            'date_inspected': fields.Datetime.now(),
            'failure_reason': reason,
        })
        self._close_activities(self.env._('Inspection failed: %(reason)s', reason=reason))
        self._create_quality_alerts(reason)
        for fai in self:
            for production in fai.production_ids:
                production.message_post(body=self.env._(
                    'First-article inspection %(name)s failed for revision %(rev)s: %(reason)s',
                    name=fai.name, rev=fai.revision, reason=reason))
        return True

    def _create_quality_alerts(self, reason):
        """Raise a quality alert for the failed first article, linked to the inspection, the failing check
        and the first manufacturing order, so the non-conformance is followed up in the Quality app."""
        Alert = self.env['quality.alert']
        for fai in self:
            failed_check = fai.check_ids.filtered(lambda check: check.quality_state == 'fail')[:1]
            alert = Alert.create({
                'title': self.env._('FAI failed: %(product)s rev %(rev)s',
                                    product=fai.product_tmpl_id.display_name, rev=fai.revision),
                'description': plaintext2html(reason or ''),
                'fai_id': fai.id,
                'check_id': failed_check.id,
                'product_tmpl_id': fai.product_tmpl_id.id,
                'product_id': fai.product_id.id,
                'production_id': fai.production_id.id,
                'team_id': fai.team_id.id or failed_check.team_id.id or Alert._get_default_team_id(),
                'company_id': fai.company_id.id,
                'user_id': self.env.user.id,
                'priority': '2',
            })
            fai.message_post(body=self.env._('Quality alert %(alert)s raised.', alert=alert.display_name))

    def action_view_alerts(self):
        self.ensure_one()
        action = self.env['ir.actions.actions']._for_xml_id('quality_control.quality_alert_action_check')
        action['domain'] = [('fai_id', '=', self.id)]
        action['context'] = {'create': False}
        if len(self.alert_ids) == 1:
            action.update({'views': [(False, 'form')], 'res_id': self.alert_ids.id, 'view_mode': 'form'})
        return action

    def _close_activities(self, feedback):
        self.activity_feedback(['incipient_mrp_first_article_inspection.mail_activity_type_fai'], feedback=feedback)

    def action_new_attempt(self):
        """Open a new inspection attempt for a failed FAI (same product revision and order)."""
        self.ensure_one()
        if self.state != 'failed':
            raise UserError(self.env._('Only a failed inspection can be re-inspected.'))
        if self._get_active_fai(self.product_tmpl_id, self.revision):
            raise UserError(self.env._('%(product)s revision %(rev)s already has an open or passed inspection.',
                                       product=self.product_tmpl_id.display_name, rev=self.revision))
        production = self.production_id if self.production_id.state not in ('cancel', 'done') else False
        failed = self.search_count([('product_tmpl_id', '=', self.product_tmpl_id.id),
                                    ('revision', '=', self.revision), ('state', '=', 'failed')])
        new = self.sudo().create({  # users lack create access on FAI
            'product_tmpl_id': self.product_tmpl_id.id,
            'product_id': self.product_id.id,
            'revision': self.revision,
            'production_id': production.id if production else False,
            'company_id': self.company_id.id,
            'attempt': failed + 1,
            'user_id': self.user_id.id,
            'team_id': self.team_id.id,
            # The product's current characteristics, or the previous attempt's when it has none any more.
            'check_ids': self._prepare_check_commands()
            or [fields.Command.create(check._prepare_fai_copy_vals()) for check in self.check_ids],
        })
        new = new.with_env(self.env)
        if production:
            production.fai_id = new
        self.message_post(body=self.env._('Re-inspection opened: %(name)s.', name=new.name))
        new._schedule_inspection_activity()
        return new._get_formview_action()

    def action_reset(self):
        for fai in self:
            if fai.state == 'open':
                continue
            other = self._get_active_fai(fai.product_tmpl_id, fai.revision)
            if other and other != fai:
                raise UserError(self.env._(
                    'Cannot reset %(name)s: %(other)s already covers %(product)s revision %(rev)s.',
                    name=fai.name, other=other.name, product=fai.product_tmpl_id.display_name, rev=fai.revision))
        self.with_context(fai_force_write=True).write({
            'state': 'open', 'inspector_id': False, 'date_inspected': False, 'failure_reason': False})
        return True

    def action_cancel(self):
        if any(fai.state != 'open' for fai in self):
            raise UserError(self.env._('Only inspections waiting for inspection can be cancelled.'))
        self.write({'state': 'cancel'})
        self.activity_unlink(['incipient_mrp_first_article_inspection.mail_activity_type_fai'])
        return True

    def _get_formview_action(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
        }

    def action_view_productions(self):
        self.ensure_one()
        action = self.env['ir.actions.actions']._for_xml_id('mrp.mrp_production_action')
        action['domain'] = [('id', 'in', self.production_ids.ids)]
        action['context'] = {'create': False}
        if len(self.production_ids) == 1:
            action.update({'views': [(False, 'form')], 'res_id': self.production_ids.id, 'view_mode': 'form'})
        return action
