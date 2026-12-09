{
    'name': 'Delivery Address per Sales Order Line',
    'version': '19.0.1.0.0',
    'category': 'Sales/Sales',
    'summary': 'Ship one sales order to several customer sites: a delivery address on every order line, '
               'one delivery per address, shipping cost per address, address summary and grouped PDFs',
    'description': """
Give every sales order line its own delivery address, chosen from the customer company and its delivery
addresses (default: the order's delivery address). On confirmation the order creates one delivery per
address, each with its own lines; backorders keep their address and the customer still gets one order and
one invoice. The order shows a Delivery Addresses tab with each address, its lines, amount, shipping cost,
deliveries and delivery status. Shipping methods are rated once per address with one shipping line per
address. Quotation and order PDFs group the lines under a "Deliver to" heading per address. A line's address
can still be changed after confirmation until its goods ship: the goods move to the delivery for the new
address automatically.
""",
    'author': 'Incipient Corp',
    'website': 'www.incipientcorp.com',
    'license': 'OPL-1',
    'depends': ['sale_stock', 'stock_delivery'],
    'data': [
        'security/ir.model.access.csv',
        'security/delivery_address_security.xml',
        'views/sale_order_views.xml',
        'wizard/choose_delivery_carrier_views.xml',
        'report/sale_order_report_templates.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
    'images': ['static/description/banner.gif'],
    'price': 99,
    'currency': 'USD',
}
