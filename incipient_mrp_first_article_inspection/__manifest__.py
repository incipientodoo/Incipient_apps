{
    'name': 'First-Article Inspection (FAI)',
    'version': '19.0.1.0.0',
    'category': 'Supply Chain/Quality',
    'summary': 'First-article inspection built on Odoo Enterprise Quality: the first manufacturing order of '
               'every new part and drawing revision creates the FAI with its quality checks, failures raise '
               'quality alerts, and FAI status shows on the manufacturing order and the product',
    'description': """
Requires Odoo Enterprise (Quality). Flag the products that need a first-article inspection (FAI), keep their
current drawing revision on the product and define their FAI characteristics as Quality control points
(measurements with nominal and limits, or pass/fail checks). When a manufacturing order is confirmed for such
a product, the module checks whether the part has already been inspected at that revision. If not, it creates
an FAI linked to the manufacturing order, the product and the revision, with one Quality check per
characteristic, and schedules an activity for the inspector. Later manufacturing orders at the same revision
reuse the existing FAI; changing the drawing revision triggers a new FAI on the next manufacturing order. The
inspector records the measured values (judged against the limits copied on the inspection), attaches
evidence files and passes or fails the inspection; a failure records the reason, raises a Quality Alert for
the follow-up and is re-inspected. A product flagged for FAI without a revision is reported on the
manufacturing order. FAI status is shown on the manufacturing order and the product, inspections are found
in the Quality app, and the FAI report can be printed as audit evidence.
""",
    'author': 'Incipient Corp',
    'website': 'www.incipientcorp.com',
    'license': 'OPL-1',
    'depends': ['quality_mrp'],
    'data': [
        'security/mrp_fai_security.xml',
        'security/ir.model.access.csv',
        'data/mrp_fai_data.xml',
        'views/mrp_fai_views.xml',
        'views/product_template_views.xml',
        'views/mrp_production_views.xml',
        'views/quality_views.xml',
        'views/res_config_settings_views.xml',
        'wizard/mrp_fai_fail_wizard_views.xml',
        'report/mrp_fai_report.xml',
        'views/mrp_fai_menus.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
    'post_init_hook': 'post_init_hook',
    'uninstall_hook': 'uninstall_hook',
    'images': ['static/description/banner.gif'],
    'price': 59,
    'currency': 'USD',
}
