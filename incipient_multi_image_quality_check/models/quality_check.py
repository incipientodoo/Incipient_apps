from odoo import models, fields, _
from odoo.exceptions import UserError

class QualityCheckPicture(models.Model):
    _name = 'quality.check.picture'
    _description = 'Quality Check Picture'

    name = fields.Char('Name')
    image = fields.Image('Image', max_width=1920, max_height=1920, required=True)
    check_id = fields.Many2one('quality.check', 'Check', ondelete='cascade')

class QualityCheck(models.Model):
    _inherit = 'quality.check'

    picture_ids = fields.One2many('quality.check.picture', 'check_id', string='Pictures')

    def do_pass(self):
        for check in self:
            if check.test_type == 'multiple_image':
                min_pics = check.point_id.minimum_pictures if check.point_id else 1
                if len(check.picture_ids) < min_pics:
                    raise UserError(_('You must provide at least %s picture(s) before validating.') % min_pics)
        return super(QualityCheck, self).do_pass()
