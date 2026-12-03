{
    'name': 'Sales Margin Floor Approval',
    'version': '19.0.1.0.0',
    'category': 'Sales/Sales',
    'summary': 'Minimum margins per product category, customer or pricelist, with sales manager approval '
               'before a quotation below the floor can be confirmed',
    'description': """
Sales managers set a minimum margin per product category and optional overrides per customer or pricelist.
Every quotation line shows Odoo's own Margin (%) next to the floor that applies to it. Lines below their floor or without a product cost are
highlighted and the quotation shows "Margin approval required": it cannot be confirmed until a sales
manager approves the exception with a reason and a comment. Salespeople request approval from the
quotation and sales managers are notified with an activity. If prices, quantities or product costs change
after approval and a margin falls further, the approval is cleared and the quotation is blocked again.
An exception report analyses approved and rejected exceptions by salesperson, customer, product category
and reason.
""",
    'author': 'Incipient Corp',
    'website': 'www.incipientcorp.com',
    'license': 'OPL-1',
    'depends': ['sale_margin'],
    'data': [
        'security/sale_margin_floor_security.xml',
        'security/ir.model.access.csv',
        'data/sale_margin_floor_data.xml',
        'views/product_category_views.xml',
        'views/sale_margin_floor_rule_views.xml',
        'views/sale_margin_approval_views.xml',
        'views/sale_order_views.xml',
        'views/res_config_settings_views.xml',
        'wizard/sale_margin_request_wizard_views.xml',
        'wizard/sale_margin_review_wizard_views.xml',
        'report/sale_margin_exception_report_views.xml',
        'views/sale_margin_floor_menus.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
    'images': ['static/description/banner.gif'],
    'price': 49,
    'currency': 'USD',
}
