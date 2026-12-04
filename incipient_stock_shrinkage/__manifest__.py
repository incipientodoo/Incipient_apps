{
    'name': 'Inventory Adjustment Reasons & Shrinkage Analytics',
    'version': '19.0.1.0.0',
    'category': 'Inventory/Inventory',
    'summary': 'Mandatory reason codes on inventory adjustments, manager approval above a value threshold, '
               'loss location per reason and a shrinkage dashboard by reason, location, product and user',
    'description': """
Every inventory adjustment must carry a reason (Damage, Theft / Unknown, Expiry, Count Error, Found Stock,
Sample, Quality Rejection or your own) and an optional note. Each reason can post to its own inventory loss
location, and therefore to its own loss account, so write-offs are separated by cause in accounting.
Adjustments whose value at product cost is above a configurable threshold are held until an inventory
manager approves them. Every adjustment move records who counted, who applied and who approved it.
A shrinkage dashboard shows losses and gains by reason, location, product, product category, user and
period, together with shrinkage as a percentage of the average inventory value of the period.
""",
    'author': 'Incipient Corp',
    'website': 'www.incipientcorp.com',
    'license': 'OPL-1',
    'depends': ['stock_account'],
    'data': [
        'security/stock_shrinkage_security.xml',
        'security/ir.model.access.csv',
        'data/stock_shrinkage_data.xml',
        'views/stock_adjustment_reason_views.xml',
        'views/stock_adjustment_approval_views.xml',
        'views/stock_quant_views.xml',
        'views/stock_move_views.xml',
        'views/res_config_settings_views.xml',
        'wizard/stock_adjustment_reason_wizard_views.xml',
        'wizard/stock_adjustment_reject_wizard_views.xml',
        'report/stock_shrinkage_report_views.xml',
        'views/stock_shrinkage_menus.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'incipient_stock_shrinkage/static/src/dashboard/**/*',
        ],
    },
    'installable': True,
    'application': False,
    'auto_install': False,
    'images': ['static/description/banner.gif'],
    'price': 19,
    'currency': 'USD',
}
