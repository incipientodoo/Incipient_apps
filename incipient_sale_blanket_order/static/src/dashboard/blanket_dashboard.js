import { Component, onWillStart, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { formatFloat } from "@web/core/utils/numbers";

export class BlanketDashboard extends Component {
    static template = "incipient_sale_blanket_order.BlanketDashboard";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.actionService = useService("action");
        this.state = useState({ data: null });
        onWillStart(() => this.load());
    }

    async load() {
        this.state.data = await this.orm.call("sale.blanket.order", "get_dashboard_data", []);
    }

    qty(value) {
        return formatFloat(value || 0, { digits: [false, 0] });
    }

    money(value) {
        const currency = this.state.data.currency;
        const amount = formatFloat(value || 0, { digits: [false, currency.digits] });
        return currency.position === "before" ? `${currency.symbol} ${amount}` : `${amount} ${currency.symbol}`;
    }

    pct(value) {
        return Math.max(0, Math.min(100, Math.round(value || 0)));
    }

    stateLabel(state) {
        return state === "to_approve" ? _t("To Approve") : _t("Scheduled");
    }

    openAgreements(domain = [], name = _t("Sales Agreements")) {
        this.actionService.doAction({
            type: "ir.actions.act_window",
            name,
            res_model: "sale.blanket.order",
            views: [
                [false, "list"],
                [false, "kanban"],
                [false, "form"],
            ],
            domain,
        });
    }

    openAgreement(id) {
        this.actionService.doAction({
            type: "ir.actions.act_window",
            res_model: "sale.blanket.order",
            res_id: id,
            views: [[false, "form"]],
        });
    }

    openReleases(filter) {
        this.actionService.doAction("incipient_sale_blanket_order.action_sale_blanket_order_schedule", {
            additionalContext: { search_default_open: 0, [`search_default_${filter}`]: 1 },
        });
    }

    openForecast() {
        this.actionService.doAction("incipient_sale_blanket_order.action_server_blanket_forecast");
    }

    openBalances() {
        this.actionService.doAction("incipient_sale_blanket_order.action_sale_blanket_order_line_analysis");
    }
}

registry.category("actions").add("incipient_sale_blanket_order.dashboard", BlanketDashboard);
