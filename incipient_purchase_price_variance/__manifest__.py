{
    'name': 'Purchase Target Price & Price Variance (PPV)',
    'version': '19.0.1.0.0',
    'category': 'Inventory/Purchase',
    'summary': 'Target purchase prices per product and period, PPV on purchase orders and vendor bills, '
               'manager approval above a variance threshold and a PPV report',
    'description': """
Finance and purchasing maintain one target (standard) price per product and period, optionally per vendor.
Every purchase order line shows the target valid on the order date with the variance per unit, in total
and in percent, converted to the company currency and the target's unit of measure. Orders with a line
above the approval threshold wait for a purchasing manager to approve them with a reason. Vendor bill
lines record the variance against the target and against the purchase order price. A PPV report
analyses favourable and unfavourable variance by product, category, vendor, buyer and period, and a
price history shows target, purchase and billed prices side by side.
""",
    'author': 'Incipient Corp',
    'website': 'www.incipientcorp.com',
    'license': 'OPL-1',
    'depends': ['purchase_stock', 'account'],
    'data': [
        'security/purchase_ppv_security.xml',
        'security/ir.model.access.csv',
        'views/purchase_target_price_views.xml',
        'views/purchase_order_views.xml',
        'views/account_move_views.xml',
        'views/product_views.xml',
        'views/res_config_settings_views.xml',
        'wizard/purchase_ppv_approval_wizard_views.xml',
        'report/purchase_ppv_report_views.xml',
        'report/purchase_price_history_views.xml',
        'views/purchase_ppv_menus.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
    'images': ['static/description/banner.gif'],
    'price': 79,
    'currency': 'USD',
}
