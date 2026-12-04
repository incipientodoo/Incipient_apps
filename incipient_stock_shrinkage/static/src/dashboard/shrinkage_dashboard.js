import { Component, onWillStart, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { formatFloat } from "@web/core/utils/numbers";

const { DateTime } = luxon;

const PERIODS = [
    { key: "this_month", label: _t("This Month") },
    { key: "last_month", label: _t("Last Month") },
    { key: "this_quarter", label: _t("This Quarter") },
    { key: "this_year", label: _t("This Year") },
    { key: "last_12", label: _t("Last 12 Months") },
];

function periodBounds(key) {
    const today = DateTime.local();
    switch (key) {
        case "last_month": {
            const d = today.minus({ months: 1 });
            return [d.startOf("month"), d.endOf("month")];
        }
        case "this_quarter":
            return [today.startOf("quarter"), today.endOf("quarter")];
        case "this_year":
            return [today.startOf("year"), today.endOf("year")];
        case "last_12":
            return [today.minus({ months: 11 }).startOf("month"), today.endOf("month")];
        default:
            return [today.startOf("month"), today.endOf("month")];
    }
}

export class ShrinkageDashboard extends Component {
    static template = "incipient_stock_shrinkage.ShrinkageDashboard";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.actionService = useService("action");
        this.periods = PERIODS;
        const [from, to] = periodBounds("this_month");
        this.state = useState({
            period: "this_month",
            dateFrom: from.toISODate(),
            dateTo: to.toISODate(),
            data: null,
            loading: true,
        });
        this.sections = [
            { key: "by_reason", title: _t("By Reason"), field: "reason_id", icon: "fa-tags" },
            { key: "by_location", title: _t("By Location"), field: "location_id", icon: "fa-map-marker" },
            { key: "by_product", title: _t("Top Products"), field: "product_id", icon: "fa-cube" },
            { key: "by_category", title: _t("By Product Category"), field: "categ_id", icon: "fa-sitemap" },
            { key: "by_user", title: _t("By User (Applied)"), field: "applied_by_id", icon: "fa-user" },
            { key: "by_counter", title: _t("By User (Counted)"), field: "counted_by_id", icon: "fa-user-o" },
        ];
        onWillStart(() => this.load());
    }

    async load() {
        this.state.loading = true;
        this.state.data = await this.orm.call("stock.shrinkage.report", "get_dashboard_data", [
            this.state.dateFrom,
            this.state.dateTo,
        ]);
        this.state.loading = false;
    }

    async selectPeriod(key) {
        const [from, to] = periodBounds(key);
        Object.assign(this.state, { period: key, dateFrom: from.toISODate(), dateTo: to.toISODate() });
        await this.load();
    }

    async onDateChange(field, ev) {
        if (!ev.target.value) {
            return;
        }
        this.state[field] = ev.target.value;
        this.state.period = "custom";
        await this.load();
    }

    money(value) {
        const currency = this.state.data.currency;
        const amount = formatFloat(value || 0, { digits: [false, currency.digits] });
        return currency.position === "before" ? `${currency.symbol} ${amount}` : `${amount} ${currency.symbol}`;
    }

    percent(value) {
        return `${formatFloat(value || 0, { digits: [false, 2] })} %`;
    }

    barWidth(row, rows) {
        const max = Math.max(...rows.map((r) => Math.max(r.loss, r.gain)), 0);
        return max ? Math.round((row.loss / max) * 100) : 0;
    }

    gainWidth(row, rows) {
        const max = Math.max(...rows.map((r) => Math.max(r.loss, r.gain)), 0);
        return max ? Math.round((row.gain / max) * 100) : 0;
    }

    trendHeight(value) {
        const max = Math.max(...this.state.data.trend.map((t) => Math.max(t.loss, t.gain)), 0);
        return max ? Math.max(Math.round((value / max) * 100), value ? 2 : 0) : 0;
    }

    openAnalysis(extraDomain = [], name = _t("Shrinkage Analysis"), groupBy = false) {
        const context = groupBy ? { group_by: [groupBy] } : {};
        this.actionService.doAction({
            type: "ir.actions.act_window",
            name,
            res_model: "stock.shrinkage.report",
            views: [
                [false, "list"],
                [false, "pivot"],
                [false, "graph"],
            ],
            domain: [...this.state.data.domain, ...extraDomain],
            context,
        });
    }

    openRow(section, row) {
        this.openAnalysis([[section.field, "=", row.id]], `${section.title}: ${row.name}`);
    }

    openApprovals() {
        this.actionService.doAction("incipient_stock_shrinkage.action_stock_adjustment_approval");
    }
}

registry.category("actions").add("incipient_stock_shrinkage.dashboard", ShrinkageDashboard);
