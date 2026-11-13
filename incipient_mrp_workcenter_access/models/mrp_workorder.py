# -*- coding: utf-8 -*-

from odoo import models, api
from odoo.exceptions import AccessError

class MrpWorkorder(models.Model):
    _inherit = 'mrp.workorder'

    def _check_workcenter_access(self):
        if self.env.user.has_group('mrp.group_mrp_manager'):
            return True
            
        if not self.env.user.has_group('mrp_workorder.group_mrp_wo_shop_floor'):
            return True

        for workorder in self:
            if not workorder.workcenter_id or workorder.workcenter_id.id not in self.env.user.workcenter_ids.ids:
                wc_name = workorder.workcenter_id.name if workorder.workcenter_id else 'None'
                raise AccessError(
                    f"You are not authorized to perform operations on the work order '{workorder.name}' "
                    f"because it is assigned to Work Center '{wc_name}', "
                    "which is not in your assigned Work Centers."
                )

    def button_start(self):
        self._check_workcenter_access()
        return super(MrpWorkorder, self).button_start()

    def button_pending(self):
        self._check_workcenter_access()
        return super(MrpWorkorder, self).button_pending()

    def button_finish(self):
        self._check_workcenter_access()
        return super(MrpWorkorder, self).button_finish()

    def record_production(self):
        self._check_workcenter_access()
        return super(MrpWorkorder, self).record_production()

    def action_mark_as_done(self):
        self._check_workcenter_access()
        return super(MrpWorkorder, self).action_mark_as_done()

    def write(self, vals):
        if self.env.user.has_group('mrp_workorder.group_mrp_wo_shop_floor') and not self.env.user.has_group('mrp.group_mrp_manager'):
            # Any write operation by a shop floor operator on an unauthorized work order is blocked.
            self._check_workcenter_access()
        return super(MrpWorkorder, self).write(vals)

