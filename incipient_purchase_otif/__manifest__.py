{
    'name': 'Purchase Original Promise Date & Supplier OTIF',
    'version': '19.0.1.0.0',
    'category': 'Inventory/Purchase',
    'summary': 'Requested, locked confirmed and expected dates per PO line, date change log with reasons, '
               'On-Time In-Full (OTIF) scoring, supplier scorecards and a daily expediting list',
    'description': """
Every purchase order line keeps three dates: the date the buyer requested, the date the supplier first
confirmed (locked, editable by purchasing managers only) and the current expected date. Each change of
the expected date after confirmation is logged with the old and new date, the user and a reason.
Receipts are scored on time against the confirmed date plus a tolerance and in full against the ordered
quantity within a quantity tolerance; both tolerances are set per company and can be overridden per
vendor. OTIF analysis reports on-time, in-full and OTIF percentages by vendor, product, category, buyer
and period, buyers work a daily expediting list of late and at-risk lines, and the vendor's OTIF score is
shown on the vendor form and on purchase orders.
""",
    'author': 'Incipient Corp',
    'website': 'www.incipientcorp.com',
    'license': 'OPL-1',
    'depends': ['purchase_stock'],
    'data': [
        'security/purchase_otif_security.xml',
        'security/ir.model.access.csv',
        'data/purchase_otif_change_reason_data.xml',
        'views/purchase_otif_change_reason_views.xml',
        'views/purchase_otif_date_log_views.xml',
        'views/purchase_order_line_views.xml',
        'views/purchase_order_views.xml',
        'views/res_partner_views.xml',
        'views/res_config_settings_views.xml',
        'wizard/purchase_otif_reschedule_wizard_views.xml',
        'views/purchase_otif_menus.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
    'images': ['static/description/banner.gif'],
    'price': 89,
    'currency': 'USD',
}
