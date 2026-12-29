"use strict";
/*
 * <u-combobox>: turns the <select> before it into a search box whose options come from the
 * server. The select stays the form control and only ever holds the options that were chosen.
 *
 * As a custom element it starts by itself wherever it appears: in a new inline row, or in
 * content that htmx swaps in.
 */
(() => {
    if (customElements.get("u-combobox")) return; // a page may load this twice
    let created = 0;

    function build(tag, properties = {}, ...children) {
        const element = Object.assign(document.createElement(tag), properties);
        element.append(...children);
        return element;
    }

    class Combobox extends HTMLElement {
        connectedCallback() {
            this.select = this.previousElementSibling;
            if (!this.select?.matches("select")) return;
            this.multiple = this.select.multiple;
            this.inline = "inline" in this.dataset; // the list is always open, as in filters
            this.typing = false; // whether the input has a search term rather than the selection
            this.open = false;
            this.active = null;
            this.page = 0;
            this.more = false;
            this.build();
            this.listen();
            this.sync();
        }

        disconnectedCallback() {
            this.request?.abort();
            clearTimeout(this.timer);
            this.listeners?.abort();
            this.observer?.disconnect();
        }

        build() {
            const id = `u-combobox-${++created}`;
            const { label } = this.dataset;
            this.input = build("input", { type: "text", autocomplete: "off", spellcheck: false });
            this.clear = build("button", { type: "button", className: "combobox-clear", textContent: "×" });
            this.control = build("div", { className: "combobox-control" }, this.input, this.clear);
            this.list = build("ul", { id });
            this.status = build("p", { hidden: true });
            this.popup = build("div", { className: "combobox-popup", hidden: !this.inline }, this.list, this.status);
            const attributes = [
                [this.input, {
                    role: "combobox", "aria-label": label, "aria-autocomplete": "list",
                    "aria-expanded": this.inline, "aria-controls": id,
                }],
                [this.clear, { "aria-label": this.dataset.clear }],
                [this.list, { role: "listbox", "aria-label": label }],
                [this.status, { role: "status" }],
            ];
            for (const [element, values] of attributes) {
                for (const [name, value] of Object.entries(values)) element.setAttribute(name, value);
            }
            if (this.multiple) this.list.setAttribute("aria-multiselectable", "true");
            for (const name of ["aria-describedby", "aria-invalid"]) {
                const value = this.select.getAttribute(name);
                if (value) this.input.setAttribute(name, value);
            }
            // With the keyboard, emptying the input clears the selection.
            this.select.tabIndex = this.clear.tabIndex = -1;
            this.replaceChildren(this.control, this.popup); // a cloned inline row has old children
        }

        listen() {
            this.listeners = new AbortController();
            const { signal } = this.listeners;
            const on = (target, type, handler, options) =>
                target.addEventListener(type, handler, { signal, ...options });

            // The popups for adding and changing objects edit the select's options.
            this.observer = new MutationObserver(() => this.sync());
            this.observer.observe(this.select, {
                childList: true, characterData: true, subtree: true, attributeFilter: ["disabled"],
            });
            on(this.select, "change", () => this.sync());
            on(this.select, "focus", () => this.input.focus()); // its <label> was clicked

            on(this.control, "mousedown", (event) => {
                if (event.target === this.input || event.target.closest("button")) return;
                event.preventDefault();
                this.input.focus();
            });
            on(this.control, "click", (event) => {
                const remove = event.target.closest("[data-value]");
                if (this.input.disabled) return;
                if (remove) this.deselect(remove.dataset.value);
                else if (event.target === this.clear) this.deselect(this.select.value);
                else this.show();
                this.input.focus();
            });
            on(this.input, "focus", () => {
                if (this.inline) this.show();
                else if (!this.multiple) this.input.select();
            });
            on(this.input, "input", () => {
                this.typing = true;
                this.show();
                this.search(200);
            });
            on(this.input, "keydown", (event) => this.keydown(event));
            on(this.input, "blur", () => {
                const emptied = this.typing && !this.input.value && !this.multiple && !this.inline;
                this.hide();
                if (emptied && !this.required && this.select.value) this.deselect(this.select.value);
            });

            on(this.popup, "mousedown", (event) => event.preventDefault()); // keeps the focus
            on(this.list, "mousemove", (event) => this.activate(event.target.closest("li")));
            on(this.list, "click", (event) => {
                const item = event.target.closest("li");
                if (item) this.choose(item);
            });
            on(this.list, "scroll", () => {
                const { scrollTop, clientHeight, scrollHeight } = this.list;
                if (this.more && !this.request && scrollTop + clientHeight > scrollHeight - 80) {
                    this.load(this.page + 1);
                }
            });
            on(window, "resize", () => this.place());
            on(document, "scroll", () => this.place(), { capture: true, passive: true });

            if (this.dependencies.length) {
                on(document, "change", ({ target }) => {
                    if (!target.name || target.form !== this.select.form) return;
                    if (!this.dependencies.some((name) => this.nameOf(name) === target.name)) return;
                    for (const option of this.chosen) option.selected = false;
                    if (!this.multiple) this.select.value = "";
                    this.changed();
                });
            }
        }

        get required() {
            return "required" in this.dataset;
        }
        get chosen() {
            return [...this.select.selectedOptions].filter((option) => option.value);
        }
        get dependencies() {
            return this.dataset.dependsOn?.split(" ") ?? [];
        }

        /* The name of another field: in the same inline row, or else in the main form. */
        nameOf(field) {
            const prefix = this.select.name.match(/^.*-\d+-/)?.[0] ?? "";
            return this.select.form?.elements.namedItem(prefix + field) ? prefix + field : field;
        }

        /* ---- Selection ---- */
        sync() {
            const { chosen } = this;
            this.input.disabled = this.select.disabled;
            this.clear.hidden = this.multiple || this.inline || this.required || !chosen.length
                || this.select.disabled;
            if (this.multiple) {
                for (const chip of this.control.querySelectorAll(".combobox-chip")) chip.remove();
                this.control.prepend(...chosen.map((option) => {
                    const remove = build("button", { type: "button", textContent: "×" });
                    remove.dataset.value = option.value;
                    remove.setAttribute("aria-label", `${this.dataset.remove} ${option.text}`);
                    return build("span", { className: "combobox-chip" }, option.text, remove);
                }));
            } else if (!this.inline && !this.typing) {
                this.input.value = chosen[0]?.text ?? "";
            }
            this.input.placeholder = this.multiple && chosen.length ? "" : this.dataset.placeholder ?? "";
            const values = new Set(chosen.map((option) => option.value));
            for (const item of this.list.children) {
                item.setAttribute("aria-selected", values.has(item.dataset.value));
            }
            this.place(); // chips may have changed the height
        }

        changed() {
            this.typing = false;
            if (this.multiple || this.inline) this.input.value = "";
            this.sync();
            this.select.dispatchEvent(new Event("change", { bubbles: true }));
        }

        choose(item) {
            const { value } = item.dataset;
            const { chosen } = this;
            if (chosen.some((option) => option.value === value)) {
                if (this.multiple) return this.deselect(value);
                this.typing = false;
                this.hide();
                return;
            }
            let option = [...this.select.options].find((candidate) => candidate.value === value);
            if (!option) {
                option = new Option(item.dataset.text, value);
                this.select.append(option);
            }
            option.selected = true; // a single select drops the previous one
            const searched = this.multiple && this.input.value;
            this.changed();
            if (!this.multiple) this.hide();
            else if (searched) this.search(0); // back to all options
        }

        deselect(value) {
            for (const option of this.chosen) {
                if (option.value === value) option.selected = false;
            }
            if (!this.multiple) this.select.value = "";
            this.changed();
        }

        /* ---- The list ---- */
        show() {
            if (this.open || this.input.disabled) return;
            this.open = true;
            this.popup.hidden = false;
            this.input.setAttribute("aria-expanded", "true");
            this.place();
            this.search(0);
        }

        hide() {
            this.typing = false;
            if (this.inline) return;
            this.request?.abort();
            this.request = null;
            clearTimeout(this.timer);
            this.open = false;
            this.popup.hidden = true;
            this.input.setAttribute("aria-expanded", "false");
            this.list.replaceChildren(); // other fields may change what is offered
            this.activate(null);
            if (this.multiple) this.input.value = "";
            this.sync();
        }

        /* Fixed, because scrolling containers such as inline tables would cut it off. */
        place() {
            if (!this.open || this.inline) return;
            const box = this.control.getBoundingClientRect();
            const page = document.documentElement;
            const below = page.clientHeight - box.bottom;
            const above = below < 260 && box.top > below;
            const width = Math.min(Math.max(box.width, 220), page.clientWidth - 16);
            const { style } = this.popup;
            style.width = `${width}px`;
            style.left = `${Math.max(8, Math.min(box.left, page.clientWidth - width - 8))}px`;
            style.top = above ? "auto" : `${box.bottom + 4}px`;
            style.bottom = above ? `${page.clientHeight - box.top + 4}px` : "auto";
            this.list.style.maxHeight = `${Math.max(100, Math.min(280, (above ? box.top : below) - 16))}px`;
        }

        get term() {
            return this.typing ? this.input.value.trim() : "";
        }

        search(delay) {
            clearTimeout(this.timer);
            this.request?.abort();
            this.request = null;
            this.more = false;
            this.activate(null); // so Enter can't choose a result of the previous search
            if (this.term.length < Number(this.dataset.minLength ?? 0)) {
                this.list.replaceChildren();
                this.say(this.dataset.short);
            } else {
                this.timer = setTimeout(() => this.load(1), delay);
            }
        }

        async load(page) {
            const url = new URL(this.dataset.url, location.href);
            url.searchParams.set("term", this.term);
            url.searchParams.set("page", page);
            if (this.dependencies.length) {
                const data = new FormData(this.select.form);
                for (const field of this.dependencies) {
                    for (const value of data.getAll(this.nameOf(field))) {
                        if (value) url.searchParams.append(`values.${field}`, value);
                    }
                }
            }
            const request = this.request = new AbortController();
            this.list.setAttribute("aria-busy", "true");
            let data = null;
            try {
                const response = await fetch(url, { signal: request.signal });
                // An expired session redirects to the login page.
                if (response.ok && !response.redirected) data = await response.json();
            } catch { /* data stays null */ }
            if (request.signal.aborted) return;
            this.request = null;
            this.list.removeAttribute("aria-busy");
            if (page === 1 || !data) this.list.replaceChildren();
            this.page = page;
            this.more = data?.pagination?.more ?? false;
            if (!data) return this.say(this.dataset.error);
            const items = data.results.map((result) => this.createItem(result));
            this.list.append(...items);
            this.say(this.list.children.length ? "" : this.dataset.empty);
            this.sync();
            if (page === 1) {
                this.list.scrollTop = 0;
                const selected = this.multiple ? null : this.list.querySelector('[aria-selected="true"]');
                this.activate(selected ?? items[0] ?? null, true);
            }
        }

        createItem({ id, text, description, icon }) {
            const item = build("li", { id: `${this.list.id}-${this.list.children.length}-${id}` });
            item.setAttribute("role", "option");
            item.dataset.value = id;
            item.dataset.text = text;
            if (icon) item.insertAdjacentHTML("beforeend", icon); // escaped by the server
            item.append(build("span", { textContent: text }));
            if (description) item.append(build("small", { textContent: description }));
            return item;
        }

        say(message) {
            this.status.textContent = message ?? "";
            this.status.hidden = !message;
        }

        activate(item, scroll = false) {
            if (item === this.active && item) return;
            this.active?.classList.remove("active");
            this.active = item;
            if (item) {
                item.classList.add("active");
                this.input.setAttribute("aria-activedescendant", item.id);
                if (scroll) item.scrollIntoView({ block: "nearest" });
            } else {
                this.input.removeAttribute("aria-activedescendant");
            }
        }

        keydown(event) {
            if (event.isComposing) return;
            const { key } = event;
            if (key === "ArrowDown" || key === "ArrowUp") {
                if (this.open) {
                    const next = key === "ArrowDown"
                        ? this.active?.nextElementSibling ?? this.list.firstElementChild
                        : this.active?.previousElementSibling ?? this.list.lastElementChild;
                    if (next) this.activate(next, true);
                } else {
                    this.show();
                }
            } else if (key === "Enter" && this.open) {
                if (this.active) this.choose(this.active);
            } else if (key === "Escape" && this.open && !this.inline) {
                this.hide();
            } else {
                if (key === "Backspace" && this.multiple && !this.input.value) {
                    const last = this.chosen.at(-1);
                    if (last) this.deselect(last.value);
                }
                return;
            }
            event.preventDefault();
        }
    }

    customElements.define("u-combobox", Combobox);
})();
