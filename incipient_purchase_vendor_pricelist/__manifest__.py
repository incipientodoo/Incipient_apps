{
    'name': 'Purchase Vendor Price List Selection',
    'version': '19.0.1.0.0',
    'category': 'Inventory/Purchase',
    'summary': 'Choose which vendor price list line prices each purchase order line, '
               'e.g. next year\'s agreed price on an order placed this year',
    'description': """
Odoo prices a purchase order line with the vendor price line valid on the order date. When buyers order now
for delivery next year, that is today's price, not the price agreed for next year.

This app adds a Vendor Price List field to every purchase order line. It lists the vendor's price lines for
the line's product (and variant) in the order's company, current, future-dated and undated, and hides lines
whose end date has already passed. Each option shows the price, currency, minimum quantity and validity dates.
By default the field shows the line Odoo selects itself. Choosing another line sets the unit price to that
line's price, converted to the order line's unit of measure and the order currency; the buyer can still type
another price afterwards. A quantity below the chosen line's minimum only gives a warning.

The chosen line is saved on the order line, logged in the chatter and kept on revisions (cancel, set back to
RFQ). It becomes read-only once the order is confirmed or waiting for approval. It also works on RFQs
created by Replenishment (the chosen price is kept when more quantity is added) and by drop ship sales orders.
""",
    'author': 'Incipient Corp',
    'website': 'www.incipientcorp.com',
    'license': 'OPL-1',
    'depends': ['purchase_stock'],
    'data': [
        'views/purchase_order_views.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
    'images': ['static/description/banner.gif'],
    'price': 99,
    'currency': 'USD',
}
