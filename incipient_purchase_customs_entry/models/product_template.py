import re

from odoo import api, fields, models
from odoo.exceptions import ValidationError

HTS_PATTERN = re.compile(r'^[0-9][0-9. ]*$')


def check_hts_format(env, value):
    """HTS numbers are digits separated by dots or spaces (e.g. 8471.30.0100). The app does not
    validate the classification itself (that stays the broker's and importer's responsibility)."""
    if value and not HTS_PATTERN.match(value.strip()):
        raise ValidationError(env._(
            "The HTS code '%(code)s' is not valid: use digits separated by dots, e.g. 8471.30.0100.", code=value))


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    hts_code = fields.Char(
        string='HTS Code',
        help="US Harmonized Tariff Schedule number (up to 10 digits, e.g. 8471.30.0100) proposed on customs "
             "entry lines. The classification is the importer's and broker's responsibility.")
    customs_origin_country_id = fields.Many2one(
        'res.country', string='Country of Origin (Customs)',
        help="Country of origin proposed on customs entry lines. It can be overridden per lot and per entry line.")
    customs_entry_line_count = fields.Integer(compute='_compute_customs_entry_line_count')

    @api.constrains('hts_code')
    def _check_hts_code(self):
        for template in self:
            check_hts_format(self.env, template.hts_code)

    def _compute_customs_entry_line_count(self):
        groups = self.env['incipient.customs.entry.line']._read_group(
            [('product_id.product_tmpl_id', 'in', self.ids), ('entry_id.state', '!=', 'cancel')],
            ['product_id'], ['__count'])
        counts = {}
        for product, count in groups:
            counts[product.product_tmpl_id.id] = counts.get(product.product_tmpl_id.id, 0) + count
        for template in self:
            template.customs_entry_line_count = counts.get(template.id, 0)

    def action_view_customs_entry_lines(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'incipient_purchase_customs_entry.action_customs_entry_line')
        action['domain'] = [('product_id.product_tmpl_id', '=', self.id)]
        action['context'] = {'search_default_not_cancelled': 1}
        return action

    def _get_customs_origin_country(self):
        """Customs origin of the product, falling back to the Inventory 'Country of Origin' field
        when the stock_delivery module adds it."""
        self.ensure_one()
        if self.customs_origin_country_id:
            return self.customs_origin_country_id
        if 'country_of_origin' in self._fields:
            return self.country_of_origin
        return self.env['res.country']


class ProductProduct(models.Model):
    _inherit = 'product.product'

    def action_view_customs_entry_lines(self):
        self.ensure_one()
        action = self.product_tmpl_id.action_view_customs_entry_lines()
        action['domain'] = [('product_id', '=', self.id)]
        return action
