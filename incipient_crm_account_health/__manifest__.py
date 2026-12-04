{
    'name': 'CRM Account Health & Churn Risk',
    'version': '19.0.1.0.0',
    'category': 'Sales/CRM',
    'summary': 'Score every customer from 0 to 100 on order rhythm, spend trend, overdue invoices and support '
               'tickets, track the trend and alert the account manager when an account starts to decline',
    'description': """
Give every customer a single, explainable health score. A weekly job (or the Recalculate button) scores each
commercial partner with confirmed sales in the last 12 months from weighted factors: days since the last order
compared with the customer's own order rhythm, spend in the last 90 days compared with the previous 90 days (or the
same period last year for seasonal customers), overdue invoices (amount and days overdue) and, when Helpdesk is
installed, open tickets and complaints. Customers with fewer than three orders are marked "Not enough history".
Scores fall into configurable bands (Healthy, Watch, At risk) and are stored with their factor breakdown and a full
history. When a customer drops a band or falls by more than the alert threshold, the account manager receives an
activity listing the main reasons. The Account Health dashboard lists customers by score, trend and revenue at risk.
""",
    'author': 'Incipient Corp',
    'website': 'www.incipientcorp.com',
    'license': 'OPL-1',
    'depends': ['crm', 'sale_management', 'account'],
    'data': [
        'security/crm_account_health_security.xml',
        'security/ir.model.access.csv',
        'data/mail_activity_type_data.xml',
        'data/ir_cron_data.xml',
        'views/crm_account_health_views.xml',
        'views/crm_account_health_history_views.xml',
        'views/res_partner_views.xml',
        'views/res_config_settings_views.xml',
        'views/crm_account_health_menus.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
    'images': ['static/description/banner.gif'],
    'price': 49,
    'currency': 'USD',
}
