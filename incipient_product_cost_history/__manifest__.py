{
    'name': 'Product Cost History',
    'version': '19.0.1.0.0',
    'category': 'Supply Chain/Inventory',
    'summary': 'Record every product cost change with old and new value, cause, source document, user, '
               'date and reason, and show it as a timeline, a chart, a cost-at-date lookup and a report',
    'description': """
Know what a product cost at any date, and why it changed.

Every time the cost of a product variant changes, the app adds a cost history line with the old cost, the new
cost, the change amount and percentage, the cause, the source document, the user and the date. Causes are
detected automatically: receipts that move the average cost (vendor receipts, manufacturing output, inventory
adjustments and returns, vendor bill and purchase price corrections), validated landed costs, manual cost
updates, valuation adjustments (revaluations), costs computed from the bill of materials, imports and other
changes such as a new costing method.

The product form gets a Cost History tab with a cost-over-time chart and the timeline. The Cost History report
lists changes across products by period, product, category, cause, user and company, in list, pivot and graph
views, with drill-down to the receipt, landed cost, valuation adjustment, bill of materials or other source
document. A Cost at Date lookup answers "what did this product cost on 15 February?".

Administrators can require a reason for manual cost changes, and changes above a configurable percentage are
flagged for review. Only members of the Product Cost Manager group can change a cost by hand. History lines
are read-only, kept per company and per variant, in company currency and the product's unit of measure.
""",
    'author': 'Incipient Corp',
    'website': 'www.incipientcorp.com',
    'license': 'OPL-1',
    'depends': ['stock_landed_costs', 'mrp_account'],
    'data': [
        'security/cost_history_security.xml',
        'security/ir.model.access.csv',
        'views/product_cost_history_views.xml',
        'views/product_views.xml',
        'views/res_config_settings_views.xml',
        'wizard/product_cost_at_date_views.xml',
        'views/cost_history_menus.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'incipient_product_cost_history/static/src/components/**/*',
        ],
    },
    'installable': True,
    'application': False,
    'auto_install': False,
    'images': ['static/description/banner.gif'],
    'price': 49,
    'currency': 'USD',
}
