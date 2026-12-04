import hashlib
import secrets

from odoo import _, api, fields, models


def hash_token(raw_token):
    """SHA-256 hash of a raw token; only this hash is stored in the database."""
    return hashlib.sha256(raw_token.encode()).hexdigest()


class PowerbiToken(models.Model):
    """An API token (menu Power BI > API Tokens).

    API calls made with it run as ``user_id``, so that user's access rights, record rules and
    companies decide what Power BI receives. The raw token is shown once; only its hash is kept.
    """
    _name = 'incipient.powerbi.token'
    _description = 'Power BI API Token'
    _order = 'create_date desc, id desc'

    name = fields.Char(string='Description', required=True)
    user_id = fields.Many2one(
        'res.users', string='Run As User', required=True, ondelete='cascade',
        default=lambda self: self.env.user, domain=[('share', '=', False)],
        help='API calls made with this token run as this user. Its access rights, '
             'record rules and allowed companies decide what Power BI can read.')
    active = fields.Boolean(default=True)
    expiry_date = fields.Datetime(string='Expires On', help='Leave empty for a token that never expires.')
    token_hash = fields.Char(readonly=True, copy=False, index=True, groups='base.group_system')
    token_prefix = fields.Char(string='Token Starts With', readonly=True, copy=False)
    is_generated = fields.Boolean(compute='_compute_is_generated')
    last_used = fields.Datetime(readonly=True, copy=False)
    log_ids = fields.One2many('incipient.powerbi.api.log', 'token_id', string='API Calls')
    log_count = fields.Integer(compute='_compute_log_count')

    _token_hash_uniq = models.Constraint('UNIQUE (token_hash)', 'Token hashes must be unique.')

    @api.depends('token_prefix')
    def _compute_is_generated(self):
        """True once a token value has been generated (the prefix is stored)."""
        for token in self:
            token.is_generated = bool(token.token_prefix)

    def _compute_log_count(self):
        """Number of API calls made with each token, for the smart button."""
        counts = dict(self.env['incipient.powerbi.api.log']._read_group( 
            [('token_id', 'in', self.ids)], ['token_id'], ['__count']))
        for token in self:
            token.log_count = counts.get(token, 0)

    def action_generate_token(self):
        """Create a new secret, store only its hash, and show it once."""
        self.ensure_one()
        raw_token = secrets.token_urlsafe(32)
        # sudo: token_hash is restricted to system users so nobody can read it back,
        # but Power BI managers must be able to set it on tokens they manage.
        self.sudo().write({  # sudo: hash is system-only
            'token_hash': hash_token(raw_token),
            'token_prefix': raw_token[:8],
        })
        wizard = self.env['incipient.powerbi.token.show'].create({
            'token_id': self.id,
            'token': raw_token,
        })
        return {
            'type': 'ir.actions.act_window',
            'name': _('Your Power BI API Token'),
            'res_model': 'incipient.powerbi.token.show',
            'res_id': wizard.id,
            'view_mode': 'form',
            'target': 'new',
        }

    def action_view_logs(self):
        """Smart button: open the audit log filtered on this token."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('API Calls'),
            'res_model': 'incipient.powerbi.api.log',
            'view_mode': 'list,form',
            'domain': [('token_id', '=', self.id)],
        }

    @api.model
    def _find_valid_token(self, raw_token):
        """Return the active, unexpired token matching ``raw_token``, or an empty recordset."""
        if not raw_token:
            return self.browse()
        token = self.search([('token_hash', '=', hash_token(raw_token))], limit=1)
        if not token or not token.user_id.active:
            return self.browse()
        if token.expiry_date and token.expiry_date < fields.Datetime.now():
            return self.browse()
        return token
