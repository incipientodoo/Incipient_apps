{
    'name': 'Sale Order Versioning',
    'version': '19.0.1.0.0',
    'category': 'Sales/Sales',
    'summary': 'Numbered quotation versions with reasons, side-by-side comparison, accepted-version record '
               'and reason-based revisions of confirmed orders',
    'description': """
Keep every round of a quotation instead of overwriting it. "New Version" asks for a reason, freezes the
current version as a read-only snapshot (Rev 1, Rev 2...) and continues under the same order number with a
version suffix (S00012-R2, suffix configurable). The Versions tab lists every version with its date,
author, untaxed amount, total and reason. Compare any two versions to see added, removed and changed
lines (product, quantity, price, discount, taxes) and the difference in totals. The customer portal and
sent documents always show the latest version, and the version the customer accepted (portal signature,
online payment or manual confirmation) is recorded so the order shows "Confirmed from Rev 2". Confirmed
orders can only be changed through "Amend Order", which requires a reason and records a revision with
its differences. Any previous version can be printed.
""",
    'author': 'Incipient Corp',
    'website': 'www.incipientcorp.com',
    'license': 'OPL-1',
    'depends': ['sale'],
    'data': [
        'security/sale_order_version_security.xml',
        'security/ir.model.access.csv',
        'data/sale_order_version_reason_data.xml',
        'report/sale_order_version_report.xml',
        'views/sale_order_version_views.xml',
        'views/sale_order_version_reason_views.xml',
        'views/sale_order_views.xml',
        'views/res_config_settings_views.xml',
        'wizard/sale_order_version_wizard_views.xml',
        'wizard/sale_order_version_compare_views.xml',
        'views/sale_order_version_menus.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
    'images': ['static/description/banner.gif'],
    'price': 29,
    'currency': 'USD',
}
