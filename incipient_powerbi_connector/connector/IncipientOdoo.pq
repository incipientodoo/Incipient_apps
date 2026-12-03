// Incipient Odoo custom connector for Power BI Desktop.
// Build it into IncipientOdoo.mez with the Power Query SDK (see ../README.md).
section IncipientOdoo;

PageSize = 5000;

[DataSource.Kind = "IncipientOdoo", Publish = "IncipientOdoo.Publish"]
shared IncipientOdoo.Contents = Value.ReplaceType(IncipientOdooImpl, IncipientOdooType);

IncipientOdooType = type function (
    url as (type text meta [
        Documentation.FieldCaption = "Odoo URL",
        Documentation.FieldDescription = "Base URL of the Odoo server, e.g. https://erp.example.com",
        Documentation.SampleValues = {"https://erp.example.com"}
    ])
) as table meta [
    Documentation.Name = "Incipient Odoo",
    Documentation.LongDescription = "Loads the Odoo models exposed in Odoo > Power BI > Power BI Models."
];

IncipientOdooImpl = (url as text) as table =>
    let
        baseUrl = Text.TrimEnd(url, "/"),
        response = GetJson(baseUrl, "powerbi/v1/tables", []),
        rows = List.Transform(response[tables], (t) =>
            {t[name], t[table_name], GetTable(baseUrl, t[table_name], t[columns]), "Table", "Table", true}),
        source = #table({"Name", "Key", "Data", "ItemKind", "ItemName", "IsLeaf"}, rows),
        navTable = Table.ToNavigationTable(source, {"Key"}, "Name", "Data", "ItemKind", "ItemName", "IsLeaf")
    in
        navTable;

GetJson = (baseUrl as text, path as text, query as record) =>
    let
        response = Web.Contents(baseUrl, [
            RelativePath = path,
            Query = query,
            Headers = [
                Authorization = "Bearer " & Extension.CurrentCredential()[Key],
                Accept = "application/json"
            ],
            ManualCredentials = true
        ])
    in
        Json.Document(response);

GetPage = (baseUrl as text, tableName as text, offset as number) =>
    GetJson(baseUrl, "powerbi/v1/tables/" & tableName,
        [limit = Number.ToText(PageSize), offset = Number.ToText(offset)]);

GetTable = (baseUrl as text, tableName as text, columns as list) as table =>
    let
        pages = List.Generate(
            () => GetPage(baseUrl, tableName, 0),
            (page) => page <> null,
            (page) => if page[next_offset] = null then null else GetPage(baseUrl, tableName, page[next_offset]),
            (page) => page[data]),
        columnNames = List.Transform(columns, each [name]),
        asTable = Table.FromRecords(List.Combine(pages), columnNames, MissingField.UseNull),
        typed = Table.TransformColumnTypes(asTable,
            List.Transform(columns, each {[name], ToMType([type])}))
    in
        typed;

ToMType = (columnType as text) as type =>
    if columnType = "integer" then Int64.Type
    else if columnType = "number" then type number
    else if columnType = "boolean" then type logical
    else if columnType = "date" then type date
    else if columnType = "datetime" then type datetime
    else type text;

Table.ToNavigationTable = (
    table as table, keyColumns as list, nameColumn as text, dataColumn as text,
    itemKindColumn as text, itemNameColumn as text, isLeafColumn as text
) as table =>
    let
        tableType = Value.Type(table),
        newTableType = Type.AddTableKey(tableType, keyColumns, true) meta [
            NavigationTable.NameColumn = nameColumn,
            NavigationTable.DataColumn = dataColumn,
            NavigationTable.ItemKindColumn = itemKindColumn,
            Preview.DelayColumn = itemNameColumn,
            NavigationTable.IsLeafColumn = isLeafColumn
        ]
    in
        Value.ReplaceType(table, newTableType);

IncipientOdoo = [
    TestConnection = (dataSourcePath) => {"IncipientOdoo.Contents", dataSourcePath},
    Authentication = [
        Key = [KeyLabel = "API Token", Label = "Odoo Power BI API Token"]
    ],
    Label = "Incipient Odoo"
];

IncipientOdoo.Publish = [
    Beta = true,
    Category = "Other",
    ButtonText = {"Incipient Odoo", "Connect to Odoo with a Power BI API token"},
    SupportsDirectQuery = false
];
