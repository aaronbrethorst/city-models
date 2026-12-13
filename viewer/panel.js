// Control panel for the viewer. One DOM tree, two layouts (CSS in index.html):
// a compact floating panel with collapsible sections on desktop, and a bottom
// sheet with one tab per section and touch-sized controls on phones.

const el = (tag, props = {}, ...kids) => {
  const n = Object.assign(document.createElement(tag), props);
  n.append(...kids);
  return n;
};

export function createPanel(root) {
  const controls = [];

  // Row builders for a container. Each control reads and writes obj[key] and
  // returns { update, show, enable, name }.
  function rows(parent) {
    const label = (t) => el("span", { className: "p-label", textContent: t });
    // `read` takes the input's value, `update` paints obj[key] back into the row.
    const add = (cls, name, input, event, read, update, onChange, out) => {
      const row = el("label", { className: `p-row ${cls}` }, label(name), ...(out ? [input, out] : [input]));
      input.addEventListener(event, () => {
        const v = read();
        if (v === undefined) return;
        update(v);
        onChange?.(v);
      });
      parent.append(row);
      const c = {
        update: () => update(),
        show(v) { row.hidden = !v; },
        enable(v) { input.disabled = !v; },
        name(t) { row.firstChild.textContent = t; },
      };
      c.update();
      controls.push(c);
      return c;
    };
    return {
      slider(obj, key, name, min, max, step, { format = String, onChange } = {}) {
        const input = el("input", { type: "range", min, max, step });
        const out = el("span", { className: "p-val" });
        // The text shows the real value even where the slider has to clamp it.
        const update = (v) => { if (v !== undefined) obj[key] = v; else input.value = obj[key]; out.textContent = format(obj[key]); };
        return add("p-slider", name, input, "input", () => +input.value, update, onChange, out);
      },
      color(obj, key, name, { onChange } = {}) {
        const input = el("input", { type: "color" });
        const out = el("span", { className: "p-val" });
        const update = (v) => { if (v !== undefined) obj[key] = v; else input.value = obj[key]; out.textContent = obj[key].replace("#", ""); };
        return add("p-color", name, input, "input", () => input.value, update, onChange, out);
      },
      checkbox(obj, key, name, { onChange } = {}) {
        const input = el("input", { type: "checkbox" });
        const update = (v) => { if (v !== undefined) obj[key] = v; else input.checked = !!obj[key]; };
        return add("p-check", name, input, "change", () => input.checked, update, onChange);
      },
      select(obj, key, name, options, { onChange } = {}) {
        const input = el("select", {}, ...options.map(([value, text]) => el("option", { value, textContent: text })));
        const update = (v) => { if (v !== undefined) obj[key] = v; else input.value = obj[key]; };
        return add("", name, input, "change", () => input.value, update, onChange);
      },
      date(obj, key, name, { onChange } = {}) {
        const input = el("input", { type: "date" });
        const update = (v) => { if (v !== undefined) obj[key] = v; else input.value = obj[key]; };
        // A cleared date is ignored, so don't leave the field blank: repaint the date in use on blur.
        input.addEventListener("blur", () => { if (!input.value) update(); });
        return add("", name, input, "change", () => input.value || undefined, update, onChange); // ignore a cleared date
      },
      // items: [label, onClick, primary?]
      buttons(items) {
        parent.append(el("div", { className: "p-buttons" }, ...items.map(([text, fn, primary]) => {
          const b = el("button", { type: "button", className: primary ? "p-btn primary" : "p-btn", textContent: text });
          b.addEventListener("click", fn);
          return b;
        })));
      },
    };
  }

  const nameEl = el("div", { className: "p-name" }), areaEl = el("div", { className: "p-area" });
  const toggle = el("button", { type: "button", className: "p-toggle" });
  toggle.setAttribute("aria-label", "Hide or show controls");
  toggle.innerHTML = `<svg width="14" height="14" viewBox="0 0 14 14" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M2 4h10M2 7h10M2 10h10"/></svg>`;
  const tabs = el("div", { className: "p-tabs" });
  const top = el("div", { className: "p-top" });
  const body = el("div", { className: "p-body" }, top);
  root.append(el("div", { className: "p-head" }, el("div", {}, nameEl, areaEl), toggle), tabs, body);

  const setOpen = (open) => { root.classList.toggle("closed", !open); toggle.setAttribute("aria-expanded", open); };
  toggle.addEventListener("click", () => setOpen(root.classList.contains("closed")));
  setOpen(true);

  // Phones show one section at a time: the active tab's.
  const sections = [];
  let active = null, topHome = null;
  const activate = (s) => {
    active = s;
    for (const x of sections) { x.node.classList.toggle("on", x === s); x.tab.setAttribute("aria-pressed", x === s); }
    root.classList.toggle("top-on", s === topHome);
  };

  return {
    title(name, area) { nameEl.textContent = name; areaEl.textContent = area; },
    show(v = true) { root.hidden = !v; },
    update() { controls.forEach((c) => c.update()); },
    // Rows above the sections on desktop; on phones they show with `home`'s tab only.
    top(home) { topHome = home; activate(active); return rows(top); },
    section(name) {
      const head = el("button", { type: "button", className: "p-sec-head", textContent: name });
      const sBody = el("div", { className: "p-sec-body" });
      const node = el("div", { className: "p-sec" }, head, sBody);
      const tab = el("button", { type: "button", className: "p-tab", textContent: name });
      const s = { node, tab, ...rows(sBody),
        show(v) {
          node.hidden = tab.hidden = !v;
          if (!v && active === s) activate(sections.find((x) => !x.node.hidden));
        } };
      // Desktop: the heading collapses its section (CSS keys off aria-expanded).
      head.setAttribute("aria-expanded", true);
      head.addEventListener("click", () => head.setAttribute("aria-expanded", head.getAttribute("aria-expanded") !== "true"));
      tab.addEventListener("click", () => { activate(s); setOpen(true); });
      sections.push(s);
      tabs.append(tab);
      body.append(node);
      activate(active ?? s);
      return s;
    },
  };
}
