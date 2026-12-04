from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.fields import Domain

# Check fields that make up the inspection evidence: frozen once the FAI has an outcome.
CHECK_LOCKED_FIELDS = {'measure', 'quality_state', 'additional_note', 'picture', 'title', 'test_type_id',
                       'fai_id', 'fai_norm', 'fai_tolerance_min', 'fai_tolerance_max', 'fai_unit',
                       'fai_instrument'}


class QualityPoint(models.Model):
    """FAI characteristics are quality control points attached to a product template. They are never
    picked up by the standard check generation (receipts, manufacturing orders, repairs): their checks
    are only created on first-article inspections."""
    _inherit = 'quality.point'

    fai_product_tmpl_id = fields.Many2one(
        'product.template', string='FAI Product', index='btree_not_null', ondelete='cascade',
        help='This control point is a first-article inspection characteristic of the product.')
    fai_instrument = fields.Char(string='Instrument', help='Gauge or instrument to use, e.g. bore micrometer.')

    @api.model
    def default_get(self, fields):
        res = super().default_get(fields)
        if self.env.context.get('fai_default_measure') and 'test_type_id' in fields:
            # Most first-article characteristics are dimensions.
            measure = self.env.ref('quality_control.test_type_measure', raise_if_not_found=False)
            if measure:
                res['test_type_id'] = measure.id
        return res

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('fai_product_tmpl_id'):
                vals.setdefault('measure_on', 'product')
                if not vals.get('picking_type_ids'):
                    # Required on control points; FAI points are excluded from the automatic check
                    # generation, so the manufacturing operation types only document where they apply.
                    company_id = vals.get('company_id') or self.env.company.id
                    picking_types = self.env['stock.picking.type'].sudo().search(  # operation types need no read access
                        [('code', '=', 'mrp_operation'), ('company_id', '=', company_id)])
                    vals['picking_type_ids'] = [fields.Command.set(picking_types.ids)]
        return super().create(vals_list)

    @api.model
    def _get_domain(self, product_ids, picking_type_id, measure_on=False, on_demand=False):
        domain = super()._get_domain(product_ids, picking_type_id, measure_on=measure_on, on_demand=on_demand)
        return Domain(domain) & Domain('fai_product_tmpl_id', '=', False)

    @api.constrains('fai_product_tmpl_id', 'test_type_id', 'tolerance_min', 'tolerance_max')
    def _check_fai_limits(self):
        for point in self:
            if point.fai_product_tmpl_id and point.test_type == 'measure' and point.tolerance_min > point.tolerance_max:
                raise ValidationError(self.env._(
                    'The lower limit of "%(name)s" cannot be greater than its upper limit.',
                    name=point.title or point.name))

    def _prepare_fai_check_vals(self, product, team, company):
        """Values of the quality check created for this characteristic on a first-article inspection. The
        limits are copied so that the inspection keeps the specification it was judged against."""
        self.ensure_one()
        return {
            'point_id': self.id,
            'title': self.title or self.name,
            'test_type_id': self.test_type_id.id,
            'measure_on': 'product',
            'product_id': product.id,
            'team_id': team.id or self.team_id.id,
            'company_id': company.id,
            'fai_sequence': self.sequence,
            'fai_norm': self.norm,
            'fai_tolerance_min': self.tolerance_min,
            'fai_tolerance_max': self.tolerance_max,
            'fai_unit': self.norm_unit if self.test_type == 'measure' else False,
            'fai_instrument': self.fai_instrument,
        }


class QualityCheck(models.Model):
    _inherit = 'quality.check'

    fai_id = fields.Many2one('mrp.fai', string='First-Article Inspection', index='btree_not_null',
                             ondelete='cascade', check_company=True)
    fai_state = fields.Selection(related='fai_id.state', string='FAI Status')
    fai_sequence = fields.Integer(string='Sequence', default=10)
    fai_norm = fields.Float(string='Nominal', digits='Quality Tests')
    fai_tolerance_min = fields.Float(string='Lower Limit', digits='Quality Tests')
    fai_tolerance_max = fields.Float(string='Upper Limit', digits='Quality Tests')
    fai_unit = fields.Char(string='Measure Unit')
    fai_instrument = fields.Char(string='Instrument')

    # ------------------------------------------------------------------
    # Judging against the specification copied on the inspection
    # ------------------------------------------------------------------

    def _fai_measure_passes(self):
        self.ensure_one()
        return self.fai_tolerance_min <= self.measure <= self.fai_tolerance_max

    def _measure_passes(self):
        if self.fai_id:
            return self._fai_measure_passes()
        return super()._measure_passes()

    @api.depends('measure', 'fai_tolerance_min', 'fai_tolerance_max')
    def _compute_measure_success(self):
        fai_checks = self.filtered(lambda c: c.fai_id and c.test_type == 'measure')
        for check in fai_checks:
            check.measure_success = 'pass' if check._fai_measure_passes() else 'fail'
        return super(QualityCheck, self - fai_checks)._compute_measure_success()

    @api.depends('measure_success')
    def _compute_warning_message(self):
        res = super()._compute_warning_message()
        for check in self.filtered(lambda c: c.fai_id and c.measure_success == 'fail'):
            check.warning_message = self.env._(
                'You measured %(measure)s %(unit)s and it should be between %(min)s and %(max)s %(unit)s.',
                measure=check.measure, unit=check.fai_unit or '', min=check.fai_tolerance_min,
                max=check.fai_tolerance_max)
        return res

    @api.onchange('measure')
    def _onchange_fai_measure(self):
        for check in self:
            if check.fai_id and check.test_type == 'measure':
                check.quality_state = 'pass' if check._fai_measure_passes() else 'fail'

    # ------------------------------------------------------------------
    # CRUD: evidence is frozen once the inspection has an outcome
    # ------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        checks = super().create(vals_list)
        checks.fai_id._check_lines_editable()
        for check, vals in zip(checks, vals_list):
            if (check.fai_id and check.test_type == 'measure' and vals.get('measure')
                    and vals.get('quality_state', 'none') == 'none'):
                check.do_measure()
        return checks

    def write(self, vals):
        fai_checks = self.filtered('fai_id')
        if fai_checks and CHECK_LOCKED_FIELDS & set(vals) and not self.env.context.get('fai_force_write'):
            fai_checks.fai_id._check_lines_editable()
        res = super().write(vals)
        if 'measure' in vals and 'quality_state' not in vals:
            # Entering a measured value on a first-article inspection judges it against the limits.
            for check in fai_checks.filtered(lambda c: c.test_type == 'measure'):
                check.do_measure()
        return res

    @api.ondelete(at_uninstall=False)
    def _unlink_except_fai_evidence(self):
        if not self.env.context.get('fai_force_write'):
            self.fai_id._check_lines_editable()

    @api.constrains('fai_id', 'fai_tolerance_min', 'fai_tolerance_max', 'test_type_id')
    def _check_fai_limits(self):
        for check in self:
            if check.fai_id and check.test_type == 'measure' and check.fai_tolerance_min > check.fai_tolerance_max:
                raise ValidationError(self.env._(
                    'The lower limit of "%(name)s" cannot be greater than its upper limit.', name=check.title))

    def _prepare_fai_copy_vals(self):
        self.ensure_one()
        vals = {field: self[field] for field in ('title', 'fai_sequence', 'fai_norm', 'fai_tolerance_min',
                                                 'fai_tolerance_max', 'fai_unit', 'fai_instrument')}
        vals.update({
            'point_id': self.point_id.id,
            'test_type_id': self.test_type_id.id,
            'measure_on': 'product',
            'product_id': self.product_id.id,
            'team_id': self.team_id.id,
            'company_id': self.company_id.id,
        })
        return vals

    def action_open_fai(self):
        self.ensure_one()
        return self.fai_id._get_formview_action()


class QualityAlert(models.Model):
    _inherit = 'quality.alert'

    fai_id = fields.Many2one('mrp.fai', string='First-Article Inspection', index='btree_not_null',
                             check_company=True, ondelete='set null')

    def action_open_fai(self):
        self.ensure_one()
        return self.fai_id._get_formview_action()
