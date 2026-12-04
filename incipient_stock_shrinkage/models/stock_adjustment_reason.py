from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

REASON_DIRECTION = [
    ('loss', 'Losses Only'),
    ('gain', 'Gains Only'),
    ('both', 'Losses and Gains'),
]


class StockAdjustmentReason(models.Model):
    _name = 'stock.adjustment.reason'
    _description = 'Inventory Adjustment Reason'
    _order = 'sequence, id'

    sequence = fields.Integer(default=10)
    name = fields.Char(string='Reason', required=True, translate=True)
    code = fields.Char(help='Short code used in reports and imports.')
    description = fields.Text(translate=True)
    active = fields.Boolean(default=True)
    color = fields.Integer()
    direction = fields.Selection(
        REASON_DIRECTION, string='Applies To', required=True, default='both',
        help='Restrict the reason to count differences that remove stock (losses), add stock (gains) or both.')
    note_required = fields.Boolean(
        help='Users must explain the difference with a note when they use this reason.')
    company_id = fields.Many2one(
        'res.company', index=True,
        help='Leave empty to share the reason between all companies.')
    loss_location_id = fields.Many2one(
        'stock.location', company_dependent=True,
        domain="[('usage', '=', 'inventory'), ('company_id', 'in', [False, current_company_id])]",
        help="Virtual inventory location the stock is moved to (losses) or taken from (gains). Leave empty to use "
             "the company's default inventory loss location. The accounting entries use the Stock Valuation "
             "Account configured on the location.")
    move_count = fields.Integer(string='Adjustments', compute='_compute_move_count')

    _code_company_uniq = models.Constraint(
        'UNIQUE(code, company_id)', 'An adjustment reason with this code already exists.')

    @api.constrains('loss_location_id')
    def _check_loss_location(self):
        for reason in self:
            if reason.loss_location_id and reason.loss_location_id.usage != 'inventory':
                raise ValidationError(self.env._(
                    'The loss location of reason "%s" must be a virtual location of type Inventory Loss.',
                    reason.name))

    def _compute_move_count(self):
        counts = dict(self.env['stock.move']._read_group(
            [('adjustment_reason_id', 'in', self.ids), ('state', '=', 'done')],
            ['adjustment_reason_id'], ['__count']))
        for reason in self:
            reason.move_count = counts.get(reason, 0)

    def _allows_quantity(self, difference):
        """Return whether this reason may be used for a count difference with the given sign."""
        self.ensure_one()
        if self.direction == 'loss':
            return difference < 0
        if self.direction == 'gain':
            return difference > 0
        return True

    def action_create_loss_location(self):
        """Create a dedicated loss location for the reason under the company's default loss location."""
        company = self.env.company
        default_loss = self.env['stock.quant']._adjustment_default_loss_location(company)
        for reason in self:
            if reason.loss_location_id:
                raise UserError(self.env._('Reason "%s" already has a loss location.', reason.name))
            location = self.env['stock.location'].create({
                'name': reason.name,
                'usage': 'inventory',
                'location_id': default_loss.location_id.id if default_loss else False,
                'company_id': company.id,
            })
            reason.loss_location_id = location
        return True

    def action_view_moves(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'incipient_stock_shrinkage.action_stock_adjustment_moves')
        action['domain'] = [('adjustment_reason_id', '=', self.id)]
        return action
