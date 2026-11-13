# -*- coding: utf-8 -*-
{
    'name': 'Multi-Image Quality Check Evidence Capture',
    'version': '19.0.1.0.0',
    'category': 'Manufacturing/Quality',
    'summary': 'Adds a multiple image quality test type to collect several attachment images before the check can pass.',
    'description': """
Multi-Image Quality Check Evidence Capture
==========================================
Adds a 'multiple image' quality test type.
The QC wizard then requires/collects several attachment images before the check can pass.
Applies to any manufacturer or purchaser doing photo-based inspection.
    """,
    'author': 'Incipient Corp',
    'website': 'www.incipientcorp.com',
    'license': 'OPL-1',
    'depends': [
        'quality_control','purchase'
    ],
    'data': [
        'data/quality_data.xml',
        'security/ir.model.access.csv',
        'views/quality_views.xml',
        'wizard/quality_check_wizard_views.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
    'images': ['static/description/banner.gif'],
    'price': 60,
    'currency': 'USD',
}
