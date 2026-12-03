from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    blanket_planning_horizon = fields.Integer(
        string="Agreement Planning Horizon (days)", default=90,
        help="Unreleased agreement releases dated within this many days from today are passed to the "
             "reordering rules as forecast demand.")
    blanket_release_lead_days = fields.Integer(
        string="Default Release Lead Days", default=7,
        help="Default number of days before a release date at which automatic release creates the quotation.")
    blanket_auto_release = fields.Boolean(
        string="Automatic Release by Default",
        help="New agreements create their release quotations automatically.")
    blanket_consume_normal_orders = fields.Boolean(
        string="Normal Orders Consume Agreements", default=True,
        help="Confirmed sales orders for a product under a confirmed agreement of the same customer "
             "consume the agreement balance and its forecast, at the agreed price.")
