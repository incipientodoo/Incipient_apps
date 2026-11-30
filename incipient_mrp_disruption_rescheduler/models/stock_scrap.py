from odoo import models


class StockScrap(models.Model):
    _inherit = 'stock.scrap'

    def do_scrap(self):
        """Validate the scrap, then record a scrap disruption for each storable product scrapped."""
        res = super().do_scrap()
        for scrap in self.filtered(lambda s: s.state == 'done' and s.product_id.is_storable):
            scrap._register_scrap_disruption()
        return res

    def _register_scrap_disruption(self):
        """FR-03: components were scrapped, the stock left may no longer cover the demand."""
        self.ensure_one()
        Event = self.env['mrp.disruption.event']
        source = self.production_id or self.picking_id or self
        Event._register_disruption({
            'event_type': 'scrap',
            'company_id': self.company_id.id,
            'description': self.env._(
                'Scrap: %(scrap)s, %(qty)s %(uom)s %(product)s%(origin)s',
                scrap=self.name, qty=self.scrap_qty, uom=self.product_uom_id.name,
                product=self.product_id.display_name,
                origin=f' ({source.name})' if source != self else ''),
            'source_document': self.name,
            'source_model': 'stock.scrap',
            'source_res_id': self.id,
            'scrap_id': self.id,
            'product_id': self.product_id.id,
            'quantity': self.scrap_qty,
            'uom_id': self.product_uom_id.id,
        }, source_key=f'scrap:{self.id}', variant='done')
