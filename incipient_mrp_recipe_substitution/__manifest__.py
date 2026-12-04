{
    'name': 'Recipe Substitution Manager',
    'version': '19.0.1.0.0',
    'category': 'Supply Chain/Manufacturing',
    'summary': 'Approved alternate components on BoM lines with priority, conversion ratio, allergen block, '
               'cost impact, approval and a full substitution record on manufacturing orders',
    'description': """
Keep production running during shortages while allowing only approved substitutes, at the correct quantity,
with visible cost impact and protection against new allergens.

Each bill of materials component line holds a list of approved alternates, each with a priority, a conversion
ratio (for example 1 kg imported flour = 1.05 kg in-house flour) and quality rules: an approval flag, a maximum
substitution percentage and quality notes for the operator. Products carry their allergens.

When a manufacturing order is confirmed and a component is short, the order suggests the highest-priority
approved alternate that has enough stock. The operator substitutes from the approved list only, fully or
partially; the substitute quantity is converted with the ratio and the cost difference is shown before
confirming. A substitute that would introduce an allergen absent from the finished product (its own
allergens plus those of the original components) is blocked with an explanation. Alternates flagged for
approval wait for a Manufacturing Administrator. Every substitution (original, substitute, ratio, quantities,
costs, user and date) is recorded on the manufacturing order and linked to the stock moves for lot
traceability.
""",
    'author': 'Incipient Corp',
    'website': 'www.incipientcorp.com',
    'license': 'OPL-1',
    'depends': ['mrp'],
    'data': [
        'security/mrp_substitution_security.xml',
        'security/ir.model.access.csv',
        'data/mrp_substitution_data.xml',
        'data/mrp_allergen_data.xml',
        'views/mrp_allergen_views.xml',
        'views/product_template_views.xml',
        'views/mrp_bom_line_alternate_views.xml',
        'views/mrp_bom_views.xml',
        'views/mrp_substitution_views.xml',
        'views/mrp_production_views.xml',
        'wizard/mrp_substitution_wizard_views.xml',
        'wizard/mrp_substitution_reject_wizard_views.xml',
        'report/mrp_substitution_report.xml',
        'views/mrp_substitution_menus.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
    'images': ['static/description/banner.gif'],
    'price': 89,
    'currency': 'USD',
}
