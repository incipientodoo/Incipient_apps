{
    'name': 'CRM Competitor & Win/Loss Tracking',
    'version': '19.0.1.0.0',
    'category': 'Sales/CRM',
    'summary': 'Competitors and competing prices on opportunities, mandatory win and loss reasons, '
               'win rate by competitor, product category, salesperson, team and period, and price gaps on lost deals',
    'description': """
Keep a list of the competitors you bid against and record one or more of them on each opportunity, with the
price they quoted when known. Marking an opportunity won asks for a win reason; marking it lost requires a loss
reason (Odoo's Lost Reasons) and lets the salesperson record the winning competitor and its price. Win/Loss and
Competitor analyses report the win rate (won / (won + lost)) by competitor, product category, salesperson, sales
team and period, the top win and loss reasons, and the average price gap between our price and the winning
competitor's price on lost deals. Our price is the untaxed total of the linked quotation (confirmed order first,
then the latest open quotation, then the latest cancelled one), or the expected revenue when no quotation is
linked. Each competitor shows its history: deals faced, won, lost and lost to it.
""",
    'author': 'Incipient Corp',
    'website': 'www.incipientcorp.com',
    'license': 'OPL-1',
    'depends': ['crm', 'product', 'sale_crm'],
    'data': [
        'security/crm_win_loss_security.xml',
        'security/ir.model.access.csv',
        'data/crm_win_reason_data.xml',
        'views/crm_competitor_views.xml',
        'views/crm_win_reason_views.xml',
        'views/crm_lead_views.xml',
        'wizard/crm_lead_win_views.xml',
        'wizard/crm_lead_lost_views.xml',
        'report/crm_win_loss_report_views.xml',
        'report/crm_competitor_report_views.xml',
        'views/crm_win_loss_menus.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
    'images': ['static/description/banner.gif'],
    'price': 29,
    'currency': 'USD',
}
