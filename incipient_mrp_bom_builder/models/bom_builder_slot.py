from odoo import fields, models


class BomBuilderSlot(models.Model):
    """A position in the BoM that every sellable combination must fill,
    e.g. 'Wood module', 'Light source', 'Rigging kit'."""
    _name = 'bom.builder.slot'
    _description = 'BoM Builder Slot'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    required = fields.Boolean(
        default=True,
        help='If set, the coverage check reports every option combination '
             'that gets no component for this slot.')
    active = fields.Boolean(default=True)
    note = fields.Text()
