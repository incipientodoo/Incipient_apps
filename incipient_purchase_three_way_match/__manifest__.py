{
    'name': 'Three-Way Match Panel & Bill Exceptions',
    'version': '19.0.1.0.0',
    'category': 'Inventory/Purchase',
    'summary': 'Right-side panel on vendor bills comparing purchase order, receipt and bill per line, '
               'price and quantity tolerances, Matched / Exception status, posting and payment block '
               'and an exception workbench with owners, resolutions and a full log',
    'description': """
Before a supplier is paid, every vendor bill line is compared with what was ordered on the purchase order,
what was received in the warehouse and what was billed before. A panel on the right side of the bill shows,
per line, the ordered, received, previously billed and billed quantities, the purchase order and bill unit
prices and the quantity and price variances in amount and percent, with a clear status.

Price and quantity tolerances (percentage, amount or both) are set per company and can be overridden per
vendor. Lines outside tolerance put the bill in Exception with the exception type: quantity not received,
over-billed quantity or price above the purchase order. Bills in exception can be blocked from posting,
from payment or both. Every exception is routed to an owner (the buyer for price exceptions, accounts
payable for quantity exceptions) and listed in an exception workbench with amount at risk and age.

Owners resolve an exception by accepting the variance (approvers only, with a reason), requesting a credit
note, correcting the bill or waiting for the goods. The match is re-checked automatically when goods are
received, the bill or purchase order changes or a credit note is posted, and every exception and its
resolution is logged. Bills without a purchase order (services, utilities) are excluded from matching.
Products billed "On ordered quantities" are checked against the ordered quantity instead of the received
quantity.

Requires Odoo Enterprise: the settings appear in Purchase > Configuration > Settings under 3-way matching
once that option (module account_3way_match) is enabled.
""",
    'author': 'Incipient Corp',
    'website': 'www.incipientcorp.com',
    'license': 'OPL-1',
    'depends': ['purchase_stock', 'account_3way_match'],
    'data': [
        'security/three_way_match_security.xml',
        'security/ir.model.access.csv',
        'data/three_way_match_data.xml',
        'views/purchase_match_exception_views.xml',
        'views/account_move_views.xml',
        'views/res_partner_views.xml',
        'views/res_config_settings_views.xml',
        'wizard/purchase_match_resolve_wizard_views.xml',
        'views/three_way_match_menus.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'incipient_purchase_three_way_match/static/src/match_panel/**/*',
        ],
    },
    'post_init_hook': '_post_init_match_open_bills',
    'installable': True,
    'application': False,
    'auto_install': False,
    'images': ['static/description/banner.gif'],
    'price': 149,
    'currency': 'USD',
}
