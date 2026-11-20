{
    'name': 'Dual UoM - Secondary Unit on Orders & Reports',
    'version': '19.0.1.0.0',
    'category': 'Inventory/Inventory',
    'summary': 'Show quantities in a second unit (e.g. 40 Bags / 2,000 lb) on sales orders, '
               'purchase orders, transfers, manufacturing orders and their printed reports',
    'description': """
Dual UoM - Secondary Unit on Orders & Reports
=============================================
* One Secondary Unit per product, chosen among the units sharing the product unit's reference (e.g. Bag (50 lb) for lb)
* Converted quantity and secondary unit on sales order lines, purchase order lines, transfers and manufacturing orders
* Both units on printed quotations / sales orders, RFQs / purchase orders, delivery slips, picking operations and production orders
* Uses the standard Odoo unit conversions, no extra conversion table
    """,
    'author': 'Incipient Corp',
    'website': 'http://www.incipientcorp.com',
    'support': 'support@incipientcorp.com',
    'license': 'OPL-1',
    'price': 49.91,
    'currency': 'USD',
    'depends': ['sale_stock', 'purchase_stock', 'mrp'],
    'data': [
        'views/product_template_views.xml',
        'views/sale_order_views.xml',
        'views/purchase_order_views.xml',
        'views/mrp_production_views.xml',
        'views/stock_picking_views.xml',
        'views/stock_report_views.xml',
        'report/report_templates.xml',
    ],
    'images': ['static/description/banner.gif'],
    'pre_init_hook': 'pre_init_hook',
    'installable': True,
    'application': False,
    'auto_install': False,
}
