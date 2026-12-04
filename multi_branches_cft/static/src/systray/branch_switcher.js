import { Component, onWillStart, useState } from "@odoo/owl";
import { Dropdown } from "@web/core/dropdown/dropdown";
import { DropdownItem } from "@web/core/dropdown/dropdown_item";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { browser } from "@web/core/browser/browser";
import { user } from "@web/core/user";

export class OperatingBranchSwitcher extends Component {
    static template = "multi_branches_cft.OperatingBranchSwitcher";
    static components = { Dropdown, DropdownItem };
    static props = {};

    setup() {
        this.orm = useService("orm");
        this.state = useState({ current: false, branches: [] });
        onWillStart(async () => {
            const data = await this.orm.call("res.users", "get_operating_branch_switcher_data", []);
            Object.assign(this.state, data);
        });
    }

    get currentName() {
        const branch = this.state.branches.find((b) => b.id === this.state.current);
        return branch ? branch.name : "—";
    }

    async switchBranch(branchId) {
        if (branchId === this.state.current) {
            return;
        }
        await this.orm.call("res.users", "switch_operating_branch", [branchId]);
        browser.location.reload();
    }
}

export const systrayItem = {
    Component: OperatingBranchSwitcher,
    isDisplayed: () => user.hasGroup("multi_branches_cft.group_multi_branch"),
};

registry.category("systray").add("OperatingBranchSwitcher", systrayItem, { sequence: 2 });
