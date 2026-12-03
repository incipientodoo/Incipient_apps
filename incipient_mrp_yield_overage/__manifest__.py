{
    'name': 'Yield & Overage Planner',
    'version': '19.0.1.0.0',
    'category': 'Supply Chain/Manufacturing',
    'summary': 'Planned overage per BoM component, expected yield per BoM, overage-aware requirements, '
               'planning and planned cost, and supervisor approval with reason codes for consumption '
               'above tolerance',
    'description': """
Plan for the material you know you will lose, and control the losses you did not expect.

Each bill of materials component line carries a planned overage (waste allowance) percentage and each bill of
materials an expected yield. Manufacturing orders require BoM quantity x (1 + overage %) of every component, so
reservations, reordering rules, purchase suggestions and the planned cost of the order all include the
expected loss. The order shows its planned component cost, the part of it that is planned overage, the
expected good output and the planned cost per good unit.

When production is recorded, the actual consumption of every component is compared with the planned
consumption. Over-consumption within the BoM consumption tolerance passes automatically. Over-consumption above
the tolerance blocks the completion of the order until a Manufacturing Supervisor approves it with a reason
code; operators can request the approval from the order. Every difference (component, planned, actual,
difference, tolerance, cost impact, approver, reason and date) is kept in the Consumption Log.
""",
    'author': 'Incipient Corp',
    'website': 'www.incipientcorp.com',
    'license': 'OPL-1',
    'depends': ['mrp'],
    'data': [
        'security/mrp_yield_security.xml',
        'security/ir.model.access.csv',
        'data/mrp_yield_data.xml',
        'views/mrp_consumption_reason_views.xml',
        'views/mrp_consumption_variance_views.xml',
        'views/mrp_bom_views.xml',
        'views/mrp_production_views.xml',
        'views/res_config_settings_views.xml',
        'wizard/mrp_consumption_approval_wizard_views.xml',
        'views/mrp_yield_menus.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
    'images': ['static/description/banner.gif'],
    'price': 89,
    'currency': 'USD',
}
