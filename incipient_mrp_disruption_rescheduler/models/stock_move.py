from collections import defaultdict

from odoo import models


class StockMove(models.Model):
    _inherit = 'stock.move'

    def _action_done(self, cancel_backorder=False):
        """Validate the moves, then record a short receipt disruption for receipts closed under quantity."""
        # FR-03: remember what each receipt move expected before it is split or closed.
        shortages = {}
        for move in self:
            if (move.picking_code == 'incoming' and move.picking_id and move.product_id.is_storable
                    and move.state not in ('done', 'cancel')
                    and move.product_uom.compare(move.quantity, move.product_uom_qty) < 0):
                shortages[move.id] = (move.product_uom_qty, move.quantity)
        moves = super()._action_done(cancel_backorder=cancel_backorder)
        if shortages:
            self.browse(list(shortages)).exists()._register_short_receipts(shortages)
        return moves

    def _register_short_receipts(self, shortages):
        """Record a short receipt disruption for each receipt move done or cancelled below its demand.

        :param shortages: {move id: (expected quantity, received quantity)} taken before validation
        """
        Event = self.env['mrp.disruption.event']
        by_picking = defaultdict(lambda: self.env['stock.move'])
        # A move received partly is done; a move not received at all is cancelled when no backorder is kept.
        for move in self.filtered(lambda m: m.state in ('done', 'cancel')):
            by_picking[move.picking_id] |= move
        for picking, moves in by_picking.items():
            for move in moves:
                expected, received = shortages[move.id]
                backorder = picking.backorder_ids[:1]
                Event._register_disruption({
                    'event_type': 'short_receipt',
                    'company_id': move.company_id.id,
                    'description': self.env._(
                        'Short Receipt: %(picking)s, %(product)s %(received)s of %(expected)s %(uom)s%(backorder)s',
                        picking=picking.name, product=move.product_id.display_name, received=received,
                        expected=expected, uom=move.product_uom.name,
                        backorder=self.env._(' (backorder %s)', backorder.name) if backorder else ''),
                    'source_document': picking.origin and f'{picking.name} ({picking.origin})' or picking.name,
                    'source_model': 'stock.picking',
                    'source_res_id': picking.id,
                    'picking_id': picking.id,
                    'purchase_line_id': move.purchase_line_id.id,
                    'product_id': move.product_id.id,
                    'quantity': expected - received,
                    'uom_id': move.product_uom.id,
                }, source_key=f'short_receipt:{move.id}', variant='done')
