# -*- coding: utf-8 -*-
{
    'name': 'Shop Floor Workcenter-Based Access Restriction',
    'version': '19.0.1.0.0',
    'category': 'Manufacturing',
    'summary': 'Assigns work centers to users and uses record rules so non-manager shop-floor operators only see/act on work orders for their assigned workcenters.',
    'description': """
Work Center-based Access Control for Odoo Manufacturing Shop Floor
==================================================================
This module restricts access to work orders based on the work centers assigned to a user.
Manufacturing Managers can access all work orders.
    """,
    'author': 'Incipient Corp',
    'website': 'www.incipientcorp.com',
    'license': 'OPL-1',
    'depends': [
        'mrp_workorder',
    ],
    'data': [
        'security/ir_rule.xml',
        'views/res_users_views.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
    'images': ['static/description/banner.gif'],
    'price': 100,
    'currency': 'USD',
}
