from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    ctp_max_bom_depth = fields.Integer(
        string="Sub-assembly Levels Simulated",
        default=3,
        help="How many bill-of-materials levels below the sold product are simulated. "
             "Deeper sub-assemblies fall back to their manufacturing lead time.")
    ctp_include_unplanned_load = fields.Boolean(
        string="Count Unplanned Manufacturing Orders",
        default=True,
        help="Also treat work orders of confirmed but not yet planned manufacturing orders as "
             "work-center load. Odoo itself only blocks work-center time for planned work orders.")
    ctp_auto_commitment_date = fields.Boolean(
        string="Auto-set Delivery Date",
        default=True,
        help="Set the quotation delivery date to the latest promise date of its lines, "
             "so that it flows into the scheduled date of the delivery order.")
