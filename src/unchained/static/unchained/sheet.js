"use strict";
/*
 * Change forms in a sheet over the list. The form is a page of its own, in a frame, because
 * Django's scripts and those of widgets set up a form once, when its page loads.
 */
(() => {
    const getSheet = () => document.getElementById("form-sheet");
    const wide = matchMedia("(min-width: 901px)"); // smaller screens get the full page

    function isChangeLink(link) {
        const [before, after] = getSheet().dataset.url.split("__pk__");
        const { origin, pathname } = link;
        return origin === location.origin && pathname.startsWith(before) && pathname.endsWith(after)
            && /^[^/]+$/.test(pathname.slice(before.length, pathname.length - after.length));
    }

    function open(link) {
        const sheet = getSheet();
        const url = new URL(link.href);
        url.searchParams.set("_popup", "1");
        url.searchParams.set("_sheet", "1");
        const frame = document.createElement("iframe");
        frame.title = link.textContent.trim();
        frame.src = url;
        frame.addEventListener("load", () => onLoad(sheet, frame, link));
        sheet.querySelector("[data-full-page]").href = link.href;
        sheet.querySelector(".sheet-body").replaceChildren(frame);
        sheet.setAttribute("aria-busy", "true");
        sheet.showModal();
    }

    /* Also called when the form comes back with errors, or was saved. */
    function onLoad(sheet, frame, link) {
        const page = frame.contentDocument;
        if (!page) { // may not be shown in a frame, e.g. the login page or an error
            location.assign(link.href);
            return;
        }
        if (page.documentElement.dataset.sheetDone !== undefined) {
            sheet.close();
            refreshList(link.pathname);
            return;
        }
        sheet.removeAttribute("aria-busy");
        // Not if the user is in the form already: that would take the focus from their field.
        if (document.activeElement !== frame) frame.focus();
        page.addEventListener("click", (event) => {
            const clicked = event.target.closest("a[href]");
            if (!clicked || event.defaultPrevented) return;
            if (clicked.matches(".closelink")) {
                event.preventDefault();
                close(sheet);
            } else if (!clicked.target && !clicked.getAttribute("href").startsWith("#")) {
                clicked.target = "_top"; // other pages don't belong in the sheet
            }
        });
        page.addEventListener("keydown", (event) => {
            if (event.key !== "Escape" || event.defaultPrevented) return;
            if (page.querySelector("dialog[open]")) return; // e.g. Django's calendar: close that first
            event.preventDefault();
            close(sheet);
        });
    }

    function close(sheet) {
        const page = sheet.querySelector("iframe")?.contentWindow;
        let unchanged = true;
        try {
            // form.js cancels this if there are unsaved changes.
            unchanged = page.dispatchEvent(new page.CustomEvent("unchained:close", { cancelable: true }));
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

    /* On the document, because htmx replaces the list and the sheet. */
    document.addEventListener("click", (event) => {
        const { target } = event;
        const sheet = getSheet();
        if (!sheet || event.defaultPrevented) return;
        if (target === sheet || target.closest("#form-sheet [data-close]")) { // the backdrop or the button
            close(sheet);
            return;
        }
        const link = target.closest("#result_list a[href]");
        if (!link || link.target || !wide.matches || !isChangeLink(link)) return;
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        open(link);
    });
    document.addEventListener("keydown", (event) => {
        // Not left to "cancel", which browsers don't always let a page prevent.
        if (event.key !== "Escape" || !event.target.closest?.("#form-sheet")) return;
        event.preventDefault();
        close(getSheet());
    });
    document.addEventListener("cancel", (event) => {
        if (event.target.id !== "form-sheet") return;
        event.preventDefault();
        close(event.target);
    }, true); // doesn't bubble, like "close"
    document.addEventListener("close", (event) => {
        if (event.target.id === "form-sheet") event.target.querySelector(".sheet-body").replaceChildren();
    }, true);
})();
