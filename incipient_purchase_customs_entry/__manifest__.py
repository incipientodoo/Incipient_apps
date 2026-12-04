{
    'name': 'US Tariff & Customs Entry Ledger',
    'version': '19.0.1.0.0',
    'category': 'Inventory/Purchase',
    'summary': 'Record US customs entries with layered duties (base, Section 301, Section 232, IEEPA, other) '
               'per product and lot, push each line\'s own duties and fees into landed cost, and report '
               'duty per unit, margin impact and refund-eligible duty',
    'description': """
Keep an auditable record of every US import entry inside Odoo.

A customs entry holds the entry number, entry type, entry date, port of entry, importer of record, customs
broker and status. It is linked to the receipts it covers, their purchase orders and the broker's vendor
bill. Entry lines per product (and lot) carry the HTS code, country of origin, quantity and entered value,
and the duty billed for every duty layer: base duty, Section 301, Section 232, IEEPA and any other layer the
user configures, each with its own Chapter 99 HTS reference and rate. Entry-level fees (MPF, HMF, ...) are
allocated to the lines by entered value.

Lines can be loaded from the linked receipts or imported from a broker spreadsheet (XLSX or CSV, a
downloadable template follows the configured duty layers and fee types). Confirmation checks that every
line is complete and warns when the entry total differs from the broker bill, then creates a landed cost
that adds exactly each line's own duties and allocated fees to its receipt move, so every product's cost
reflects its own duties.

Reports show duty by layer, HTS code, origin, vendor and period, duty per unit, duty as a percentage of the
entered value and the margin impact against the actual invoiced sales price. The refund report lists
refund-eligible duty (e.g. IEEPA) per entry, line and HTS code for a date range, exports it to Excel and
every entry records its refund claim status (not claimed, claimed, received).

The app records the duty data supplied by your customs broker. It does not classify goods or calculate
legal duty rates and is not customs or legal advice.
""",
    'author': 'Incipient Corp',
    'website': 'www.incipientcorp.com',
    'license': 'OPL-1',
    'depends': ['purchase_stock', 'stock_landed_costs'],
    'external_dependencies': {'python': ['openpyxl', 'xlsxwriter']},
    'data': [
        'security/customs_entry_security.xml',
        'security/ir.model.access.csv',
        'data/customs_entry_data.xml',
        'views/customs_config_views.xml',
        'views/customs_entry_views.xml',
        'views/customs_entry_duty_views.xml',
        'views/product_views.xml',
        'views/stock_picking_views.xml',
        'views/purchase_order_views.xml',
        'views/account_move_views.xml',
        'views/stock_landed_cost_views.xml',
        'views/res_config_settings_views.xml',
        'wizard/customs_entry_import_views.xml',
        'wizard/customs_confirm_wizard_views.xml',
        'wizard/customs_refund_report_views.xml',
        'wizard/customs_margin_analysis_views.xml',
        'views/customs_menus.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
    'images': ['static/description/banner.gif'],
    'price': 99,
    'currency': 'USD',
}
