from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.fields import Domain


class CrmCompetitor(models.Model):
    _name = 'crm.competitor'
    _description = 'Competitor'
    _inherit = ['mail.thread']
    _order = 'name, id'

    name = fields.Char(required=True, tracking=True)
    website = fields.Char(tracking=True)
    note = fields.Html(string='Notes')
    active = fields.Boolean(default=True, tracking=True)
    company_id = fields.Many2one(
        'res.company', index=True,
        help='Leave empty to share this competitor between all companies.')
    color = fields.Integer('Color Index')
    line_ids = fields.One2many('crm.lead.competitor', 'competitor_id', string='Opportunities Faced')

    deal_count = fields.Integer('Deals Faced', compute='_compute_history')
    open_count = fields.Integer('Open', compute='_compute_history')
    won_count = fields.Integer('Won Against', compute='_compute_history',
                               help='Opportunities we won while this competitor was competing.')
    lost_count = fields.Integer('Lost Against', compute='_compute_history',
                                help='Opportunities we lost while this competitor was competing.')
    lost_to_count = fields.Integer('Lost To', compute='_compute_history',
                                   help='Lost opportunities this competitor won.')
    win_rate = fields.Float('Win Rate (%)', compute='_compute_history', digits=(16, 1),
                            help='Won / (Won + Lost) for closed opportunities where this competitor was recorded.')

    @api.constrains('name', 'company_id')
    def _check_unique_name(self):
        """Prevent two competitors with the same name (case-insensitive) in the same company."""
        domains = {
            competitor: [
                ('id', '!=', competitor.id),
                ('name', '=ilike', competitor.name.strip()),
                ('company_id', '=', competitor.company_id.id),
            ]
            for competitor in self
        }
        # One search for all checked competitors, then match each competitor's own domain in memory.
        candidates = self.with_context(active_test=False).search(Domain.OR(domains.values()))
        for competitor, domain in domains.items():
            if candidates.filtered_domain(domain):
                raise ValidationError(_('A competitor named "%s" already exists.', competitor.name))

    def _compute_history(self):
        """Count the open, won and lost opportunities faced by each competitor, the deals it won from us and our win
        rate against it.
        """
        counts = {
            (competitor.id, status): count
            for competitor, status, count in self.env['crm.lead.competitor']._read_group(
                [('competitor_id', 'in', self.ids)], ['competitor_id', 'won_status'], ['__count'])
        }
        lost_to = dict(self.env['crm.lead.competitor']._read_group(
            [('competitor_id', 'in', self.ids), ('is_winner', '=', True)], ['competitor_id'], ['__count']))
        for competitor in self:
            won = counts.get((competitor.id, 'won'), 0)
            lost = counts.get((competitor.id, 'lost'), 0)
            competitor.won_count = won
            competitor.lost_count = lost
            competitor.open_count = counts.get((competitor.id, 'pending'), 0)
            competitor.deal_count = won + lost + competitor.open_count
            competitor.lost_to_count = lost_to.get(competitor, 0)
            competitor.win_rate = won / (won + lost) * 100 if won + lost else 0.0

    def action_view_opportunities(self):
        """Open the opportunities, archived ones included, on which this competitor was recorded."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Opportunities against %s', self.name),
            'res_model': 'crm.lead',
            'view_mode': 'list,form,kanban',
            'views': [(self.env.ref('crm.crm_case_tree_view_oppor').id, 'list'), (False, 'form'), (False, 'kanban')],
            'domain': [('type', '=', 'opportunity'), ('competitor_line_ids.competitor_id', '=', self.id)],
            'context': {'active_test': False, 'create': False},
        }

    def action_view_analysis(self):
        """Open the competitor win/loss analysis filtered on this competitor, grouped by status."""
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('incipient_crm_win_loss.action_crm_competitor_report')
        action['domain'] = [('competitor_id', '=', self.id)]
        action['context'] = {'search_default_group_by_won_status': 1}
        return action
