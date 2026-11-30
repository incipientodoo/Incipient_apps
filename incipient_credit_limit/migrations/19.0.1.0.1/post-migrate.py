from odoo import api, SUPERUSER_ID
from odoo.tools.convert import convert_file


def migrate(cr, version):
    """Reload the credit hold email template: the installed copy has a body that never rendered.

    The template is declared in a noupdate block, which a normal upgrade never rewrites.
    """
    env = api.Environment(cr, SUPERUSER_ID, {})
    convert_file(env, 'incipient_credit_limit', 'data/mail_template.xml', {}, mode='init', noupdate=True)
