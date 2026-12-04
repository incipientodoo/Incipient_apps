from odoo import api, fields, models
from odoo.fields import Domain

FAI_STATUS = [
    ('not_required', 'Not Required'),
    ('missing_revision', 'Revision Missing'),
    ('pending', 'Awaiting First MO'),
    ('open', 'To Inspect'),
    ('passed', 'Passed'),
    ('failed', 'Failed'),
]


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    fai_required = fields.Boolean(
        string='Requires First-Article Inspection', tracking=True,
        help='The first manufacturing order of this product, and the first one after each drawing revision '
             'change, creates a first-article inspection.')
    drawing_revision = fields.Char(
        tracking=True, copy=False,
        help='Current revision of the part drawing (e.g. B). Changing it requires a new first-article '
             'inspection on the next manufacturing order.')
    fai_point_ids = fields.One2many('quality.point', 'fai_product_tmpl_id', string='Inspection Characteristics',
                                    copy=False,
                                    help='Quality control points measured or checked on every new first-article '
                                         'inspection of this product.')
    fai_ids = fields.One2many('mrp.fai', 'product_tmpl_id', string='First-Article Inspections')
    fai_count = fields.Integer(string='FAI Count', compute='_compute_fai_status')
    fai_current_id = fields.Many2one('mrp.fai', string='Current FAI', compute='_compute_fai_status',
                                     help='Latest inspection for the current drawing revision.')
    fai_status = fields.Selection(FAI_STATUS, string='FAI Status', compute='_compute_fai_status',
                                  search='_search_fai_status')
    fai_last_id = fields.Many2one('mrp.fai', string='Last Created FAI', readonly=True, copy=False,
                                  index='btree_not_null')

    @api.depends('fai_required', 'drawing_revision', 'fai_ids.state', 'fai_ids.revision')
    def _compute_fai_status(self):
        Fai = self.env['mrp.fai'].sudo()  # any user sees the FAI status
        for product in self:
            fais = Fai.search([('product_tmpl_id', '=', product.id)]) if product.id else Fai
            product.fai_count = len(fais)
            revision = (product.drawing_revision or '').strip()
            current = fais.filtered(lambda f: f.revision == revision and f.state != 'cancel').sorted('id', reverse=True)
            # Prefer the inspection that covers the revision (open/passed) over earlier failed attempts.
            current = current.filtered(lambda f: f.state in ('open', 'passed'))[:1] or current[:1]
            product.fai_current_id = current.with_env(self.env) if revision else False
            if not product.fai_required:
                product.fai_status = 'not_required'
            elif not revision:
                product.fai_status = 'missing_revision'
            elif not current:
                product.fai_status = 'pending'
            else:
                product.fai_status = current.state

    def _search_fai_status(self, operator, value):
        if operator not in ('in', 'not in'):
            return NotImplemented
        products = self.with_context(active_test=False).search(Domain.TRUE).filtered(lambda p: p.fai_status in value)
        return [('id', operator, products.ids)]

    def write(self, vals):
        res = super().write(vals)
        if vals.get('drawing_revision') or vals.get('fai_required'):
            # Orders waiting for a revision (AC-05) get their FAI as soon as the revision is set.
            waiting = self.env['mrp.production'].search([
                ('product_id.product_tmpl_id', 'in', self.ids),
                ('fai_missing_revision', '=', True),
                ('state', 'not in', ('draft', 'done', 'cancel')),
            ], order='id')
            waiting._fai_process()
        return res

    def copy(self, default=None):
        new_products = super().copy(default)
        for product, new_product in zip(self, new_products):
            # Characteristics are control points: duplicate them whatever the user's Quality rights.
            for point in product.sudo().fai_point_ids:  # any user reads the FAI points
                point.copy({'fai_product_tmpl_id': new_product.id})
        return new_products

    def action_view_fai(self):
        self.ensure_one()
        action = self.env['ir.actions.actions']._for_xml_id('incipient_mrp_first_article_inspection.action_mrp_fai')
        action['domain'] = [('product_tmpl_id', '=', self.id)]
        action['context'] = {'default_product_tmpl_id': self.id, 'search_default_groupby_revision': 1}
        return action
