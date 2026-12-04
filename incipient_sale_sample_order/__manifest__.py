{
    'name': 'Sales Sample & Trial Orders',
    'version': '19.0.1.0.0',
    'category': 'Sales/Sales',
    'summary': 'Free sample and trial orders linked to opportunities: sample cost, manager approval above a '
               'cost limit, follow-up after delivery, automatic conversion detection and conversion reports',
    'description': """
Mark a quotation as a Sample Order: it is free for the customer (price 0, nothing to invoice), linked to an
opportunity (or given a reason why not) and its sample cost is calculated from product cost x quantity plus
shipping, in company currency. Samples whose cost exceeds the company limit wait for a sales manager to
approve them with a comment. When the sample is delivered the cost can be posted to a dedicated sample /
marketing expense account, and after a set number of days a follow-up activity is created for the
salesperson. If the customer confirms a paid order for the sampled product (or the same product category)
within the conversion window, the sample line is marked converted and linked to that order; otherwise the
sample shows "Outcome Needed" until the salesperson records the outcome and reason. A Sample Analysis report
shows sample count, sample cost, conversion rate and revenue from converted samples by product, customer,
salesperson and period, and sample history is shown on the customer and the opportunity.
""",
    'author': 'Incipient Corp',
    'website': 'www.incipientcorp.com',
    'license': 'OPL-1',
    'depends': ['sale_crm', 'sale_stock'],
    'data': [
        'security/sale_sample_security.xml',
        'security/ir.model.access.csv',
        'data/sale_sample_data.xml',
        'views/sale_sample_outcome_reason_views.xml',
        'views/sale_order_views.xml',
        'views/crm_lead_views.xml',
        'views/res_partner_views.xml',
        'views/res_config_settings_views.xml',
        'wizard/sale_sample_approval_wizard_views.xml',
        'wizard/sale_sample_outcome_wizard_views.xml',
        'report/sale_sample_report_views.xml',
        'views/sale_sample_menus.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
    'images': ['static/description/banner.gif'],
    'price': 29,
    'currency': 'USD',
}
