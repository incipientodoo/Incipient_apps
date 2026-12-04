{
    'name': 'Blanket Sales Agreements with Planning Forecast',
    'version': '19.0.1.0.0',
    'category': 'Sales/Sales',
    'summary': 'Customer blanket agreements with committed quantity, agreed price and a release schedule; '
               'releases become quotations at the agreed price and future releases feed reordering rules '
               'as forecast demand without double counting',
    'description': """
Record a customer's blanket agreement once: committed quantity per product, agreed unit price, currency,
validity dates and a release schedule (entered by hand or generated weekly / monthly).
Each scheduled release becomes a normal quotation at the agreed price, by hand or automatically a set
number of days before its date. The agreement tracks committed, scheduled, released, delivered, invoiced
and remaining quantities, asks for sales manager approval when a release would exceed the remaining
commitment, blocks releases once the agreement is expired or closed and lets a manager approve an extension.
Confirmed sales orders for an agreement product also consume the agreement balance.
Unreleased releases inside a configurable planning horizon are deducted as forecast demand in the
reordering rules (Inventory > Replenishment), so purchase and manufacturing suggestions see future demand
early. Once the release order is confirmed its forecast is removed and the real order demand replaces it.
A dashboard and reports show balances, upcoming and overdue releases and forecast demand.
""",
    'author': 'Incipient Corp',
    'website': 'www.incipientcorp.com',
    'license': 'OPL-1',
    'depends': ['sale_stock'],
    'data': [
        'security/sale_blanket_order_security.xml',
        'security/ir.model.access.csv',
        'data/sale_blanket_order_data.xml',
        'views/sale_blanket_order_views.xml',
        'views/sale_blanket_order_schedule_views.xml',
        'views/sale_blanket_order_line_views.xml',
        'views/sale_order_views.xml',
        'views/stock_warehouse_orderpoint_views.xml',
        'views/res_config_settings_views.xml',
        'wizard/sale_blanket_schedule_wizard_views.xml',
        'wizard/sale_blanket_release_wizard_views.xml',
        'wizard/sale_blanket_extension_wizard_views.xml',
        'report/sale_blanket_order_report.xml',
        'views/sale_blanket_order_menus.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'incipient_sale_blanket_order/static/src/dashboard/**/*',
        ],
    },
    'installable': True,
    'application': False,
    'auto_install': False,
    'images': ['static/description/banner.gif'],
    'price': 49,
    'currency': 'USD',
}
