from odoo import api, fields, models


class MaintenanceEquipment(models.Model):
    _inherit = 'maintenance.equipment'

    disruption_workcenter_id = fields.Many2one(
        'mrp.workcenter', string='Production Work Center', check_company=True, index='btree_not_null',
        help='Work center made unavailable while this equipment is under maintenance.')
    disruption_native_workcenter = fields.Boolean(compute='_compute_disruption_native_workcenter')

    def _compute_disruption_native_workcenter(self):
        """Flag whether Odoo Enterprise already links equipment to work centers, to hide our own field."""
        # Odoo Enterprise (mrp_maintenance) links equipment and requests to work centers itself.
        native = 'workcenter_id' in self._fields
        for equipment in self:
            equipment.disruption_native_workcenter = native


class MaintenanceRequest(models.Model):
    _inherit = 'maintenance.request'

    disruption_workcenter_id = fields.Many2one(
        'mrp.workcenter', string='Affected Work Center', compute='_compute_disruption_workcenter_id')
    disruption_native_workcenter = fields.Boolean(compute='_compute_disruption_workcenter_id')

    @api.depends('equipment_id')
    def _compute_disruption_workcenter_id(self):
        """Show the work center the request makes unavailable and whether Enterprise provides that link."""
        native = 'workcenter_id' in self._fields
        for request in self:
            request.disruption_workcenter_id = request._get_disruption_workcenter()
            request.disruption_native_workcenter = native

    def _get_disruption_workcenter(self):
        """Work center blocked by the request: the one set on the request (Enterprise), else the
        work center of the equipment."""
        self.ensure_one()
        if 'workcenter_id' in self._fields and self.workcenter_id:
            return self.workcenter_id
        equipment = self.equipment_id
        if 'workcenter_id' in equipment._fields and equipment.workcenter_id:
            return equipment.workcenter_id
        return equipment.disruption_workcenter_id

    @api.model_create_multi
    def create(self, vals_list):
        """Create the requests, then record a maintenance disruption for those that block a work center."""
        requests = super().create(vals_list)
        requests._register_maintenance_disruption()
        return requests

    def write(self, vals):
        """Record a maintenance disruption again when the downtime window, work center or stage changes."""
        res = super().write(vals)
        if {'schedule_date', 'schedule_end', 'equipment_id', 'workcenter_id', 'stage_id', 'archive'} & set(vals):
            self._register_maintenance_disruption()
        return res

    def _register_maintenance_disruption(self):
        """FR-02: maintenance makes a work center unavailable for a period."""
        Event = self.env['mrp.disruption.event']
        now = fields.Datetime.now()
        for request in self:
            if request.archive or request.stage_id.done or not request.schedule_date or not request.schedule_end:
                continue
            if request.schedule_end <= now or request.schedule_end <= request.schedule_date:
                continue
            workcenter = request._get_disruption_workcenter()
            if not workcenter:
                continue
            company = request.company_id or workcenter.company_id or self.env.company
            Event._register_disruption({
                'event_type': 'maintenance',
                'company_id': company.id,
                'description': self.env._(
                    'Maintenance: %(wc)s down %(start)s → %(end)s (%(request)s)',
                    wc=workcenter.display_name, request=request.name,
                    start=Event._format_date(request.schedule_date, with_time=True, company=company),
                    end=Event._format_date(request.schedule_end, with_time=True, company=company)),
                'source_document': request.name,
                'source_model': 'maintenance.request',
                'source_res_id': request.id,
                'maintenance_request_id': request.id,
                'workcenter_id': workcenter.id,
                'downtime_start': request.schedule_date,
                'downtime_end': request.schedule_end,
            }, source_key=f'maintenance:{request.id}',
                variant=f'{workcenter.id}:{request.schedule_date}>{request.schedule_end}')
