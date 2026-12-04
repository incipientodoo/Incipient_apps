from odoo import fields, models
from odoo.fields import Command


class CrmLead(models.Model):
    _inherit = 'crm.lead'

    reorder_prediction_ids = fields.One2many('sale.reorder.prediction', 'lead_id', string='Reorder Products')

    def _prepare_opportunity_quotation_context(self):
        """ A quotation made from a reorder opportunity starts with the products at their usual quantity. """
        context = super()._prepare_opportunity_quotation_context()
        predictions = self.reorder_prediction_ids
        if predictions:
            context['default_order_line'] = [
                Command.create({'product_id': p.product_id.id, 'product_uom_qty': p.usual_qty}) for p in predictions]
        return context
