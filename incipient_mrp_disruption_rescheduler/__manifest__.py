{
    'name': 'Manufacturing Disruption Auto-Rescheduler',
    'version': '19.0.1.0.0',
    'category': 'Supply Chain/Manufacturing',
    'summary': 'Detect late purchases, maintenance downtime, scrap and short receipts, propose new '
               'manufacturing order dates and warn sales about at-risk orders',
    'description': """
The module watches four kinds of supply and capacity disruptions: a vendor date on a purchase
order line moving later, a maintenance request blocking a work center, components being scrapped
and receipts validated with less than the expected quantity. A scheduled job analyses each new
disruption every 15 minutes, finds the confirmed manufacturing orders it affects, calculates new
start and finish dates (component availability and work-center capacity) and lists the sales
orders whose committed delivery date would be missed. The planner accepts or rejects the
proposal: on acceptance the manufacturing order dates are updated, the sales orders are flagged
At Risk and their salespeople receive an activity and a chatter message. Every event, proposal and
decision is logged.
""",
    'author': 'Incipient Corp',
    'website': 'www.incipientcorp.com',
    'license': 'OPL-1',
    'depends': ['sale_mrp', 'purchase_stock', 'maintenance'],
    'data': [
        'security/mrp_disruption_security.xml',
        'security/ir.model.access.csv',
        'data/ir_sequence_data.xml',
        'data/mail_activity_type_data.xml',
        'data/ir_cron_data.xml',
        'views/mrp_disruption_event_views.xml',
        'views/mrp_reschedule_proposal_views.xml',
        'views/sale_order_views.xml',
        'views/maintenance_views.xml',
        'views/res_config_settings_views.xml',
        'wizard/mrp_reschedule_reject_wizard_views.xml',
        'views/mrp_disruption_menus.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
    'images': ['static/description/banner.gif'],
    'price': 59,
    'currency': 'USD',
}
