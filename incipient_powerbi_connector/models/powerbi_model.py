import datetime
import re

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools.safe_eval import safe_eval, datetime as safe_datetime, time as safe_time

# Field types that cannot be represented as a Power BI column.
EXCLUDED_TTYPES = ('binary', 'properties', 'properties_definition', 'json')

# Odoo field type -> column type advertised in the schema (mapped to M types by the connector).
COLUMN_TYPES = {
    'integer': 'integer',
    'many2one': 'integer',
    'many2one_reference': 'integer',
    'float': 'number',
    'monetary': 'number',
    'boolean': 'boolean',
    'date': 'date',
    'datetime': 'datetime',
}


class PowerbiModel(models.Model):
    """A dataset: one Odoo model published to Power BI (menu Power BI > Power BI Models).

    It decides which model, which fields (``field_ids``) and which rows (``domain``) are published.
    Who may read it is decided by the token's user: Odoo access rights, record rules and companies.
    The table key is the name Power BI shows and uses in URLs.
    """
    _name = 'incipient.powerbi.model'
    _description = 'Power BI Exposed Model'
    _order = 'sequence, name'

    name = fields.Char(string='Table Name', required=True, translate=True)
    table_name = fields.Char(
        string='Table Key', required=True, copy=False,
        compute='_compute_table_name', store=True, readonly=False, precompute=True,
        help='Technical key used in the API URL, e.g. /powerbi/v1/tables/sale_order')
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    description = fields.Text()
    model_id = fields.Many2one(
        'ir.model', required=True, ondelete='cascade',
        domain=[('transient', '=', False)])
    model_name = fields.Char(related='model_id.model', string='Model Technical Name')
    field_ids = fields.Many2many(
        'ir.model.fields', 'incipient_powerbi_model_field_rel', 'powerbi_model_id', 'field_id',
        string='Fields',
        domain="[('model_id', '=', model_id), ('ttype', 'not in', %s)]" % (list(EXCLUDED_TTYPES),))
    domain = fields.Char(
        string='Record Filter', default='[]',
        help='Only records matching this domain are sent to Power BI.')

    _table_name_uniq = models.Constraint('UNIQUE (table_name)', 'The table key must be unique.')

    @api.depends('model_id')
    def _compute_table_name(self):
        """Default table key from the model name, e.g. ``sale.order`` -> ``sale_order``."""
        for record in self:
            if record.model_id and not record.table_name:
                record.table_name = record.model_id.model.replace('.', '_')

    @api.onchange('model_id')
    def _onchange_model_id(self):
        """Clear the field list when the model changes, and suggest the model's name as table name."""
        self.field_ids = False
        if self.model_id and not self.name:
            self.name = self.model_id.name

    @api.constrains('table_name')
    def _check_table_name(self):
        """Table keys are used in URLs: lowercase letters, digits and underscores only."""
        for record in self:
            if not re.fullmatch(r'[a-z0-9_]+', record.table_name or ''):
                raise ValidationError(_('The table key may only contain lowercase letters, digits and underscores.'))

    @api.constrains('field_ids', 'model_id')
    def _check_fields(self):
        """Published fields must belong to the dataset's model and be of a type Power BI can hold."""
        for record in self:
            wrong_model = record.field_ids.filtered(lambda f: f.model_id != record.model_id)
            if wrong_model:
                raise ValidationError(_('Fields %(fields)s do not belong to model %(model)s.',
                                        fields=', '.join(wrong_model.mapped('name')), model=record.model_id.model))
            excluded = record.field_ids.filtered(lambda f: f.ttype in EXCLUDED_TTYPES)
            if excluded:
                raise ValidationError(_(
                    'These fields cannot be exported to Power BI: %s', ', '.join(excluded.mapped('name'))))

    @api.constrains('domain', 'model_id')
    def _check_domain(self):
        """Refuse a record filter that Odoo cannot evaluate, so API calls never fail on it later."""
        for record in self:
            record._validate_domain()

    def _validate_domain(self):
        """Raise a ValidationError when the record filter cannot be evaluated on the model."""
        self.ensure_one()
        try:
            domain = self._get_domain()
            # sudo: only validates the domain syntax against the model; no data is returned.
            self.env[self.model_id.model].sudo().search_count(domain, limit=1)  # sudo: syntax check
        except Exception as e:
            raise ValidationError(_('Invalid record filter for %(table)s: %(error)s', table=self.name, error=e))

    @api.model_create_multi
    def create(self, vals_list):
        """Create datasets, then put the deletion trigger on their tables."""
        records = super().create(vals_list)
        self.env['incipient.powerbi.deletion.log']._sync_triggers()
        return records

    def write(self, vals):
        """Re-sync the deletion triggers when the model, table key or active flag changes."""
        res = super().write(vals)
        if {'model_id', 'table_name', 'active'} & set(vals):
            self.env['incipient.powerbi.deletion.log']._sync_triggers()
        return res

    def unlink(self):
        """Delete datasets, then remove the deletion triggers that are no longer needed."""
        res = super().unlink()
        self.env['incipient.powerbi.deletion.log']._sync_triggers()
        return res

    def action_add_all_fields(self):
        """Button Add All Stored Fields: publish every stored field of the model that Power BI can hold."""
        stored = self.env['ir.model.fields'].search([
            ('model_id', 'in', self.model_id.ids),
            ('store', '=', True),
            ('ttype', 'not in', EXCLUDED_TTYPES),
        ])
        for record in self:
            record.field_ids |= stored.filtered(lambda f: f.model_id == record.model_id)

    # ------------------------------------------------------------------
    # Export helpers used by the API controller
    # ------------------------------------------------------------------

    def _get_domain(self, env=None):
        """Evaluate the record filter; ``uid``/``user`` refer to the user of ``env``."""
        self.ensure_one()
        env = env or self.env
        eval_context = {
            'uid': env.uid,
            'user': env.user,
            'datetime': safe_datetime,
            'time': safe_time,
            'context_today': lambda: fields.Date.context_today(env.user),
        }
        domain = list(safe_eval(self.domain or '[]', eval_context))
        if self.model_id.model == 'incipient.powerbi.deletion.log':
            # Only list deletions of the datasets this user may read through the connector.
            # sudo: reads the dataset configuration; access is then checked for the user of env.
            datasets = self.sudo().search([  # sudo: read config
                ('model_id.model', '!=', 'incipient.powerbi.deletion.log')])
            readable = datasets.filtered(lambda d: d._is_allowed_for(env)).model_id.mapped('model')
            domain.append(('model_name', 'in', readable))
        return domain

    def _is_allowed_for(self, env):
        """Whether the user of ``env`` may read this table at all (its model exists and is readable)."""
        self.ensure_one()
        if self.model_id.model not in env:
            return False
        return env[self.model_id.model].has_access('read')

    def _get_export_fields(self, env):
        """Configured fields that exist and that the user of ``env`` may read; ``id`` always first."""
        self.ensure_one()
        Model = env[self.model_id.model]
        names = ['id']
        for field in self.field_ids.sorted('name'):
            model_field = Model._fields.get(field.name)
            if field.name != 'id' and model_field and Model._has_field_access(model_field, 'read'):
                names.append(field.name)
        return names

    def _get_columns(self, env):
        """Column schema, including the helper columns added for relations and selections."""
        self.ensure_one()
        Model = env[self.model_id.model]
        columns = []
        for name in self._get_export_fields(env):
            field = Model._fields[name]
            columns.append({
                'name': name,
                'label': field._description_string(env) if name != 'id' else 'ID',
                'type': COLUMN_TYPES.get(field.type, 'text'),
                'odoo_type': field.type,
            })
            if field.type == 'many2one':
                columns.append({'name': f'{name}_name', 'label': f'{field._description_string(env)} (Name)',
                                'type': 'text', 'odoo_type': 'char'})
            elif field.type == 'selection':
                columns.append({'name': f'{name}_label', 'label': f'{field._description_string(env)} (Label)',
                                'type': 'text', 'odoo_type': 'char'})
        return columns

    def _serialize_rows(self, env, rows, field_names, utc_suffix=''):
        """Flatten ``search_read`` output into JSON-friendly, Power BI friendly rows.

        ``utc_suffix`` is appended to datetimes, e.g. ``'Z'`` for OData ``Edm.DateTimeOffset``.
        """
        self.ensure_one()
        Model = env[self.model_id.model]
        model_fields = {name: Model._fields[name] for name in field_names}
        selection_labels = {
            name: dict(field._description_selection(env))
            for name, field in model_fields.items() if field.type == 'selection'
        }
        result = []
        for row in rows:
            out = {}
            for name, field in model_fields.items():
                value = row.get(name)
                if field.type == 'many2one':
                    out[name] = value[0] if value else None
                    out[f'{name}_name'] = value[1] if value else None
                elif field.type in ('one2many', 'many2many'):
                    out[name] = ','.join(str(v) for v in value) if value else None
                elif field.type == 'selection':
                    out[name] = value or None
                    out[f'{name}_label'] = selection_labels[name].get(value) if value else None
                elif field.type == 'boolean':
                    out[name] = bool(value)
                elif value is False:
                    out[name] = None
                elif isinstance(value, datetime.datetime):
                    out[name] = value.strftime('%Y-%m-%dT%H:%M:%S') + utc_suffix
                elif isinstance(value, datetime.date):
                    out[name] = value.isoformat()
                else:
                    out[name] = value
            result.append(out)
        return result
