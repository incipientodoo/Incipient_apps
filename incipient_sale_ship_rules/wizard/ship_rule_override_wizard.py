from odoo import _, fields, models
from odoo.exceptions import AccessError, UserError


class ShipRuleOverrideWizard(models.TransientModel):
    _name = 'ship.rule.override.wizard'
    _description = 'Shipping Rule Override'

    picking_ids = fields.Many2many('stock.picking', 'ship_rule_override_wizard_picking_rel',
                                   string='Deliveries Breaking the Rule', readonly=True)
    all_picking_ids = fields.Many2many('stock.picking', 'ship_rule_override_wizard_all_picking_rel',
                                       string='Deliveries to Validate', readonly=True)
    violation_details = fields.Text(string='Rule Broken', readonly=True)
    reason = fields.Char(string='Override Reason',
                         help="Why the customer's shipping rule may be broken, e.g. 'Customer approved by phone'.")

    def action_override_validate(self):
        self.ensure_one()
        if not self.env.user.has_group('stock.group_stock_manager'):
            raise AccessError(_("Only a warehouse manager (Inventory Administrator) can override a shipping rule."))
        reason = (self.reason or '').strip()
        if not reason:
            raise UserError(_("Enter a reason for the override."))
        self.picking_ids._ship_log_override(reason)
        return (self.all_picking_ids or self.picking_ids).button_validate()
