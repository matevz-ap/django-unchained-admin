"use strict";
/*
 * Pages in a sheet over this one: change forms opened from the list (change_form_sheet), and the
 * page of any a[data-sheet]. They are in a frame, because Django's scripts and those of widgets
 * set up a form once, when its page loads.
 */
(() => {
    const sheet = document.getElementById("sheet");
    if (!sheet) return;
    const fullPage = sheet.querySelector("[data-full-page]");
    const body = sheet.querySelector(".sheet-body");
    const wide = matchMedia("(min-width: 901px)"); // smaller screens get the full page
    const opensElsewhere = (event) => event.metaKey || event.ctrlKey || event.shiftKey || event.altKey;

    function isChangeLink(link) {
        const url = document.getElementById("changelist")?.dataset.formSheet;
        if (!url || !link.closest("#result_list")) return false;
        const [before, after] = url.split("__pk__");
        const { origin, pathname } = link;
        return origin === location.origin && pathname.startsWith(before) && pathname.endsWith(after)
            && /^[^/]+$/.test(pathname.slice(before.length, pathname.length - after.length));
    }

    function open(link, isForm) {
        const url = new URL(link.href);
        if (isForm) {
            url.searchParams.set("_popup", "1");
            url.searchParams.set("_sheet", "1");
        }
        const label = link.title || link.textContent.trim();
        const frame = document.createElement("iframe");
        frame.title = label;
        frame.src = url;
        const state = { link, isForm, url: link.href, page: null };
        for (const type of ["unchained:ready", "load"]) {
            frame.addEventListener(type, () => onReady(frame, state));
        }
        fullPage.href = link.href;
        fullPage.target = link.target;
        sheet.setAttribute("aria-label", label);
        sheet.classList.toggle("page", !isForm);
        body.replaceChildren(frame);
        sheet.setAttribute("aria-busy", "true");
        sheet.showModal();
    }

    /* For every page the frame shows, e.g. when a form comes back with errors, or was saved. */
    function onReady(frame, state) {
        const page = frame.contentDocument;
        if (!page) { // may not be shown in a frame, e.g. the login page or an error
            location.assign(state.url);
            return;
        }
        if (page === state.page) return; // "load", after "unchained:ready"
        state.page = page;
        if (page.documentElement.dataset.sheetDone !== undefined) {
            sheet.close();
            refreshList(state.link.pathname);
            return;
        }
        if (!state.isForm) fullPage.href = page.URL;
        frame.dataset.ready = "";
        sheet.removeAttribute("aria-busy");
        // Not if the user is in the page already: that would take the focus from their field.
        if (document.activeElement !== frame) frame.focus();
        page.addEventListener("click", (event) => {
            const clicked = event.target.closest("a[href]");
            if (!clicked || event.defaultPrevented) return;
            if (state.isForm && clicked.matches(".closelink")) {
                event.preventDefault();
                close();
            } else if (clicked.target || clicked.getAttribute("href").startsWith("#")) {
                // The browser's own behaviour is right.
            } else if (state.isForm) {
                clicked.target = "_top"; // other pages don't belong in the sheet
            } else if (/^https?:$/.test(clicked.protocol) && !clicked.hasAttribute("download") && !opensElsewhere(event)) {
                state.url = clicked.href;
                sheet.setAttribute("aria-busy", "true");
            }
        });
        page.addEventListener("keydown", (event) => {
            if (event.key !== "Escape" || event.defaultPrevented) return;
            if (page.querySelector("dialog[open]")) return; // e.g. Django's calendar: close that first
            event.preventDefault();
            close();
        });
    }

    function close() {
        const page = body.querySelector("iframe")?.contentWindow;
        let unchanged = true;
        try {
            // form.js cancels this if there are unsaved changes. Other pages can do the same.
            unchanged = page.dispatchEvent(new page.CustomEvent("unchained:close", { cancelable: true }));
            // They may not have a script for it, so don't lose a text at least.
            if (sheet.matches(".page")) {
                unchanged &&= [...page.document.querySelectorAll("textarea")]
                    .every((field) => field.value === field.defaultValue);
            }
        } catch { /* nothing of ours in the frame */ }
        if (unchanged || confirm(sheet.dataset.confirm)) sheet.close();
    }

    /* The change may move the row, remove it, or change counts and totals: get it all again. */
    async function refreshList(pathname) {
        const selected = new Set([...document.querySelectorAll("#result_list input.action-select:checked")]
            .map((box) => box.value));
        const expanded = new Map([...document.querySelectorAll("#result_list .row-toggle button")]
            .map((button) => [button.value, button.getAttribute("aria-expanded")]));
        const { scrollX, scrollY } = window;
        const main = document.getElementById("main");
        await htmx.ajax("GET", location.pathname + location.search, {
            source: main, target: main, swap: "outerHTML", headers: { "HX-Target": "main#main" },
        });
        let restored;
        for (const box of document.querySelectorAll("#result_list input.action-select")) {
            if (!selected.has(box.value)) continue;
            box.checked = true;
            restored = box;
        }
        // A single change updates the selection bar and highlights every checked row.
        restored?.dispatchEvent(new Event("change", { bubbles: true }));
        for (const button of document.querySelectorAll("#result_list .row-toggle button")) {
            const previous = expanded.get(button.value);
            if (previous !== undefined && previous !== button.getAttribute("aria-expanded")) button.click();
        }
        const link = [...document.querySelectorAll("#result_list a")].find((item) => item.pathname === pathname);
        (link ?? document.getElementById("main")).focus({ preventScroll: true });
        scrollTo({ left: scrollX, top: scrollY, behavior: "instant" });
    }

    /* On the document, because htmx replaces the list. */
    document.addEventListener("click", (event) => {
        if (event.defaultPrevented) return;
        const link = event.target.closest('#result_list a[href], a[data-sheet][href]:not([href=""])');
        if (!link || !wide.matches || opensElsewhere(event)) return;
        const isPage = link.dataset.sheet !== undefined;
        const isForm = isChangeLink(link);
        if (!isPage && (!isForm || link.target)) return;
        event.preventDefault();
        open(link, isForm);
    });
    sheet.addEventListener("click", (event) => {
        if (event.target === sheet || event.target.closest("[data-close]")) close(); // the backdrop or the button
    });
    sheet.addEventListener("keydown", (event) => {
        // Not left to "cancel", which browsers don't always let a page prevent.
        if (event.key !== "Escape") return;
        event.preventDefault();
        close();
    });
    sheet.addEventListener("cancel", (event) => {
        event.preventDefault();
        close();
    });
    sheet.addEventListener("close", () => {
        sheet.removeAttribute("aria-busy");
        body.replaceChildren();
    });
})();
