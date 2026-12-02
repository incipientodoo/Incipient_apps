{
    'name': 'Rule-Based BoM Builder: Template Import, Coverage Check & Safe Re-load',
    'version': '19.0.1.1.0',
    'category': 'Manufacturing/Manufacturing',
    'summary': 'Generate BoMs from product-option rules, check every option combination '
               'for a complete BoM before loading, and re-load changed data safely',
    'description': """
Rule-Based BoM Builder
======================
Define once which component each product option (attribute value) brings into the BoM,
then generate Manufacture, Kit and Subcontracting BoMs from those rules.

* Coverage check: lists every option combination that would not get a complete BoM
* Stable references: re-generating updates existing BoM lines instead of duplicating them
* Load batches with a log, and one-step undo (archive) of a batch
* Generic: no client-specific code or data
    """,
    'author': 'Incipient Corp',
    'website': 'www.incipientcorp.com',
    'license': 'OPL-1',
    'depends': ['mrp', 'purchase_stock'],
    'data': [
        'security/bom_builder_security.xml',
        'security/ir.model.access.csv',
        'views/bom_builder_slot_views.xml',
        'views/bom_builder_rule_views.xml',
        'views/bom_builder_batch_views.xml',
        'wizard/bom_builder_check_views.xml',
        'wizard/bom_builder_import_views.xml',
        'views/bom_builder_menus.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
    'images': ['static/description/banner.gif'],
    'price': 99,
    'currency': 'USD',
}
