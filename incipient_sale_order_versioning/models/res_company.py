from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    sale_version_suffix = fields.Char(
        string="Version Suffix", default='-R', required=True,
        help="Text placed between the order number and the version number, e.g. '-R' gives S00012-R2.")
