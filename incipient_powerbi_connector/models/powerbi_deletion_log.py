from datetime import timedelta

from odoo import api, fields, models
from odoo.tools import SQL
from odoo.tools.sql import TableKind, table_kind

TRIGGER_NAME = 'incipient_powerbi_deletion'
FUNCTION_NAME = 'incipient_powerbi_log_deletion'


class PowerbiDeletionLog(models.Model):
    """Records deleted from the tables of published datasets.

    Rows are written by a PostgreSQL trigger, not by the ORM, so deletions made by
    database cascades (for example order lines removed with their order) and by raw
    SQL in Odoo (for example stock quant merges) are captured too.
    """
    _name = 'incipient.powerbi.deletion.log'
    _description = 'Power BI Deleted Record'
    _order = 'deleted_at desc, id desc'
    _rec_name = 'model_name'

    model_name = fields.Char(string='Model', required=True, index=True, readonly=True)
    table_names = fields.Char(
        string='Table Keys', readonly=True,
        help='Power BI table keys published for this model when the record was deleted.')
    res_id = fields.Integer(string='Record ID', required=True, index=True, readonly=True, aggregator=None)
    deleted_at = fields.Datetime(required=True, index=True, readonly=True)
    user_id = fields.Many2one(
        'res.users', string='Deleted By', readonly=True, index=True, ondelete='set null',
        help='Odoo user whose action deleted the record. Empty when Odoo did not say who '
             '(deletions made by SQL outside a delete action, or made before this field existed).')

    def init(self):
        """Create or update the PostgreSQL trigger function that fills this table (runs on install and upgrade)."""
        # Statement-level trigger function: one INSERT per DELETE statement, whatever the row count.
        # TG_ARGV[0] is the model name and TG_ARGV[1] the published table keys of the deleted table.
        # The deleting user comes from the setting incipient_powerbi.uid, set by unlink() (models/base.py).
        # The function name must stay equal to FUNCTION_NAME.
        self.env.cr.execute("""
            CREATE OR REPLACE FUNCTION incipient_powerbi_log_deletion() RETURNS trigger
            LANGUAGE plpgsql AS $$
            BEGIN
                INSERT INTO incipient_powerbi_deletion_log
                    (model_name, table_names, res_id, user_id, deleted_at, create_date, write_date)
                SELECT TG_ARGV[0], TG_ARGV[1], old_rows.id,
                       NULLIF(current_setting('incipient_powerbi.uid', true), '')::integer,
                       now() AT TIME ZONE 'UTC', now() AT TIME ZONE 'UTC', now() AT TIME ZONE 'UTC'
                  FROM old_rows;
                RETURN NULL;
            END
            $$
        """)

    def _register_hook(self):
        """Sync the triggers once all modules are loaded (server start and after every install/upgrade)."""
        super()._register_hook()
        self._sync_triggers(force=True)

    @api.model
    def _sync_triggers(self, force=False):
        """Put the deletion trigger on the table of every active dataset, and remove it elsewhere.

        While modules are still loading, models of modules loaded after this one (sale, stock, ...)
        are not in the registry yet and would look deleted, so their triggers would be dropped.
        The sync is then skipped; ``_register_hook`` runs it once the registry is complete.
        """
        if not force and not self.pool.ready:
            return
        cr = self.env.cr
        # sudo: reads the dataset configuration only, to decide which tables to watch.
        datasets = self.env['incipient.powerbi.model'].sudo().search([('active', '=', True)])  # sudo: read config
        wanted = {}
        for dataset in datasets:
            name = dataset.model_id.model
            if name == self._name or name not in self.env:
                continue
            Model = self.env[name]
            if Model._abstract or not Model._auto or Model._table_query:
                continue
            if table_kind(cr, Model._table) != TableKind.Regular:
                continue
            wanted.setdefault(Model._table, (name, set()))[1].add(dataset.table_name)
        wanted = {table: (name, ','.join(sorted(keys))) for table, (name, keys) in wanted.items()}

        cr.execute(SQL(
            """SELECT c.relname, t.tgargs
                 FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
                WHERE t.tgname = %s""", TRIGGER_NAME))
        existing = {
            table: tuple(arg.decode() for arg in bytes(args).split(b'\x00')[:-1])
            for table, args in cr.fetchall()
        }
        for table, args in existing.items():
            if wanted.get(table) != args:
                cr.execute(SQL('DROP TRIGGER IF EXISTS %s ON %s', SQL.identifier(TRIGGER_NAME), SQL.identifier(table)))
        for table, (name, keys) in wanted.items():
            if existing.get(table) != (name, keys):
                cr.execute(SQL(
                    """CREATE TRIGGER %s AFTER DELETE ON %s
                       REFERENCING OLD TABLE AS old_rows
                       FOR EACH STATEMENT EXECUTE FUNCTION %s(%s, %s)""",
                    SQL.identifier(TRIGGER_NAME), SQL.identifier(table), SQL.identifier(FUNCTION_NAME), name, keys))

    @api.model
    def _drop_triggers(self):
        """Remove every deletion trigger and the trigger function (module uninstall)."""
        cr = self.env.cr
        cr.execute(SQL(
            """SELECT c.relname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
                WHERE t.tgname = %s""", TRIGGER_NAME))
        for (table,) in cr.fetchall():
            cr.execute(SQL('DROP TRIGGER IF EXISTS %s ON %s', SQL.identifier(TRIGGER_NAME), SQL.identifier(table)))
        cr.execute(SQL('DROP FUNCTION IF EXISTS %s()', SQL.identifier(FUNCTION_NAME)))

    @api.model
    def _gc_old_entries(self):
        """Delete entries older than the retention period (system parameter, default 90 days)."""
        # sudo: ir.config_parameter is system-only; the retention setting is not sensitive.
        days = int(self.env['ir.config_parameter'].sudo().get_param(  # sudo: system param
            'incipient_powerbi_connector.deletion_log_retention_days', 90))
        if days > 0:
            self.search([('deleted_at', '<', fields.Datetime.now() - timedelta(days=days))]).unlink()
