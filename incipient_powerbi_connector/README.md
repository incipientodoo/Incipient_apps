# Power BI Connector (Incipient)

Publishes selected Odoo models and fields to Microsoft Power BI, Fabric and Excel through a token-secured OData v4 feed and REST API.
Odoo 19, Community and Enterprise. Depends only on `base`, `base_setup` and `web`.

## Features

- **Power BI app** with Power BI Models, API Tokens, Logs (API Audit Trail, Deleted Records) and Configuration > Settings.
- **Settings** (Power BI > Configuration > Settings): copyable OData and REST URLs, maximum page size and both log retention periods.
- **API tokens**: generated per user and shown once. Only a SHA-256 hash is stored. Tokens can be revoked (archived), given an expiry date, or regenerated.
- **Model and field selection**: choose the model, the fields (or "Add All Stored Fields") and an optional record filter (domain).
- **Role-based access**: every call runs as the token's user, so the user's model access rights, field groups and record rules decide what each token can read.
- **Multi-company**: data covers the token user's allowed companies. Add `?company_ids=1,3` to narrow it.
- **Audit trail**: logs the endpoint, time, user, token, status, HTTP code, row count, duration, IP and error. Logs are written in their own transaction, so failed calls are kept. A daily cron purges logs after `incipient_powerbi_connector.log_retention_days` (default 90).
- **Paging and incremental loads**: `limit`/`offset` paging (max `incipient_powerbi_connector.max_page_size`, default 10000) and `since=<UTC ISO datetime>` to filter on `write_date`.

## Deletion log

Fabric loads only changed rows each day, so it also needs to know which rows were deleted in Odoo.

- A PostgreSQL trigger sits on the table of every active dataset. Whenever rows are deleted, it writes the model, the dataset table keys, the record ID, the deletion time (UTC) and the user who deleted it (`user_id`, plus `user_id_name` in the API) to **Power BI > Deleted Records**.
- Because it is a database trigger, it also catches deletions that never pass through the ORM: database cascades (order lines removed with their order) and raw SQL in Odoo (stock quant merges).
- The log is published as the **Deleted Records** dataset (table key `deleted_records`), created on install. Read it like any other table, for example `/odata/deleted_records?$filter=deleted_at ge 2026-01-01T00:00:00Z`, or `/powerbi/v1/tables/deleted_records?since=...`.
- A token only sees deletions of the datasets its user may read.
- Triggers are added and removed automatically when datasets are created, archived, changed or deleted, and on every module upgrade. The uninstall hook removes them.
- Entries older than `incipient_powerbi_connector.deletion_log_retention_days` (default 90) are removed by the daily log cleanup.
- The user comes from Odoo's delete action (`unlink`, see `models/base.py`). Deletions by raw SQL without one are logged with an empty user.
- Not caught: `TRUNCATE`, and deletions in datasets that were archived at the time.

## API

All calls need the header `Authorization: Bearer <token>`.

| Method | Path | Returns |
|---|---|---|
| GET | `/powerbi/v1/tables` | Tables the token can read, with a column schema |
| GET | `/powerbi/v1/tables/<table_key>?limit=&offset=&since=&company_ids=&fields=` | One page of rows plus `total` and `next_offset`; `fields=id,name,amount_total` returns only those columns |

Column conventions:
- Many2one fields return the id, plus a `<field>_name` column.
- Selection fields return the key, plus a `<field>_label` column.
- x2many fields return comma-separated ids.
- Datetimes are UTC `YYYY-MM-DDTHH:MM:SS`.
- Binary, JSON and properties fields cannot be exposed.

Errors return JSON `{"error": {"status", "message"}}` with codes 400, 401, 403, 404 or 500.

```bash
curl -H "Authorization: Bearer $TOKEN" "https://erp.example.com/powerbi/v1/tables/sale_order?limit=100"
```

The routes need the database to be resolvable without a session. Use a single database, or set `dbfilter` (e.g. `^%d$` or a fixed name) on the server.

## Code map

Every class and method has a docstring; this is where to start reading.

| File | What it holds |
|---|---|
| `models/powerbi_model.py` | Datasets (Power BI Models): model, fields, record filter; builds columns and rows for the API |
| `models/powerbi_token.py` | API tokens: generate (hash only stored), expiry, revoke, lookup |
| `models/powerbi_api_log.py` | Audit trail, one line per call, and the daily cleanup |
| `models/powerbi_deletion_log.py` | Deleted records log and the PostgreSQL triggers that fill it |
| `models/res_config_settings.py` | Settings page: connection URLs, page size, retention periods |
| `controllers/main.py` | JSON REST API (`/powerbi/v1/...`) and the shared request flow: token check, run as the token's user, error handling, audit log (`_handle_call`) |
| `controllers/odata.py` | OData v4 feed (`/odata/...`): table list, `$metadata`, rows with paging, and the `$filter` / `$select` / `$orderby` translators |
| `wizard/powerbi_token_show.py` | Pop-up that shows a new token once |
| `tests/test_powerbi_connector.py` | Tokens, REST and OData calls, access rights, deletion log, settings |
| `connector/*.pq` | Power Query files for Power BI Desktop and Dataflows (optional routes) |

## Setup in Odoo

1. Install the module. Admin users get the **Power BI / Administrator** group. Give it to other users in Settings > Users.
2. **Power BI > Power BI Models > New**: pick a model and fields, and optionally set a record filter.
3. **Power BI > API Tokens > New**: pick the "Run As User", save, click **Generate Token** and copy the token and the OData URL from the pop-up.
4. Optional: **Power BI > Configuration > Settings** to change the page size and log retention.

Tip: create a dedicated internal user with read-only access to just the published models and use it as the token's Run As User.

Do not install this module together with another module that also serves `/odata` or `/powerbi/v1` routes.

## Connecting from Power BI

### Recommended: built-in OData connector (Power BI Online, Desktop, Excel)

No custom connector, no Windows, no gateway (when Odoo has a public HTTPS URL).

1. Power BI Online: open a workspace and choose **New item > Dataflow Gen2**. In Desktop, use **Get data** instead.
2. Choose **OData**.
3. **URL:** `https://<your-odoo>/odata`
4. **Authentication kind:** Basic. **Username:** anything (e.g. `powerbi`). **Password:** the API token.
5. The **Navigator** lists every exposed table. Tick the ones you want, then **Create**.
6. Dataflow Gen2: set **Data destination** to a Lakehouse (update method Replace), then **Publish**. Then open the dataflow's **Schedule** settings and turn on scheduled refresh.
7. Lakehouse > **New semantic model** > pick the tables > **Create report**.

Endpoints (read-only, OData v4, JSON):

| Path | Returns |
|---|---|
| `/odata` | Service document: the tables this token can read |
| `/odata/$metadata` | CSDL schema with column types |
| `/odata/<table_key>` | Rows, 5000 per page, with `@odata.nextLink` |
| `/odata/<table_key>/$count` | Row count |

Supported query options: `$select`, `$filter` (`eq ne gt ge lt le`, `and or not`, `contains`, `startswith`, `endswith`, `null`, date/datetime literals), `$orderby`, `$top`, `$skip`, `$count`. Anything else returns 501, so a filter is never silently ignored.

Behind a reverse proxy (nginx), run Odoo with `proxy_mode = True`. Behind ngrok, links switch to https from the `X-Forwarded-Proto` header.


### Option A: custom connector (navigator lists all tables)

1. Install the **Power Query SDK** extension in VS Code and create a new connector project named `IncipientOdoo`.
2. Replace the generated `IncipientOdoo.pq` with `connector/IncipientOdoo.pq` from this module, then build it to get `IncipientOdoo.mez`.
3. Copy the `.mez` to `Documents\Power BI Desktop\Custom Connectors\`.
4. In Power BI Desktop, go to **File > Options > Security > Data Extensions** and allow uncertified extensions. Restart.
5. **Get Data > Incipient Odoo**: enter the Odoo URL, then the API token as the key, and pick tables in the Navigator.

For scheduled refresh in the Power BI Service, install the `.mez` on an on-premises data gateway.

### Option B: no connector (one blank query per table)

Paste `connector/NoConnector_BlankQuery.pq` into **Get Data > Blank Query > Advanced Editor**, set the URL, token and table key, and choose **Anonymous** credentials.

### Option C: Power BI Service only (browser, works from Linux)

Odoo must be reachable from the internet over HTTPS. Power BI's cloud cannot call `localhost`.

1. In a workspace, choose **New > Dataflow** (Gen2 if you have Fabric capacity or a trial, otherwise Gen1).
2. Choose **Blank query** and create the queries from `connector/Dataflow_PowerQueryOnline.pq`: the `GetOdooTable` function, then one query per table.
3. When asked for credentials for the Odoo URL, choose **Anonymous**, then save.
4. Gen1: refresh the dataflow and set a scheduled refresh. Gen2: set the destination to a Lakehouse, publish, and schedule.
5. Build the report in the browser. Gen2: Lakehouse > **New semantic model** > **Create report**.

The token appears in the query text, so anyone who can edit the dataflow can see it. Give the token a dedicated user with read-only rights on just the exposed models.
