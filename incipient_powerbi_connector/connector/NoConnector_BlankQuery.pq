// Load one Odoo table without installing the custom connector.
// Power BI Desktop > Get Data > Blank Query > Advanced Editor, paste this, then set the three values below.
// When prompted for credentials for the URL, choose "Anonymous" (the token travels in the header).
let
    BaseUrl = "https://erp.example.com",
    Token = "PASTE-YOUR-API-TOKEN",
    TableName = "sale_order",
    PageSize = 5000,

    GetPage = (offset as number) =>
        Json.Document(Web.Contents(BaseUrl, [
            RelativePath = "powerbi/v1/tables/" & TableName,
            Query = [limit = Number.ToText(PageSize), offset = Number.ToText(offset)],
            Headers = [Authorization = "Bearer " & Token, Accept = "application/json"]
        ])),

    Pages = List.Generate(
        () => GetPage(0),
        (page) => page <> null,
        (page) => if page[next_offset] = null then null else GetPage(page[next_offset]),
        (page) => page[data]),

    Rows = List.Combine(Pages),
    Result = Table.FromRecords(Rows, null, MissingField.UseNull)
in
    Result
