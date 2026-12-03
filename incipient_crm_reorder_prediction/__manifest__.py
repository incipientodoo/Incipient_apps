{
    'name': 'CRM Reorder-Cycle Prediction',
    'version': '19.0.1.0.0',
    'category': 'Sales/CRM',
    'summary': "Learn each customer's buying rhythm per product, predict the next order date and usual quantity, "
               'and prompt the salesperson with an activity, opportunity or draft quotation before the reorder is due',
    'description': """
For every customer and product bought regularly, a daily job reads the confirmed sales of the last 12 months and
calculates the average interval between orders, the usual quantity and the next expected order date (last order
date plus the average interval). Pairs with fewer than the minimum number of orders are not predicted. A set
number of days before the expected date the customer's salesperson (or the sales team leader, or a default user)
receives the configured follow-up: an activity, an opportunity or a draft quotation, pre-filled with the product
and the usual quantity. When the customer orders, the prediction moves forward automatically and no follow-up is
created for the cycle that was already covered. Customers past their expected date by more than the tolerance
appear on the Overdue Reorders list. Irregular buyers are flagged with a confidence level, and customers, products
or product categories can be excluded from prediction.
""",
    'author': 'Incipient Corp',
    'website': 'www.incipientcorp.com',
    'license': 'OPL-1',
    'depends': ['sale_management', 'sale_crm'],
    'data': [
        'security/sale_reorder_security.xml',
        'security/ir.model.access.csv',
        'data/mail_activity_type_data.xml',
        'data/sale_reorder_dismiss_reason_data.xml',
        'data/ir_cron_data.xml',
        'views/sale_reorder_prediction_views.xml',
        'views/sale_reorder_dismiss_reason_views.xml',
        'views/res_config_settings_views.xml',
        'views/res_partner_views.xml',
        'views/product_views.xml',
        'views/crm_lead_views.xml',
        'views/sale_order_views.xml',
        'wizard/sale_reorder_dismiss_views.xml',
        'views/sale_reorder_menus.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
    'images': ['static/description/banner.gif'],
    'price': 49,
    'currency': 'USD',
}
