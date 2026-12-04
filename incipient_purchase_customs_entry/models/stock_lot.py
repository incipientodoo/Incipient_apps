from odoo import fields, models


class StockLot(models.Model):
    _inherit = 'stock.lot'

    customs_origin_country_id = fields.Many2one(
        'res.country', string='Country of Origin (Customs)',
        help="Overrides the product's country of origin on customs entry lines for this lot.")
