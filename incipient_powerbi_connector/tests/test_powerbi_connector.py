import base64
from datetime import timedelta

from odoo import Command, fields
from odoo.exceptions import ValidationError
from odoo.tests import HttpCase, tagged


@tagged('post_install', '-at_install')
class TestPowerbiConnector(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Field = cls.env['ir.model.fields']
        partner_model = cls.env['ir.model']._get('res.partner')
        cls.reader = cls.env['res.users'].create({
            'name': 'Power BI Reader',
            'login': 'powerbi_reader',
            'group_ids': [Command.set([cls.env.ref('base.group_user').id])],
        })
        cls.dataset = cls.env['incipient.powerbi.model'].create({
            'name': 'Contacts',
            'model_id': partner_model.id,
            'field_ids': [Command.set(Field.search([
                ('model_id', '=', partner_model.id),
                ('name', 'in', ('name', 'email', 'is_company', 'type', 'parent_id', 'write_date')),
            ]).ids)],
            'domain': "[('email', '=like', '%@pbi-test.example')]",
        })
        cls.company_partner = cls.env['res.partner'].create({
            'name': 'PBI Company', 'is_company': True, 'email': 'company@pbi-test.example'})
        cls.contact = cls.env['res.partner'].create({
            'name': "PBI O'Contact", 'email': 'contact@pbi-test.example', 'parent_id': cls.company_partner.id})
        cls.other = cls.env['res.partner'].create({'name': 'Not Published', 'email': 'other@elsewhere.example'})
        cls.token = cls.env['incipient.powerbi.token'].create({'name': 'Test token', 'user_id': cls.reader.id})
        wizard_action = cls.token.action_generate_token()
        cls.raw_token = cls.env['incipient.powerbi.token.show'].browse(wizard_action['res_id']).token

    def _get(self, path, token=None, basic=False):
        token = self.raw_token if token is None else token
        if basic:
            credentials = base64.b64encode(f'powerbi:{token}'.encode()).decode()
            return self.url_open(path, headers={'Authorization': f'Basic {credentials}'})
        return self.url_open(path, headers={'Authorization': f'Bearer {token}'} if token else {})

    # ------------------------------------------------------------------ tokens

    def test_token_stored_as_hash_only(self):
        self.assertEqual(self.token.token_prefix, self.raw_token[:8])
        self.assertNotEqual(self.token.sudo().token_hash, self.raw_token)  # sudo: read hash
        self.assertEqual(self.env['incipient.powerbi.token']._find_valid_token(self.raw_token), self.token)

    def test_invalid_expired_and_revoked_tokens_are_refused(self):
        self.assertEqual(self._get('/odata', token='').status_code, 401)
        self.assertEqual(self._get('/odata', token='wrong').status_code, 401)
        self.token.expiry_date = fields.Datetime.now() - timedelta(days=1)
        self.assertEqual(self._get('/odata').status_code, 401)
        self.token.expiry_date = False
        self.token.active = False
        self.assertEqual(self._get('/odata').status_code, 401)

    def test_calls_are_logged(self):
        self._get('/powerbi/v1/tables/res_partner')
        self._get('/powerbi/v1/tables/res_partner', token='wrong')
        logs = self.env['incipient.powerbi.api.log'].search([('table_name', '=', 'res_partner')])
        self.assertEqual(sorted(logs.mapped('status')), ['failure', 'success'])
        self.assertEqual(logs.filtered(lambda log: log.status == 'success').token_id, self.token)
        self.assertTrue(self.token.last_used)

    # ------------------------------------------------------------------ REST

    def test_rest_table_list_and_rows(self):
        tables = self._get('/powerbi/v1/tables').json()['tables']
        partner_table = next(t for t in tables if t['table_name'] == 'res_partner')
        columns = [c['name'] for c in partner_table['columns']]
        self.assertIn('parent_id_name', columns)
        self.assertIn('type_label', columns)

        body = self._get('/powerbi/v1/tables/res_partner?limit=1').json()
        self.assertEqual(body['total'], 2, 'the record filter keeps only the two test partners')
        self.assertEqual(body['count'], 1)
        self.assertEqual(body['next_offset'], 1)

        body = self._get('/powerbi/v1/tables/res_partner?fields=id,parent_id_name').json()
        row = next(r for r in body['data'] if r['id'] == self.contact.id)
        self.assertEqual(row, {'id': self.contact.id, 'parent_id_name': 'PBI Company'})

    def test_rest_rejects_unpublished_columns_and_tables(self):
        self.assertEqual(self._get('/powerbi/v1/tables/res_partner?fields=id,phone').status_code, 400)
        self.assertEqual(self._get('/powerbi/v1/tables/res_users').status_code, 404)

    # ------------------------------------------------------------------ OData

    def test_odata_service_metadata_and_rows_with_basic_auth(self):
        service = self._get('/odata', basic=True).json()
        self.assertIn('res_partner', [t['name'] for t in service['value']])
        metadata = self._get('/odata/$metadata', basic=True)
        self.assertIn(b'EntityType Name="res_partner"', metadata.content)
        self.assertIn(b'Name="is_company" Type="Edm.Boolean"', metadata.content)

        body = self._get("/odata/res_partner?$filter=is_company eq true&$select=id,name&$count=true",
                         basic=True).json()
        self.assertEqual(body['@odata.count'], 1)
        self.assertEqual(body['value'], [{'id': self.company_partner.id, 'name': 'PBI Company'}])

        body = self._get("/odata/res_partner?$filter=contains(name,'O''Contact')", basic=True).json()
        self.assertEqual([r['id'] for r in body['value']], [self.contact.id])

        count = self._get('/odata/res_partner/$count', basic=True)
        self.assertEqual(count.text, '2')

    def test_odata_paging_and_unsupported_options(self):
        body = self._get('/odata/res_partner?$top=1&$orderby=name desc', basic=True).json()
        self.assertEqual(len(body['value']), 1)
        self.assertEqual(body['value'][0]['name'], "PBI O'Contact")
        self.assertNotIn('@odata.nextLink', body, '$top=1 asks for one row only')
        self.assertEqual(self._get('/odata/res_partner?$expand=parent_id', basic=True).status_code, 501)
        self.assertEqual(self._get('/odata/res_partner?$filter=phone eq 1', basic=True).status_code, 400)

    def test_access_rights_of_token_user_apply(self):
        """A user without read access on a dataset's model does not see that table."""
        self.env['incipient.powerbi.model'].create({
            'name': 'Config Parameters',
            'model_id': self.env['ir.model']._get('ir.config_parameter').id,
        })
        names = [t['name'] for t in self._get('/odata', basic=True).json()['value']]
        self.assertNotIn('ir_config_parameter', names)

    # ------------------------------------------------------------------ deletions

    def test_deleted_records_are_logged_with_user(self):
        doomed = self.env['res.partner'].create({'name': 'To Delete', 'email': 'gone@pbi-test.example'})
        doomed_id = doomed.id
        doomed.unlink()
        entry = self.env['incipient.powerbi.deletion.log'].search([('res_id', '=', doomed_id)])
        self.assertEqual(entry.model_name, 'res.partner')
        self.assertEqual(entry.table_names, 'res_partner')
        self.assertEqual(entry.user_id, self.env.user)

        body = self._get(f'/odata/deleted_records?$filter=res_id eq {doomed_id}', basic=True).json()
        self.assertEqual(len(body['value']), 1)

    def test_archived_dataset_stops_logging_deletions(self):
        self.dataset.active = False
        doomed = self.env['res.partner'].create({'name': 'Not Logged'})
        doomed_id = doomed.id
        doomed.unlink()
        self.assertFalse(self.env['incipient.powerbi.deletion.log'].search([('res_id', '=', doomed_id)]))

    # ------------------------------------------------------------------ configuration

    def test_dataset_validation(self):
        with self.assertRaises(ValidationError):
            self.dataset.table_name = 'Bad Key'
        with self.assertRaises(ValidationError):
            self.dataset.domain = "[('no_such_field', '=', 1)]"

    def test_old_logs_are_purged(self):
        Log = self.env['incipient.powerbi.api.log']
        old = Log.create({'endpoint': '/odata', 'status': 'success',
                          'called_at': fields.Datetime.now() - timedelta(days=200)})
        recent = Log.create({'endpoint': '/odata', 'status': 'success'})
        Log._gc_old_logs()
        self.assertFalse(old.exists())
        self.assertTrue(recent.exists())

    def test_settings_show_connection_urls(self):
        settings = self.env['res.config.settings'].create({'powerbi_max_page_size': 500})
        self.assertTrue(settings.powerbi_odata_url.endswith('/odata'))
        settings.execute()
        self.assertEqual(
            self.env['ir.config_parameter'].sudo().get_param(  # sudo: read param
                'incipient_powerbi_connector.max_page_size'), '500')
