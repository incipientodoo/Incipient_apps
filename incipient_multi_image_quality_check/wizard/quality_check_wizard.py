from odoo import models, fields, _
from odoo.exceptions import UserError

class QualityCheckWizard(models.TransientModel):
    _inherit = 'quality.check.wizard'

    picture_ids = fields.One2many(related='current_check_id.picture_ids', readonly=False)

    def do_pass(self):
        self.ensure_one()
        if self.test_type == 'multiple_image':
            min_pics = self.current_check_id.point_id.minimum_pictures if self.current_check_id.point_id else 1
            if len(self.picture_ids) < min_pics:
                raise UserError(_('You must provide at least %s picture(s) before validating.') % min_pics)
        return super(QualityCheckWizard, self).do_pass()
