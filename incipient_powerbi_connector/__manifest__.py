{
    'name': 'Power BI Connector',
    'version': '19.0.1.0.0',
    'category': 'Productivity',
    'summary': 'Publish selected Odoo models and fields to Microsoft Power BI, Fabric and Excel through a '
               'token-secured OData v4 feed and REST API, with an audit trail and a deleted-records log',
    'description': """
Choose which Odoo models, fields and records are published to Power BI. Each published model becomes a
table in the Power BI navigator. Power BI connects with its built-in OData connector (Desktop, Power BI
Service dataflows, Fabric Dataflow Gen2 and Excel), so no custom connector or gateway is needed when Odoo
has a public HTTPS address. A JSON REST API and ready-made Power Query files are included for other tools.

API tokens are shown once and stored only as a SHA-256 hash. Every call runs as the token's user, so that
user's access rights, record rules and allowed companies decide what Power BI receives. Tokens can be
revoked, regenerated or given an expiry date. Every call is written to an audit trail (endpoint, user,
token, status, rows, duration, IP and error), failed calls included.

For incremental loads, rows can be filtered on their last change date, and a database trigger records
every record deleted from a published table, including deletions made by database cascades, so Power BI
and Fabric can remove them too.
""",
    'author': 'Incipient Corp',
    'website': 'www.incipientcorp.com',
    'license': 'OPL-1',
    'depends': ['base', 'base_setup', 'web'],
    'data': [
        'security/powerbi_security.xml',
        'security/ir.model.access.csv',
        'data/ir_cron.xml',
        'wizard/powerbi_token_show_views.xml',
        'views/powerbi_token_views.xml',
        'views/powerbi_model_views.xml',
        'views/powerbi_api_log_views.xml',
        'views/powerbi_deletion_log_views.xml',
        'views/res_config_settings_views.xml',
        'views/menus.xml',
        'data/powerbi_deletion_dataset.xml',
    ],
    'uninstall_hook': 'uninstall_hook',
    'installable': True,
    'application': True,
    'auto_install': False,
    'price': 100,
    'currency': 'USD',
    'images': ['static/description/banner.gif'],
}
