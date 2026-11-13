# -*- coding: utf-8 -*-
{
    'name': 'Multi-Image Portal Upload for Vendors',
    'version': '19.0.1.0.0',
    'category': 'Tools',
    'summary': 'A generic reusable multi-image-upload widget pattern for portal-facing lines.',
    'description': """
Multi-Image Portal Upload for Vendors
=====================================
A portal controller and JS modal letting vendors upload and view multiple images per purchase order line via a generic gallery model.
    """,
    'author': 'Incipient Corp',
    'website': 'www.incipientcorp.com',
    'license': 'OPL-1',
    'depends': [
        'portal',
        'purchase',
        'sale_management',
        'project',
        'hr_timesheet',
        'industry_fsm_sale',
        'contacts'
    ],
    'data': [
        'security/ir.model.access.csv',
        'data/ir_config_parameter.xml',
        'views/portal_multi_image_views.xml',
        'views/sale_order_views.xml',
        'views/purchase_order_views.xml',
        'views/purchase_portal_templates.xml',
        'views/sale_portal_templates.xml',
        'views/project_task_portal_templates.xml',
        'views/hr_timesheet_portal_templates.xml',
        'views/industry_fsm_sale_portal_templates.xml',
    ],
    'assets': {
        'web.assets_frontend': [
            'incipient_multi_image_portal/static/src/js/multi_image_upload.js',
            'incipient_multi_image_portal/static/src/xml/multi_image_upload.xml',
        ],
    },
    'installable': True,
    'application': False,
    'auto_install': False,
    'images': ['static/description/banner.gif'],
    'price':50,
    'currency': 'USD',
}
