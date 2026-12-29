"use strict";
/* Theme behaviour. Listeners sit on the document, so they outlive the <main> htmx swaps. */
(() => {
    const store = {
        get(key) {
            try { return localStorage.getItem(key); } catch { return null; }
        },
        set(key, value) {
            try {
                if (value) localStorage.setItem(key, value);
                else localStorage.removeItem(key);
            } catch { /* storage blocked: the state just isn't remembered */ }
        },
    };
    const root = document.documentElement;
    // For sheet.js, if this page is in a sheet: "load" would wait for every image.
    document.addEventListener("DOMContentLoaded", () => {
        window.frameElement?.dispatchEvent(new CustomEvent("unchained:ready"));
    });
    const palette = () => document.getElementById("palette");
    /* For state the server renders, so there is no flash. An empty value removes the cookie. */
    function setCookie(name, value) {
        document.cookie = `${name}=${value}; path=/; samesite=lax; max-age=${value ? 31536000 : 0}`;
    }

    /* ---- Theme: stored in a cookie so the server renders it, with no flash ---- */
    function setTheme(theme) {
        if (theme === "system") delete root.dataset.theme;
        else root.dataset.theme = theme;
        setCookie("unchained_theme", theme);
        markTheme();
    }
    function markTheme() {
        for (const button of document.querySelectorAll("[data-set-theme]")) {
            button.setAttribute("aria-pressed", button.dataset.setTheme === (root.dataset.theme || "system"));
        }
    }
    markTheme();

    /* ---- Sidebar with only its icons: a cookie too, for the same reason ---- */
    function toggleCollapsed(button) {
        const collapsed = root.dataset.sidebar !== "collapsed";
        if (collapsed) root.dataset.sidebar = "collapsed";
        else delete root.dataset.sidebar;
        setCookie("unchained_sidebar", collapsed ? "collapsed" : "");
        const menu = button.closest("details.menu");
        if (menu) {
            menu.open = false;
            menu.querySelector("summary").focus();
        }
    }

    /* ---- Collapsible sidebar sections: a cookie as well ---- */
    document.addEventListener("click", (event) => {
        const button = event.target.closest(".nav-section h2 button");
        if (!button) return;
        const closed = button.closest(".nav-section").classList.toggle("closed");
        button.setAttribute("aria-expanded", !closed);
        const sections = [...document.querySelectorAll(".nav-section.closed")];
        setCookie("unchained_closed_sections", sections.map((item) => encodeURIComponent(item.dataset.title)).join("&"));
    });

    function openPalette() {
        const dialog = palette();
        if (dialog && !dialog.open) {
            dialog.dispatchEvent(new CustomEvent("palette-open"));
            dialog.showModal();
        }
    }

    document.addEventListener("click", (event) => {
        for (const menu of document.querySelectorAll("details.menu[open]")) {
            if (!menu.contains(event.target)) menu.open = false;
        }
        const target = event.target.closest("[data-set-theme], [data-open-palette], [data-toggle-sidebar], [data-collapse-sidebar]");
        if (target?.dataset.setTheme !== undefined) setTheme(target.dataset.setTheme);
        else if (target?.dataset.openPalette !== undefined) openPalette();
        else if (target?.dataset.collapseSidebar !== undefined) toggleCollapsed(target);

        const button = event.target.closest(".row-toggle button, .panel-error button");
        if (button?.matches(".row-toggle button")) togglePanels(button);
        else if (button) loadPanel(button.closest("[data-panel]"));

        const sidebar = document.getElementById("sidebar");
        if (target?.dataset.toggleSidebar !== undefined) sidebar?.classList.toggle("open");
        else if (sidebar && !sidebar.contains(event.target)) sidebar.classList.remove("open");
    });

    document.addEventListener("keydown", (event) => {
        if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
            event.preventDefault();
            openPalette();
        } else if (event.key === "Escape") {
            const menu = document.querySelector("details.menu[open]");
            if (menu) {
                menu.open = false;
                menu.querySelector("summary").focus();
            }
        }
    });

    /* ---- Filters with a form ---- */
    document.addEventListener("toggle", (event) => {
        if (!event.target.matches("details.menu.filter[open]")) return;
        const panel = event.target.querySelector(".menu-panel");
        panel.style.translate = "";
        const { left, right } = panel.getBoundingClientRect();
        const space = root.clientWidth - 8;
        if (right > space) panel.style.translate = `${space - right}px`;
        else if (left < 8) panel.style.translate = `${8 - left}px`;
        event.target.querySelector(".filter-form input:not([type=hidden])")?.focus();
    }, true); // toggle doesn't bubble
    document.addEventListener("change", (event) => {
        // An autocomplete has nothing to apply: choosing something is enough.
        if (event.target.matches(".filter-form select")) event.target.form.requestSubmit();
    });
    document.addEventListener("formdata", (event) => {
        if (!event.target.matches(".filter-form")) return;
        const { formData } = event;
        for (const name of new Set(formData.keys())) {
            if (!formData.getAll(name).some(Boolean)) formData.delete(name); // tidier links
        }
    });

    /* ---- The panel with all filters ---- */
    const filterPanel = () => document.getElementById("filter-panel");
    const sectionsOf = (panel) => [...panel.querySelectorAll("details.filter")];
    // Recognizes a control in the next version of the panel.
    const controlKey = (element) => [
        element.tagName, element.name, element.type === "checkbox" && element.value, element.textContent.trim(),
    ].join("|");
    let panelState = null; // of the open panel, while htmx replaces it

    function openFilterPanel(state) {
        const panel = filterPanel();
        const body = panel.querySelector(".filter-sections");
        const template = panel.querySelector("template");
        const content = document.createDocumentFragment();
        // Without a template the toolbar has every filter, but phones don't show them there.
        content.append(...[...(template?.content ?? document).querySelectorAll(
            template ? "details.filter" : "#changelist-filter > details.filter",
        )].map((filter) => document.importNode(filter, true)));
        for (const element of content.querySelectorAll("[id], label[for]")) {
            // The toolbar may have the same filter.
            if (element.id) element.id = `panel-${element.id}`;
            if (element.htmlFor && element.matches("label")) element.htmlFor = `panel-${element.htmlFor}`;
        }
        for (const section of content.querySelectorAll("details.filter")) {
            section.classList.remove("menu");
            section.open = !state?.closed.includes(section.dataset.filterTitle);
            // Checking a second box quickly sends both, instead of waiting for the first.
            section.querySelector(".filter-form")?.setAttribute("hx-sync", "this:replace");
        }
        body.replaceChildren(content);
        htmx.process(body);
        panel.classList.toggle("reopened", Boolean(state));
        panel.showModal();
        if (!state) return;
        const section = sectionsOf(panel).find((item) => item.dataset.filterTitle === state.section);
        const control = [...(section?.querySelectorAll("a, button, input, summary") ?? [])]
            .find((element) => controlKey(element) === state.control);
        (control ?? section?.querySelector("summary"))?.focus({ preventScroll: true });
        body.scrollTop = state.scroll;
    }
    document.addEventListener("click", (event) => {
        if (event.target.closest(".more-filters")) openFilterPanel();
        else if (event.target.id === "filter-panel" || event.target.closest("#filter-panel [data-close]")) {
            filterPanel().close(); // the backdrop or the button
        }
    });
    document.addEventListener("change", (event) => {
        const { target } = event;
        if (!target.matches("#filter-panel .filter-options input")) return;
        if (target.closest("[hx-boost\\:inherited]")) target.form.requestSubmit();
    });
    document.addEventListener("htmx:before:request", (event) => {
        const source = event.target;
        // The other filters' links and forms don't know about this change yet.
        const panel = source.closest?.("#filter-panel");
        if (panel) for (const section of sectionsOf(panel)) section.inert = !section.contains(source);
    });
    document.addEventListener("htmx:before:swap", () => {
        const panel = filterPanel();
        if (!panel?.open) return;
        const focused = panel.contains(document.activeElement) ? document.activeElement : null;
        panelState = {
            scroll: panel.querySelector(".filter-sections").scrollTop,
            closed: sectionsOf(panel).filter((item) => !item.open).map((item) => item.dataset.filterTitle),
            section: focused?.closest("details.filter")?.dataset.filterTitle,
            control: focused && controlKey(focused),
        };
    });
    document.addEventListener("htmx:after:swap", () => {
        if (panelState && filterPanel() && !filterPanel().open) openFilterPanel(panelState);
        panelState = null;
    });

    /* ---- Exact count for the current search and filters ---- */
    document.addEventListener("click", async (event) => {
        const button = event.target.closest("button[data-count]");
        if (!button || button.disabled) return;
        const buttons = button.closest("#changelist").querySelectorAll("button[data-count]");
        for (const item of buttons) item.disabled = true;
        try {
            const response = await fetch(location.href, { headers: { "X-Unchained": "count" } });
            if (!response.ok || response.redirected) throw new Error();
            const { count, label } = await response.json();
            if (!button.isConnected) return; // the filters have changed
            for (const item of buttons) item.replaceWith(label);
            const total = list()?.querySelector("[data-total]");
            if (total) {
                total.dataset.total = count;
                syncSelection();
            }
        } catch {
            for (const item of buttons) {
                item.disabled = false;
                item.textContent = item.dataset.retry;
            }
        }
    });

    /* ---- Panels below a change list row ---- */
    function togglePanels(button) {
        const row = button.closest("tr");
        const open = button.getAttribute("aria-expanded") !== "true";
        let panels = row.nextElementSibling;
        if (!panels?.matches(".panels")) {
            panels = document.getElementById("row-panels").content.firstElementChild.cloneNode(true);
            row.after(panels);
        }
        button.setAttribute("aria-expanded", open);
        panels.hidden = !open;
        if (!open) return;
        for (const slot of panels.querySelectorAll("[data-panel]:not([data-requested])")) {
            slot.dataset.panel = slot.dataset.panel.replace("__pk__", encodeURIComponent(button.value));
            slot.dataset.requested = "";
            loadPanel(slot);
        }
    }
    async function loadPanel(slot) {
        const error = slot.querySelector(".panel-error");
        error.hidden = true;
        slot.setAttribute("aria-busy", "true");
        // Each slot is its own source: htmx queues requests that share one, and drops some.
        await htmx.ajax("GET", slot.dataset.panel, { source: slot, target: slot, swap: "outerHTML" });
        if (!slot.isConnected) return; // replaced by the content
        slot.removeAttribute("aria-busy");
        error.hidden = false;
    }

    /* ---- htmx: never swap something that isn't the page we asked for ---- */
    document.addEventListener("htmx:before:response", (event) => {
        const { target, request, response } = event.detail.ctx;
        if (target?.dataset?.panel !== undefined) {
            if (response.raw.redirected) location.reload(); // the session expired
            if (response.raw.redirected || response.status >= 400) event.preventDefault();
            return;
        }
        if (target?.id !== "main") return;
        const requested = new URL(request.action, location.href);
        const received = new URL(response.raw.url || requested, location.href);
        // An expired session redirects to the login page; errors have their own page.
        if (received.pathname !== requested.pathname || response.status >= 400) {
            event.preventDefault();
            location.href = requested.href;
        }
    });

    /* ---- htmx: fields in a list send their own value, not every row's ---- */
    let collectFormData;
    htmx.registerExtension("unchained", {
        init(api) { collectFormData = api.collectFormData; },
        htmx_config_request(field, { ctx }) {
            const { form } = ctx.request;
            if (field === form || !form?.matches("[data-own-values]")) return;
            // Without a form, htmx collects the field and its hx-include.
            const body = collectFormData(field, null);
            for (const [name, value] of Object.entries({ ...ctx.vals, ...ctx.values })) body.set(name, value);
            ctx.request.body = body;
        },
    });

    /* ---- Fields that save themselves: data-revert and data-remove-row ---- */
    // A redirect is the login page of an expired session.
    const isSaved = ({ response }) => Boolean(response?.raw.ok && !response.raw.redirected);
    // Before the swap, which may replace the field and with it the way to its row.
    document.addEventListener("htmx:after:request", ({ detail: { ctx } }) => {
        const field = ctx.sourceElement;
        if (!field.matches("[data-revert], [data-remove-row]")) return;
        if (!isSaved(ctx)) {
            ctx.swap = "none";
        } else if (field.matches("[data-remove-row]")) {
            const row = field.closest("tr");
            if (row?.nextElementSibling?.matches(".panels")) row.nextElementSibling.remove();
            row?.remove();
            syncSelection();
        }
    });
    document.addEventListener("htmx:finally:request", ({ detail: { ctx } }) => {
        const field = ctx.sourceElement;
        if (!field.matches("[data-revert], [data-remove-row]")) return;
        const isBox = field.matches("[type=checkbox]");
        const options = field.matches("select") ? [...field.options] : [];
        if (isSaved(ctx)) {
            delete field.dataset.unsaved;
            if (isBox) field.defaultChecked = field.checked;
            for (const option of options) option.defaultSelected = option.selected;
            if (isBox || !field.matches("input, select, textarea")) return;
            field.classList.add("saved");
            setTimeout(() => field.classList.remove("saved"), 1500);
            return;
        }
        // A choice goes back to what is saved. A text stays, so it isn't lost.
        if (isBox) field.checked = field.defaultChecked;
        for (const option of options) option.selected = option.defaultSelected;
        field.dataset.unsaved = "";
        const text = [400, 409, 422].includes(ctx.response?.status) ? (ctx.text ?? "").trim() : "";
        window.alert(text && !text.startsWith("<") ? text : "Could not save the change.");
    });

    /* ---- Row selection and the floating action bar ---- */
    const list = () => document.getElementById("changelist-form");
    const boxes = () => [...(list()?.querySelectorAll("input.action-select") ?? [])];
    let lastBox = null; // where a shift-click range starts

    function syncSelection() {
        const all = boxes();
        const checked = all.filter((box) => box.checked);
        const allChecked = all.length > 0 && checked.length === all.length;
        for (const box of all) box.closest("tr").classList.toggle("selected", box.checked);

        const toggle = document.getElementById("action-toggle");
        if (toggle) {
            toggle.checked = allChecked;
            toggle.indeterminate = checked.length > 0 && !allChecked;
        }
        const bar = list()?.querySelector(".selection-bar");
        if (!bar) return;
        const input = bar.querySelector("input.select-across");
        if (input && !allChecked) input.value = 0;
        const across = input?.value === "1";
        const count = bar.querySelector("[data-total]");
        count.textContent = across ? count.dataset.total : checked.length;
        const selectAcross = bar.querySelector("[data-select-across]");
        if (selectAcross) selectAcross.hidden = !allChecked || across;
        bar.hidden = !checked.length;
    }

    document.addEventListener("change", (event) => {
        if (event.target.id === "action-toggle") {
            for (const box of boxes()) box.checked = event.target.checked;
        } else if (!event.target.matches("input.action-select")) {
            return;
        }
        syncSelection();
    });

    document.addEventListener("click", (event) => {
        const { target } = event;
        if (target.matches("input.action-select")) {
            const all = boxes();
            const from = all.indexOf(lastBox); // -1 once the list was swapped
            if (event.shiftKey && from >= 0) {
                const [start, end] = [from, all.indexOf(target)].sort((a, b) => a - b);
                for (const box of all.slice(start, end + 1)) box.checked = target.checked;
            }
            lastBox = target;
        } else if (target.closest("[data-select-across]")) {
            list().querySelector("input.select-across").value = 1;
            syncSelection();
        } else if (target.closest("[data-clear-selection]")) {
            for (const box of boxes()) box.checked = false;
            syncSelection();
        }
    });

    /* ---- Actions with a dialog ---- */
    const nativeSubmit = (form) => HTMLFormElement.prototype.submit.call(form);
    let openedRow = null; // the button of the row menu that was used last

    function hasDialog(form, button) {
        if (button?.dataset.dialog !== undefined) return true;
        if (form.id !== "changelist-form" || button?.name !== "index") return false;
        const actions = button.closest("[data-dialogs]");
        const chosen = actions?.querySelector("select[name=action]")?.value;
        return Boolean(chosen) && actions.dataset.dialogs.split(" ").includes(chosen);
    }

    /* Returns the response if it is about the dialog, or null after leaving the page. */
    async function askServer(form, button, step) {
        form.classList.add("htmx-request"); // shows the loading bar
        try {
            const response = await fetch(form.getAttribute("action") || location.href, {
                method: "POST",
                body: new FormData(form, button),
                headers: { "X-Unchained-Dialog": step },
                redirect: "manual", // following it would use up Django's message
            });
            if (response.headers.has("X-Unchained-Dialog")) return response;
            if (response.type === "opaqueredirect") {
                location.assign(location.pathname + location.search);
                return null;
            }
        } catch { /* offline: let the browser say so */ } finally {
            form.classList.remove("htmx-request");
        }
        // Not a dialog, e.g. an error page: send it again as a normal form, to show that.
        form.dataset.native = "";
        if (button?.form === form) form.requestSubmit(button);
        else nativeSubmit(form);
        return null;
    }

    function showDialog(html) {
        let dialog = document.getElementById("action-dialog");
        if (!dialog) {
            dialog = document.createElement("dialog");
            dialog.id = "action-dialog";
            dialog.setAttribute("aria-labelledby", "action-title");
            dialog.addEventListener("close", () => {
                if (openedRow?.isConnected) openedRow.focus();
                openedRow = null;
            });
            document.body.append(dialog);
        }
        dialog.innerHTML = html;
        if (!dialog.open) dialog.showModal();
        const field = dialog.querySelector(".errors :is(input, select, textarea)")
            ?? dialog.querySelector(".action-field :is(input, select, textarea)")
            ?? dialog.querySelector("[type=submit]");
        field?.focus();
    }

    document.addEventListener("submit", async (event) => {
        const { target: form, submitter } = event;
        const inDialog = form.matches("#action-dialog form");
        if (form.dataset.native !== undefined) {
            delete form.dataset.native;
            return;
        }
        if (!inDialog && !hasDialog(form, submitter)) return;
        event.preventDefault();
        if (form.classList.contains("htmx-request")) return; // clicked twice
        const response = await askServer(form, submitter, inDialog ? "validate" : "open");
        if (!response) return;
        if (response.status === 204) {
            // Valid. A normal submit from here, so the action may return any page or a file.
            nativeSubmit(form);
            form.closest("dialog").close();
        } else {
            showDialog(await response.text());
        }
    });
    document.addEventListener("click", (event) => {
        const close = event.target.closest("#action-dialog [data-close]");
        if (!close) return;
        event.preventDefault();
        close.closest("dialog").close();
    });

    /* ---- The menu with a row's actions, fetched when it is opened ---- */
    async function openRowMenu(button) {
        const url = button.closest("table").dataset.rowActions;
        let menu = document.getElementById("row-menu");
        if (!menu) {
            menu = document.createElement("div");
            menu.id = "row-menu";
            menu.className = "menu-panel";
            menu.popover = "auto";
            menu.addEventListener("toggle", (event) => {
                if (event.newState === "open") return;
                document.querySelector(".row-actions [aria-expanded=true]")?.setAttribute("aria-expanded", "false");
            });
            document.getElementById("main").append(menu); // outside the list's own form
        }
        openedRow = button;
        button.setAttribute("aria-busy", "true");
        let response;
        try {
            response = await fetch(url.replace("__pk__", encodeURIComponent(button.value)));
        } catch { /* handled below */ }
        button.removeAttribute("aria-busy");
        if (openedRow !== button || !button.isConnected) return; // another one was opened since
        if (!response?.ok || response.redirected) { // signed out, or the object is gone
            location.reload();
            return;
        }
        menu.innerHTML = await response.text();
        menu.showPopover();
        button.setAttribute("aria-expanded", "true");
        const at = button.getBoundingClientRect();
        const { width, height } = menu.getBoundingClientRect();
        const left = root.dir === "rtl" ? at.left : at.right - width;
        const below = at.bottom + 4;
        menu.style.left = `${Math.max(8, Math.min(left, root.clientWidth - width - 8))}px`;
        menu.style.top = `${below + height > innerHeight - 8 ? Math.max(8, at.top - height - 4) : below}px`;
        menu.querySelector("a, button")?.focus();
    }
    let menuWasOpen = false; // pressing the button closes an open menu before it is clicked
    document.addEventListener("pointerdown", (event) => {
        const button = event.target.closest(".row-actions button");
        menuWasOpen = button?.getAttribute("aria-expanded") === "true";
    }, true);
    document.addEventListener("click", (event) => {
        const button = event.target.closest(".row-actions button");
        if (button && !menuWasOpen) openRowMenu(button);
        menuWasOpen = false;
    });
    addEventListener("scroll", (event) => {
        const menu = document.getElementById("row-menu");
        if (menu?.matches(":popover-open") && !menu.contains(event.target)) menu.hidePopover();
    }, true);

    /* ---- Sidebar badges: their queries shouldn't hold up the page ---- */
    async function loadBadges() {
        const links = [...document.querySelectorAll("#sidebar a[data-badge]")];
        if (!links.length) return;
        const response = await fetch(links[0].dataset.badge, { headers: { "X-Unchained": "badges" } });
        if (!response.ok || response.redirected) return;
        const page = new DOMParser().parseFromString(await response.text(), "text/html");
        for (const found of page.querySelectorAll("a")) {
            const link = links.find((item) => item.getAttribute("href") === found.getAttribute("href"));
            link?.prepend(document.adoptNode(found.firstElementChild));
        }
    }
    loadBadges().catch(() => { /* the sidebar works without them */ });

    /* ---- Collapsible change list groups, remembered per browser ---- */
    const groupKey = (group) => `unchained:closed:${location.pathname}:${group.dataset.group}`;
    function setClosed(group, closed) {
        group.classList.toggle("closed", closed);
        group.querySelector(".group button").setAttribute("aria-expanded", !closed);
    }
    document.addEventListener("click", (event) => {
        const group = event.target.closest(".group button")?.closest("[data-group]");
        if (!group) return;
        const closed = !group.classList.contains("closed");
        setClosed(group, closed);
        store.set(groupKey(group), closed ? "1" : "");
    });

    /* State the server doesn't know; needed again whenever htmx brings in a new list. */
    function restoreList() {
        for (const group of document.querySelectorAll("#result_list [data-group]")) {
            setClosed(group, store.get(groupKey(group)) === "1");
        }
        syncSelection(); // the browser may restore checked boxes on back/forward
    }
    restoreList();
    document.addEventListener("htmx:after:swap", restoreList);

    /* ---- ⌘K: jump to a page or a record, or search one model's records ---- */
    function setUpPalette(dialog) {
        const input = dialog.querySelector("input");
        const results = dialog.querySelector(".palette-results");
        const template = results.querySelector("template");
        const empty = results.querySelector("p");
        const links = () => [...results.querySelectorAll("a")];
        let pages = [];
        let timer, request;

        function select(selected) {
            for (const link of links()) link.setAttribute("aria-selected", link === selected);
        }
        function createLink({ title, url, icon, emoji, model }) {
            const link = template.content.firstElementChild.cloneNode(true);
            const [emojiIcon, svgIcon, label] = link.children;
            link.href = url;
            if (model) link.dataset.model = "";
            label.textContent = title;
            if (emoji) {
                emojiIcon.textContent = emoji;
                svgIcon.remove();
            } else {
                svgIcon.firstElementChild.setAttribute("href", icon);
                emojiIcon.remove();
            }
            return link;
        }
        function render() {
            const query = input.value.trim();
            let found = pages;
            if (query) {
                const lower = query.toLowerCase();
                const searches = pages.filter((page) => page.search).map((page) => ({
                    ...page,
                    model: true,
                    title: `${page.title}: “${query}”`,
                    url: `${page.url}?q=${encodeURIComponent(query)}`,
                }));
                found = [...pages.filter((page) => page.title.toLowerCase().includes(lower)), ...searches];
            }
            for (const link of links()) link.remove();
            template.after(...found.map(createLink));
            select(links()[0]);
            clearTimeout(timer);
            request?.abort();
            const searching = Boolean(query && dialog.dataset.search);
            empty.hidden = found.length > 0 || searching;
            if (searching) timer = setTimeout(() => searchRecords(query), 200);
        }
        /* The site's own search, UNCHAINED["SEARCH"]: after the pages, before the models. */
        async function searchRecords(query) {
            const { signal } = request = new AbortController();
            let found = [];
            try {
                const url = `${dialog.dataset.search}?q=${encodeURIComponent(query)}`;
                const response = await fetch(url, { headers: { "X-Unchained": "search" }, signal });
                if (response.ok && !response.redirected) {
                    const page = new DOMParser().parseFromString(await response.text(), "text/html");
                    found = [...page.querySelectorAll("a")];
                }
            } catch { /* the pages work without it */ }
            if (signal.aborted) return;
            const wasFirst = links()[0]?.getAttribute("aria-selected") === "true";
            const nextTo = links().find((link) => link.dataset.model !== undefined) ?? empty;
            nextTo.before(...found.map((link) => document.adoptNode(link)));
            empty.hidden = links().length > 0;
            if (wasFirst || !links().some((link) => link.getAttribute("aria-selected") === "true")) {
                select(links()[0]); // unless another one was picked in the meantime
            }
        }

        dialog.addEventListener("palette-open", () => {
            const urls = new Set();
            pages = [
                ...document.querySelectorAll("#sidebar nav a"),
                ...(document.getElementById("unlisted-models")?.content.children ?? []),
                ...document.querySelectorAll("#sidebar [data-site-link]"),
            ].filter(({ href }) => !urls.has(href) && urls.add(href)).map((link) => {
                const emoji = link.querySelector("span.icon")?.textContent ?? "";
                const text = link.cloneNode(true);
                text.querySelector(".badge")?.remove();
                return {
                    title: text.textContent.replace(emoji, "").trim(),
                    url: link.getAttribute("href"),
                    icon: link.querySelector("use")?.getAttribute("href") ?? "",
                    emoji,
                    search: "search" in link.dataset,
                };
            });
            input.value = "";
            render();
        });
        input.addEventListener("input", render);
        dialog.addEventListener("close", () => {
            clearTimeout(timer);
            request?.abort();
        });
        results.addEventListener("mousemove", (event) => {
            const link = event.target.closest("a");
            if (link) select(link);
        });
        dialog.addEventListener("click", (event) => {
            if (event.target === dialog) dialog.close(); // the backdrop
        });
        dialog.addEventListener("keydown", (event) => {
            const all = links();
            if (!all.length) return;
            const index = all.findIndex((link) => link.getAttribute("aria-selected") === "true");
            if (event.key === "Enter") {
                location.href = all[index].href;
            } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
                const next = all[(index + (event.key === "ArrowDown" ? 1 : -1) + all.length) % all.length];
                select(next);
                next.scrollIntoView({ block: "nearest" });
            } else {
                return;
            }
            event.preventDefault();
        });
    }
    if (palette()) setUpPalette(palette());
})();
