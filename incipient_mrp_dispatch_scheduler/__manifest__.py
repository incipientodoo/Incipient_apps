{
    'name': 'Manufacturing Priority & Dispatch-Rule Scheduler',
    'version': '19.0.1.0.0',
    'category': 'Supply Chain/Manufacturing',
    'summary': 'Re-sequence open work orders per work center by earliest due date, customer priority, '
               'critical ratio or shortest processing time, adjust by drag-and-drop in a review Gantt with '
               'downstream cascade, protect a frozen horizon and apply only after confirmation',
    'description': """
Each work center processes a queue of work orders, and the order of that queue decides which customer
orders ship on time. This module lets the production planner re-sequence that queue by an agreed
dispatch rule instead of the confirmation order.

The planner creates a Dispatch Schedule for one or more work centers and picks a rule: earliest due date,
customer priority, critical ratio (time left to the due date divided by the remaining processing time)
or shortest processing time. The system re-sequences the open work orders on those work centers on the
work-center calendar, keeps every work order that starts inside the frozen horizon (a company setting in
hours, editable per run) untouched and never moves work orders that are in progress or done.

The result is a draft: a list and a Gantt chart show the planned dates before and after, with the due
date, customer priority, critical ratio and late or overlapping work orders highlighted. The planner can
drag work orders in the Gantt chart; downstream operations of the same manufacturing order are pushed so
that operation order is always preserved, and a work order cannot be dragged before its upstream
operation or into the frozen horizon. Nothing changes on the shop floor until the planner confirms;
cancelling leaves every work order as it was.

Customer priority is maintained on the customer and copied to the sales order, where it can be
overridden. Due date is the manufacturing order deadline, or the sales order delivery date when the
deadline is empty. Work orders without a priority or due date are sequenced last and listed as a warning.

Requires Odoo Enterprise (Manufacturing work-order planning, module mrp_workorder).
""",
    'author': 'Incipient Corp',
    'website': 'www.incipientcorp.com',
    'license': 'OPL-1',
    'depends': ['mrp_workorder', 'sale_mrp'],
    'data': [
        'security/dispatch_security.xml',
        'security/ir.model.access.csv',
        'data/ir_sequence_data.xml',
        'views/mrp_dispatch_schedule_line_views.xml',
        'views/mrp_dispatch_schedule_views.xml',
        'views/res_partner_views.xml',
        'views/sale_order_views.xml',
        'views/mrp_production_views.xml',
        'views/mrp_workorder_views.xml',
        'views/res_config_settings_views.xml',
        'views/dispatch_menus.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'incipient_mrp_dispatch_scheduler/static/src/scss/dispatch_gantt.scss',
        ],
    },
    'installable': True,
    'application': False,
    'auto_install': False,
    'images': ['static/description/banner.gif'],
    'price': 49,
    'currency': 'USD',
}
