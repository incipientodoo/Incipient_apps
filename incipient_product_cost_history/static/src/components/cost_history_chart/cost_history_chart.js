import { Component, onWillUnmount, useEffect, useRef, useState } from "@odoo/owl";
import { loadBundle } from "@web/core/assets";
import { getColor } from "@web/core/colors/colors";
import { cookie } from "@web/core/browser/cookie";
import { _t } from "@web/core/l10n/translation";
import { formatDate, deserializeDateTime } from "@web/core/l10n/dates";
import { formatFloat } from "@web/core/utils/numbers";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { useRecordObserver } from "@web/model/relational_model/utils";
import { standardWidgetProps } from "@web/views/widgets/standard_widget_props";

/**
 * Cost-over-time chart of the product's cost history (current company), one stepped line per variant.
 */
export class CostHistoryChart extends Component {
    static template = "incipient_product_cost_history.CostHistoryChart";
    static props = { ...standardWidgetProps };

    setup() {
        this.orm = useService("orm");
        this.canvasRef = useRef("canvas");
        this.state = useState({ lines: [], loaded: false });
        this.chart = null;
        this.lastKey = null;

        useRecordObserver(async (record) => {
            const key = `${record.resModel}:${record.resId}:${record.data.cost_history_count}`;
            if (key === this.lastKey) {
                return;
            }
            this.lastKey = key;
            await loadBundle("web.chartjs_lib");
            await this.loadLines(record);
        });
        useEffect(
            () => {
                this.renderChart();
            },
            () => [this.state.lines, this.state.loaded]
        );
        onWillUnmount(() => this.chart?.destroy());
    }

    async loadLines(record) {
        if (!record.resId) {
            this.state.lines = [];
            this.state.loaded = true;
            return;
        }
        this.state.lines = await this.orm.call(record.resModel, "get_cost_history_chart_data", [
            [record.resId],
        ]);
        this.state.loaded = true;
    }

    get isEmpty() {
        return this.state.loaded && !this.state.lines.length;
    }

    /**
     * One label per day with changes; each variant carries its cost forward between its own changes.
     * A leading "start" point shows the cost before the first change, unless that was the initial cost (0).
     */
    buildData() {
        const lines = this.state.lines;
        const days = [];
        const dayOf = new Map();
        for (const line of lines) {
            const day = formatDate(deserializeDateTime(line.date));
            if (days[days.length - 1] !== day) {
                days.push(day);
            }
            dayOf.set(line.id, days.length - 1);
        }
        const products = [];
        for (const line of lines) {
            if (!products.find((p) => p[0] === line.product_id[0])) {
                products.push(line.product_id);
            }
        }
        const firstOf = (product) => lines.find((l) => l.product_id[0] === product[0]);
        const withStart = products.some((p) => firstOf(p).old_cost);
        const labels = withStart ? [_t("Start"), ...days] : [...days];
        const offset = withStart ? 1 : 0;
        const scheme = cookie.get("color_scheme");
        const datasets = products.map((product, index) => {
            const own = lines.filter((l) => l.product_id[0] === product[0]);
            const data = new Array(labels.length).fill(null);
            if (withStart && own[0].old_cost) {
                data[0] = own[0].old_cost;
            }
            for (const line of own) {
                data[dayOf.get(line.id) + offset] = line.new_cost;
            }
            // carry the cost forward over the days the variant did not change
            for (let i = 1; i < data.length; i++) {
                if (data[i] === null && data[i - 1] !== null) {
                    data[i] = data[i - 1];
                }
            }
            const color = getColor(index, scheme);
            return {
                label: product[1],
                data,
                stepped: "before",
                borderColor: color,
                backgroundColor: color,
                pointRadius: 3,
                borderWidth: 2,
                fill: false,
            };
        });
        return { labels, datasets };
    }

    renderChart() {
        if (this.chart) {
            this.chart.destroy();
            this.chart = null;
        }
        if (!this.canvasRef.el || !this.state.lines.length || !window.Chart) {
            return;
        }
        const data = this.buildData();
        this.chart = new window.Chart(this.canvasRef.el, {
            type: "line",
            data,
            options: {
                maintainAspectRatio: false,
                animation: false,
                plugins: {
                    legend: { display: data.datasets.length > 1, position: "bottom" },
                    tooltip: {
                        callbacks: {
                            title: (items) => items[0].label,
                            label: (item) =>
                                `${item.dataset.label}: ${formatFloat(item.parsed.y, { digits: [16, 2] })}`,
                        },
                    },
                },
                scales: {
                    x: { ticks: { maxRotation: 0, autoSkip: true, maxTicksLimit: 8 } },
                    y: { beginAtZero: false, title: { display: true, text: _t("Cost") } },
                },
            },
        });
    }
}

export const costHistoryChart = {
    component: CostHistoryChart,
    fieldDependencies: [{ name: "cost_history_count", type: "integer" }],
};

registry.category("view_widgets").add("cost_history_chart", costHistoryChart);
