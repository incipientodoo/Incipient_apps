{
    'name': 'Ship-Complete & Partial-Ship Rules per Customer',
    'version': '19.0.1.0.0',
    'category': 'Inventory/Delivery',
    'summary': 'Per-customer shipping rule (ship complete, line complete, partial above a minimum value, '
               'partial allowed) copied to sales orders and enforced on deliveries, with logged manager overrides',
    'description': """
Set each customer's shipping rule once: Ship complete, Line complete, Partial above a minimum value, or
Partial allowed. New sales orders take the rule (and the minimum value, converted to the order currency)
and the salesperson can change it for one order with a reason. The rule also drives Odoo's standard
Shipping Policy. The customer delivery only becomes Ready when the rule is met, and validating a shipment
that breaks the rule is blocked: only an Inventory Administrator can override it, with a reason. Backorders
follow the same rule, and every override is logged and analysed by customer, user and reason.
""",
    'author': 'Incipient Corp',
    'website': 'www.incipientcorp.com',
    'license': 'OPL-1',
    'depends': ['sale_stock'],
    'data': [
        'security/ship_rule_security.xml',
        'security/ir.model.access.csv',
        'views/res_partner_views.xml',
        'views/sale_order_views.xml',
        'views/stock_picking_views.xml',
        'wizard/ship_rule_override_wizard_views.xml',
        'report/ship_rule_override_views.xml',
        'views/ship_rule_menus.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
    'images': ['static/description/banner.gif'],
    'price': 29,
    'currency': 'USD',
}
