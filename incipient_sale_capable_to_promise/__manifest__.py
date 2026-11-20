{
    'name': 'Sales Promise Date Engine (Capable-to-Promise)',
    'version': '19.0.1.0.0',
    'summary': 'Realistic delivery dates on quotations based on work-center load and component supply',
    'description': """
When a manufactured product is added to a quotation, the module simulates its production
after the work already booked on each work center, checks component supply by date
(on-hand stock, incoming purchase orders and open manufacturing orders) and shows the
earliest feasible date together with the binding constraint (work center or component).
The simulation is read-only: no manufacturing orders, work orders or reservations are created.
The order delivery date is set automatically from the latest promise date.
""",
    'category': 'Sales/Sales',
    'author': 'Incipient Corp',
    'website': 'www.incipientcorp.com',
    'license': 'OPL-1',
    'depends': ['sale_management', 'sale_mrp', 'purchase_stock'],
    'data': [
        'views/res_config_settings_views.xml',
        'views/sale_order_views.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
    'images': ['static/description/banner.gif'],
    'price': 89,
    'currency': 'USD',
}
