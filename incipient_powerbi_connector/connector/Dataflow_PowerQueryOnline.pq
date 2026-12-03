// Power BI Service (browser only, no Desktop): use in a Dataflow (Power Query Online).
// Workspace > New > Dataflow > Add new tables > Blank query. Create the queries below one by one.
// Connection for the Odoo URL: Authentication kind "Anonymous" (the token travels in the header).

// ---------------------------------------------------------------------------
// Query 1, name it: GetOdooTable   (a function; untick "Enable load" if asked)
// ---------------------------------------------------------------------------
(TableName as text) as table =>
let
    BaseUrl = "https://erp.example.com",
    Token = "PASTE-YOUR-API-TOKEN",
    PageSize = 5000,

    GetJson = (path as text, query as record) =>
        Json.Document(Web.Contents(BaseUrl, [
            RelativePath = path,
            Query = query,
            Headers = [Authorization = "Bearer " & Token, Accept = "application/json"]
        ])),

    Schema = List.First(List.Select(GetJson("powerbi/v1/tables", [])[tables], each [table_name] = TableName)),
    Columns = Schema[columns],

    GetPage = (offset as number) =>
        GetJson("powerbi/v1/tables/" & TableName, [limit = Number.ToText(PageSize), offset = Number.ToText(offset)]),

    Pages = List.Generate(
        () => GetPage(0),
        (page) => page <> null,
        (page) => if page[next_offset] = null then null else GetPage(page[next_offset]),
        (page) => page[data]),

    ToType = (t as text) as type =>
        if t = "integer" then Int64.Type
        else if t = "number" then type number
        else if t = "boolean" then type logical
        else if t = "date" then type date
        else if t = "datetime" then type datetime
        else type text,

    AsTable = Table.FromRecords(List.Combine(Pages), List.Transform(Columns, each [name]), MissingField.UseNull),
    Typed = Table.TransformColumnTypes(AsTable, List.Transform(Columns, each {[name], ToType([type])}))
in
    Typed

// ---------------------------------------------------------------------------
// Query 2..n, one per Odoo table, e.g. name it: Sales Orders
// ---------------------------------------------------------------------------
let
    Source = GetOdooTable("sale_order")
in
    Source
