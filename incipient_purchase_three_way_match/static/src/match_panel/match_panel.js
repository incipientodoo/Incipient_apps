import { Component, onMounted, onPatched, onWillUnmount, useRef, useState } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardWidgetProps } from "@web/views/widgets/standard_widget_props";

const STORAGE_KEY = "incipient_three_way_match_panel_collapsed";
const WIDE_SCREEN = 1200;

function readCollapsed() {
    try {
        const value = browser.localStorage.getItem(STORAGE_KEY);
        if (value !== null) {
            return value === "1";
        }
    } catch {
        // storage not available: use the default below
    }
    return browser.innerWidth < WIDE_SCREEN;
}

function writeCollapsed(value) {
    try {
        browser.localStorage.setItem(STORAGE_KEY, value ? "1" : "0");
    } catch {
        // storage not available: the state is only kept for this page
    }
}

/**
 * Right-side panel of the vendor bill form comparing, for each bill line, the purchase order, the receipts
 * and previous bills, with the open three-way match exceptions and their resolution.
 */
export class ThreeWayMatchPanel extends Component {
    static template = "incipient_purchase_three_way_match.ThreeWayMatchPanel";
    static props = { ...standardWidgetProps };

    setup() {
        this.action = useService("action");
        this.orm = useService("orm");
        this.root = useRef("root");
        // "showExcluded": the user opened the panel on a bill excluded from matching (kept for this form only).
        this.state = useState({ collapsed: readCollapsed(), showExcluded: false, top: 0 });
        this.onResize = () => this.updateLayout();
        onMounted(() => {
            browser.addEventListener("resize", this.onResize);
            this.updateLayout();
        });
        onPatched(() => this.updateLayout());
        onWillUnmount(() => {
            browser.removeEventListener("resize", this.onResize);
            this.content?.classList.remove("o_twm_panel_open");
        });
    }

    get data() {
        return this.props.record.data.match_panel_data || {};
    }

    get visible() {
        return Boolean(this.data.visible);
    }

    get content() {
        return this.root.el?.closest(".o_content");
    }

    updateLayout() {
        const content = this.content;
        if (!content) {
            return;
        }
        const top = Math.max(0, Math.round(content.getBoundingClientRect().top));
        if (top !== this.state.top) {
            this.state.top = top;
        }
        const open = this.visible && !this.isCollapsed && browser.innerWidth >= WIDE_SCREEN;
        content.classList.toggle("o_twm_panel_open", open);
    }

    get panelStyle() {
        return `top: ${this.state.top}px;`;
    }

    get isCollapsed() {
        // Bills excluded from matching (no purchase order lines) only show the tab unless opened on purpose.
        return this.data.applicable ? this.state.collapsed : !this.state.showExcluded;
    }

    toggle() {
        if (!this.data.applicable) {
            this.state.showExcluded = !this.state.showExcluded;
            return;
        }
        this.state.collapsed = !this.state.collapsed;
        writeCollapsed(this.state.collapsed);
    }

    async ensureSaved() {
        const record = this.props.record;
        if (record.isNew || record.dirty) {
            const saved = await record.save();
            if (!saved) {
                return false;
            }
        }
        return Boolean(record.resId);
    }

    async callAndReload(method, args = []) {
        if (!(await this.ensureSaved())) {
            return;
        }
        const record = this.props.record;
        const result = await this.orm.call("account.move", method, [[record.resId], ...args]);
        if (result && typeof result === "object" && result.type) {
            await this.action.doAction(result, { onClose: () => record.load() });
        } else {
            await record.load();
        }
    }

    onResolve() {
        return this.callAndReload("action_match_resolve");
    }

    onRecheck() {
        return this.callAndReload("action_match_recheck");
    }

    async onOpenException(exceptionId) {
        const record = this.props.record;
        await this.action.doAction(
            {
                type: "ir.actions.act_window",
                res_model: "purchase.match.exception",
                res_id: exceptionId,
                views: [[false, "form"]],
                target: "new",
            },
            { onClose: () => record.load() }
        );
    }

    statusIcon(state) {
        return state === "matched" ? "fa-check-circle" : "fa-exclamation-triangle";
    }

    variance(sign) {
        if (sign > 0) {
            return "text-danger";
        }
        if (sign < 0) {
            return "text-success";
        }
        return "text-muted";
    }
}

export const threeWayMatchPanel = {
    component: ThreeWayMatchPanel,
    fieldDependencies: [{ name: "match_panel_data", type: "json" }],
};

registry.category("view_widgets").add("three_way_match_panel", threeWayMatchPanel);
