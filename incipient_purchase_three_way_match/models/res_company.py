from odoo import fields, models

TOLERANCE_TYPES = [
    ('percent', 'Percentage'),
    ('amount', 'Amount'),
    ('both', 'Percentage and Amount'),
]

BLOCK_MODES = [
    ('none', 'Do not block'),
    ('payment', 'Block payment'),
    ('posting', 'Block posting'),
    ('both', 'Block posting and payment'),
]

# Fields whose change requires the open bills to be matched again.
MATCH_TOLERANCE_FIELDS = (
    'match_price_tolerance_type', 'match_price_tolerance_pct', 'match_price_tolerance_amount',
    'match_qty_tolerance_type', 'match_qty_tolerance_pct', 'match_qty_tolerance_qty',
)


class ResCompany(models.Model):
    _inherit = 'res.company'

    match_price_tolerance_type = fields.Selection(
        TOLERANCE_TYPES, string='Price Tolerance Type', default='percent', required=True,
        help='Percentage: the bill price may exceed the PO price by the percentage.\n'
             'Amount: the bill price may exceed the PO price by the amount per unit.\n'
             'Percentage and Amount: the variance must stay within both limits.')
    match_price_tolerance_pct = fields.Float(string='Price Tolerance (%)', default=2.0, digits=(16, 2))
    match_price_tolerance_amount = fields.Monetary(
        string='Price Tolerance (Amount / Unit)', currency_field='currency_id', default=0.0,
        help='Accepted price increase per unit, in company currency.')
    match_qty_tolerance_type = fields.Selection(
        TOLERANCE_TYPES, string='Quantity Tolerance Type', default='percent', required=True,
        help='Percentage: of the ordered quantity.\nAmount: in units of the purchase order line.\n'
             'Percentage and Amount: the variance must stay within both limits.')
    match_qty_tolerance_pct = fields.Float(string='Quantity Tolerance (%)', default=0.0, digits=(16, 2))
    match_qty_tolerance_qty = fields.Float(string='Quantity Tolerance (Units)', default=0.0, digits='Product Unit')
    match_block_mode = fields.Selection(
        BLOCK_MODES, string='Bills in Exception', default='payment', required=True,
        help='What is prevented while a vendor bill is in three-way match exception.')
    match_ap_user_id = fields.Many2one(
        'res.users', string='Accounts Payable Owner', domain=[('share', '=', False)],
        help='Owner of quantity exceptions (quantity not received, over-billed quantity). Also owner of '
             'price exceptions when the purchase order has no buyer. Empty: the user who created the bill.')
    match_approver_id = fields.Many2one(
        'res.users', string='Variance Approver', domain=[('share', '=', False)],
        help='Receives an activity when a user without approval rights asks for a variance to be accepted.')
    match_schedule_activity = fields.Boolean(
        string='Schedule Activities for Owners', default=True,
        help='Schedule a to-do activity on the bill for the owner of every new exception.')

    def _match_tolerances(self):
        """Return the company tolerance settings as a dict."""
        self.ensure_one()
        return {fname: self[fname] for fname in MATCH_TOLERANCE_FIELDS}

    def write(self, vals):
        res = super().write(vals)
        if any(fname in vals for fname in MATCH_TOLERANCE_FIELDS):
            self.env['account.move']._match_recheck_open_bills([('company_id', 'in', self.ids)])
        return res
