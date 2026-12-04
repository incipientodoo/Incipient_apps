# Dual UoM - Secondary Unit on Orders & Reports (Odoo 19)

Technical name: `incipient_dual_uom` · Version `19.0.1.0.0` · License OPL-1 · Author Incipient Corp

Food, feed and chemical businesses stock and price in weight (lb) but handle material in bags or pallets. This module adds **one Secondary Unit per product** and shows every quantity in both units:

- **Sales order lines**, **purchase order lines**, **transfers** (demand and done) and **manufacturing orders** show the converted quantity and the secondary unit, e.g. *2,000 lb / 40.00 Bag (50 lb)*.
- **Printed documents** show both units: quotations / sales orders, RFQs / purchase orders, delivery slips (including backorder, serial and aggregated lines), picking operations, and production orders with their components.

It is display only. Quantities, reservations, prices and valuation are unchanged, and secondary quantities are exact conversions, never rounded. Conversions come from the standard Odoo 19 units, so there is no extra conversion table.

Depends on `sale_stock`, `purchase_stock` and `mrp`. Works on Community and Enterprise.

## Configuration

1. *Settings → General Settings*: enable **Units of Measure & Packagings**.
2. *Inventory → Configuration → Units & Packagings*: create the handling units relative to the stock unit, e.g. *Bag (50 lb)* = 50 lb, or *Pallet (40 bags)* = 40 *Bag (25 lb)*.
3. *Inventory → Products → (product) → General Information tab → Secondary Unit* (right below *Quantity On Hand*): choose the unit. The dropdown only lists units sharing the product unit's reference (`uom.uom._has_common_reference`): for lb, g, kg, oz, ton and any bag or pallet defined in lb; for Units, Pack of 6. The product unit itself and units without a conversion are refused on save.

## Where it shows

| Document | Screen | Printed |
|---|---|---|
| Sales order line | *Secondary* column (optional *Secondary Qty* number column) | Quotation / Order |
| Purchase order line | *Secondary* column (optional *Secondary Qty* number column) | Request for Quotation, Purchase Order |
| Transfer (stock move) | *Secondary Demand* and *Secondary Quantity* columns | Delivery Slip, Picking Operations |
| Manufacturing order | *Secondary Qty* on the form, *Secondary* column in the list | Production Order (product and components) |
| Inventory → Reporting → Stock | *On Hand (Secondary)*, optional *Free to Use (Secondary)* | — |
| Inventory → Reporting → Locations | *On Hand (Secondary)* per quant (location, lot, package) | — |

On printed documents the secondary line is skipped when Odoo already prints that unit in the same cell, for example when the line is entered in *Bag* or the delivery shows its packaging.

## Technical notes

- Product field: `product.template.incipient_secondary_uom_id`. The domain uses the computed `incipient_allowed_uom_ids`, the units sharing the product unit's reference.
- Conversion: `product.product._incipient_secondary_qty(qty, uom)` uses the standard `uom.uom._compute_quantity(round=False)`. `_incipient_format_qty()` formats e.g. `40.00 Bag (50 lb)`.
- Stored fields:
  - `incipient_secondary_qty` and the related `incipient_secondary_uom_id` on `sale.order.line`, `purchase.order.line`, `mrp.production` and `stock.move`;
  - `incipient_secondary_quantity` (done quantity) on `stock.move` only.
  
  They are recomputed when a product's secondary unit changes. `stock.move.line` has a non-stored `incipient_secondary_qty`.
- Stock reports: non-stored `product.product.incipient_secondary_qty_available_display` / `incipient_secondary_free_qty_display` (follow the report's location/warehouse context) and `stock.quant.incipient_secondary_display`.
- A `pre_init_hook` creates the stored columns empty, so installing on a large database does not recompute every existing order line and stock move.
- Reports use one QWeb snippet, `incipient_dual_uom.report_secondary_qty`. It prints under the main quantity with the CSS class `o_incipient_secondary_qty`.
- Store cover: `static/description/banner.gif`, declared in the manifest `images`. It's the animated image shown on the Apps Store kanban card instead of the icon.

## Store listing assets

- `static/description/index.html`: store description page in the Incipient template. It has 7 walkthrough steps, 9 features and 10 FAQs.
- `static/description/banner.gif`: the animated 600×300 cover on the Apps Store kanban card, declared in the manifest `images`. All Incipient apps use this size.
- `static/description/assets/screenshots/step_1.png` to `step_7.png`:
  1. Units & Packagings, *Bag (50 lb)* = 50 lb
  2. Product form: *Secondary Unit* below *Quantity On Hand*, with the filtered dropdown
  3. Sales order: *Secondary* column
  4. Purchase order: *Secondary* column
  5. Manufacturing order: *Secondary Qty*
  6. Inventory → Reporting → Stock: *On Hand (Secondary)*
  7. Delivery slip printed in both units
- Company assets, copied unchanged from the Incipient apps repo:
  - `icon.png`: the company app icon
  - `incipient-corp.png`: the company logo in the page header, and in white in the footer
  - `index_file.css`: Bootstrap 5.3 for local preview only. apps.odoo.com strips the `<link>` and uses its own Bootstrap.

## Tests

```bash
./odoo-bin -d <db> -i incipient_dual_uom --test-enable --test-tags=/incipient_dual_uom --stop-after-init
```

The 10 tests cover:
- the unit dropdown and its validation;
- sales and purchase lines;
- transfers and move lines;
- manufacturing orders;
- every printed report, including no duplicate line when the order is entered in the secondary unit;
- recomputation when the secondary unit changes;
- the *Stock* and *Locations* reports and the field's place on the *General Information* tab.

## Support

Incipient Corp · http://www.incipientcorp.com · support@incipientcorp.com
