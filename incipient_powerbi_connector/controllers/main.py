import base64
import binascii
import logging
import re
import time

from odoo import SUPERUSER_ID, api, fields, http
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.http import Response, request

_logger = logging.getLogger(__name__)

DEFAULT_PAGE_SIZE = 1000
MAX_PAGE_SIZE_PARAM = 'incipient_powerbi_connector.max_page_size'


def column_sources(columns, export_fields):
    """Map each published column to the Odoo field it is read from.

    Helper columns ``<many2one>_name`` and ``<selection>_label`` come from their base field.
    """
    sources = {}
    for name in columns:
        if name in export_fields:
            sources[name] = name
        elif name.endswith('_name'):
            sources[name] = name[:-len('_name')]
        elif name.endswith('_label'):
            sources[name] = name[:-len('_label')]
    return sources


class ApiError(Exception):
    """An error returned to the caller with an HTTP status (400, 401, 403, 404, 501) and a readable message."""
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


class PowerBIController(http.Controller):
    """JSON REST API for Power Query, scripts or any program: ``/powerbi/v1/...``.

    Every call goes through ``_handle_call``: token check, run as the token's user, audit log.
    The OData controller (``odata.py``) reuses these helpers.
    """

    @http.route('/powerbi/v1/tables', type='http', auth='public', methods=['GET'], csrf=False, save_session=False)
    def list_tables(self, company_ids=None, **kwargs):
        """GET /powerbi/v1/tables: the datasets this token can read, with their columns and types."""
        return self._handle_call(None, company_ids, self._list_tables)

    @http.route('/powerbi/v1/tables/<string:table_name>', type='http', auth='public', methods=['GET'],
                csrf=False, save_session=False)
    def table_data(self, table_name, limit=None, offset=None, since=None, company_ids=None, **kwargs):
        """GET /powerbi/v1/tables/<table_key>: one page of rows of a dataset.

        Query parameters: ``limit`` and ``offset`` (paging), ``since`` (only rows changed since this
        UTC date-time, on ``write_date``), ``company_ids`` (only some of the user's companies),
        ``fields`` (comma-separated columns to return, for example ``id,name,amount_total``).
        """
        columns = kwargs.get('fields')
        return self._handle_call(
            table_name, company_ids,
            lambda env: self._read_table(env, table_name, limit, offset, since, columns))

    # ------------------------------------------------------------------
    # Endpoints
    # ------------------------------------------------------------------

    def _list_tables(self, env):
        """Build the body of /powerbi/v1/tables; returns ``(body, number of tables)``."""
        tables = []
        for table in self._get_tables(env):
            tables.append({
                'table_name': table.table_name,
                'name': table.name,
                'model': table.model_id.model,
                'description': table.description or '',
                'columns': table._get_columns(env),
            })
        return {'tables': tables}, len(tables)

    def _read_table(self, env, table_name, limit, offset, since, columns=None):
        """Read one page of a dataset for the JSON API; returns ``(body, number of rows)``.

        Applies the dataset's record filter and ``since``, reads the published fields in id order,
        and returns ``total`` and ``next_offset`` (``None`` on the last page) so callers can page.
        ``columns`` (the ``fields`` parameter) limits the returned columns, like OData ``$select``.
        """
        table = self._get_tables(env, table_name)
        if not table:
            raise ApiError(404, f"Table '{table_name}' does not exist or is not available to this token.")

        limit = self._parse_int(limit, 'limit', DEFAULT_PAGE_SIZE)
        offset = self._parse_int(offset, 'offset', 0)
        # sudo: reads a non-sensitive, system-only paging setting.
        max_size = int(env['ir.config_parameter'].sudo().get_param(MAX_PAGE_SIZE_PARAM, 10000))  # sudo: system param
        limit = max(1, min(limit, max_size))

        Model = env[table.model_id.model]
        domain = list(table._get_domain(env))
        if since:
            try:
                since_dt = fields.Datetime.to_datetime(since.replace('T', ' ').rstrip('Z')[:19])
            except ValueError:
                raise ApiError(400, "Parameter 'since' must be an ISO datetime in UTC, e.g. 2026-01-31T00:00:00.")
            domain.append(('write_date', '>=', since_dt))

        field_names = table._get_export_fields(env)
        published = [c['name'] for c in table._get_columns(env)]
        selected = self._pick_columns(columns, published, 'fields')
        if columns:
            sources = column_sources(published, field_names)
            field_names = [f for f in field_names if f in {sources[c] for c in selected}]

        total = Model.search_count(domain)
        rows = Model.search_read(domain, field_names, offset=offset, limit=limit, order='id')
        next_offset = offset + len(rows) if offset + len(rows) < total else None
        data = table._serialize_rows(env, rows, field_names)
        if columns:
            data = [{name: row[name] for name in selected} for row in data]
        return {
            'table_name': table.table_name,
            'total': total,
            'offset': offset,
            'limit': limit,
            'count': len(rows),
            'next_offset': next_offset,
            'fields': selected,
            'data': data,
        }, len(rows)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _get_tables(self, env, table_name=None):
        """Published datasets the user of ``env`` may read, optionally only the one with ``table_name``.

        Checks happen per dataset in ``_is_allowed_for``: active, and model read access of the token's user.
        """
        domain = [('table_name', '=', table_name)] if table_name else []
        # sudo: the table configuration is admin-only; access is then checked per user below.
        tables = request.env['incipient.powerbi.model'].sudo().search(domain)  # sudo: admin config
        return tables.filtered(lambda t: t._is_allowed_for(env))

    @staticmethod
    def _pick_columns(value, published, param):
        """Columns asked for in ``value`` (comma-separated), or all published columns when empty or ``*``.

        Only published columns are accepted, so a caller can never read an unpublished field (400).
        """
        if not value or value.strip() == '*':
            return list(published)
        names = [name.strip() for name in value.split(',') if name.strip()]
        unknown = [name for name in names if name not in published]
        if unknown:
            raise ApiError(400, f"Unknown column(s) in {param}: {', '.join(unknown)}.")
        return names

    @staticmethod
    def _parse_int(value, name, default):
        """Read a non-negative integer query parameter (``limit``, ``$top``...); 400 if it is not one."""
        if value in (None, ''):
            return default
        try:
            parsed = int(value)
        except ValueError:
            raise ApiError(400, f"Parameter '{name}' must be an integer.")
        if parsed < 0:
            raise ApiError(400, f"Parameter '{name}' must not be negative.")
        return parsed

    @staticmethod
    def _request_token():
        """API token from ``Authorization: Bearer <token>`` or HTTP Basic (password = token).

        Basic is what the built-in OData connector of Power BI and Excel offers, so the
        user name is ignored and the token goes in the password box.
        """
        header = (request.httprequest.headers.get('Authorization') or '').strip()
        match = re.match(r'^(bearer|basic)\s+(\S+)$', header, re.IGNORECASE)
        if not match:
            return None
        if match.group(1).lower() == 'bearer':
            return match.group(2)
        try:
            username, _sep, password = base64.b64decode(match.group(2)).decode().partition(':')
        except (binascii.Error, UnicodeDecodeError):
            return None
        return password or username

    def _user_env(self, token, company_ids):
        """Environment of the token's user, limited to its companies (or the requested subset)."""
        user = token.user_id
        allowed = user.company_ids.ids
        if company_ids:
            try:
                requested = [int(c) for c in company_ids.split(',') if c.strip()]
            except ValueError:
                raise ApiError(400, "Parameter 'company_ids' must be a comma separated list of ids.")
            if set(requested) - set(allowed):
                raise ApiError(403, 'The token user cannot access some of the requested companies.')
            allowed = requested
        # Keep the user's default company first, as the web client does.
        if user.company_id.id in allowed:
            allowed = [user.company_id.id] + [c for c in allowed if c != user.company_id.id]
        context = dict(request.env.context, allowed_company_ids=allowed, lang=user.lang, tz=user.tz)
        return api.Environment(request.env.cr, user.id, context)

    def _handle_call(self, table_name, company_ids, func, odata=False):
        """Authenticate, run ``func(env)`` and log the call.

        ``func`` returns ``(body, record_count)``; ``body`` is a dict sent as JSON, or a
        ready ``Response``. With ``odata`` errors and headers follow the OData v4 format.
        """
        start = time.monotonic()
        token = None
        status, record_count, error, body = 200, 0, None, None
        try:
            # sudo: the caller is anonymous until the token is checked; the lookup is by hash only.
            token = request.env['incipient.powerbi.token'].sudo()._find_valid_token(  # sudo: anonymous
                self._request_token())
            if not token:
                raise ApiError(401, 'Missing, invalid, inactive or expired API token.')
            env = self._user_env(token, company_ids)
            with request.env.cr.savepoint():
                body, record_count = func(env)
        except ApiError as e:
            status, error = e.status, e.message
        except AccessError as e:
            status, error = 403, str(e)
        except (UserError, ValidationError, ValueError, SyntaxError) as e:
            status, error = 400, str(e)
        except Exception as e:
            _logger.exception('Power BI API call failed')
            status, error = 500, f'Internal error: {e}'

        self._log_call(token, table_name, status, record_count, error, start)
        headers = [('Cache-Control', 'no-store')]
        if odata:
            headers += [('OData-Version', '4.0'),
                        ('Content-Type', 'application/json; odata.metadata=minimal; charset=utf-8')]
        if error:
            body = ({'error': {'code': str(status), 'message': error}} if odata
                    else {'error': {'status': status, 'message': error}})
        elif isinstance(body, Response):
            # $metadata (XML) and $count (text) keep their own Content-Type.
            body.headers['Cache-Control'] = 'no-store'
            if odata:
                body.headers['OData-Version'] = '4.0'
            return body
        if status == 401:
            headers.append(('WWW-Authenticate', 'Basic realm="Odoo Power BI"' if odata else 'Bearer'))
        return request.make_json_response(body, headers=headers, status=status)

    def _log_call(self, token, table_name, status, record_count, error, start):
        """Write the audit log in its own transaction so it survives a rollback of the request."""
        vals = {
            'endpoint': request.httprequest.full_path.rstrip('?'),
            'table_name': table_name,
            'token_id': token.id if token else False,
            'user_id': token.user_id.id if token else False,
            'status': 'success' if status < 400 else 'failure',
            'http_status': status,
            'record_count': record_count,
            'duration_ms': int((time.monotonic() - start) * 1000),
            'ip_address': request.httprequest.remote_addr,
            'error_message': error,
        }
        try:
            with request.env.registry.cursor() as cr:
                # Superuser: the audit log and last_used are written by the system, not by the caller.
                env = api.Environment(cr, SUPERUSER_ID, {})
                env['incipient.powerbi.api.log'].create(vals)
                if token:
                    env['incipient.powerbi.token'].browse(token.id).last_used = fields.Datetime.now()
        except Exception:
            _logger.exception('Could not write the Power BI API log')
