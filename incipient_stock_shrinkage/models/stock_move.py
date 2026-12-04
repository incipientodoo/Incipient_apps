from odoo import api, fields, models


class StockMove(models.Model):
    _inherit = 'stock.move'

    adjustment_reason_id = fields.Many2one(
        'stock.adjustment.reason', readonly=True, index='btree_not_null')
    adjustment_note = fields.Char(readonly=True)
    adjustment_counted_by_id = fields.Many2one('res.users', string='Counted By', readonly=True)
    adjustment_applied_by_id = fields.Many2one('res.users', string='Applied By', readonly=True)
    adjustment_approved_by_id = fields.Many2one('res.users', string='Approved By', readonly=True)
    adjustment_approval_id = fields.Many2one(
        'stock.adjustment.approval', string='Approval Request', readonly=True, index='btree_not_null')
    adjustment_direction = fields.Selection(
        [('loss', 'Loss'), ('gain', 'Gain')], string='Adjustment Type',
        compute='_compute_adjustment_direction', store=True,
        help='Loss: stock left an internal location for an inventory loss location. Gain: the opposite.')

    @api.depends('is_inventory', 'location_id.usage', 'location_dest_id.usage')
    def _compute_adjustment_direction(self):
        internal = ('internal', 'transit')
        for move in self:
            if not move.is_inventory:
                move.adjustment_direction = False
            elif move.location_id.usage in internal and move.location_dest_id.usage == 'inventory':
                move.adjustment_direction = 'loss'
            elif move.location_id.usage == 'inventory' and move.location_dest_id.usage in internal:
                move.adjustment_direction = 'gain'
            else:
                move.adjustment_direction = False


class StockMoveLine(models.Model):
    _inherit = 'stock.move.line'

    adjustment_reason_id = fields.Many2one(
        related='move_id.adjustment_reason_id', store=True, string='Adjustment Reason', index='btree_not_null')
    adjustment_note = fields.Char(related='move_id.adjustment_note', string='Adjustment Note')
    adjustment_counted_by_id = fields.Many2one(related='move_id.adjustment_counted_by_id', string='Counted By')
    adjustment_applied_by_id = fields.Many2one(related='move_id.adjustment_applied_by_id', string='Applied By')
    adjustment_approved_by_id = fields.Many2one(related='move_id.adjustment_approved_by_id', string='Approved By')
