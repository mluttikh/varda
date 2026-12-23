// The editor's page. No build step and no library: one state object, one
// function that draws the form from it, and one that asks the server what the
// file would be. Typing changes the state; only a change of shape redraws.
(() => {
  "use strict";
  const token = document.body.dataset.token;
  const $ = (id) => document.getElementById(id);
  const view = $("view");

  // --- small things --------------------------------------------------------

  const h = (tag, props = {}, ...kids) => {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(props)) {
      if (value === undefined || value === null || value === false) continue;
      if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
      else if (key === "class") node.className = value;
      else if (key === "value") node.value = value;
      else if (value === true) node.setAttribute(key, "");
      else node.setAttribute(key, value);
    }
    if (tag === "input") {
      // A column called "Code" or "Number" is no login and no credit card.
      for (const [key, value] of [["autocomplete", "off"], ["data-1p-ignore", ""], ["data-lpignore", "true"], ["data-bwignore", ""]]) {
        node.setAttribute(key, value);
      }
    }
    node.append(...kids.flat(3).filter((kid) => kid !== null && kid !== undefined && kid !== false));
    return node;
  };

  const ask = async (path, body) => {
    const answer = await fetch(path, {
      method: body ? "POST" : "GET",
      headers: { "X-Varda-Token": token, "Content-Type": "application/json" },
      body: body && JSON.stringify(body),
    });
    const found = await answer.json();
    if (!answer.ok) throw Object.assign(new Error(found.error), { status: answer.status });
    return found;
  };

  const empty = (value) =>
    value === undefined || value === null || value === "" ||
    (typeof value === "object" && !Object.keys(value).length);

  // People write words; files hold names. These two go back and forth, as
  // the site does when it shows a name.
  const spoken = (name) => {
    const words = name.replace(/([a-z0-9])(?=[A-Z])/g, "$1 ").replace(/_/g, " ").split(/\s+/).filter(Boolean);
    const text = words
      .map((w) => (w.length > 1 && w === w.toUpperCase() && w !== w.toLowerCase() ? w : w.toLowerCase()))
      .join(" ");
    return text.charAt(0).toUpperCase() + text.slice(1);
  };
  const plain = (text) => text.normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/[^A-Za-z0-9]+/g, " ").trim();
  const snake = (text) => plain(text).toLowerCase().replace(/ /g, "_").replace(/^(?=\d)/, "n");
  const pascal = (text) =>
    plain(text).split(" ").map((w) => w.charAt(0).toUpperCase() + w.slice(1)).join("").replace(/^(?=\d)/, "N");
  const fileOf = (name) => name.replace(/([a-z0-9])(?=[A-Z])/g, "$1_").toLowerCase();

  const KINDS = ["dimension", "fact", "bridge", "codes"];
  const SECTIONS = { dimensions: "link", columns: "column", measures: "measure", values: "value" };

  // --- state ---------------------------------------------------------------

  let P = null; // the project, as the server describes it
  let S = null; // the file being edited
  const stored = new WeakSet(); // entries the file already had
  const opened = new WeakSet(); // entries shown open
  let tab = "page";
  let here = location.hash; // where we are, to go back to

  const load = async () => {
    P = await ask("/api/project");
    $("home").textContent = P.title;
    document.title = P.title;
  };
  const kindOf = (data) => KINDS.find((k) => k in data);

  // --- the overview --------------------------------------------------------

  const home = () => {
    S = null;
    bar();
    const of = (kind) => P.tables.filter((t) => t.kind === kind);
    const facts = [...of("fact"), ...of("bridge")];
    const used = new Set(facts.flatMap((f) => f.links));
    const dims = of("dimension").filter((d) => used.has(d.name));
    const card = (t) =>
      h("li", { class: "card" },
        h("a", { href: `#/${t.file}` }, t.title),
        h("p", {}, t.description),
        t.open ? h("span", { class: "tag wanted" }, `${t.open} to do`) : null);
    const list = (title, found) =>
      found.length ? h("section", {}, h("h2", {}, title), h("ul", { class: "cards" }, found.map(card))) : null;
    const matrix = facts.length && dims.length
      ? h("section", {},
          h("h2", {}, "What you can group by what"),
          h("div", { class: "scroll" },
            h("table", { class: "matrix" },
              h("thead", {}, h("tr", {}, h("td"),
                dims.map((d) => h("th", { scope: "col" }, h("span", {}, h("a", { href: `#/${d.file}` }, d.title)))))),
              h("tbody", {}, facts.map((f) =>
                h("tr", {},
                  h("th", { scope: "row" }, h("a", { href: `#/${f.file}` }, f.title)),
                  dims.map((d) => {
                    const n = f.links.filter((l) => l === d.name).length;
                    return h("td", {}, n
                      ? h("span", { class: "dot", title: `${f.title} by ${d.title}` }, n > 1 ? String(n) : "")
                      : "");
                  })))))))
      : null;
    view.replaceChildren(
      h("div", { class: "home" },
        h("header", {},
          h("h1", {}, P.title),
          h("div", { class: "make" },
            h("button", { onclick: () => go("#/new/fact") }, "New fact"),
            h("button", { onclick: () => go("#/new/dimension") }, "New dimension"),
            h("button", { onclick: () => go("#/new/codes") }, "New code list"))),
        P.broken.length
          ? h("section", {}, h("h2", {}, "Files that could not be read"),
              h("ul", {}, P.broken.map((b) => h("li", {}, h("code", {}, `${b.file}:${b.line}`), ` ${b.message}`))))
          : null,
        matrix,
        list("Facts", of("fact")), list("Dimensions", of("dimension")),
        list("Bridges", of("bridge")), list("Code lists", P.codes)));
  };

  // --- opening, previewing, saving -----------------------------------------

  const open = async (file) => {
    const found = await ask(`/api/table?file=${encodeURIComponent(file)}`);
    if (!found.readable) {
      notice(`${file} cannot be read as it is. Correct it in a text editor first; varda check says what is wrong.`);
      home();
      return;
    }
    S = { file, data: found.data, hash: found.hash, dirty: false, isNew: false, findings: [], suggestions: {} };
    keep();
    if (found.comments) {
      notice("This file has comments between its lines. Saving here keeps the one at the top and drops the others.");
    }
    draw();
    preview();
  };

  const make = (kind) => {
    const data = { [kind]: "" };
    for (const [part, section] of [["fact", "dimensions"], ["dimension", "columns"], ["codes", "values"]]) {
      if (kind === part) data[section] = [];
    }
    S = { file: null, data, hash: null, dirty: false, isNew: true, findings: [], suggestions: {} };
    draw();
    preview();
    view.querySelector("input")?.focus();
  };

  const keep = () => {
    for (const section of Object.keys(SECTIONS)) {
      for (const pair of S.data[section] || []) stored.add(pair);
    }
  };

  const target = () => {
    if (S.file) return S.file;
    const kind = kindOf(S.data);
    const folder = kind === "codes" ? "codes" : "tables";
    return `${folder}/${fileOf(S.data[kind] || "") || "new_table"}.yaml`;
  };

  // Redrawing while a click or a choice is under way would take the button
  // or the list from under it, so a redraw waits until that is over.
  let pressed = false;
  let waiting = 0;
  const later = (wait = 0) => {
    clearTimeout(waiting);
    waiting = setTimeout(() => (pressed ? later(50) : S && draw()), wait);
  };
  addEventListener("pointerdown", () => { pressed = true; }, true);
  for (const over of ["click", "pointercancel"]) addEventListener(over, () => { pressed = false; }, true);
  addEventListener("pointerup", () => setTimeout(() => { pressed = false; }, 30), true);

  let timer = 0;
  let asked = 0;
  const touch = () => {
    S.dirty = true;
    bar();
    clearTimeout(timer);
    timer = setTimeout(preview, 250);
  };

  const preview = async () => {
    const now = ++asked;
    const mine = S;
    let found;
    try {
      found = await ask("/api/preview", { file: target(), data: S.data });
    } catch (error) {
      if (now === asked) notice(error.message);
      return;
    }
    if (now !== asked || S !== mine) return;
    S.findings = found.findings;
    S.suggestions = found.suggestions;
    S.text = found.text;
    show(found);
    paint();
    bar();
  };

  const show = (found) => {
    const frame = $("page");
    const at = frame.contentWindow?.scrollY || 0;
    frame.onload = () => frame.contentWindow.scrollTo(0, at);
    frame.srcdoc = found.html || "<p style='font:14px system-ui;padding:24px;color:gray'>Give it a name, and its page appears here.</p>";
    $("text").textContent = found.text;
  };

  const save = async () => {
    const kind = kindOf(S.data);
    if (!S.data[kind]) {
      notice("Give it a name first.");
      return;
    }
    try {
      const found = await ask("/api/save", { file: target(), data: S.data, hash: S.hash });
      const first = S.isNew;
      Object.assign(S, { hash: found.hash, file: found.file, dirty: false, isNew: false, saved: true });
      keep();
      notice("");
      await load();
      if (first) {
        here = `#/${found.file}`;
        history.replaceState(null, "", here);
      }
      draw();
      preview();
    } catch (error) {
      if (error.status === 409) {
        notice(error.message, h("button", { onclick: () => { notice(""); open(S.file); } }, "Open it again"));
      } else notice(error.message);
    }
  };

  const notice = (message, ...buttons) => {
    $("notice").hidden = !message;
    $("notice").replaceChildren(message, ...buttons);
  };

  const bar = () => {
    const wrong = S ? S.findings.filter((f) => f.severity !== "info") : [];
    $("save").hidden = !S;
    $("save").disabled = !S?.dirty;
    $("status").textContent = !S ? "" : S.dirty ? "Not saved yet" : S.saved ? "Saved" : "";
    $("todo").hidden = !wrong.length;
    const missing = wrong.filter((f) => f.missing).length;
    const rest = wrong.length - missing;
    $("todo").textContent = [rest && `${rest} to look at`, missing && `${missing} to fill in`].filter(Boolean).join(", ");
  };

  // --- findings, beside what they are about --------------------------------

  const paint = () => {
    view.querySelectorAll(".finding, .count").forEach((node) => node.remove());
    const places = new Map([...view.querySelectorAll("[data-path]")].map((n) => [n.dataset.path, n]));
    for (const finding of S.findings) {
      const path = [...finding.path];
      while (path.length && !places.has(path.join("."))) path.pop(); // to what is around it
      const place = places.get(path.join("."));
      if (!place) {
        // About the table as a whole, so before everything else.
        view.querySelector(".form > .kind").after(h("p", { class: `finding ${finding.severity}` }, finding.message));
        continue;
      }
      const look = finding.missing ? "" : finding.severity;
      // Beside its own field, what is missing needs no more words.
      const here = finding.missing && place.dataset.path === finding.path.join(".");
      place.append(h("p", { class: `finding ${look}` }, here ? "Still to fill in" : finding.message));
      place.closest("details.more:not([open])")?.setAttribute("open", "");
      const card = place.closest(".entry");
      if (card && finding.severity !== "info") {
        const line = card.querySelector("summary");
        const badge = line.querySelector(".count") || line.appendChild(h("span", { class: "count" }, "0"));
        badge.textContent = Number(badge.textContent) + 1;
        if (look) badge.classList.add(look);
      }
    }
    view.querySelectorAll(".suggest").forEach((slot) => {
      const found = S.suggestions[slot.dataset.for];
      const term = found && P.terms.find((t) => t.curie === found.term);
      slot.replaceChildren(...(term
        ? [`Perhaps ${found.grade === "close" ? "close to " : ""}“${term.name}”: ${found.why}. `,
           h("button", { class: "plain", onclick: () => slot.use(found) }, "Use it")]
        : []));
    });
  };

  const toFirst = () => {
    const first = view.querySelector(".finding.error, .finding.warning") || view.querySelector(".finding");
    if (!first) return;
    for (let at = first.closest("details"); at; at = at.parentElement.closest("details")) at.open = true;
    first.scrollIntoView({ block: "center", behavior: "smooth" });
    first.closest("[data-path]")?.querySelector("input, select, textarea, button")?.focus({ preventScroll: true });
  };

  // --- fields --------------------------------------------------------------
  //
  // Each kind of field is one function of where its value lives: `get` reads
  // it, `set` writes it and says the file changed.

  let ids = 0;
  const box = (field, path, control, label = true) => {
    const id = control.id || control.querySelector?.("input, select, textarea")?.id;
    return h("div", { class: "field", "data-path": path.join(".") },
      label && h(id ? "label" : "div", id ? { for: id } : { class: "label" }, field.title),
      // The list of types says what the help says about writing one.
      field.help && field.type !== "datatype" && h("p", { class: "help" }, field.help),
      control);
  };

  const slot = (holder, key) => ({
    get: () => holder[key],
    set: (value) => {
      if (empty(value)) delete holder[key];
      else holder[key] = value;
      touch();
    },
  });

  const input = (at, props = {}) =>
    h("input", { id: `f${++ids}`, value: at.get() ?? "", oninput: (e) => at.set(e.target.value), ...props });

  const select = (at, options, props = {}) => {
    const node = h("select", { id: `f${++ids}`, onchange: (e) => at.set(e.target.value), ...props },
      options.map((o) => (o.group
        ? h("optgroup", { label: o.group }, o.options.map((x) => h("option", { value: x[0], title: x[2] }, x[1])))
        : h("option", { value: o[0] }, o[1]))));
    node.value = at.get() ?? "";
    return node;
  };

  const controls = {
    text: (f, at) => input(at, { placeholder: f.example }),
    email: (f, at) => input(at, { type: "email", placeholder: f.example }),
    link: (f, at) => input(at, { type: "url", placeholder: f.example || "https://" }),
    date: (f, at) => input(at, { type: "date" }),
    decimal: (f, at) =>
      input(at, { type: "number", step: "any", oninput: (e) => at.set(e.target.value === "" ? "" : Number(e.target.value)) }),
    "long text": (f, at) =>
      h("textarea", { id: `f${++ids}`, rows: 2, placeholder: f.example, value: at.get() ?? "", oninput: (e) => at.set(e.target.value) }),
    list: (f, at) =>
      input({ get: () => [at.get() ?? []].flat().join(", "), set: (v) => at.set(v.split(",").map((x) => x.trim()).filter(Boolean)) },
        { placeholder: "one, two" }),
    boolean: (f, at) =>
      select({ get: () => (at.get() === undefined ? "" : String(at.get())), set: (v) => at.set(v === "" ? "" : v === "true") },
        [["", "As usual"], ["true", "Yes"], ["false", "No"]]),
    choice: (f, at, path, usual) => {
      if (f.essential && f.choices.length <= 4) {
        const name = `f${++ids}`;
        return h("div", { class: "options", role: "radiogroup", "aria-label": f.title },
          f.choices.map(([value, label]) =>
            h("label", {},
              h("input", { type: "radio", name, value, checked: at.get() === value, onchange: () => { at.set(value); draw(); } }),
              label)));
      }
      return select(at, [["", usual ? `${usual}, as for every table` : "Choose…"],
        ...f.choices.map(([value, said]) => [value, said === value ? value : `${value}: ${said}`])]);
    },
    unit: (f, at) => {
      const now = at.get();
      const deep = now && typeof now === "object";
      return input({ get: () => (deep ? now.symbol || now.ucum_code : now), set: (v) => at.set(deep ? { ...now, symbol: v } : v) },
        { placeholder: "kg, EUR, count" });
    },
    datatype: (f, at) => typeField(at),
    meaning: (f, at, path) => meaning(at, path),
    sum: (f, at) => sumField(at),
    columns: (f, at) => chips(at, f.name === "key" ? ["columns"] : ["dimensions", "columns"]),
    column: (f, at) => select(at, [["", "None"], ...(S.data.columns || []).map(([n, d]) => [n, d.title || spoken(n)])]),
    dimension: (f, at) =>
      select(at, [["", "Choose…"], ...P.tables.filter((t) => t.kind === "dimension").map((t) => [t.name, t.title])],
        { onchange: (e) => { at.set(e.target.value); later(400); } }),
    versions: (f, at) => toggles(at, P.versions.map((v) => [v, spoken(v)])),
    rows: (f, at) => rows(at),
    drills: (f, at) => drills(at),
  };
  controls.integer = controls.decimal;
  controls["boolean or name"] = controls.boolean;

  const control = (field, holder, path, usual) => {
    const at = slot(holder, field.name);
    const build = controls[field.type];
    return build ? build(field, at, path, usual) : h("p", { class: "help" }, "Change this one in the file.");
  };

  const typeField = (at) => {
    const now = String(at.get() ?? "");
    const [, base = "", one, two] = /^(\w+)(?:\((\d+)(?:\s*,\s*(\d+))?\))?$/.exec(now) || [];
    const say = (group, found) => ({ group, options: found.map((t) => [t.name, t.help ? `${t.title} (${t.help})` : t.title]) });
    const pick = select({ get: () => base, set: (v) => { at.set({ text: "text(100)", decimal: "decimal(18,2)" }[v] || v); later(400); } }, [
      ["", "Choose…"],
      ...(P.types.named.length ? [say("Your own types", P.types.named)] : []),
      say("Types", P.types.base),
      ...(P.types.codes.length ? [say("One of a code list", P.types.codes)] : []),
    ]);
    const size = (value, set, word) => [
      h("input", { type: "number", min: 0, value, "aria-label": word, oninput: (e) => e.target.value !== "" && at.set(set(e.target.value)) }),
      h("span", {}, word)];
    return h("div", { class: "pair" }, pick,
      base === "text" ? size(one ?? "", (v) => `text(${v})`, "characters") : null,
      base === "decimal" ? size(two ?? 0, (v) => `decimal(${one || 18},${v})`, "decimals") : null);
  };

  const toggles = (at, options) =>
    h("div", { class: "chips" }, options.map(([value, label]) => {
      const now = [at.get() ?? []].flat();
      return h("button", { type: "button", "aria-pressed": String(now.includes(value)), onclick: () => {
        const next = now.includes(value) ? now.filter((v) => v !== value) : [...now, value];
        at.set(options.map(([v]) => v).filter((v) => next.includes(v)));
        draw();
      } }, label);
    }));

  const chips = (at, sections) => {
    const options = sections.flatMap((s) => (S.data[s] || []).map(([n, d]) => [n, d.title || spoken(n)])).filter(([n]) => n);
    if (!options.length) return h("p", { class: "help" }, `Add ${sections.length > 1 ? "dimensions or columns" : "a column"} first, and choose here.`);
    const known = options.map(([n]) => n);
    const single = [at.get() ?? []].flat();
    return toggles({
      get: () => single.filter((n) => known.includes(n)),
      // One key column is written as a name, several as a list.
      set: (v) => at.set(sections.length === 1 && v.length === 1 ? v[0] : v),
    }, options);
  };

  const sumField = (at) => {
    const now = at.get();
    const partly = now && typeof now === "object";
    const mode = select({ get: () => (partly ? "except" : now), set: (v) => { at.set(v === "except" ? { except: [], take: "last" } : v); later(400); } }, [
      ["", "Choose…"], ["always", "Yes, always"], ["except", "Yes, but not over everything"], ["never", "No, never"]]);
    if (!partly) return mode;
    const inner = (key) => ({ get: () => now[key], set: (v) => { now[key] = v; touch(); } });
    const over = inner("except");
    return h("div", {}, mode,
      h("p", { class: "help" }, "Not over:"),
      toggles({ get: over.get, set: (v) => over.set(v.length === 1 ? v[0] : v) }, (S.data.dimensions || []).map(([n, d]) => [n, d.title || spoken(n)])),
      h("p", { class: "help" }, "Instead, take:"),
      select(inner("take"), P.takes.map((t) => [t, `the ${t} value`])));
  };

  // --- meaning -------------------------------------------------------------

  const GRADES = [["is", "exactly this"], ["close", "close to this"], ["related", "related to this"],
    ["broad", "a kind of this"], ["narrow", "wider than this"]];

  const meaning = (at, path) => {
    const now = at.get();
    const redo = (value) => { at.set(value); draw(); };
    const clear = h("button", { type: "button", class: "plain", onclick: () => redo("") }, "Change");
    if (empty(now)) return picker(redo, path);
    if (typeof now === "object" && "wanted" in now) {
      return h("div", { class: "chosen" },
        h("div", { class: "pair" }, h("span", { class: "tag wanted" }, "wanted"), clear),
        h("p", { class: "help" }, "What should the term mean? It goes on the list for whoever keeps the vocabulary."),
        input({ get: () => now.wanted, set: (v) => { now.wanted = v; touch(); } }));
    }
    if (typeof now === "object" && "nothing" in now) {
      return h("div", { class: "chosen" }, h("div", { class: "pair" },
        select({ get: () => now.nothing, set: (v) => { now.nothing = v; touch(); } }, Object.entries(P.reasons)), clear));
    }
    const pairs = typeof now === "string" ? [["is", now]] : Object.entries(now);
    if (pairs.length > 1 || Array.isArray(pairs[0][1])) {
      return h("div", { class: "chosen" }, `Several terms: ${pairs.map(([, t]) => t).join(", ")}. Change them in the file.`);
    }
    const [grade, curie] = pairs[0];
    const term = P.terms.find((t) => t.curie === curie);
    return h("div", { class: "chosen" },
      h("div", { class: "pair" }, h("strong", {}, term ? term.name : curie),
        h("div", { class: "pair" },
          select({ get: () => (grade === "exact" ? "is" : grade), set: (v) => redo(v === "is" ? curie : { [v]: curie }) }, GRADES, { "aria-label": "How close" }), clear)),
      term && h("p", { class: "help" }, term.definition));
  };

  const fits = (path) => {
    // What a row is, is a kind of thing; what a link is, a relation; what a
    // column holds, a property. Each list starts with those.
    const section = path.length > 1 ? path[0] : S.data.codes === undefined ? "table" : "codes";
    const first = { table: ["class"], codes: ["term"], values: ["term", "individual"], dimensions: ["object"] }[section]
      || ["datatype", "annotation", "property"];
    return (t) => {
      if (section === "table" && t.kind === "term" && t.classes.length) return -1; // its class says it
      if (section === "codes") return t.codes ? 2 : t.kind === "term" ? 1 : -1;
      return first.includes(t.kind) ? 2 : t.kind === "term" ? 1 : section === "table" ? -1 : 0;
    };
  };

  const picker = (choose, path) => {
    const rank = fits(path);
    const ranked = P.terms.map((t) => [rank(t), t]).filter(([r]) => r >= 0);
    const list = h("ul", { class: "terms", role: "listbox", hidden: true });
    let at = 0;
    const lines = () => [...list.children];
    const mark = (next) => {
      lines()[at]?.setAttribute("aria-selected", "false");
      at = (next + lines().length) % lines().length;
      lines()[at].setAttribute("aria-selected", "true");
      lines()[at].scrollIntoView({ block: "nearest" });
    };
    const option = (kid, pick, name = "") =>
      h("li", { role: "option", class: name, onmousedown: (e) => { e.preventDefault(); pick(); } }, kid);
    const fill = () => {
      const typed = field.value.trim();
      const words = typed.toLowerCase().split(/\s+/).filter(Boolean);
      const found = ranked
        .map(([r, t]) => {
          const name = t.name.toLowerCase();
          const rest = `${name} ${t.also.join(" ")} ${t.curie} ${t.definition}`.toLowerCase();
          if (!words.every((w) => rest.includes(w))) return null;
          return [r + words.filter((w) => name.includes(w)).length * 4 + (name === typed.toLowerCase() ? 9 : 0), t];
        })
        .filter(Boolean).sort((a, b) => b[0] - a[0]).slice(0, 30);
      list.replaceChildren(
        ...found.map(([, t]) =>
          option([h("strong", {}, t.name), " ", h("span", { class: "muted" }, t.says), t.definition && h("p", {}, t.definition)],
            () => choose(t.curie))),
        option(typed ? `Not there: ask for a term for “${typed}”` : "Not there: ask for a new term", () => choose({ wanted: typed || " " }), "other"),
        option("It needs no term", () => choose({ nothing: Object.keys(P.reasons)[0] }), "other"));
      list.hidden = false;
      at = 0;
      mark(0);
    };
    const field = h("input", {
      id: `f${++ids}`, role: "combobox", "aria-expanded": "false", autocomplete: "off",
      placeholder: P.terms.length ? "Search the vocabulary" : "This project has no vocabulary yet",
      oninput: fill, onfocus: fill, onblur: () => { list.hidden = true; },
      onkeydown: (e) => {
        if (e.key === "ArrowDown") mark(at + 1);
        else if (e.key === "ArrowUp") mark(at - 1);
        else if (e.key === "Enter" && !list.hidden) lines()[at].dispatchEvent(new MouseEvent("mousedown"));
        else if (e.key === "Escape") list.hidden = true;
        else return;
        e.preventDefault();
      },
    });
    const suggest = h("p", { class: "suggest", "data-for": path.join(".") });
    suggest.use = (found) => choose(found.grade === "is" ? found.term : { [found.grade]: found.term });
    return h("div", {}, h("div", { class: "picker" }, field, list), suggest);
  };

  // --- lists of things -----------------------------------------------------

  const swap = (from, to) => {
    const swapped = (v) => (v === from ? to : v);
    for (const key of ["unique", "key"]) {
      const now = S.data[key];
      if (Array.isArray(now)) S.data[key] = now.map(swapped).filter(Boolean);
      else if (now === from) S.data[key] = to;
      if (empty(S.data[key])) delete S.data[key];
    }
    S.data.examples = S.data.examples?.map((row) =>
      Object.fromEntries(Object.entries(row).map(([k, v]) => [swapped(k), v]).filter(([k]) => k)));
    for (const [, m] of S.data.measures || []) {
      if (m.sum && typeof m.sum === "object") m.sum.except = [m.sum.except].flat().map(swapped).filter(Boolean);
    }
  };

  const nameField = (pair, section) => {
    const label = { dimensions: "Called here", values: "Code" }[section] || "Name";
    if (section === "values") {
      return box({ title: label }, [section, pair[0], "name"],
        input({ get: () => pair[0], set: (v) => { pair[0] = v.trim(); touch(); } }));
    }
    const at = {
      get: () => pair[1].title || (pair[0] ? spoken(pair[0]) : ""),
      set: (text) => {
        // The file's own name stays once it is saved: tables, reports and
        // other files know it by that. Only what people see changes.
        if (!stored.has(pair)) {
          const next = snake(text);
          if (pair[0]) swap(pair[0], next);
          pair[0] = next;
        }
        if (text.trim() && spoken(pair[0]) !== text.trim()) pair[1].title = text.trim();
        else delete pair[1].title;
        touch();
      },
    };
    return box({ title: label }, [section, pair[0], "title"], input(at, {
      onchange: () => later(), placeholder: { measures: "Net amount", columns: "Customer number" }[section] }));
  };

  // Choosing the dimension names the link after it; two links to one
  // dimension, such as a shipper and a consignee, need a name of their own.
  const linkField = (pair) => {
    const at = slot(pair[1], "to");
    return controls.dimension(null, { get: at.get, set: (v) => {
      at.set(v);
      const named = snake(spoken(v));
      if (!pair[0] && v && !S.data.dimensions.some(([n]) => n === named)) pair[0] = named;
    } });
  };

  const summary = (pair, section) => {
    const [name, d] = pair;
    const type = String(d.type || "");
    const of = [...P.types.named, ...P.types.codes, ...P.types.base].find((t) => t.name === type.replace(/\(.*/, ""));
    const dimension = P.tables.find((t) => t.name === d.to)?.title || d.to;
    const parts = {
      dimensions: [dimension === (d.title || spoken(name)) ? "" : dimension],
      values: [d.title],
    }[section] || [of?.title || type, typeof d.unit === "object" ? d.unit.symbol : d.unit, d.description];
    return [h("strong", {}, section === "values" ? name || "New code" : d.title || (name ? spoken(name) : "New")),
      h("span", { class: "muted" }, parts.filter(Boolean).join(" · "))];
  };

  const entry = (pair, section) => {
    const [name, details] = pair;
    const part = SECTIONS[section];
    const path = [section, name];
    const known = P.fields[part].filter((f) => f.name !== "title" || section === "values");
    const draws = (f) => box(f, [...path, f.name], control(f, details, [...path, f.name]));
    const first = known.filter((f) => f.essential);
    const rest = known.filter((f) => !f.essential);
    const own = section === "values" ? [] : P.groups.filter((g) => g.column.length);
    const short = first.shift();
    const groups = own.map((g) => group(g, g.column, details, path));
    return h("details", { class: "entry", open: opened.has(pair), "data-path": path.join("."),
      ontoggle: (e) => { if (e.target.open) opened.add(pair); else opened.delete(pair); } },
      h("summary", {}, summary(pair, section)),
      h("div", { class: "inside" },
        h("div", { class: "two" }, section === "dimensions"
          ? [box(short, [...path, "to"], linkField(pair)), nameField(pair, section)]
          : [nameField(pair, section), draws(short)]),
        first.map(draws),
        section === "dimensions" ? null : groups,
        rest.length ? h("details", { class: "more" }, h("summary", {}, "More"), rest.map(draws),
          section === "dimensions" ? groups : null) : null,
        h("div", { class: "foot" }, h("button", { type: "button", class: "plain", onclick: () => {
          S.data[section] = S.data[section].filter((p) => p !== pair);
          swap(pair[0], "");
          touch();
          draw();
        } }, "Remove"))));
  };

  const ADD = { dimensions: "Add a dimension", columns: "Add a column", measures: "Add a measure", values: "Add a code" };
  const entries = (field) => {
    const section = field.name;
    const now = S.data[section] || [];
    return h("section", { "data-path": section },
      h("h2", {}, field.title),
      field.help && h("p", { class: "help" }, field.help),
      now.length ? h("div", { class: "entries" }, now.map((pair) => entry(pair, section))) : null,
      h("button", { type: "button", onclick: () => {
        const pair = ["", {}];
        S.data[section] = [...now, pair];
        opened.add(pair);
        touch();
        draw();
        [...view.querySelectorAll(`[data-path="${section}"] .entry`)].pop().querySelector(".inside input, .inside select").focus();
      } }, ADD[section]));
  };

  const group = (g, declared, holder, path) => {
    const values = holder[g.name] || {};
    const usual = path.length ? {} : P.defaults[g.name] || {};
    const live = new Proxy(values, {
      set: (t, k, v) => { t[k] = v; holder[g.name] = t; return true; },
      deleteProperty: (t, k) => { delete t[k]; if (empty(t)) delete holder[g.name]; return true; },
    });
    const drawn = declared.map((f) => box(f, [...path, g.name, f.name], control(f, live, [...path, g.name, f.name], usual[f.name])));
    return path.length ? h("div", { class: "field" }, drawn)
      : h("section", { "data-path": g.name }, h("h2", {}, g.title), g.help && h("p", { class: "help" }, g.help), drawn);
  };

  const scalar = (text) => {
    if (/^-?(0|[1-9]\d*)(\.\d+)?$/.test(text)) return Number(text);
    return { true: true, false: false }[text] ?? text;
  };

  const rows = (at) => {
    const names = ["dimensions", "columns", "measures"].flatMap((s) => S.data[s] || []).filter(([n]) => n);
    if (!names.length) return h("p", { class: "help" }, "Add columns first.");
    const now = at.get() || [];
    return h("div", {},
      now.length ? h("div", { class: "scroll" }, h("table", { class: "grid" },
        h("thead", {}, h("tr", {}, names.map(([n, d]) => h("th", {}, d.title || spoken(n))))),
        h("tbody", {}, now.map((row, i) => h("tr", {}, names.map(([n, d]) =>
          h("td", { "data-path": `examples.${i}.${n}` },
            h("input", { value: row[n] ?? "", "aria-label": `${d.title || spoken(n)}, row ${i + 1}`,
              oninput: (e) => { if (e.target.value === "") delete row[n]; else row[n] = scalar(e.target.value); at.set(now); } })))))))) : null,
      h("button", { type: "button", onclick: () => { at.set([...now, {}]); draw(); } }, "Add a row"));
  };

  const drills = (at) => {
    const now = at.get() || [];
    return h("div", {},
      now.map((pair) => h("div", { class: "two field", "data-path": `drill.${pair[0]}` },
        box({ title: "Name" }, ["drill", pair[0], "name"], input({ get: () => pair[0] && spoken(pair[0]), set: (v) => { pair[0] = snake(v); touch(); } })),
        "tree" in pair[1] ? h("p", { class: "help" }, "Change this one in the file.")
          : box({ title: "From coarse to fine" }, ["drill", pair[0], "path"], input(slot(pair[1], "path"), { placeholder: "country > city" })))),
      h("button", { type: "button", onclick: () => { at.set([...now, ["", { path: "" }]]); draw(); } }, "Add a drill path"));
  };

  // --- the form ------------------------------------------------------------

  const title = (kind) => {
    const at = {
      get: () => S.data.title || (S.data[kind] ? spoken(S.data[kind]) : ""),
      set: (text) => {
        if (S.isNew) S.data[kind] = pascal(text);
        if (text.trim() && spoken(S.data[kind]) !== text.trim()) S.data.title = text.trim();
        else delete S.data.title;
        touch();
      },
    };
    const words = { fact: "What do you measure or record?", dimension: "What do you group by?", bridge: "What does it link?", codes: "What are these codes of?" };
    const example = { fact: "Store visit", dimension: "Customer", codes: "Transport mode" };
    return box({ title: words[kind], help: S.isNew ? "One of them, so “Customer” and not “Customers”." : "" }, [kind],
      input(at, { placeholder: example[kind] }));
  };

  const fromTerms = () => {
    const term = P.terms.find((t) => t.curie === S.data.means);
    const have = new Set((S.data.values || []).map(([code]) => code));
    const fresh = (term?.codes || []).filter(([code]) => !have.has(code));
    if (!fresh.length) return null;
    return h("button", { type: "button", onclick: () => {
      S.data.values = [...(S.data.values || []), ...fresh.map(([code, d]) => [code, { ...d }])];
      touch();
      draw();
    } }, `Fill in the ${fresh.length} codes below ${term.name}`);
  };

  const draw = () => {
    const kind = kindOf(S.data);
    const fields = P.fields[kind === "codes" ? "codes" : "table"].filter((f) => !f.kinds.length || f.kinds.includes(kind));
    const by = (name) => fields.find((f) => f.name === name);
    const one = (name) => by(name) && box(by(name), [name], control(by(name), S.data, [name]));
    const placed = ["title", "description", "kind", "history", "grain", "unique", "key", "means", "dimensions", "columns", "measures", "examples", "values", "drill"];
    const versioned = S.data.history === "versioned";
    const rest = fields.filter((f) => !placed.includes(f.name) && (versioned || !["durable_key", "versioned_by"].includes(f.name)));
    const lists = kind === "dimension" ? ["columns", "dimensions"] : ["dimensions", "columns"];
    const scroll = window.scrollY;
    const focus = [...view.querySelectorAll(".form input, .form select, .form textarea, .form button")].indexOf(document.activeElement);
    const form = h("div", { class: "form" },
      h("p", { class: "kind" }, h("span", { class: `chip ${kind}` }, { codes: "Code list" }[kind] || spoken(kind)),
        S.file && h("code", {}, S.file)),
      h("section", {}, title(kind), one("description"), one("kind"), one("history"), one("grain")),
      h("section", {}, one("means"), kind === "codes" && h("p", { class: "field" }, fromTerms())),
      kind === "codes" ? entries(by("values")) : lists.map((n) => entries(by(n))),
      kind === "codes" ? null : h("section", {}, one("unique"), S.data.keys ? null : one("key")),
      by("measures") && entries(by("measures")),
      kind === "codes" ? null : P.groups.filter((g) => g.table.length).map((g) => group(g, g.table, S.data, [])),
      kind === "codes" ? null : h("section", {}, one("examples"), one("drill")),
      rest.length ? h("details", { class: "more" }, h("summary", {}, "More"), rest.map((f) => one(f.name))) : null);
    const old = view.querySelector(".form");
    if (old) old.replaceWith(form);
    else view.replaceChildren(h("div", { class: "split" }, form, pane()));
    if (focus >= 0) [...form.querySelectorAll("input, select, textarea, button")][focus]?.focus({ preventScroll: true });
    window.scrollTo(0, scroll);
    paint();
    bar();
  };

  const pane = () => {
    const turn = (to) => {
      tab = to;
      $("page").hidden = tab !== "page";
      $("text").hidden = tab !== "file";
      node.querySelectorAll("[role=tab]").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.tab === tab)));
    };
    const button = (name, label) =>
      h("button", { role: "tab", "data-tab": name, "aria-selected": String(tab === name), onclick: () => turn(name) }, label);
    const node = h("aside", { class: "pane" },
      h("div", { class: "tabs", role: "tablist" }, button("page", "Its page"), button("file", "Its file")),
      h("iframe", { id: "page", title: "The table's page", hidden: tab !== "page" }),
      h("pre", { id: "text", tabindex: 0, hidden: tab !== "file" }));
    return node;
  };

  // --- getting around ------------------------------------------------------

  const go = (to) => { location.hash = to; };
  const route = async () => {
    if (S?.dirty) {
      const next = location.hash;
      history.replaceState(null, "", here || "#/");
      const leave = (then) => () => { notice(""); then(); };
      notice("This table has changes that are not saved.",
        h("button", { onclick: leave(async () => { await save(); if (!S.dirty) go(next); }) }, "Save and go on"),
        h("button", { onclick: leave(() => { S.dirty = false; go(next); }) }, "Throw them away"));
      return;
    }
    here = location.hash;
    notice("");
    window.scrollTo(0, 0);
    const at = here.replace(/^#\/?/, "");
    view.replaceChildren();
    try {
      await load();
      if (at.startsWith("new/")) make(at.slice(4));
      else if (at) await open(at);
      else home();
    } catch (error) {
      notice(error.message);
    }
  };

  $("save").addEventListener("click", save);
  $("todo").addEventListener("click", toFirst);
  document.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key === "s") {
      e.preventDefault();
      if (S?.dirty) save();
    }
  });
  window.addEventListener("beforeunload", (e) => { if (S?.dirty) e.preventDefault(); });
  window.addEventListener("hashchange", route);
  route();
})();
