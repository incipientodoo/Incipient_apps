"""Read-only OData v4 feed of the exposed tables.

Power BI (Desktop and the online Get data / Dataflows), Excel and most BI tools have a
built-in OData connector: the user enters ``https://<odoo>/odata`` and the API token as the
Basic password, and the navigator lists every exposed table. No custom connector needed.
"""
import datetime
import operator
import re
from urllib.parse import urlencode

from lxml import etree

from odoo.fields import Domain
from odoo.http import request, route

from .main import ApiError, PowerBIController, column_sources

NAMESPACE = 'Odoo'
EDMX_NS = 'http://docs.oasis-open.org/odata/ns/edmx'
EDM_NS = 'http://docs.oasis-open.org/odata/ns/edm'
EDM_TYPES = {
    'integer': 'Edm.Int64',
    'number': 'Edm.Double',
    'boolean': 'Edm.Boolean',
    'date': 'Edm.Date',
    'datetime': 'Edm.DateTimeOffset',
    'text': 'Edm.String',
}
DEFAULT_ODATA_PAGE_SIZE = 5000
SUPPORTED_OPTIONS = {'$select', '$filter', '$orderby', '$top', '$skip', '$count', '$format'}

COMPARISONS = {'eq': '=', 'ne': '!=', 'gt': '>', 'ge': '>=', 'lt': '<', 'le': '<='}
PY_COMPARISONS = {'eq': operator.eq, 'ne': operator.ne, 'gt': operator.gt,
                  'ge': operator.ge, 'lt': operator.lt, 'le': operator.le}
TEXT_FUNCTIONS = ('contains', 'startswith', 'endswith')

TOKEN_RE = re.compile(r"""\s*(?:
      (?P<string>'(?:[^']|'')*')
    | (?P<datetime>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2}))
    | (?P<date>\d{4}-\d{2}-\d{2})
    | (?P<number>-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)[mMdDfFlL]?
    | (?P<punct>[(),])
    | (?P<word>[A-Za-z_][A-Za-z0-9_]*)
    )""", re.VERBOSE)


class ODataFilter:
    """Translate a ``$filter`` expression into an Odoo domain.

    Supports ``eq ne gt ge lt le``, ``and or not``, parentheses, ``null``/``true``/``false``,
    string, number, date and datetime literals, and ``contains``/``startswith``/``endswith``.
    Anything else is rejected rather than silently ignored, so results are never wrong.
    """

    def __init__(self, text, columns, sources, model):
        """Split the ``$filter`` text into tokens; ``columns`` and ``sources`` are the dataset's published columns."""
        self.text = text
        self.columns = columns
        self.sources = sources
        self.model = model
        self.tokens = self._tokenize(text)
        self.pos = 0

    def parse(self):
        """Return the Odoo domain for the whole ``$filter``; 400 if text is left over."""
        domain = self._or()
        if self.pos < len(self.tokens):
            raise ApiError(400, f"Unexpected '{self.tokens[self.pos][1]}' in $filter.")
        return domain

    # -- tokens --------------------------------------------------------

    @staticmethod
    def _tokenize(text):
        """Cut the ``$filter`` text into ``(kind, text)`` tokens: strings, dates, numbers, brackets, words."""
        tokens, pos = [], 0
        while pos < len(text):
            if text[pos:].strip() == '':
                break
            match = TOKEN_RE.match(text, pos)
            if not match:
                raise ApiError(400, f"Cannot parse $filter near '{text[pos:pos + 20]}'.")
            kind = match.lastgroup
            tokens.append((kind, match.group(kind)))
            pos = match.end()
        return tokens

    def _peek(self, kind=None, value=None):
        """Return the next token without consuming it, or ``None`` if it is not of the given kind/value."""
        if self.pos >= len(self.tokens):
            return None
        token = self.tokens[self.pos]
        if kind and token[0] != kind:
            return None
        if value and token[1].lower() != value:
            return None
        return token

    def _next(self, kind=None, value=None):
        """Consume and return the next token; 400 if it is missing or not what was expected."""
        token = self._peek(kind, value)
        if not token:
            expected = value or kind or 'more input'
            raise ApiError(400, f"Expected {expected} in $filter.")
        self.pos += 1
        return token

    # -- grammar -------------------------------------------------------

    def _or(self):
        """``a or b or ...``: lowest precedence."""
        domains = [self._and()]
        while self._peek('word', 'or'):
            self._next()
            domains.append(self._and())
        return Domain.OR(domains)

    def _and(self):
        """``a and b and ...``: binds tighter than ``or``."""
        domains = [self._not()]
        while self._peek('word', 'and'):
            self._next()
            domains.append(self._not())
        return Domain.AND(domains)

    def _not(self):
        """``not a``: binds tighter than ``and``."""
        if self._peek('word', 'not'):
            self._next()
            return ~self._not()
        return self._primary()

    def _primary(self):
        """A bracketed expression, a function call such as ``contains(...)``, or ``column op value``."""
        if self._peek('punct', '('):
            self._next()
            domain = self._or()
            self._next('punct', ')')
            return domain
        name = self._next('word')[1]
        if self._peek('punct', '('):
            return self._function(name.lower())
        op = self._next('word')[1].lower()
        if op not in COMPARISONS:
            raise ApiError(501, f"Operator '{op}' is not supported in $filter.")
        return self._comparison(name, op, self._literal())

    def _function(self, function):
        """``contains``, ``startswith`` or ``endswith`` (column, 'text'); other functions return 501."""
        if function not in TEXT_FUNCTIONS:
            raise ApiError(501, f"Function '{function}' is not supported in $filter.")
        self._next('punct', '(')
        column = self._next('word')[1]
        self._next('punct', ',')
        value = self._literal()
        self._next('punct', ')')
        if not isinstance(value, str):
            raise ApiError(400, f"{function}() needs a text value.")
        return self._text_match(column, function, value)

    def _literal(self):
        """Read one value: 'text', number, date, UTC date-time, true, false or null."""
        kind, raw = self._next()
        if kind == 'string':
            return raw[1:-1].replace("''", "'")
        if kind == 'datetime':
            value = datetime.datetime.fromisoformat(raw.replace('Z', '+00:00'))
            return value.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        if kind == 'date':
            return datetime.date.fromisoformat(raw)
        if kind == 'number':
            return float(raw) if re.search(r'[.eE]', raw) else int(raw)
        if kind == 'word' and raw.lower() in ('true', 'false', 'null'):
            return {'true': True, 'false': False, 'null': None}[raw.lower()]
        raise ApiError(400, f"Expected a value in $filter, got '{raw}'.")

    # -- domain building -----------------------------------------------

    def _column(self, name):
        """Return ``(column info, Odoo field name, field)`` for a published column; 400 if it is not published."""
        if name not in self.columns or name not in self.sources:
            raise ApiError(400, f"Unknown column '{name}' in $filter.")
        source = self.sources[name]
        return self.columns[name], source, self.model._fields[source]

    def _comparison(self, name, op, value):
        """Domain for ``column eq|ne|gt|ge|lt|le value``.

        ``<field>_label`` columns compare on the readable label; ``<field>_name`` columns allow only eq/ne;
        id-list columns of one2many/many2many fields cannot be filtered (501).
        """
        _column, source, field = self._column(name)
        if field.type in ('one2many', 'many2many'):
            raise ApiError(501, f"Filtering on the id list column '{name}' is not supported.")
        if value is None:
            if op not in ('eq', 'ne'):
                raise ApiError(400, 'null can only be compared with eq or ne.')
            return Domain(source, COMPARISONS[op], False)
        if name != source and field.type == 'selection':
            compare = PY_COMPARISONS[op]
            return self._label_domain(source, field, lambda label: compare(label, value))
        if name != source and op not in ('eq', 'ne'):
            raise ApiError(501, f"Only eq and ne are supported on '{name}'.")
        if field.type == 'date' and isinstance(value, datetime.datetime):
            value = value.date()
        return Domain(source, COMPARISONS[op], value)

    def _text_match(self, name, function, value):
        """Domain for ``contains``/``startswith``/``endswith`` on a text column (case-sensitive, like OData)."""
        column, source, field = self._column(name)
        if column['type'] != 'text' or field.type in ('one2many', 'many2many'):
            raise ApiError(400, f"{function}() is only supported on text columns.")
        if name != source and field.type == 'selection':
            check = {
                'contains': lambda label: value in label,
                'startswith': lambda label: label.startswith(value),
                'endswith': lambda label: label.endswith(value),
            }[function]
            return self._label_domain(source, field, check)
        if function == 'contains':
            return Domain(source, 'like', value)
        escaped = re.sub(r'([\\%_])', r'\\\1', value)
        pattern = f'{escaped}%' if function == 'startswith' else f'%{escaped}'
        return Domain(source, '=like', pattern)

    def _label_domain(self, source, field, check):
        """Turn a test on selection labels into ``field in (matching keys)``."""
        keys = [key for key, label in field._description_selection(self.model.env) if check(label)]
        return Domain(source, 'in', keys)


class PowerBIODataController(PowerBIController):
    """OData v4 feed for Fabric, Power BI and Excel: ``/odata/...``.

    ``/odata`` lists the tables (the Navigator), ``/odata/$metadata`` describes their columns,
    ``/odata/<table_key>`` returns rows page by page and ``/odata/<table_key>/$count`` counts them.
    Authentication, run-as user and the audit log come from ``PowerBIController._handle_call``.
    """

    @route(['/odata', '/odata/'], type='http', auth='public', methods=['GET'], csrf=False, save_session=False)
    def odata_service(self, **kwargs):
        """GET /odata: the service document, i.e. the list of tables shown in the Power BI Navigator."""
        return self._handle_call(None, None, self._odata_service_document, odata=True)

    @route('/odata/$metadata', type='http', auth='public', methods=['GET'], csrf=False, save_session=False)
    def odata_metadata(self, **kwargs):
        """GET /odata/$metadata: the XML schema (columns and types) Power BI uses to type each column."""
        return self._handle_call(None, None, self._odata_metadata, odata=True)

    @route('/odata/<string:table_name>', type='http', auth='public', methods=['GET'],
           csrf=False, save_session=False)
    def odata_entity_set(self, table_name, **kwargs):
        """GET /odata/<table_key>: rows of one dataset, with $select, $filter, $orderby, $top, $skip, $count."""
        return self._handle_call(
            table_name, None, lambda env: self._odata_entity_set(env, table_name), odata=True)

    @route('/odata/<string:table_name>/$count', type='http', auth='public', methods=['GET'],
           csrf=False, save_session=False)
    def odata_count(self, table_name, **kwargs):
        """GET /odata/<table_key>/$count: the number of rows only, as plain text (accepts $filter)."""
        return self._handle_call(
            table_name, None, lambda env: self._odata_entity_set(env, table_name, count_only=True), odata=True)

    # ------------------------------------------------------------------

    @staticmethod
    def _public_url(url):
        """Use https in returned links when a TLS proxy (nginx, ngrok) forwarded the call.

        Odoo's proxy_mode only applies when X-Forwarded-Host is sent, which ngrok does not.
        """
        if request.httprequest.headers.get('X-Forwarded-Proto', '').lower() == 'https' and url.startswith('http://'):
            return 'https://' + url[len('http://'):]
        return url

    def _odata_root(self):
        """Absolute URL of the service root (``.../odata/``), used in ``@odata.context`` links."""
        return self._public_url(request.httprequest.url_root.rstrip('/') + '/odata/')

    def _odata_service_document(self, env):
        """Body of /odata: one entry per readable dataset (table key, readable name)."""
        tables = self._get_tables(env)
        return {
            '@odata.context': self._odata_root() + '$metadata',
            'value': [
                {'name': t.table_name, 'title': t.name, 'kind': 'EntitySet', 'url': t.table_name}
                for t in tables
            ],
        }, len(tables)

    def _odata_metadata(self, env):
        """Build the ``$metadata`` CSDL XML.

        One EntityType per readable dataset, keyed on ``id``, with one Property per published column
        (``Edm.Int64``, ``Edm.Double``, ``Edm.Date``, ``Edm.DateTimeOffset``...), plus the EntityContainer.
        """
        tables = self._get_tables(env)

        def edm(parent, tag, **attrs):
            return etree.SubElement(parent, f'{{{EDM_NS}}}{tag}', attrs)

        root = etree.Element(f'{{{EDMX_NS}}}Edmx', nsmap={'edmx': EDMX_NS}, Version='4.0')
        services = etree.SubElement(root, f'{{{EDMX_NS}}}DataServices')
        schema = etree.SubElement(services, f'{{{EDM_NS}}}Schema', nsmap={None: EDM_NS}, Namespace=NAMESPACE)
        for table in tables:
            entity = edm(schema, 'EntityType', Name=table.table_name)
            edm(edm(entity, 'Key'), 'PropertyRef', Name='id')
            for column in table._get_columns(env):
                attrs = {'Name': column['name'], 'Type': EDM_TYPES.get(column['type'], 'Edm.String')}
                if column['name'] == 'id':
                    attrs['Nullable'] = 'false'
                edm(entity, 'Property', **attrs)
        container = edm(schema, 'EntityContainer', Name='Container')
        for table in tables:
            edm(container, 'EntitySet', Name=table.table_name, EntityType=f'{NAMESPACE}.{table.table_name}')

        xml = etree.tostring(root, xml_declaration=True, encoding='utf-8')
        return request.make_response(xml, [('Content-Type', 'application/xml; charset=utf-8')]), len(tables)

    def _odata_entity_set(self, env, table_name, count_only=False):
        """Body of /odata/<table_key> (or only the count with ``count_only``).

        Order of work: check the dataset is readable, refuse unknown ``$`` options (501), combine the record
        filter with ``$filter``, choose columns (``$select``), sort (``$orderby``), apply ``$skip``/``$top``,
        read one page (5,000 rows by default) and add ``@odata.nextLink`` when more rows exist.
        """
        table = self._get_tables(env, table_name)
        if not table:
            raise ApiError(404, f"Table '{table_name}' does not exist or is not available to this token.")
        args = request.httprequest.args
        unsupported = sorted(k for k in args if k.startswith('$') and k not in SUPPORTED_OPTIONS)
        if unsupported:
            raise ApiError(501, f"Query option {', '.join(unsupported)} is not supported.")

        Model = env[table.model_id.model]
        export_fields = table._get_export_fields(env)
        columns = {c['name']: c for c in table._get_columns(env)}
        sources = column_sources(columns, export_fields)

        domain = Domain(table._get_domain(env))
        if args.get('$filter'):
            domain &= ODataFilter(args['$filter'], columns, sources, Model).parse()

        if count_only:
            count = Model.search_count(domain)
            return request.make_response(str(count), [('Content-Type', 'text/plain; charset=utf-8')]), 0

        select = self._odata_select(args.get('$select'), columns)
        read_fields = [f for f in export_fields if f in {sources[c] for c in select}]
        order = self._odata_order(args.get('$orderby'), columns, sources)
        top = self._parse_int(args.get('$top'), '$top', None)
        skip = self._parse_int(args.get('$skip'), '$skip', 0)

        # sudo: reads a non-sensitive, system-only paging setting.
        max_size = int(env['ir.config_parameter'].sudo().get_param(  # sudo: system param
            'incipient_powerbi_connector.max_page_size', 10000))
        limit = min(DEFAULT_ODATA_PAGE_SIZE, max_size)
        if top is not None:
            limit = min(limit, top)

        # Read one extra row to know whether another page exists.
        rows = Model.search_read(domain, read_fields, offset=skip, limit=limit + 1, order=order) if limit else []
        has_more = len(rows) > limit
        rows = rows[:limit]
        values = table._serialize_rows(env, rows, read_fields, utc_suffix='Z')

        context = self._odata_root() + f'$metadata#{table.table_name}'
        if args.get('$select'):
            context += f"({','.join(select)})"
        body = {'@odata.context': context}
        if args.get('$count', '').lower() == 'true':
            body['@odata.count'] = Model.search_count(domain)
        body['value'] = [{name: row[name] for name in select} for row in values]

        remaining = None if top is None else top - len(rows)
        if has_more and remaining != 0:
            next_args = {k: v for k, v in args.items()}
            next_args['$skip'] = skip + len(rows)
            if remaining is not None:
                next_args['$top'] = remaining
            body['@odata.nextLink'] = self._public_url(request.httprequest.base_url) + '?' + urlencode(next_args)
        return body, len(rows)

    @staticmethod
    def _odata_select(select, columns):
        """Columns to return for ``$select`` (all published columns when it is missing or ``*``).

        Only published columns are accepted, so ``$select`` can never read an unpublished field (400).
        """
        return PowerBIController._pick_columns(select, list(columns), '$select')

    @staticmethod
    def _odata_order(orderby, columns, sources):
        """Build a safe ORM order from ``$orderby``; only published columns are accepted."""
        terms = []
        for part in (orderby or '').split(','):
            if not part.strip():
                continue
            pieces = part.split()
            name, direction = pieces[0], (pieces[1].lower() if len(pieces) > 1 else 'asc')
            if name not in columns or len(pieces) > 2 or direction not in ('asc', 'desc'):
                raise ApiError(400, f"Invalid $orderby term '{part.strip()}'.")
            terms.append(f'{sources[name]} {direction}')
        if not any(term.startswith('id ') for term in terms):
            terms.append('id asc')  # stable order so $skip paging never repeats or drops rows
        return ', '.join(terms)
