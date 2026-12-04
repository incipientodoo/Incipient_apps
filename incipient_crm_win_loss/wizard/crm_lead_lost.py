from odoo import _, api, fields, models
from odoo.exceptions import UserError


class CrmLeadLost(models.TransientModel):
    _inherit = 'crm.lead.lost'

    require_lost_reason = fields.Boolean(compute='_compute_require_lost_reason')
    lost_competitor_id = fields.Many2one('crm.competitor', string='Lost To',
                                         help='Competitor that won the opportunity, if known.')
    lost_competitor_price = fields.Monetary("Competitor's Price", currency_field='lost_competitor_currency_id',
                                            help="Winning competitor's price, if known.")
    lost_competitor_currency_id = fields.Many2one('res.currency', string='Currency',
                                                  default=lambda self: self.env.company.currency_id)

    @api.depends('lead_ids.type')
    def _compute_require_lost_reason(self):
        """Require a loss reason when at least one opportunity (not a plain lead) is lost."""
        for wizard in self:
            wizard.require_lost_reason = any(lead.type == 'opportunity' for lead in wizard.lead_ids)

    @api.onchange('lost_competitor_id')
    def _onchange_lost_competitor_id(self):
        """Prefill the competitor's price and currency from its line on the opportunity."""
        line = self.lead_ids.competitor_line_ids.filtered(lambda line: line.competitor_id == self.lost_competitor_id)
        if self.lost_competitor_id and len(line) == 1 and line.price:
            self.lost_competitor_price = line.price
            self.lost_competitor_currency_id = line.currency_id

    def action_lost_reason_apply(self):
        """Check the loss reason, record the winning competitor and its price on the opportunities, then mark them
        lost.
        """
        self.ensure_one()
        if self.require_lost_reason and not self.lost_reason_id:
            raise UserError(_('Please select a loss reason.'))
        if self.lost_competitor_id:
            for lead in self.lead_ids:
                line = lead.competitor_line_ids.filtered(lambda line: line.competitor_id == self.lost_competitor_id)
                price_vals = {'price': self.lost_competitor_price,
                              'currency_id': self.lost_competitor_currency_id.id} if self.lost_competitor_price else {}
                if line:
                    line.write(price_vals)
                else:
                    self.env['crm.lead.competitor'].create(
                        dict(price_vals, lead_id=lead.id, competitor_id=self.lost_competitor_id.id))
        res = super().action_lost_reason_apply()
        # Written once the leads are lost, so the status change does not clear it.
        if self.lost_competitor_id:
            self.lead_ids.write({'lost_competitor_id': self.lost_competitor_id.id})
        return res
