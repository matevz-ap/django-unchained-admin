"use strict";
/* Change forms: tabs, conditional fields, a save bar on one line, and a warning before losing unsaved changes. */
(() => {
    const form = document.querySelector(".change-form #content-main > form, #changelist-form");
    if (!form) return;
    const editableList = form.id === "changelist-form";
    const TAB_KEY = "unchained:tab";

    /* ---- Tabs: fieldsets and inlines with the class "tab", and "tab-section" for more fieldsets in one ---- */
    function setUpTabs() {
        const tabs = [];
        let current = null; // the tab that sections are added to
        for (const section of form.querySelectorAll(".module:is(.tab, .tab-section)")) {
            const group = section.closest(".inline-group");
            const heading = section.querySelector(
                [":scope > ", ":scope > details > summary > "]
                    .map((path) => path + (group ? ".inline-heading" : ".fieldset-heading")).join(),
            );
            section.classList.add("tab-ready");
            if (!section.matches(".tab")) {
                if (current && !group) current.panels.push(section);
                continue;
            }
            current = null;
            // Without a name there is nothing to click on; and an inline's own fieldsets stay in it.
            if (!heading) continue;
            const details = section.querySelector(":scope > details");
            if (details) details.open = true;
            current = { panels: [group ?? section], section, title: heading.textContent.trim() };
            tabs.push(current);
        }
        if (tabs.length < 2) return;

        const list = document.createElement("div");
        list.className = "tabs";
        list.setAttribute("role", "tablist");
        function select(selected) {
            for (const { button, panels } of tabs) {
                const active = button === selected;
                button.setAttribute("aria-selected", active);
                button.tabIndex = active ? 0 : -1;
                for (const panel of panels) panel.hidden = !active;
            }
        }
        for (const [index, tab] of tabs.entries()) {
            tab.panels.forEach((panel, part) => { panel.id ||= `tab-panel-${index}-${part}`; });
            tab.section.classList.add("in-tab"); // the tab replaces its heading
            const button = document.createElement("button");
            button.type = "button";
            button.setAttribute("role", "tab");
            button.setAttribute("aria-controls", tab.panels.map((panel) => panel.id).join(" "));
            button.dataset.title = button.textContent = tab.title;
            tab.errors = tab.panels.reduce((sum, panel) => sum + panel.querySelectorAll(".errorlist").length, 0);
            if (tab.errors) {
                const badge = document.createElement("span");
                badge.className = "badge";
                badge.dataset.color = "red";
                badge.textContent = tab.errors;
                button.append(badge);
            }
            tab.button = button;
            list.append(button);
        }
        list.addEventListener("click", (event) => {
            const button = event.target.closest("button");
            if (button) select(button);
        });
        list.addEventListener("keydown", (event) => {
            const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
            if (!step) return;
            event.preventDefault();
            const direction = document.documentElement.dir === "rtl" ? -step : step;
            const index = tabs.findIndex(({ button }) => button === document.activeElement);
            const next = tabs[(index + direction + tabs.length) % tabs.length].button;
            select(next);
            next.focus();
        });
        tabs[0].panels[0].before(list);

        // "Save and continue editing" comes back to the same tab.
        let remembered = null;
        try {
            remembered = sessionStorage.getItem(TAB_KEY);
            sessionStorage.removeItem(TAB_KEY);
        } catch { /* storage blocked */ }
        const first = tabs.find((tab) => tab.errors)
            ?? tabs.find((tab) => tab.title === remembered)
            ?? tabs[0];
        select(first.button);
        form.addEventListener("submit", (event) => {
            if (event.submitter?.name !== "_continue") return;
            try {
                sessionStorage.setItem(TAB_KEY, list.querySelector("[aria-selected=true]").dataset.title);
            } catch { /* storage blocked */ }
        });
    }

    /* ---- Conditional fields ---- */
    function setUpConditions({ fields, values }) {
        function valuesOf(name) {
            if (name in values) return values[name]; // read-only
            const escaped = CSS.escape(name);
            // Dates with a time are two inputs, name_0 and name_1.
            const inputs = form.querySelectorAll(`[name="${escaped}"], [name="${escaped}_0"]`);
            return [...inputs].flatMap((input) => {
                if (input.matches("[type=checkbox], [type=radio]")) return input.checked ? [input.value] : [];
                if (input.matches("select")) return [...input.selectedOptions].map((option) => option.value);
                return [input.value];
            }).filter(Boolean);
        }
        function matches(name, accepted) {
            const current = valuesOf(name);
            // Selects for a nullable boolean have these values.
            const filled = current.some((value) => !["false", "unknown"].includes(value));
            return accepted.some((value) => (typeof value === "boolean" ? value === filled : current.includes(value)));
        }
        // The rows of a field: a line of its own, or one of several boxes in a line.
        const rowsOf = (name) => [...form.querySelectorAll(`.field-${CSS.escape(name)}`)]
            .filter((row) => !row.closest(".inline-group"))
            .filter((row, _index, all) => !all.some((other) => other !== row && row.contains(other)))
            .map((row) => row.closest("fieldset:not(.module)") ?? row);
        const targets = Object.entries(fields).map(([name, needed]) => ({ rows: rowsOf(name), needed }));

        function update() {
            for (const { rows, needed } of targets) {
                const shown = Object.entries(needed).every(([name, accepted]) => matches(name, accepted));
                for (const row of rows) {
                    // An error has to be seen to be corrected.
                    row.hidden = !shown && !row.querySelector(".errorlist") && !row.matches(".errors");
                    const line = row.closest(".form-multiline");
                    if (line) line.hidden = [...line.children].every((child) => child.hidden || child.matches(".hidden"));
                }
            }
        }
        update();
        // The calendar changes its input without an event, but does focus it.
        for (const type of ["input", "change", "focusin"]) form.addEventListener(type, update);
    }

    /* ---- Save bar: when it would take more than one line, only "Save" stays outside the menu ---- */
    function keepOnOneLine(row) {
        const menu = row.querySelector(":scope > details.menu");
        const [main, ...others] = row.querySelectorAll(":scope > :is(input, button)");
        if (!menu || !others.length) return;
        const panel = menu.querySelector(".menu-panel");
        main.after(menu);
        function fit() {
            menu.hidden = true;
            menu.open = false;
            menu.after(...others);
            const { bottom } = main.getBoundingClientRect();
            if ([...row.children].every((item) => item.hidden || item.getBoundingClientRect().top < bottom)) return;
            panel.append(...others);
            menu.hidden = false;
        }
        let width = null;
        new ResizeObserver(() => {
            if (row.clientWidth === width) return; // only its height, which fit() itself changes
            width = row.clientWidth;
            fit();
        }).observe(row);
    }

    /* ---- Unsaved changes ---- */
    function warnAboutUnsavedChanges() {
        function snapshot() {
            const state = [];
            for (const element of form.elements) {
                const { name, type } = element;
                if (!name || name === "csrfmiddlewaretoken" || type === "submit") continue;
                if (editableList && !name.startsWith("form-")) continue;
                if (element.matches("select")) {
                    // The two lists of filter_horizontal: what counts is what is in the second.
                    const isMoved = element.id.endsWith("_to") && element.matches(".filtered");
                    const options = isMoved ? element.options : element.selectedOptions;
                    if (!element.id.endsWith("_from")) state.push([name, ...[...options].map((o) => o.value).sort()]);
                } else if (type === "checkbox" || type === "radio") {
                    state.push([name, element.value, element.checked]);
                } else if (type === "file") {
                    state.push([name, element.files.length]);
                } else {
                    state.push([name, element.value]);
                }
            }
            return JSON.stringify(state);
        }
        let saved = null;
        let submitting = false;
        // After Django's own scripts have changed the widgets. A form that comes back with
        // errors has not been saved.
        const start = () => setTimeout(() => {
            saved = document.querySelector("#content .errornote") ? "" : snapshot();
        });
        if (document.readyState === "complete") start();
        else addEventListener("load", start);
        form.addEventListener("submit", (event) => {
            submitting = !editableList || event.submitter?.name === "_save";
        });
        addEventListener("pageshow", () => { submitting = false; }); // back again
        // The second is from sheet.js, before it closes the sheet this form is in.
        for (const type of ["beforeunload", "unchained:close"]) {
            addEventListener(type, (event) => {
                if (!submitting && saved !== null && snapshot() !== saved) event.preventDefault();
            });
        }
    }

    if (document.body.dataset.warnUnsaved !== undefined) warnAboutUnsavedChanges();
    if (editableList) return;
    setUpTabs();
    form.querySelectorAll(".submit-row").forEach(keepOnOneLine);
    if (document.body.dataset.conditions) setUpConditions(JSON.parse(document.body.dataset.conditions));
})();
