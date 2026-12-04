from odoo.tools.sql import column_exists, create_column

# No product has a secondary unit at install time, so the stored secondary quantities are
# all empty: create the columns upfront instead of letting the ORM compute every existing row.
_PRECREATED_COLUMNS = {
    'sale_order_line': ['incipient_secondary_qty', 'incipient_secondary_uom_id'],
    'purchase_order_line': ['incipient_secondary_qty', 'incipient_secondary_uom_id'],
    'mrp_production': ['incipient_secondary_qty', 'incipient_secondary_uom_id'],
    'stock_move': ['incipient_secondary_qty', 'incipient_secondary_quantity', 'incipient_secondary_uom_id'],
}


def pre_init_hook(env):
    """Create the stored secondary quantity columns empty so install does not compute every existing row."""
    for table, columns in _PRECREATED_COLUMNS.items():
        for column in columns:
            if not column_exists(env.cr, table, column):
                create_column(env.cr, table, column, 'int4' if column.endswith('_id') else 'numeric')
