// The editor's page. No build step and no library: one state object, one
// function that draws the form from it, and one that asks the server what the
// file would be. Typing changes the state; only a change of shape redraws.
(() => {
  "use strict";
  const token = document.body.dataset.token;
  const $ = (id) => document.getElementById(id);
  const view = $("view");
  const site = document.body.dataset.site; // where the documentation is
  // On a website varda runs in this browser, and nothing is sent anywhere
  // until somebody asks for their changes (web.js).
  const web = window.vardaWeb;
  const SAYS = web ? web.says
    : { saved: "Saved", since: "differ from the last commit in Git", back: "Put back what the last commit has",
        none: "This project has no commit in Git yet, so there is nothing to compare it with.", deleted: "You can undo it as long as the editor runs." };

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

  const ask = web?.ask || (async (path, body) => {
    const answer = await fetch(path, {
      method: body ? "POST" : "GET",
      headers: { "X-Varda-Token": token, "Content-Type": "application/json" },
      body: body && JSON.stringify(body),
    });
    const found = await answer.json();
    if (!answer.ok) throw Object.assign(new Error(found.error), { status: answer.status });
    return found;
  });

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
  const SECTIONS = { dimensions: "link", degenerate_dimensions: "column", attributes: "column", measures: "measure", values: "value" };
  const KIND_NAMES = { fact: "Fact", dimension: "Dimension", bridge: "Bridge", codes: "Code list", folder: "Folder" };
  const FOLDER = "_folder.yaml";
  const MAKE = [["fact", "New fact"], ["dimension", "New dimension"], ["bridge", "New bridge"], ["codes", "New code list"], ["folder", "New folder"]];

  // --- state ---------------------------------------------------------------

  let P = null; // the project, as the server describes it
  let N = []; // the vocabularies whose editor runs beside this one
  let S = null; // the file being edited
  const stored = new WeakSet(); // entries the file already had
  const opened = new WeakSet(); // entries shown open
  const unfolded = new Set(); // groups of the overview shown open
  const widened = new WeakSet(); // what has its More open, a file or an entry
  let tab = "page";
  let here = location.hash; // where we are, to go back to

  const load = async () => {
    P = await ask("/api/project");
    $("home").textContent = P.title;
    document.title = P.title;
    places = null;
    count();
  };
  // The vocabulary's editor may run beside this one: it can open a term and
  // start one, and knows terms that no release has yet. Asked for on its own,
  // so nothing here waits for it, and again when somebody comes back.
  let looked = 0;
  const look = async () => {
    if (Date.now() - looked < 3000) return;
    looked = Date.now();
    try {
      const found = await ask("/api/beside");
      if (found.problem) notice(found.problem);
      if (JSON.stringify(found.beside) === JSON.stringify(N)) return;
      N = found.beside;
      if (S) { later(); paint(); }
    } catch { /* it is only a help */ }
  };
  const newer = () => N.flatMap((v) => v.terms.map((t) => ({ ...t, newer: v })));
  const allTerms = () => [...P.terms, ...newer()];
  const filled = (template, values) => template.replace(/\{(\w+)\}/g, (_, key) => encodeURIComponent(values[key] ?? ""));
  const there = (v, template, values, text) => template
    && h("a", { href: filled(template, values), target: `varda-${v.name}`, title: `In the editor of ${v.title}` }, text);
  // The vocabulary a term is from, if its editor runs: by its prefix.
  const besideOf = (term) => term.newer || N.find((v) => v.prefixes.includes(term.curie.split(":")[0]));
  const kindOf = (data) => KINDS.find((k) => k in data);
  const ownSection = () => P.columns[kindOf(S.data)] || "attributes"; // where its own columns are
  const folderAt = (path) => P.folders.find((f) => f.path === path) || P.folders.find((f) => !f.path);
  const above = (path) => folderAt(path.split("/").slice(0, -1).join("/"));
  const folderOf = (file) => file.split("/").slice(1, -1).join("/");
  const remember = (key, value) => { try { localStorage.setItem(`varda-${key}`, JSON.stringify(value)); } catch { /* private window */ } };
  const recall = (key, usual) => { try { return JSON.parse(localStorage.getItem(`varda-${key}`)) ?? usual; } catch { return usual; } };

  // --- the overview --------------------------------------------------------

  // A folder is one way to look at the tables. Who owns them and what fills
  // them are others, so the overview can be turned to each.
  const ways = () => [
    ...(P.folders.length > 1 ? [["folder", "Folder"]] : []), ["kind", "Table type"],
    ...P.shown.map((f) => [f.key, f.title])];

  const inGroups = (way) => {
    const order = { fact: 0, dimension: 1, bridge: 2 };
    const tables = [...P.tables].sort((a, b) => order[a.kind] - order[b.kind] || a.title.localeCompare(b.title));
    if (way === "kind") {
      return [["fact", "Facts"], ["dimension", "Dimensions"], ["bridge", "Bridges"]]
        .map(([kind, title]) => ({ title, tables: tables.filter((t) => t.kind === kind) }));
    }
    if (way === "folder") {
      const [root, ...rest] = P.folders;
      const lists = P.codes.map((c) => ({ ...c, kind: "codes" }));
      return [...rest.map((f) => ({ title: f.title, folder: f, tables: [...tables, ...lists].filter((t) => t.folder === f.path) })),
        { title: "In no folder", tables: tables.filter((t) => t.folder === root.path) }];
    }
    const [group, name] = way.split(".");
    const field = P.groups.find((g) => g.name === group).table.find((f) => f.name === name);
    const values = [...new Set([...field.choices.map(([v]) => v), ...tables.flatMap((t) => t.shown[way] || []).sort()])];
    return [...values.map((v) => ({ title: v, about: field.choices.find(([c]) => c === v)?.[2], tables: tables.filter((t) => t.shown[way]?.includes(v)) })),
      { title: `No ${field.title.toLowerCase()}`, tables: tables.filter((t) => !t.shown[way]) }];
  };

  // What another project shares is changed there, so it leads to its page.
  const tableLink = (t) => (t.page ? h("a", { href: `${site}${t.page}`, target: "_blank", rel: "noopener" }, t.title) : h("a", { href: `#/${t.file}` }, t.title));

  const home = () => {
    S = null;
    bar();
    const lent = P.shared.filter((t) => t.used).map((t) => ({ ...t, folder: "" }));
    const facts = [...P.tables, ...lent].filter((t) => t.kind !== "dimension")
      .sort((a, b) => a.folder.localeCompare(b.folder) || a.title.localeCompare(b.title));
    const used = new Set(facts.flatMap((f) => f.links));
    const dims = [...P.tables, ...lent].filter((t) => t.kind === "dimension" && used.has(t.name));
    const known = ways();
    const way = known.find(([w]) => w === recall("way", ""))?.[0] || known[0][0];
    const card = (t) =>
      h("li", { class: "card" },
        tableLink(t),
        h("p", {}, t.short),
        h("ul", { class: "badges" },
          t.kind && way !== "kind" ? h("li", {}, h("span", { class: `badge ${t.kind}` }, KIND_NAMES[t.kind])) : null,
          P.shown.filter((f) => t.shown?.[f.key] && f.key !== way).map((f) =>
            h("li", {}, h("span", { class: "chip" }, h("span", {}, f.title), ` ${t.shown[f.key].join(", ")}`))),
          t.draft ? h("li", {}, h("span", { class: "badge wanted" }, "Draft")) : null,
          t.open ? h("li", {}, h("span", { class: `badge ${t.draft ? "" : "wanted"}` }, `${t.open} to do`)) : null));
    // With many tables each group is closed at first, as on the site.
    const folded = P.tables.length > P.many;
    const section = ({ title, folder, about, tables }) => {
      if (!tables.length && !folder) return null;
      const edit = folder && h("a", { href: `#/tables/${folder.path}/${FOLDER}`, "aria-label": `Edit the folder ${title}` }, "Edit folder");
      const said = folder?.description || about ? h("p", { class: "muted" }, folder?.description || about) : null;
      const list = tables.length ? h("ul", { class: "cards" }, tables.map(card)) : h("p", { class: "muted" }, "No tables yet.");
      if (!folded) return h("section", {}, h("div", { class: "head" }, h("h2", {}, title), edit), said, list);
      const key = `${way} ${title}`;
      return h("details", { class: "group", open: unfolded.has(key), ontoggle: (e) => unfolded[e.target.open ? "add" : "delete"](key) },
        h("summary", {}, h("h2", {}, title), h("span", { class: "count" }, String(tables.length))),
        said, edit && h("p", {}, edit), list);
    };
    const matrix = facts.length && dims.length
      ? h("section", {},
          h("h2", {}, "Bus matrix"),
          h("div", { class: "scroll" },
            h("table", { class: "matrix" },
              h("thead", {}, h("tr", {}, h("td"),
                dims.map((d) => h("th", { scope: "col" }, h("span", {}, tableLink(d)))))),
              h("tbody", {}, facts.map((f) =>
                h("tr", {},
                  h("th", { scope: "row" }, tableLink(f)),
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
            MAKE.map(([kind, label]) => h("button", { onclick: () => go(`#/new/${kind}`) }, label)),
            h("a", { class: "aside", href: "#/requirements" }, "Required fields"))),
        P.broken.length
          ? h("section", {}, h("h2", {}, "Files with a mistake"),
              h("ul", {}, P.broken.map((b) => h("li", {}, h("code", {}, `${b.file}:${b.line}`), ` ${b.message}`))))
          : null,
        matrix,
        h("div", { class: "ways" }, h("span", { id: "by" }, "Group tables by"),
          h("div", { class: "chips", role: "group", "aria-labelledby": "by" }, known.map(([w, label]) =>
            h("button", { "aria-pressed": String(w === way), onclick: () => { remember("way", w); home(); } }, label)))),
        inGroups(way).map(section),
        [...new Set(lent.map((t) => t.by))].map((by) => section({ title: `Shared by ${by}`, tables: lent.filter((t) => t.by === by),
          about: "These are changed in their own project, and the same for everybody who uses them." })),
        section({ title: "Code lists", tables: P.codes.filter((c) => way !== "folder" || !c.folder) })));
    const drawn = view.querySelector("table.matrix");
    if (drawn) window.matrix(drawn);
  };

  // --- opening, previewing, saving -----------------------------------------

  const start = (more) => ({ file: null, hash: null, dirty: false, isNew: false, findings: [], suggestions: {}, asked: {}, gaps: [], folder: "", ...more });

  // The page beside the form, once it is there.
  let previewed = Promise.resolve();

  const open = async (file) => {
    const now = here;
    const found = await ask(`/api/table?file=${encodeURIComponent(file)}`);
    if (here !== now) return; // somebody went on before it came
    if (!found.readable) {
      notice(`${file} cannot be read as it is. Correct it in a text editor first; varda check says what is wrong.`);
      home();
      return;
    }
    const kind = file.endsWith(`/${FOLDER}`) ? "folder" : kindOf(found.data);
    S = start({ kind, file, data: found.data, hash: found.hash, folder: folderOf(file) });
    keep();
    draw();
    previewed = preview();
  };

  // Its own part of the form, opened up and in view.
  const showPlace = (path) => {
    const node = view.querySelector(`[data-path="${CSS.escape(path)}"]`);
    if (!node) return;
    if (node.tagName === "DETAILS") node.open = true;
    for (let up = node.parentElement.closest("details"); up; up = up.parentElement.closest("details")) up.open = true;
    node.scrollIntoView({ block: "start" });
    (node.querySelector(":scope > summary") || node.querySelector("input, select, textarea") || node.querySelector("button"))?.focus({ preventScroll: true });
  };

  // From another tool, which knows a table or column by its name in the
  // database: its file, with its own part of the form in view.
  const openAt = async (name) => {
    const found = await ask(`/api/place?name=${encodeURIComponent(name)}`);
    here = `#/${found.file}`;
    history.replaceState(null, "", here);
    await open(found.file);
    showPlace(found.path.join(".") || "means");
  };

  const make = (kind) => {
    const data = kind === "folder" ? {} : { [kind]: "" };
    for (const [part, section] of [["fact", "dimensions"], ["dimension", "attributes"], ["bridge", "dimensions"], ["codes", "values"]]) {
      if (kind === part) data[section] = [];
    }
    S = start({ kind, data, isNew: true });
    draw();
    previewed = preview();
    view.querySelector(".form input")?.focus();
  };

  // A folder without a file of its own is there because something is in it.
  const describe = async (file) => {
    const found = P.folders.find((f) => f.path === folderOf(file));
    if (!found) throw new Error(`there is no folder ${folderOf(file)}`);
    S = start({ kind: "folder", data: { title: found.title }, folder: found.path });
    draw();
    previewed = preview();
  };

  const requirements = () => {
    S = start({ kind: "requirements", file: "varda.yaml", data: structuredClone(P.asked.said), hash: P.asked.hash });
    draw();
    previewed = preview();
  };

  const keep = () => {
    if (!KINDS.includes(S.kind)) return;
    for (const section of Object.keys(SECTIONS)) {
      for (const pair of S.data[section] || []) stored.add(pair);
    }
  };

  const target = () => {
    if (S.kind === "folder") return S.file || `tables/${S.folder || snake(S.data.title || "") || "new_folder"}/${FOLDER}`;
    const own = S.file ? S.file.split("/").pop() : `${fileOf(S.data[S.kind] || "") || "new_table"}.yaml`;
    return [S.kind === "codes" ? "codes" : "tables", S.folder, own].filter(Boolean).join("/");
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
    if (!S) return;
    const now = ++asked;
    if (KINDS.includes(S.kind) && !S.data[S.kind]) { // nothing to say about it yet
      S.findings = [];
      show({ html: "", text: "" });
      paint();
      bar();
      return;
    }
    const mine = S;
    let found;
    try {
      found = S.kind === "requirements"
        ? await ask("/api/requirements", { said: S.data })
        : await ask("/api/preview", { file: target(), data: S.data, was: S.file });
    } catch (error) {
      if (now === asked) notice(error.message);
      return;
    }
    if (now !== asked || S !== mine) return;
    S.findings = found.findings;
    S.suggestions = found.suggestions || {};
    S.asked = found.asked || {};
    S.tried = found.tried || {};
    S.gaps = found.gaps || [];
    show(found);
    paint();
    bar();
    nudge();
  };

  // One unfinished table stops what is generated for all of them, which
  // nobody expects who only saved it to go on later.
  const nudge = () => {
    if (!S.saved || S.dirty || S.nudged || S.data.draft || !KINDS.includes(S.kind) || S.kind === "codes") return;
    const n = S.findings.filter((f) => f.missing && f.severity === "error").length;
    if (!n) return;
    S.nudged = true;
    notice(`Saved. ${n} required ${n > 1 ? "fields are" : "field is"} still empty, and until then nothing is generated for any table.`,
      h("button", { onclick: () => { S.data.draft = true; touch(); draw(); save(); } }, "Mark it as a draft"));
  };

  const show = (found) => {
    const frame = $("page");
    const at = frame.contentWindow?.scrollY || 0;
    frame.onload = () => frame.contentWindow.scrollTo(0, at);
    frame.srcdoc = found.html || "<p style='font:14px system-ui;padding:24px;color:gray'>Give it a name, and its page appears here.</p>";
    $("text").textContent = found.text;
    $("gaps").replaceChildren(gaps());
  };

  // What asking for a field does to the tables there are already.
  const gaps = () => {
    const say = (g) => [
      g.draft ? h("p", {}, h("span", { class: "badge" }, "Draft"), " Nothing is generated for it yet.") : null,
      g.required.length ? h("p", {}, h("span", { class: "badge wanted" }, `${g.required.length} required`), " ",
        [...new Set(g.required.map((p) => p.split(".").pop().replace(/_/g, " ")))].join(", ")) : null,
      g.recommended ? h("p", {}, h("span", { class: "badge" }, `${g.recommended} recommended`)) : null];
    if (!S.gaps.length) return h("p", { class: "muted" }, "Nothing is missing: every table has what is asked.");
    return h("div", {},
      h("p", { class: "muted" }, "With these settings, this is still to fill in. Nothing is generated while a required field is empty, except in a draft."),
      h("ul", { class: "gaps" }, S.gaps.map((g) => h("li", {}, h("a", { href: `#/${g.file}` }, g.title), say(g)))));
  };

  const save = async () => {
    if (S.kind === "folder" ? S.isNew && !S.data.title : S.kind !== "requirements" && !S.data[S.kind]) {
      notice("Give it a name first.");
      return;
    }
    const to = target();
    const mine = S;
    try {
      const found = S.kind === "requirements"
        ? await ask("/api/requirements/save", { said: S.data, hash: S.hash })
        : await ask("/api/save", { file: to, data: S.data, hash: S.hash, was: S.file && S.file !== to ? S.file : null });
      const placed = S.kind !== "requirements" && S.file !== found.file;
      Object.assign(S, { hash: found.hash, file: found.file, dirty: false, isNew: false, saved: true });
      keep();
      notice(web?.isFull() ? "This browser has no room left to keep your changes. Ask for them before you close this page." : "");
      await load();
      if (S !== mine) return;
      if (placed) {
        here = `#/${found.file}`;
        history.replaceState(null, "", here);
      }
      draw();
      preview();
    } catch (error) {
      if (error.status === 409) {
        notice(error.message, h("button", { onclick: () => { notice(""); S.dirty = false; route(); } }, "Open it again"));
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
    $("status").textContent = !S ? "" : S.dirty ? "Not saved yet" : S.saved || (web?.isOn() && C.changes.length) ? SAYS.saved : "";
    $("todo").hidden = !wrong.length;
    const gone = (level) => wrong.filter((f) => f.missing && f.severity === level).length;
    const rest = wrong.filter((f) => !f.missing).length;
    $("todo").textContent = [rest && `${rest} to correct`, gone("error") && `${gone("error")} required`,
      gone("warning") && `${gone("warning")} recommended`].filter(Boolean).join(", ");
  };

  // --- findings, beside what they are about --------------------------------

  // A warning may be wrong about one table or column. The file then says why,
  // and until somebody does, the warning stays.
  const exempt = ({ path, skip }) => {
    const pair = path[0] in SECTIONS && (S.data[path[0]] || []).find(([name]) => name === path[1]);
    const holder = pair ? pair[1] : S.data;
    holder.skip = { ...holder.skip, [skip]: "" };
    if (pair) opened.add(pair);
    touch();
    draw();
    const at = pair ? [...path.slice(0, 2), "skip", skip] : ["skip", skip];
    view.querySelector(`[data-path="${CSS.escape(at.join("."))}"] input`)?.focus();
  };

  const paint = () => {
    view.querySelectorAll(".finding, .count").forEach((node) => node.remove());
    view.querySelectorAll(".level.missing").forEach((node) => node.classList.remove("missing"));
    const places = new Map([...view.querySelectorAll("[data-path]")].map((n) => [n.dataset.path, n]));
    // Where the documentation explains the rule, after what it found.
    const saying = (finding, look) => h("p", { class: `finding ${look}` }, finding.message,
      finding.page && " ", finding.page && h("a", { href: finding.page, target: "_blank", rel: "noopener" }, "Why?"),
      finding.skip && " ", finding.skip && h("button", { type: "button", class: "plain", onclick: () => exempt(finding) }, "Not here"));
    for (const finding of S.findings) {
      const path = [...finding.path];
      while (path.length && !places.has(path.join("."))) path.pop(); // to what is around it
      const place = places.get(path.join("."));
      if (!place) {
        // About the table as a whole, so before everything else.
        view.querySelector(".form > .kind").after(saying(finding, finding.severity));
        continue;
      }
      const look = finding.missing ? "" : finding.severity;
      // Beside its own field, what is missing needs no more words than the
      // one that says how much it is asked for.
      const level = finding.missing && place.dataset.path === finding.path.join(".") && place.querySelector(".level");
      if (level) level.classList.add("missing");
      else {
        // Above the help, so that it stays beside the field it is about.
        const words = place.matches(".field") && place.querySelector(":scope > .about");
        const said = saying(finding, look);
        if (words) words.before(said);
        else place.append(said);
      }
      place.closest("details.more:not([open])")?.setAttribute("open", "");
      const card = place.closest(".entry");
      if (card && finding.severity !== "info") {
        const line = card.querySelector("summary");
        const badge = line.querySelector(".count") || line.appendChild(h("span", { class: "count" }, "0"));
        badge.textContent = Number(badge.textContent) + 1;
        if (look) badge.classList.add(look);
      }
    }
    paintTried();
    view.querySelectorAll(".suggest").forEach((slot) => {
      const found = S.suggestions[slot.dataset.for];
      const term = found && P.terms.find((t) => t.curie === found.term);
      if (found && "declined" in found) {
        slot.replaceChildren(`The vocabulary said no${found.declined ? `: ${found.declined}` : "."}`);
        return;
      }
      if (term && slot.asked) {
        slot.replaceChildren(h("span", { class: "badge ok" }, "answered"), ` The vocabulary has it now: “${term.name}”. `,
          h("button", { class: "plain", onclick: () => slot.use(found) }, "Use it"));
        return;
      }
      if (slot.asked) {
        slot.replaceChildren(...N.flatMap((v) => elsewhere(v, S.asked[slot.dataset.for], slot)));
        return;
      }
      slot.replaceChildren(...(term
        ? [`Perhaps ${found.grade === "close" ? "close to " : ""}“${term.name}”: ${found.why}. `,
           h("button", { class: "plain", onclick: () => slot.use(found) }, "Use it")]
        : []));
    });
  };

  // What the vocabulary's own editor says to a request, or the way to start
  // the term there. No release has it yet, so a pull can't bring it.
  const elsewhere = (v, request, slot) => {
    if (!request) return [];
    const said = v.requests.find((r) => r.id === request.id && r.asked === request.asked);
    if (said && !said.term) return [`The vocabulary on this computer says no: ${said.why} `];
    if (said) {
      return [h("span", { class: "badge ok" }, "answered"), ` “${said.name || said.term}”, in the vocabulary on this computer. ${notYet(v)} `,
        h("button", { class: "plain", onclick: () => slot.use({ grade: "is", term: said.term }) }, "Use it already")];
    }
    const name = slot.dataset.for.split(".").at(-2);
    return [there(v, v.new, { name: spoken(name || S.data.title || S.data[S.kind]), definition: request.asked, near: request.near,
      request: `${v.source}/${request.id}` }, `Start this term in ${N.length > 1 ? v.title : "the vocabulary"}`), " "].filter(Boolean);
  };
  const notYet = (v) => (v.release ? `It is newer than ${v.release}, the release this project uses.` : "The release this project uses doesn't have it.");

  const toFirst = () => {
    const first = view.querySelector(".finding.error, .finding.warning") || view.querySelector(".level.required.missing")
      || view.querySelector(".level.missing, .finding");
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

  // The label is the term a modeler knows. What it means is one click away,
  // and stays open for whoever wants to read along.
  const DOCS = "https://mluttikh.github.io/varda/";
  const explained = new Set(recall("help", []));
  const about = (key, { title, help, formal, read }) => {
    if (!help) return [null, null];
    const shown = explained.has(key);
    const words = h("div", { class: "help about", id: `h${++ids}`, hidden: !shown, "data-help": key }, h("p", {}, help),
      read ? h("p", {}, formal ? `${formal} · ` : "",
        h("a", { href: DOCS + read.replace(/\.md\b/, "/"), target: "_blank", rel: "noopener" }, "Read more")) : null);
    // Tab goes from field to field; F1 in a field does what the button does.
    const ask = h("button", { type: "button", class: "ask", tabindex: -1, title: "Explain (F1)", "aria-label": `What is ${title}?`, "aria-controls": words.id,
      "aria-expanded": String(shown), onclick: () => {
        const hide = !words.hidden;
        // Each measure has the same fields, so the same help.
        view.querySelectorAll(`[data-help="${CSS.escape(key)}"]`).forEach((same) => {
          same.hidden = hide;
          view.querySelector(`[aria-controls="${same.id}"]`).setAttribute("aria-expanded", String(!hide));
        });
        explained[hide ? "delete" : "add"](key);
        remember("help", [...explained]);
      } }, "?");
    return [ask, words];
  };

  // How much a field is asked for here, as the folder and the project say.
  const SEMI = { not_additive_over: "required", aggregate: "recommended" };
  const levelOf = (path) => {
    if (!KINDS.includes(S.kind)) return "";
    if (path[0] === "measures" && SEMI[path[2]]) return SEMI[path[2]];
    // What a code list has to say is up to the project, not to a folder.
    const levels = folderAt(S.kind === "codes" ? "" : S.folder).levels[S.kind];
    return levels[(path[0] in SECTIONS ? [path[0], ...path.slice(2)] : path).join(".")] || "";
  };
  const mark = (level) =>
    level && level !== "optional" ? h("span", { class: `level ${level}` }, level) : null;

  // What a choice does, under the help of the three where it is hard to see.
  const TRIED = ["grain_columns", "scd_type", "additivity"];
  const answered = new WeakMap(); // a measure's answers, over drawings
  const trying = (slot, given) => {
    const path = slot.dataset.tried.split(".");
    if (path[0] === "grain_columns") return window.tryout.grain(h, given);
    if (path[0] === "scd_type") return window.tryout.change(h, given, S.data.scd_type);
    const details = S.data.measures.find(([name]) => name === path[1])[1];
    // What the file says now is where the answers start, also when it changes.
    const now = JSON.stringify(given.now);
    if (answered.get(details)?.now !== now) answered.set(details, { now, answers: { ...given.now } });
    return window.tryout.sum(h, given, answered.get(details).answers, (word, never) => {
      details.additivity = word;
      delete details.not_additive_over;
      if (word === "semi_additive") details.not_additive_over = never.length > 1 ? never : never[0];
      else delete details.aggregate;
      touch();
      draw();
    });
  };
  const paintTried = () => view.querySelectorAll("[data-tried]").forEach((slot) => {
    const given = S.tried?.[slot.dataset.tried];
    const said = JSON.stringify([given, slot.dataset.tried === "scd_type" && S.data.scd_type]);
    if (slot.said === said) return; // drawn already, and somebody may be in it
    slot.said = said;
    slot.hidden = !given;
    slot.replaceChildren(...(given ? trying(slot, given) : []));
  });

  const titled = (field) => ({ ...field, ...field.on?.[S.kind] });
  // The fields few need. A choice in them draws the form again, which would
  // close it on whoever is in it.
  const further = (holder, ...inside) =>
    h("details", { class: "more", open: widened.has(holder), ontoggle: (e) => widened[e.target.open ? "add" : "delete"](holder) },
      h("summary", {}, "More"), ...inside);

  const box = (declared, path, control) => {
    const field = titled(declared);
    const id = control.id || control.querySelector?.("input, select, textarea")?.id;
    const [ask, words] = about(`${path[0] in SECTIONS ? path[0] : ""}.${field.name || field.title}`, field);
    if (words && id) (control.id ? control : control.querySelector(`#${id}`)).setAttribute("aria-describedby", words.id);
    if (TRIED.includes(field.name)) words.querySelector("a").before(h("div", { class: "tried", "data-tried": path.join("."), hidden: true }));
    return h("div", { class: "field", "data-path": path.join(".") },
      h("div", { class: "label" }, h(id ? "label" : "span", { for: id }, field.title), ask, mark(field.level === "none" ? "" : levelOf(path))),
      control, words);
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

  // A value the table gets from its folder or the project, until it has one.
  const from = (usual) => usual && `${[usual.value].flat().join(", ")}, from ${usual.from}`;

  // The dates a version can go by: of the fact itself, or of a dimension. The
  // one a dimension is known by goes without a dot, the others as month.last_day.
  const dates = (at, self) => {
    const of = (d) => [...P.tables, ...P.shared].find((t) => t.name === d.to)?.dates;
    const out = [["", "None"]];
    for (const [n, d] of S.data.dimensions || []) {
      if (!n || n === self) continue;
      const name = d.title || spoken(n);
      for (const [held, title, known] of of(d) || []) out.push([known ? n : `${n}.${held}`, `${name} (${title})`]);
    }
    for (const [n, d] of S.data[ownSection()] || []) out.push([n, d.title || spoken(n)]);
    // What the file has stays, also where it is wrong: the finding says so.
    const now = at.get();
    if (now && !out.some(([v]) => v === now)) out.push([now, now]);
    return out;
  };

  const controls = {
    text: (f, at, path, usual) => input(at, { placeholder: from(usual) || f.example }),
    email: (f, at, path, usual) => input(at, { type: "email", placeholder: from(usual) || f.example }),
    link: (f, at, path, usual) => input(at, { type: "url", placeholder: from(usual) || f.example || "https://" }),
    github: (f, at, path, usual) => input(at, { placeholder: from(usual) || f.example || "mona, or acme/transport for a team" }),
    date: (f, at) => input(at, { type: "date" }),
    decimal: (f, at, path, usual) =>
      input(at, { placeholder: from(usual), type: "number", step: "any", oninput: (e) => at.set(e.target.value === "" ? "" : Number(e.target.value)) }),
    "long text": (f, at) =>
      h("textarea", { id: `f${++ids}`, rows: 2, placeholder: f.example, value: at.get() ?? "", oninput: (e) => at.set(e.target.value) }),
    list: (f, at) =>
      input({ get: () => [at.get() ?? []].flat().join(", "), set: (v) => at.set(v.split(",").map((x) => x.trim()).filter(Boolean)) },
        { placeholder: "one, two" }),
    boolean: (f, at) =>
      select({ get: () => (at.get() === undefined ? "" : String(at.get())), set: (v) => at.set(v === "" ? "" : v === "true") },
        [["", "Default"], ["true", "Yes"], ["false", "No"]]),
    choice: (f, at, path, usual) => {
      // A choice that is a number, such as an SCD type, is one in the file.
      const plainly = (value) => (/^(0|[1-9]\d*)$/.test(value) ? Number(value) : value);
      const now = at.get() === undefined ? "" : String(at.get());
      if (f.essential && f.choices.length <= 4) {
        const name = `f${++ids}`;
        return h("div", { class: "options", role: "radiogroup", "aria-label": f.title },
          f.choices.map(([value, label, said]) =>
            h("label", {},
              h("input", { type: "radio", name, value, checked: now === value, onchange: () => { at.set(plainly(value)); draw(); } }),
              h("span", {}, h("strong", {}, label), said && h("span", {}, said)))));
      }
      return select({ get: () => now, set: (v) => at.set(plainly(v)) }, [["", from(usual) || "Choose…"],
        ...f.choices.map(([value, label, said]) => [value, said && said !== label ? `${label}: ${said}` : label])]);
    },
    unit: (f, at, path, usual, holder) => {
      const now = at.get();
      const deep = now && typeof now === "object";
      const perRow = deep && "from" in now;
      const label = deep ? now.symbol || now.ucum_code : now;
      const others = ["dimensions", ownSection()].flatMap((s) => (S.data[s] || []).map(([n, d]) => [n, d.title || spoken(n), d]))
        .filter(([n, , d]) => n && d !== holder);
      const one = perRow
        ? select({ get: () => now.from, set: (v) => at.set({ from: v }) },
          [["", others.length ? "Which one holds it?" : "Add a dimension for it first"], ...others.map(([n, title]) => [n, title])],
          { "aria-label": "The column that holds the unit" })
        // Another unit has another code, so its codes go with the label.
        : input({ get: () => label, set: (v) => at.set(deep && v === label ? now : v) },
          { placeholder: "kg, EUR, count" });
      // The likely one is filled in: a dimension named after what it holds.
      const likely = others.find(([n]) => /currency|unit/.test(n))?.[0] || "";
      if (path[0] === "values") return one; // a code has one unit
      return h("div", { class: "pair" }, one,
        h("label", { class: "per-row" },
          h("input", { type: "checkbox", checked: perRow, onchange: (e) => { at.set(e.target.checked ? { from: likely } : ""); draw(); } }),
          h("span", {}, "It differs per row")));
    },
    datatype: (f, at) => typeField(at),
    meaning: (f, at, path) => meaning(at, path),
    roles: (f, at) => chips(at, ["dimensions"], true),
    columns: (f, at, path) => (f.name === "determines" ? chips(at, ["dimensions", ownSection()], false, path[1]) : f.name === "natural_key" ? chips(at, ["dimensions", "attributes"], true) : chips(at, ["dimensions", ownSection()])),
    column: (f, at, path) => (f.name === "as_of" ? select(at, dates(at, path[1]))
      : select(at, [["", "None"], ...(S.data[ownSection()] || []).map(([n, d]) => [n, d.title || spoken(n)])])),
    dimension: (f, at) =>
      select(at, [["", "Choose…"], ...P.tables.filter((t) => t.kind === "dimension").map((t) => [t.name, t.title]),
        ...[...new Set(P.shared.map((t) => t.by))].map((by) => ({ group: `Shared by ${by}`,
          options: P.shared.filter((t) => t.by === by && t.kind === "dimension").map((t) => [t.name, t.title, t.description]) }))],
        { onchange: (e) => { at.set(e.target.value); later(400); } }),
    versions: (f, at) => toggles(at, P.versions.map((v) => [v, spoken(v)])),
    rows: (f, at) => rows(at),
    drills: (f, at) => drills(at),
    keys: (f, at) => keys(at),
    reasons: (f, at, path, usual, holder) => {
      const now = at.get() || {};
      return h("div", {}, Object.keys(now).map((code) => h("div", { class: "pair", "data-path": [...path, code].join(".") },
        h("code", {}, code),
        h("input", { value: now[code] ?? "", placeholder: "Why doesn't this hold here?", "aria-label": `Why ${code} doesn't hold here`,
          "data-skips": code, oninput: (e) => { now[code] = e.target.value; touch(); } }),
        h("button", { type: "button", class: "plain", "aria-label": `Take the exemption from ${code} away`, onclick: () => {
          delete now[code];
          if (empty(now)) delete holder.skip;
          touch();
          draw();
        } }, "Remove"))));
    },
  };
  controls.integer = controls.decimal;
  controls["boolean or name"] = controls.boolean;

  // A field that may hold several values: each choice to press, or a list
  // with commas.
  const several = (f, at, path, usual) => {
    if (f.choices.length) {
      return h("div", {}, toggles(at, f.choices),
        usual && at.get() === undefined ? h("p", { class: "help" }, from(usual)) : null);
    }
    const plainly = (v) => (["integer", "decimal"].includes(f.type) && v !== "" && !Number.isNaN(Number(v)) ? Number(v) : v);
    return input({
      get: () => [at.get() ?? []].flat().join(", "),
      set: (v) => at.set(v.split(",").map((x) => x.trim()).filter(Boolean).map(plainly)),
    }, { placeholder: from(usual) || f.example || (f.type === "github" ? "mona, acme/transport" : "one, two") });
  };

  // Several values, of which an empty text may be one. A comma stands between
  // them here, so a value that has one is for the file.
  const withEmpty = (f, at) => {
    const now = () => [at.get() ?? []].flat().map(String);
    if (now().some((v) => v.includes(","))) return h("p", { class: "help" }, "Change this one in the file.");
    const none = "An empty text";
    const put = (texts, bare) => {
      const all = [...(bare ? [""] : []), ...texts];
      at.set(all.length === 1 && all[0] ? all[0] : all);
    };
    return h("div", {},
      input({
        get: () => now().filter(Boolean).join(", "),
        set: (v) => put(v.split(",").map((x) => x.trim()).filter(Boolean), now().includes("")),
      }, { placeholder: f.example || "one, two" }),
      toggles({
        get: () => (now().includes("") ? [none] : []),
        set: (v) => put(now().filter(Boolean), v.length > 0),
      }, [[none, none, "The source has nothing between its quotes or its tags"]]));
  };

  const control = (field, holder, path, usual) => {
    const at = slot(holder, field.name);
    const build = field.empty ? withEmpty : field.many ? several : field.choices.length ? controls.choice : controls[field.type];
    return build ? build(field, at, path, usual, holder) : h("p", { class: "help" }, "Change this one in the file.");
  };

  const typeField = (at) => {
    const now = String(at.get() ?? "");
    const [, base = "", one, two] = /^(\w+)(?:\((\d+)(?:\s*,\s*(\d+))?\))?$/.exec(now) || [];
    const say = (group, found) => ({ group, options: found.map((t) => [t.name, t.help ? `${t.title} (${t.help})` : t.title]) });
    const pick = select({ get: () => base, set: (v) => { at.set({ text: "text(100)", decimal: "decimal(18,2)" }[v] || v); later(400); } }, [
      ["", "Choose…"],
      ...(P.types.named.length ? [say("Named types", P.types.named)] : []),
      say("Types", P.types.base),
      ...(P.types.codes.length ? [say("Code lists", P.types.codes)] : []),
    ]);
    const size = (value, set, word) => [
      h("input", { type: "number", min: 0, value, "aria-label": word, oninput: (e) => e.target.value !== "" && at.set(set(e.target.value)) }),
      h("span", {}, word)];
    return h("div", { class: "pair" }, pick,
      base === "text" ? size(one ?? "", (v) => `text(${v})`, "characters") : null,
      base === "decimal" ? size(two ?? 0, (v) => `decimal(${one || 18},${v})`, "decimals") : null);
  };

  const toggles = (at, options) =>
    h("div", { class: "chips" }, options.map(([value, label, said]) => {
      const now = [at.get() ?? []].flat();
      return h("button", { type: "button", title: said || null, "aria-pressed": String(now.includes(value)), onclick: () => {
        const next = now.includes(value) ? now.filter((v) => v !== value) : [...now, value];
        at.set(options.map(([v]) => v).filter((v) => next.includes(v)));
        draw();
      } }, label);
    }));

  const NAMES = { dimensions: "dimensions", degenerate_dimensions: "degenerate dimensions", attributes: "attributes" };
  const chips = (at, sections, short = false, self = "") => {
    const options = sections.flatMap((s) => (S.data[s] || []).map(([n, d]) => [n, d.title || spoken(n)])).filter(([n]) => n && n !== self);
    if (!options.length) return h("p", { class: "help" }, `Add ${sections.map((s) => NAMES[s]).join(" or ")} first, then choose here.`);
    const known = options.map(([n]) => n);
    const single = [at.get() ?? []].flat();
    return toggles({
      get: () => single.filter((n) => known.includes(n)),
      // One of them is written as a name, several as a list.
      set: (v) => at.set(short && v.length === 1 ? v[0] : v),
    }, options);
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
        h("div", { class: "pair" }, h("span", { class: "badge wanted" }, "wanted"), clear),
        h("p", { class: "help" }, "What should the term mean? It goes on the list for whoever keeps the vocabulary."),
        input({ get: () => now.wanted, set: (v) => { now.wanted = v; touch(); } }),
        proposal(redo, path, true));
    }
    if (typeof now === "object" && "nothing" in now) {
      return h("div", { class: "chosen" }, h("div", { class: "pair" },
        select({ get: () => now.nothing, set: (v) => { now.nothing = v; touch(); } }, Object.entries(P.reasons)), clear));
    }
    if (typeof now === "object" && "from" in now) {
      return h("div", { class: "chosen" },
        h("div", { class: "pair" }, h("strong", {}, "It differs per row"), clear),
        h("p", { class: "help" }, "Which columns say what it is? Such as the name of a parameter."),
        chips({ get: () => now.from, set: (v) => at.set({ from: v.length ? v : "" }) }, ["dimensions", ownSection()], true, path[1]));
    }
    const pairs = typeof now === "string" ? [["is", now]] : Object.entries(now);
    if (pairs.length > 1 || Array.isArray(pairs[0][1])) {
      return h("div", { class: "chosen" }, `Several terms: ${pairs.map(([, t]) => t).join(", ")}. Change them in the file.`);
    }
    const [grade, curie] = pairs[0];
    const term = allTerms().find((t) => t.curie === curie);
    const v = term && besideOf(term);
    return h("div", { class: "chosen" },
      h("div", { class: "pair" }, h("strong", {}, term ? term.name : curie),
        h("div", { class: "pair" },
          select({ get: () => (grade === "exact" ? "is" : grade), set: (v) => redo(v === "is" ? curie : { [v]: curie }) }, GRADES, { "aria-label": "How close" }), clear)),
      term && h("p", { class: "help" }, term.definition, v && " ", v && there(v, v.open, { iri: term.iri }, "Open the term")),
      term?.newer && h("p", { class: "help" }, h("span", { class: "badge wanted" }, "newer"),
        ` ${notYet(term.newer)} Once it is released, take that release over with varda bind pull. Until then varda check reports it.`));
  };

  const fits = (path) => {
    // What a row is, is a kind of thing; what a link is, a relation; what a
    // column holds, a property. Each list starts with those. A row of a fact
    // or bridge can be a link itself: most often of one without measures.
    const links = S.kind === "bridge" || S.data.fact_type === "factless";
    const section = path.length > 1 ? path[0] : S.data.codes === undefined ? "table" : "codes";
    const first = { table: ["class"], codes: ["term"], values: ["term", "individual"], dimensions: ["object"] }[section]
      || ["datatype", "annotation", "property"];
    return (t) => {
      if (section === "table" && t.kind === "term" && t.classes.length) return -1; // its class says it
      if (section === "codes") return t.codes ? 2 : t.kind === "term" ? 1 : -1;
      if (section === "table" && t.kind === "object" && S.kind !== "dimension") return links ? 2 : 0;
      return first.includes(t.kind) ? 2 : t.kind === "term" ? 1 : section === "table" ? -1 : 0;
    };
  };

  // What the vocabulary offers here: filled in when the check comes back.
  const proposal = (choose, path, asked = false) => {
    const slot = h("p", { class: "suggest", "data-for": path.join(".") });
    slot.asked = asked;
    slot.use = (found) => choose(found.grade === "is" ? found.term : { [found.grade]: found.term });
    return slot;
  };

  const picker = (choose, path) => {
    const rank = fits(path);
    const ranked = () => allTerms().map((t) => [rank(t), t]).filter(([r]) => r >= 0);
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
      const found = ranked()
        .map(([r, t]) => {
          const name = t.name.toLowerCase();
          const rest = `${name} ${t.also.join(" ")} ${t.curie} ${t.definition}`.toLowerCase();
          if (!words.every((w) => rest.includes(w))) return null;
          return [r + words.filter((w) => name.includes(w)).length * 4 + (name === typed.toLowerCase() ? 9 : 0), t];
        })
        .filter(Boolean).sort((a, b) => b[0] - a[0]).slice(0, 30);
      list.replaceChildren(
        ...found.map(([, t]) =>
          option([h("strong", {}, t.name), " ", h("span", { class: "muted" }, t.newer ? `${t.says}, newer than ${t.newer.release || "your release"}` : t.says), t.definition && h("p", {}, t.definition)],
            () => choose(t.curie))),
        option(typed ? `Not there: ask for a term for “${typed}”` : "Not there: ask for a new term", () => choose({ wanted: typed || " " }), "other"),
        option("It needs no term", () => choose({ nothing: Object.keys(P.reasons)[0] }), "other"),
        ...([ownSection(), "measures"].includes(path[0]) ? [option("It differs per row", () => choose({ from: "" }), "other")] : []));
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
    return h("div", {}, h("div", { class: "picker" }, field, list), proposal(choose, path));
  };

  // --- lists of things -----------------------------------------------------

  const swap = (from, to) => {
    const swapped = (v) => (v === from ? to : v);
    for (const key of ["grain_columns", "natural_key"]) {
      const now = S.data[key];
      if (Array.isArray(now)) S.data[key] = now.map(swapped).filter(Boolean);
      else if (now === from) S.data[key] = to;
      if (empty(S.data[key])) delete S.data[key];
    }
    S.data.examples = S.data.examples?.map((row) =>
      Object.fromEntries(Object.entries(row).map(([k, v]) => [swapped(k), v]).filter(([k]) => k)));
    for (const [, d] of [...(S.data.degenerate_dimensions || []), ...(S.data.dimensions || [])]) {
      if (!d.determines) continue;
      d.determines = [d.determines].flat().map(swapped).filter(Boolean);
      if (!d.determines.length) delete d.determines;
    }
    for (const [, d] of S.data.dimensions || []) {
      const [head, ...held] = (d.as_of || "").split(".");
      if (head !== from) continue;
      if (to) d.as_of = [to, ...held].join(".");
      else delete d.as_of;
    }
    for (const [, m] of S.data.measures || []) {
      if (!m.not_additive_over) continue;
      const over = [m.not_additive_over].flat().map(swapped).filter(Boolean);
      if (over.length) m.not_additive_over = over.length > 1 ? over : over[0];
      else delete m.not_additive_over;
    }
    for (const [, d] of [...(S.data[ownSection()] || []), ...(S.data.measures || [])]) {
      if (d.means?.from) {
        const told = [d.means.from].flat().map(swapped).filter(Boolean);
        if (told.length) d.means = { from: told.length > 1 ? told : told[0] };
        else delete d.means;
      }
      if (d.unit?.from !== from) continue;
      if (to) d.unit = { from: to };
      else delete d.unit;
    }
  };

  const nameField = (pair, section) => {
    const saved = section !== "values" && stored.has(pair);
    const label = saved ? "Title" : { dimensions: "Role", values: "Code" }[section] || "Name";
    if (section === "values") {
      return box({ title: label, level: "none" }, [section, pair[0], "name"],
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
    const help = saved ? "What people read. To change the name itself, in the file and the database, choose Rename."
      : section === "dimensions" ? "What this fact uses the dimension as, such as order date and ship date for Date." : "";
    return box({ title: label, help, level: "none" }, [section, pair[0], "title"], input(at, {
      onchange: () => later(), placeholder: { measures: "Net amount", attributes: "Customer segment", degenerate_dimensions: "Order number" }[section] }));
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

  const unitOf = (unit) => {
    if (typeof unit !== "object") return unit;
    return unit.from ? `per ${spoken(unit.from).toLowerCase()}` : unit.symbol;
  };

  const summary = (pair, section) => {
    const [name, d] = pair;
    const type = String(d.type || "");
    const of = [...P.types.named, ...P.types.codes, ...P.types.base].find((t) => t.name === type.replace(/\(.*/, ""));
    const dimension = [...P.tables, ...P.shared].find((t) => t.name === d.to)?.title || d.to;
    const parts = {
      dimensions: [dimension === (d.title || spoken(name)) ? "" : dimension],
      values: [d.title],
    }[section] || [of?.title || type, unitOf(d.unit), d.description];
    return [h("strong", {}, section === "values" ? name || "New code" : d.title || (name ? spoken(name) : "New")),
      h("span", { class: "muted" }, parts.filter(Boolean).join(" · "))];
  };

  // The order here is the order of the columns in the database and on the
  // site. A drag does it, and so does the keyboard.
  let dragged = null;
  const move = (section, pair, to) => {
    const list = S.data[section];
    const at = list.indexOf(pair);
    if (at < 0 || to < 0 || to >= list.length || to === at) return;
    list.splice(at, 1);
    list.splice(to, 0, pair);
    touch();
    draw();
    view.querySelectorAll(`section[data-path="${section}"] > .entries > .entry`)[to]?.querySelector("summary").focus({ preventScroll: true });
  };
  const shift = (section, pair, by) => move(section, pair, S.data[section].indexOf(pair) + by);
  const grip = (pair, section) => h("span", {
    class: "grip", draggable: "true", title: "Drag to move, or press Alt with an arrow key", "aria-hidden": "true",
    onclick: (e) => e.preventDefault(),
    ondragstart: (e) => {
      dragged = { pair, section };
      e.dataTransfer.effectAllowed = "move";
      e.dataTransfer.setData("text/plain", pair[0]);
      e.dataTransfer.setDragImage(e.target.closest(".entry"), 12, 12);
    },
    ondragend: () => { dragged = null; pressed = false; unmark(); },
  }, "⠿");
  const unmark = () => view.querySelectorAll(".drop, .drop-after").forEach((n) => n.classList.remove("drop", "drop-after"));
  // Between which two entries it would land, by the middle of each.
  const landing = (list, y) => {
    const found = [...list.children].findIndex((n) => { const b = n.getBoundingClientRect(); return y < b.top + b.height / 2; });
    return found < 0 ? list.children.length : found;
  };
  const droppable = (section) => ({
    ondragover: (e) => {
      if (dragged?.section !== section) return;
      e.preventDefault();
      unmark();
      const list = e.currentTarget;
      const at = landing(list, e.clientY);
      if (at < list.children.length) list.children[at].classList.add("drop");
      else list.lastElementChild.classList.add("drop-after");
    },
    ondrop: (e) => {
      if (dragged?.section !== section) return;
      e.preventDefault();
      const { pair } = dragged;
      const at = landing(e.currentTarget, e.clientY);
      dragged = null;
      pressed = false;
      unmark();
      move(section, pair, at > S.data[section].indexOf(pair) ? at - 1 : at);
    },
  });

  const entry = (pair, section) => {
    const [name, details] = pair;
    const part = SECTIONS[section];
    const path = [section, name];
    const semi = details.additivity === "semi_additive";
    const known = P.fields[part].filter((f) => (f.name !== "title" || section === "values")
      && (!f.kinds.length || f.kinds.includes(S.kind))
      && (semi || details[f.name] || !SEMI[f.name])
      && (f.name !== "skip" || details.skip));
    const draws = (f) => box(f, [...path, f.name], control(f, details, [...path, f.name]));
    const seen = (f) => f.essential || f.name === "skip" || ["required", "recommended"].includes(levelOf([...path, f.name]));
    const first = known.filter(seen);
    const rest = known.filter((f) => !seen(f));
    const own = section === "values" ? [] : P.groups.filter((g) => g.column.length);
    const short = first.shift();
    const groups = own.map((g) => group(g, g.column, details, path));
    return h("details", { class: "entry", open: opened.has(pair), "data-path": path.join("."),
      ontoggle: (e) => { if (e.target.open) opened.add(pair); else opened.delete(pair); } },
      h("summary", { "aria-keyshortcuts": "Alt+ArrowUp Alt+ArrowDown", onkeydown: (e) => {
        const by = { ArrowUp: -1, ArrowDown: 1 }[e.key];
        if (!e.altKey || !by) return;
        e.preventDefault();
        shift(section, pair, by);
      } }, S.data[section].length > 1 ? grip(pair, section) : null, summary(pair, section)),
      h("div", { class: "inside" }, S.asking === pair ? renamingEntry(pair, section) : null,
        h("div", { class: "two" }, section === "dimensions"
          ? [box(short, [...path, "to"], linkField(pair)), nameField(pair, section)]
          : [nameField(pair, section), draws(short)]),
        first.map(draws),
        section === "dimensions" ? null : groups,
        rest.length ? further(pair[1], rest.map(draws),
          section === "dimensions" ? groups : null) : null,
        h("div", { class: "foot" }, S.data[section].length > 1 ? [["Move up", -1], ["Move down", 1]].map(([label, by]) =>
          h("button", { type: "button", class: "plain", disabled: !S.data[section][S.data[section].indexOf(pair) + by],
            onclick: () => shift(section, pair, by) }, label)) : null,
        section !== "values" && stored.has(pair) ? h("button", { type: "button", class: "plain", "aria-expanded": String(S.asking === pair), onclick: () => {
          if (S.dirty) { notice("Save your changes first."); return; }
          notice("");
          S.asking = S.asking === pair ? "" : pair;
          opened.add(pair);
          draw();
          view.querySelector(".asking input")?.focus();
        } }, "Rename") : null,
        h("button", { type: "button", class: "plain", onclick: () => {
          S.data[section] = S.data[section].filter((p) => p !== pair);
          swap(pair[0], "");
          touch();
          draw();
        } }, "Remove"))));
  };

  const ADD = { dimensions: "Add a dimension", degenerate_dimensions: "Add a degenerate dimension", attributes: "Add an attribute",
    measures: "Add a measure", values: "Add a code" };
  const headed = (key, field, level) => {
    const [ask, words] = about(key, field);
    return [h("div", { class: "head" }, h("h2", {}, field.title), ask, mark(level)), words];
  };
  const entries = (declared) => {
    const section = declared.name;
    const field = titled(declared);
    const now = S.data[section] || [];
    return h("section", { "data-path": section },
      headed(section, field, levelOf([section])),
      now.length ? h("div", { class: "entries", ...droppable(section) }, now.map((pair) => entry(pair, section))) : null,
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
    const inFolder = path[0] === "defaults";
    const around = inFolder ? above(S.folder || snake(S.data.title || "")) : folderAt(S.folder);
    const usual = path.length && !inFolder ? {} : around.defaults[g.name] || {};
    const live = new Proxy(values, {
      set: (t, k, v) => { t[k] = v; holder[g.name] = t; return true; },
      deleteProperty: (t, k) => { delete t[k]; if (empty(t)) delete holder[g.name]; return true; },
    });
    const drawn = declared.map((f) => box(f, [...path, g.name, f.name], control(f, live, [...path, g.name, f.name], usual[f.name])));
    if (path.length && !inFolder) return h("div", { class: "field" }, drawn);
    return h("section", { "data-path": [...path, g.name].join(".") },
      inFolder ? h("h3", {}, g.title)
        : headed(g.name, { title: g.title, help: `${g.help} This project chose these fields itself, in fields/${g.name}.yaml.`.trim() }), drawn);
  };

  const scalar = (text) => {
    if (/^-?(0|[1-9]\d*)(\.\d+)?$/.test(text)) return Number(text);
    return { true: true, false: false }[text] ?? text;
  };

  const rows = (at) => {
    const names = ["dimensions", ownSection(), "measures"].flatMap((s) => S.data[s] || []).filter(([n]) => n);
    if (!names.length) return h("p", { class: "help" }, `Add dimensions or ${NAMES[ownSection()]} first.`);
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
      now.map((pair) => h("div", { class: "two field", "data-path": `hierarchies.${pair[0]}` },
        box({ title: "Name" }, ["hierarchies", pair[0], "name"], input({ get: () => pair[0] && spoken(pair[0]), set: (v) => { pair[0] = snake(v); touch(); } })),
        "tree" in pair[1] ? h("p", { class: "help" }, "Change this one in the file.")
          : box({ title: "Levels, coarse to fine" }, ["hierarchies", pair[0], "path"], input(slot(pair[1], "path"), { placeholder: "country > city" })))),
      h("button", { type: "button", onclick: () => { at.set([...now, ["", { path: "" }]]); draw(); } }, "Add a hierarchy"));
  };

  const keys = (at) => {
    const now = at.get() || [];
    const from = S.kind === "dimension" ? ["attributes"] : ["dimensions", ownSection()];
    const name = (pair) => ({ get: () => pair[0] && spoken(pair[0]), set: (v) => { pair[0] = snake(v); touch(); } });
    return h("div", {},
      now.map((pair) => h("div", { class: "field", "data-path": `alternate_keys.${pair[0]}` },
        h("div", { class: "two" },
          box({ title: "Name" }, ["alternate_keys", pair[0], "name"], input(name(pair), { placeholder: "By barcode" })),
          box({ title: "Description" }, ["alternate_keys", pair[0], "description"], input(slot(pair[1], "description")))),
        box({ title: "Columns" }, ["alternate_keys", pair[0], "columns"], chips(slot(pair[1], "columns"), from)),
        h("button", { type: "button", class: "plain", onclick: () => { at.set(now.filter((p) => p !== pair)); draw(); } }, "Remove this key"))),
      h("button", { type: "button", onclick: () => { at.set([...now, ["", {}]]); draw(); } }, "Add a key"));
  };

  // --- the form ------------------------------------------------------------

  const title = (kind) => {
    const at = {
      get: () => S.data.title || (S.data[kind] ? spoken(S.data[kind]) : ""),
      set: (text) => {
        if (kind === "folder") {
          S.data.title = text.trim();
        } else {
          if (S.isNew) S.data[kind] = pascal(text);
          if (text.trim() && spoken(S.data[kind]) !== text.trim()) S.data.title = text.trim();
          else delete S.data.title;
        }
        touch();
      },
    };
    const example = { fact: "Store visit", dimension: "Customer", bridge: "Account holder", codes: "Transport mode", folder: "Sales" };
    // Once it is saved, other files and the database know it by its name.
    const help = !S.isNew ? "What people read. To change the name itself, in every file that uses it, choose Rename."
      : kind === "folder" ? "" : "In the singular: Customer, not Customers.";
    return box({ title: S.isNew ? "Name" : "Title", help }, [kind], input(at, { placeholder: example[kind] }));
  };

  const place = () => (P.folders.length > 1
    ? box({ title: "Folder", help: S.kind === "codes"
        ? "The folders are those of the tables. The owner of a folder also owns the code lists in it."
        : "A table gets what its folder says, such as the owner, unless it says otherwise itself." }, ["folder"],
        select({ get: () => S.folder, set: (v) => { S.folder = v; touch(); later(); } },
          P.folders.map((f) => [f.path, f.path ? f.title : "No folder"])))
    : null);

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

  const drafting = () => {
    const known = P.fields.table.find((f) => f.name === "draft");
    return h("div", { class: "field", "data-path": "draft" }, h("label", { class: "check" },
      h("input", { type: "checkbox", checked: S.data.draft === true, onchange: (e) => {
        if (e.target.checked) S.data.draft = true;
        else delete S.data.draft;
        touch();
        draw();
      } }), h("span", {}, h("strong", {}, known.title), h("span", {}, known.help))));
  };

  // --- another name, and taking away ---------------------------------------

  const actions = () => {
    const there = S.kind === "folder" ? !S.isNew : Boolean(S.file);
    if (!there || S.kind === "requirements") return null;
    const act = (what) => () => {
      if (S.dirty) {
        notice("Save your changes first.");
        return;
      }
      notice("");
      S.asking = S.asking === what ? "" : what;
      draw();
      view.querySelector(".asking input, .asking .main")?.focus();
    };
    return h("span", { class: "actions" },
      h("button", { type: "button", class: "plain", "aria-expanded": String(S.asking === "rename"), onclick: act("rename") }, "Rename"),
      h("button", { type: "button", class: "plain", "aria-expanded": String(S.asking === "delete"), onclick: act("delete") }, "Delete"));
  };

  const called = () => S.data.title || (S.data[S.kind] ? spoken(S.data[S.kind]) : folderAt(S.folder).title);
  const thing = () => ({ folder: "folder", codes: "code list" })[S.kind] || "table";
  const leaveFor = (to) => { S = null; if (location.hash === to) route(); else go(to); };

  // The panel that asks for another name, and says first what it changes: of
  // the table, or of one entry in it.
  const renamer = ({ what, url, now: current, more, after, done }) => {
    const effect = h("div", { class: "effect", role: "status" });
    const button = h("button", { type: "button", class: "main", disabled: true, onclick: () => rename() }, "Rename");
    const name = h("input", { id: `f${++ids}`, value: current, oninput: () => { button.disabled = true; clearTimeout(wait); wait = setTimeout(say, 200); },
      onkeydown: (e) => {
        if (e.key === "Enter" && !button.disabled) rename();
        if (e.key === "Escape") cancel();
      } });
    let wait = 0;
    let turn = 0;
    const body = (rest) => ({ file: target(), title: name.value.trim(), hash: S.hash, ...more(name.value), ...rest });
    const say = async () => {
      const now = ++turn;
      if (!name.value.trim() || name.value.trim() === current) { effect.replaceChildren(); return; }
      try {
        const found = await ask(url, body({ only_say: true }));
        if (now !== turn) return;
        effect.replaceChildren(...[
          found.users.length ? h("p", {}, `${listed(found.users)} ${found.users.length > 1 ? "refer" : "refers"} to it, and will use the new name.`) : null,
          found.physical.length ? h("p", {}, "In the database: ", found.physical.flatMap(([a, b], i) =>
            [i ? ", " : "", h("code", {}, a), " becomes ", h("code", {}, b)]), ".") : null,
          after ? h("p", {}, after) : null].filter(Boolean));
        button.disabled = false;
      } catch (error) {
        if (now === turn) effect.replaceChildren(h("p", { class: "finding error" }, error.message));
      }
    };
    const rename = async () => {
      button.disabled = true;
      try {
        done(await ask(url, body()));
      } catch (error) {
        effect.replaceChildren(h("p", { class: "finding error" }, error.message));
      }
    };
    return h("div", { class: "asking" }, h("label", { for: name.id }, `New name of the ${what}`), name, effect,
      h("div", { class: "foot" }, button, h("button", { type: "button", onclick: cancel }, "Cancel")));
  };

  const renaming = () => renamer({ what: thing(), url: "/api/rename", now: called(),
    more: (text) => ({ name: S.kind === "folder" ? snake(text) : pascal(text) }),
    after: S.kind === "folder" ? "Its tables and code lists stay in it, and nothing changes in the database." : "",
    done: (found) => leaveFor(`#/${found.file}`) });

  const ENTRY = { dimensions: "dimension's role", degenerate_dimensions: "degenerate dimension", attributes: "attribute", measures: "measure" };
  const renamingEntry = (pair, section) => renamer({ what: ENTRY[section], url: "/api/rename-column",
    now: pair[1].title || spoken(pair[0]), more: (text) => ({ section, old: pair[0], name: snake(text) }),
    // The same page again, with the same entry open.
    done: async () => {
      const at = S.data[section].indexOf(pair);
      await load();
      await open(S.file);
      opened.add(S.data[section][at]);
      draw();
      view.querySelectorAll(`section[data-path="${section}"] > .entries > .entry`)[at]?.querySelector("summary").focus();
    } });

  const cancel = () => { S.asking = ""; draw(); };
  const listed = (words) => (words.length > 1 ? `${words.slice(0, -1).join(", ")} and ${words.at(-1)}` : words.join(""));

  const deleting = () => {
    const effect = h("div", { class: "effect", role: "status" });
    const remove = async () => {
      const [file, name] = [target(), called()];
      try {
        await ask("/api/delete", { file, hash: S.hash });
        leaveFor("#/");
        // After the overview is drawn, which clears what was said before it.
        undo = { file, name };
      } catch (error) {
        effect.replaceChildren(h("p", { class: "finding error" }, error.message));
      }
    };
    return h("div", { class: "asking" }, h("p", {}, `Delete the ${thing()} `, h("strong", {}, called()), `? Its file goes away. ${SAYS.deleted}`),
      effect, h("div", { class: "foot" }, h("button", { type: "button", class: "main", onclick: remove }, "Delete"),
        h("button", { type: "button", onclick: cancel }, "Cancel")));
  };

  let undo = null; // what was just deleted, to offer it back
  const offer = () => {
    if (!undo) return;
    const { file, name } = undo;
    undo = null;
    notice(`${name} is deleted.`, h("button", { onclick: async () => {
      try {
        await ask("/api/restore", { file });
        leaveFor(`#/${file}`);
      } catch (error) {
        notice(error.message);
      }
    } }, "Undo"));
  };

  const table = () => {
    const kind = S.kind;
    const fields = P.fields[kind === "codes" ? "codes" : "table"].filter((f) => !f.kinds.length || f.kinds.includes(kind));
    const by = (name) => fields.find((f) => f.name === name);
    const one = (name) => by(name) && box(by(name), [name], control(by(name), S.data, [name]));
    const own = ownSection();
    const placed = ["draft", "title", "description", "fact_type", "scd_type", "grain", "grain_columns", "natural_key", "means", "dimensions", own, "measures", "examples", "values", "hierarchies", "skip"];
    const versions = ["durable_key", "version_columns"];
    const more = fields.filter((f) => !placed.includes(f.name) && (S.data.scd_type === 2 || !versions.includes(f.name)));
    const asked = more.filter((f) => ["required", "recommended"].includes(levelOf([f.name])));
    const rest = more.filter((f) => !asked.includes(f));
    if (kind === "codes") {
      return [h("section", {}, h("div", { class: "two" }, title(kind), place()), one("description")),
        h("section", {}, one("means"), h("p", { class: "field" }, fromTerms())),
        entries(by("values")), rest.length ? further(S.data, rest.map((f) => one(f.name))) : null];
    }
    const lists = kind === "dimension" ? [own, "dimensions"] : ["dimensions", own];
    return [
      h("section", {}, h("div", { class: "two" }, title(kind), place()), drafting(), one("description")),
      S.data.skip ? h("section", {}, one("skip")) : null,
      h("section", {}, one("fact_type"), one("scd_type"), one("grain"), one("means")),
      lists.map((n) => entries(by(n))),
      h("section", {}, one("grain_columns"), S.data.alternate_keys ? null : one("natural_key")),
      by("measures") && entries(by("measures")),
      P.groups.filter((g) => g.table.length).map((g) => group(g, g.table, S.data, [])),
      h("section", {}, asked.map((f) => one(f.name)), one("hierarchies"), one("examples")),
      rest.length ? further(S.data, rest.map((f) => one(f.name))) : null];
  };

  // A folder says for its tables what they would otherwise each repeat.
  const folder = () => {
    S.data.defaults ??= {};
    S.data.requirements ??= {};
    const own = P.groups.filter((g) => g.table.length);
    return [
      h("section", {}, title("folder"),
        box({ title: "Description", help: "What the tables in it have in common: a business process, a source, a team." }, ["description"],
          controls["long text"]({}, slot(S.data, "description")))),
      own.length ? h("section", {}, h("h2", {}, "What its tables share"),
        h("p", { class: "muted" }, "Each table in this folder gets this, unless it says otherwise itself.")) : null,
      own.map((g) => group(g, g.table, S.data.defaults, ["defaults"])),
      h("section", {}, h("h2", {}, "Required fields"),
        h("p", { class: "muted" }, "Where this folder differs from the project."),
        asks(S.data.requirements, above(S.folder || snake(S.data.title || "")).levels, "As the project"))];
  };

  // One row for each field: how much it is asked for, here and around here.
  const asks = (said, levels, usual) => {
    const forFolder = S.kind === "folder";
    const known = new Set();
    const read = (path) => path.reduce((at, key) => at?.[key], said);
    const write = (path, value) => {
      const [first, ...rest] = path;
      const put = (at, [key, ...more], v) => {
        if (more.length) {
          at[key] = at[key] || {};
          put(at[key], more, v);
          if (empty(at[key])) delete at[key];
        } else if (v) at[key] = v;
        else delete at[key];
      };
      put(said, [first, ...rest], value);
      touch();
    };
    const parts = P.asked.parts.filter((p) => !forFolder || !["codes", "values"].includes(p.part)).map((p) => {
      const base = (path) => {
        const key = path.join(".");
        if (p.part === "values") return levels.codes[`values.${key}`];
        return p.part in levels ? levels[p.part][key] : levels.table[`${p.part}.${key}`];
      };
      const rows = p.rows.map((row) => {
        const path = [p.part, ...row.path];
        known.add(path.join("."));
        const id = `f${++ids}`;
        const group = row.path.length > 1 ? P.groups.find((g) => g.name === row.path[0])?.title : "";
        const node = h("select", { id, disabled: row.locked, onchange: (e) => { write(path, e.target.value); node.className = e.target.value; } },
          h("option", { value: "" }, row.locked ? "Always required" : `${usual}: ${base(row.path)}`),
          Object.keys(P.levels).map((l) => h("option", { value: l }, l.charAt(0).toUpperCase() + l.slice(1))));
        node.value = read(path) ?? "";
        node.className = node.value;
        return h("div", { class: "asked", "data-path": ["requirements", ...path].join("."), title: row.help },
          h("label", { for: id }, row.title, group && h("span", { class: "muted" }, ` ${group}`)), node);
      });
      const open = (p.part === "table" && !forFolder) || Boolean(said[p.part]) || opened.has(p);
      return rows.length ? h("details", { class: "part", open, ontoggle: (e) => { if (e.target.open) opened.add(p); else opened.delete(p); } },
        h("summary", {}, p.title), rows) : null;
    });
    const flat = (at, path = []) => Object.entries(at).flatMap(([k, v]) => (v && typeof v === "object" ? flat(v, [...path, k]) : [[[...path, k].join("."), v]]));
    const others = flat(said).filter(([key]) => !known.has(key));
    return h("div", {}, parts, others.length
      ? h("p", { class: "help" }, `Also set in the file: ${others.map(([k, v]) => `${k} ${v}`).join(", ")}.`) : null);
  };

  const policy = () => [
    h("header", {}, h("h1", {}, "Required fields"),
      h("p", { class: "muted" }, "What every table in this project has to say. A folder can ask for more or for less."),
      h("dl", { class: "levels" }, Object.entries(P.levels).map(([l, said]) => [h("dt", {}, l), h("dd", {}, said)]))),
    asks(S.data, P.asked.declared, "Default")];

  // Somebody may be typing when the form is drawn again. What the file gets
  // has no space at the end, but they are only between two words.
  const retype = (from, to) => {
    const bare = (text) => text.replace(/[^\p{L}\p{N}]+/gu, "").toLowerCase();
    if (!from.matches("input, textarea") || from.type !== to.type || bare(from.value) !== bare(to.value)) return;
    if (to.value !== from.value) to.value = from.value;
    if (from.selectionStart !== null) to.setSelectionRange(from.selectionStart, from.selectionEnd);
  };

  const draw = () => {
    const scroll = window.scrollY;
    // The same place in the same field, as other fields may come and go. An
    // entry goes by its place in the list: typing a name changes its path.
    const CONTROLS = "input, select, textarea, button, summary";
    const active = document.activeElement;
    const row = active.closest?.(".form .entry");
    const at = row?.closest("section") || active.closest?.(".form [data-path]");
    const nth = row ? [...at.querySelectorAll(".entry")].indexOf(row) : -1;
    const focus = at ? [...(row || at).querySelectorAll(CONTROLS)].indexOf(active) : -1;
    const [ask, words] = about("kind", P.kinds[S.kind] || {});
    ask?.removeAttribute("tabindex"); // no field to press F1 in
    ask?.setAttribute("title", "Explain");
    const form = h("div", { class: `form ${S.kind}` },
      h("p", { class: "kind" }, S.kind !== "requirements" && h("span", { class: `badge ${S.kind}` }, KIND_NAMES[S.kind]), ask,
        S.data.draft && h("span", { class: "badge wanted" }, "Draft"),
        S.file && h("code", {}, S.file), actions()), words,
      { rename: renaming, delete: deleting }[S.asking]?.() || null,
      { folder, requirements: policy }[S.kind]?.() || table());
    const old = view.querySelector(".form");
    if (old) old.replaceWith(form);
    else view.replaceChildren(h("div", { class: "split" }, form, pane()));
    if (focus >= 0) {
      const again = form.querySelector(`[data-path="${CSS.escape(at.dataset.path)}"]`);
      const next = (row ? again?.querySelectorAll(".entry")[nth] : again)?.querySelectorAll(CONTROLS)[focus];
      next?.focus({ preventScroll: true });
      if (next) retype(active, next);
    }
    window.scrollTo(0, scroll);
    paint();
    bar();
  };

  const pane = () => {
    const tabs = { requirements: [["gaps", "What is missing"], ["file", "varda.yaml"]],
      folder: [["page", "Page"], ["gaps", "What is missing"], ["file", "File"]] }[S.kind] || [["page", "Page"], ["file", "File"]];
    if (!tabs.some(([name]) => name === tab)) tab = tabs[0][0];
    const parts = { page: h("iframe", { id: "page", title: "The page in the documentation" }),
      gaps: h("div", { id: "gaps" }), file: h("pre", { id: "text", tabindex: 0 }) };
    const turn = (to) => {
      tab = to;
      for (const [name, part] of Object.entries(parts)) part.hidden = name !== tab;
      node.querySelectorAll("[role=tab]").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.tab === tab)));
    };
    const node = h("aside", { class: "pane" },
      h("div", { class: "tabs", role: "tablist" }, tabs.map(([name, label]) =>
        h("button", { role: "tab", "data-tab": name, onclick: () => turn(name) }, label))),
      Object.values(parts));
    turn(tab);
    return node;
  };

  // --- what changed since the last commit ----------------------------------

  let C = { committed: false, changes: [] };
  // Not waited for: Git may be slow, and nothing else here needs it.
  const count = async () => {
    const before = JSON.stringify(C);
    try {
      C = await ask("/api/changes");
    } catch { return; }
    $("changes").hidden = !C.committed;
    $("changes").querySelector(".number").textContent = C.changes.length;
    if (web) bar();
    // Only for something new: somebody may be typing in it.
    if (JSON.stringify(C) !== before) redraw(() => $("dialog").querySelector(".changed"));
  };

  // The list again, once a click that is under way is over, as in the form.
  const redraw = (still) => {
    if (pressed) setTimeout(redraw, 50, still);
    else if ($("dialog").open && still()) drawChanges();
  };

  const STATES = { new: "new", changed: "changed", deleted: "deleted", renamed: "renamed from", moved: "moved from" };
  const dialog = (heading, ...kids) => {
    const node = $("dialog");
    const close = h("button", { type: "button", onclick: () => node.close() }, "Close");
    node.replaceChildren(h("h2", { id: "dialog-title" }, heading), ...kids.filter(Boolean), h("div", { class: "foot" }, close));
    if (!node.open) node.showModal();
  };

  let undone = null; // {title, file}: what was just undone, to put it back
  let refused = "";
  const drawChanges = () => {
    const act = async (path, file) => {
      refused = "";
      let to;
      try {
        to = (await ask(path, { file })).now;
      } catch (error) {
        refused = error.message;
        return drawChanges();
      }
      // The page behind this shows the file as it is now, if there is one.
      const shown = S?.file;
      await load();
      const still = (at) => [...P.tables, ...P.codes].some((t) => t.file === at) || P.folders.some((f) => `tables/${f.path}/${FOLDER}` === at) || at === "varda.yaml";
      if (!shown || still(shown)) await route();
      else go(still(to) ? `#/${to}` : "#/");
      await count();
      drawChanges();
      $("dialog").querySelector(".done button, .foot button").focus();
    };
    const undo = (c) => act("/api/undo", c.file).then(() => { if (!refused) { undone = c; drawChanges(); } });
    const line = (c) => {
      const link = c.kind === "project" ? c.what.some((w) => /requirements/.test(w)) && "#/requirements" : c.state !== "deleted" && `#/${c.file}`;
      const row = h("li", {},
        link ? h("a", { href: link, onclick: () => $("dialog").close() }, c.title) : h("span", {}, c.title),
        h("span", { class: "muted" }, [STATES[c.state], c.once || (c.state === "moved" && "no folder")].filter(Boolean).join(" ")),
        h("button", { type: "button", class: "plain", disabled: Boolean(S?.dirty), "aria-label": `Undo the changes to ${c.title}`,
          title: SAYS.back, onclick: async (e) => {
            e.target.disabled = true;
            try {
              const also = (await ask("/api/undo", { file: c.file, only_say: true })).with;
              if (!also.length) return await undo(c);
              row.append(h("div", { class: "asking" },
                h("p", {}, `${listed(also)} ${also.length > 1 ? "go" : "goes"} back too: one would be wrong without the other.`),
                h("div", { class: "foot" }, h("button", { type: "button", class: "main", onclick: () => undo(c) }, "Undo them together"),
                  h("button", { type: "button", onclick: drawChanges }, "Cancel"))));
              row.querySelector(".asking button").focus();
            } catch (error) {
              refused = error.message;
              drawChanges();
            }
          } }, "Undo"),
        c.what.map((w) => h("p", {}, w)));
      return row;
    };
    const back = undone;
    const crossed = C.crossed || [];
    dialog("Your changes",
      crossed.length > 0 && h("section", { class: "crossed" }, crossed.map(choosing)),
      C.committed && h("p", { class: "muted" }, `The tables, code lists, folders and settings that ${SAYS.since}.`),
      S?.dirty && h("p", { class: "finding warning" }, "What you haven't saved yet isn't in this list. Save it first, and then you can undo things here."),
      refused ? h("p", { class: "done wrong", role: "alert" }, refused)
        : back && h("p", { class: "done", role: "status" }, `The changes to ${back.title} are undone.`,
          h("button", { type: "button", class: "plain", disabled: Boolean(S?.dirty), onclick: () => { undone = null; act("/api/restore", back.file); } }, "Put them back")),
      C.changes.length ? h("ul", { class: "changed" }, C.changes.map(line))
        : h("p", { class: "changed" }, C.committed ? "No changes yet." : SAYS.none),
      C.changes.length > 0 && (!web || crossed.length ? !web && h("p", { class: "muted" }, "They are in your project folder. Commit them with Git and open a pull request, as usual.") : web.isOn() ? proposing() : requesting()),
      web && account());
  };

  // The same file was changed elsewhere: by somebody else, or by the same
  // person at another computer.
  const choosing = (c) => {
    const settle = (mine) => async () => {
      await ask("/api/settle", { file: c.file, mine });
      await load();
      if (S && !S.dirty) await route();
      drawChanges();
    };
    return h("div", { class: "finding warning" },
      h("p", {}, h("strong", {}, c.title), c.gone ? " was deleted elsewhere after you changed it here." : " was also changed elsewhere, after you changed it here."),
      c.what.length > 0 && h("p", {}, "Yours compared with the other:"),
      c.what.map((w) => h("p", {}, w)),
      h("div", { class: "choose" }, h("button", { type: "button", onclick: settle(true) }, "Keep mine"),
        h("button", { type: "button", onclick: settle(false) }, "Take the other")));
  };

  // Signed in: the draft is on GitHub, and becomes a pull request.
  let named = "";
  const proposing = () => {
    if (S?.dirty) return h("p", { class: "muted" }, "Save what you are working on to propose it.");
    const { pull, conflicted } = web.state;
    if (pull) {
      return h("section", { class: "request" },
        h("p", {}, "These changes are in review: ", h("a", { href: pull.url, target: "_blank", rel: "noopener" }, `#${pull.number}, ${pull.title}`),
          ". What you save here is added to them."),
        conflicted && h("p", { class: "finding warning" }, "Somebody else changed the same lines meanwhile. GitHub shows which, and lets you choose."));
    }
    const said = h("p", { role: "status" });
    const title = h("input", { id: "named", value: named, oninput: (e) => { named = e.target.value; } });
    const text = h("textarea", { id: "why", rows: 2, oninput: (e) => { why = e.target.value; } });
    text.value = why;
    const button = h("button", { type: "button", class: "main", disabled: true }, "Propose these changes");
    ask("/api/proposal", {}).then((found) => {
      if (!named) title.value = found.title;
      button.disabled = false;
      button.onclick = async () => {
        button.disabled = true;
        said.replaceChildren("Opening your proposal on GitHub…");
        try {
          await web.propose(title.value.trim() || found.title, [why.trim(), found.body].filter(Boolean).join("\n\n"));
          named = why = "";
          drawChanges();
        } catch (error) {
          button.disabled = false;
          said.replaceChildren(error.message);
        }
      };
    }).catch((error) => said.replaceChildren(error.message));
    return h("section", { class: "request" },
      h("p", {}, "These changes are in a draft of your own on GitHub. The tables stay as they are until somebody accepts your proposal."),
      h("label", { for: "named" }, "Title"), title,
      h("label", { for: "why" }, "Why is it needed? ", h("span", { class: "muted" }, "optional")), text, button, said);
  };

  // What to do when GitHub doesn't have it: ask once more, or sign in again.
  const retry = () => (web.isOn() && !web.state.expired
    ? h("button", { type: "button", class: "plain", onclick: () => { notice(""); web.send(); } }, "Try again")
    : h("button", { type: "button", class: "plain", onclick: () => { notice(""); signingIn(); } }, "Sign in"));

  // Who is signed in, or how to.
  const account = () => {
    if (!web.repo) return null;
    const { user, published, problem } = web.state;
    return h("div", { class: "account", id: "account" },
      problem && h("p", { class: "finding warning", role: "alert" }, problem, " ",
        web.isOn() && retry()),
      published && h("p", {}, "Your proposal ", h("a", { href: published.url, target: "_blank", rel: "noopener" }, `#${published.number}, ${published.title}`),
        ", was accepted. The website has it within minutes."),
      web.isOn()
        ? h("p", { class: "muted" }, `Signed in to GitHub as ${user}. `, h("button", { type: "button", class: "plain", disabled: Boolean(S?.dirty), onclick: web.signOut }, "Sign out"))
        : h("p", { class: "muted" }, "Can you change the repository yourself? ",
          h("button", { type: "button", class: "plain", disabled: Boolean(S?.dirty), onclick: signingIn }, "Sign in to GitHub"), " to keep a draft there and propose it."));
  };

  const signingIn = () => {
    const said = h("p", { role: "alert" });
    const key = h("input", { id: "key", type: "password", autocomplete: "off", spellcheck: false, placeholder: "github_pat_…" });
    const link = h("a", { target: "_blank", rel: "noopener" }, "Create a token on GitHub");
    web.newToken().then((to) => { link.href = to; });
    const button = h("button", { type: "submit", class: "main" }, "Sign in");
    const form = h("form", { class: "request" },
      h("ol", {},
        h("li", {}, link, ". What it needs is filled in already."),
        h("li", {}, "There, under ", h("em", {}, "Repository access"), ", choose ", h("strong", {}, web.repo), ", and then ", h("em", {}, "Generate token"), "."),
        h("li", {}, "Copy the token and paste it here.")),
      h("label", { for: "key" }, "Token"), key, button, said,
      h("p", { class: "muted" }, "It stays in this tab and goes to GitHub only. Close the tab or sign out, and it is gone from here."));
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      button.disabled = true;
      said.replaceChildren("Asking GitHub…");
      const problem = await web.signIn(key.value).catch((error) => error.message);
      button.disabled = false;
      if (problem) said.replaceChildren(problem);
      else await showChanges();
    });
    if (web.leave) {
      dialog("Sign in to GitHub", h("section", { class: "request" },
        h("p", {}, "GitHub asks whether this editor may act for you, and brings you back to this page. What you changed is kept."),
        h("button", { type: "button", class: "main", onclick: web.leave }, "Sign in with GitHub")),
      h("details", { class: "request" }, h("summary", {}, "Or use an access token"), form));
      return;
    }
    dialog("Sign in to GitHub", form);
    key.focus();
  };

  // On a website: a GitHub issue with all of it, for the people who keep the
  // tables. It opens in a tab of its own, where somebody still has to send it.
  let why = "";
  const requesting = () => {
    if (S?.dirty) return h("p", { class: "muted" }, "Save what you are working on to ask for it.");
    const said = h("p", { role: "status" });
    const text = h("textarea", { id: "why", rows: 2, oninput: (e) => { why = e.target.value; said.replaceChildren(); } });
    text.value = why;
    const button = h("button", { type: "button", class: "main", disabled: true }, "Ask for these changes");
    // Written before the click: a browser opens a tab and copies only at once.
    web.request().then((send) => {
      button.disabled = false;
      button.onclick = async () => {
        const { opened, copying, text: all, to } = send(why);
        if (opened) {
          said.replaceChildren("GitHub opens in a new tab. Read it through and choose Create there.");
          return;
        }
        const copied = await copying;
        said.replaceChildren(to ? "It is too long to fill in on GitHub for you. " : "",
          copied ? "The request is copied. " : "Copy the request below. ",
          to ? h("a", { href: to, target: "_blank", rel: "noopener" }, "Open GitHub and paste it there") : "Send it to the people who keep these tables.",
          copied ? "" : h("textarea", { rows: 8, readonly: true, "aria-label": "The request" }, all));
      };
    }).catch((error) => said.replaceChildren(error.message));
    return h("section", { class: "request" },
      h("p", {}, "Only you can see these changes: they are kept in this browser. Ask for them, and the people who keep these tables can take them over."),
      h("label", { for: "why" }, "Why is it needed? ", h("span", { class: "muted" }, "optional")), text, button, said);
  };
  const showChanges = async () => {
    undone = null;
    refused = "";
    drawChanges();
    await count();
  };

  // --- finding, and doing what was found -----------------------------------

  const MAC = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
  const MOD = MAC ? "⌘" : "Ctrl+";
  let places = null; // every column, and what else a table is called
  let wanted = null; // {file, path}: a place to show once its file is open

  const visit = (file, path) => {
    if (S?.file === file) return showPlace(path);
    wanted = { file, path };
    go(`#/${file}`);
  };
  const recent = () => recall(`recent-${P.title}`, []);
  const visited = (file) => remember(`recent-${P.title}`, [file, ...recent().filter((f) => f !== file)].slice(0, 8));

  // Everything there is to open. What is in a table comes after tables.
  const things = () => {
    const at = (t) => ({ title: t.title, about: t.description, also: places?.also[t.file] || [], file: t.file, run: () => go(`#/${t.file}`) });
    return [
      ...P.tables.map((t) => ({ ...at(t), sub: KIND_NAMES[t.kind] || "Table", weight: 1 })),
      ...P.codes.map((t) => ({ ...at(t), sub: KIND_NAMES.codes, weight: 0.8 })),
      ...P.folders.filter((f) => f.path).map((f) => ({ ...at({ ...f, file: `tables/${f.path}/${FOLDER}` }), sub: KIND_NAMES.folder, weight: 0.7 })),
      ...P.shared.filter((t) => t.page).map((t) => ({ title: t.title, about: t.description, sub: `Shared by ${t.by}`, weight: 0.6,
        run: () => window.open(`${site}${t.page}`, "_blank", "noopener") })),
      ...(places?.columns || []).map((c) => ({ title: c.title, about: c.about, also: c.also, sub: `in ${c.in}`, run: () => visit(c.file, c.path.join(".")) })),
      ...allTerms().map((t) => {
        const v = besideOf(t);
        const to = v?.open ? filled(v.open, { iri: t.iri }) : t.page;
        return to && { title: t.name, about: t.definition, also: t.also, sub: `${t.says} in the vocabulary`, weight: -1,
          run: () => (v?.open ? window.open(to, `varda-${v.name}`) : window.open(to, "_blank", "noopener")) };
      }).filter(Boolean)];
  };

  // What can be done from here. `also` are other words for it, and a rare
  // one is only listed for somebody who types it.
  const doable = () => {
    const out = [];
    const add = (title, run, { keys, also = "", rare = true, when = true } = {}) => {
      if (when) out.push({ title, run, keys, rare, also: also.split(" ").filter(Boolean) });
    };
    const [rename, remove] = view.querySelectorAll(".form > .kind .actions button");
    add("Sign in to GitHub", signingIn, { also: "login token draft propose", when: Boolean(web?.repo && !web.isOn() && !S?.dirty) });
    add("Sign out of GitHub", () => web.signOut(), { also: "logout token", when: Boolean(web?.isOn() && !S?.dirty) });
    add("Save", save, { keys: `${MOD}S`, also: "store keep write", rare: false, when: Boolean(S?.dirty) });
    add("Go to the first thing to do", toFirst, { also: "todo missing required recommended wrong error", rare: false, when: !$("todo").hidden });
    if (rename) add(`Rename this ${thing()}…`, () => rename.click(), { also: "name title change call" });
    if (remove) add(`Delete this ${thing()}…`, () => remove.click(), { also: "remove erase drop" });
    if (S) {
      for (const [name, label] of [["page", "Show the page beside the form"], ["file", "Show the file beside the form"], ["gaps", "Show what is missing"]]) {
        const button = view.querySelector(`[data-tab="${name}"]`);
        add(label, () => button.click(), { also: "preview yaml source text", when: Boolean(button) });
      }
      for (const field of view.querySelectorAll(".form .field[data-path]")) {
        const label = field.querySelector(":scope > .label > label, :scope > .label > span")?.textContent;
        if (label && !field.closest(".entry")) add(`Go to ${label}`, () => showPlace(field.dataset.path), { also: "change edit field fill" });
      }
    }
    for (const [kind, label] of MAKE) add(label, () => go(`#/new/${kind}`), { also: "add create make table", rare: ["bridge", "folder"].includes(kind) });
    add("Your changes", showChanges, { also: `changed diff undo git commit pending${web ? " request ask send propose issue github" : ""}`, rare: false });
    add("Every table", () => go("#/"), { also: "home start overview bus matrix list", rare: false, when: Boolean(S) });
    add("Required fields", () => go("#/requirements"), { also: "settings requirements recommended optional policy rules", rare: false });
    add("Documentation", () => window.open(`${site}index.html`, "_blank", "noopener"), { also: "website site published pages", rare: false });
    for (const [w, label] of ways()) add(`Group the tables by ${label.toLowerCase()}`, () => { remember("way", w); if (S) go("#/"); else home(); }, { also: "sort order overview" });
    if (window.termloomTheme && !window.termloomTheme.locked) {
      for (const [theme, label] of [["light", "light"], ["dark", "dark"], ["", "as your computer is set"]]) {
        add(`Theme: ${label}`, () => window.termloomTheme(theme), { also: "colours appearance night mode system", when: window.termloomTheme() !== theme });
      }
    }
    add("Keyboard shortcuts", showKeys, { keys: "?", also: "keys hotkeys help", rare: false });
    return out;
  };

  const showKeys = () => dialog("Keyboard shortcuts", h("table", {}, h("tbody", {}, [
    [`${MOD}K`, "Find a table, column or action"], ["/", "Find a table, column or action"], [`${MOD}S`, "Save"],
    ["F1", "Explain the field you are in"], ["?", "These shortcuts"], ["Esc", "Close a dialog"],
  ].map(([key, what]) => h("tr", {}, h("td", {}, h("kbd", {}, key)), h("td", {}, what))))));

  const hits = (text) => {
    const only = text.startsWith("/");
    const words = (only ? text.slice(1) : text).trim();
    const can = doable();
    if (!words) {
      const known = new Map(only ? [] : things().filter((t) => t.file).map((t) => [t.file, t]));
      const last = recent().filter((f) => f !== S?.file && known.has(f)).slice(0, 5).map((f) => ({ ...known.get(f), sub: "opened recently" }));
      return [...last, ...can.filter((a) => only || !a.rare)];
    }
    // A name first, in what there is and then in what can be done.
    const found = only ? [] : window.palette.find(things(), words, 12);
    const done = window.palette.find(can, words, 8);
    const sure = done.filter((d) => d.total >= 3 * words.split(/\s+/).length);
    const say = (f) => ({ ...f.item, sub: [f.item.sub, f.by && `“${f.by}”`].filter(Boolean).join(" · ") });
    // What was only nearly typed doesn't stand beside what was.
    const real = found.some((f) => f.total > 0) || !done.length ? found : [];
    return [...real.slice(0, sure.length ? 10 : 12), ...(real.length && sure.length ? sure : done)].slice(0, 16).map(say);
  };

  const openPalette = async () => {
    const again = window.palette.open($("palette"), h, { label: "Find a table, column or action", hits,
      foot: ["Finds tables, columns, codes and terms by any of their names, and what you want to do: try “required” or “dark”. Start with ",
        h("kbd", {}, "/"), " for actions only. ", h("kbd", {}, "?"), " shows all shortcuts."] });
    if (!again || places) return;
    try {
      places = await ask("/api/places");
      if ($("palette").open) again();
    } catch { /* the tables are there without it */ }
  };

  // --- getting around ------------------------------------------------------

  const go = (to) => { location.hash = to; };
  const route = async () => {
    if (S?.dirty) {
      const next = location.hash;
      history.replaceState(null, "", here || "#/");
      const leave = (then) => () => { notice(""); then(); };
      notice("There are changes here that are not saved.",
        h("button", { onclick: leave(async () => { await save(); if (!S?.dirty) go(next); }) }, "Save and go on"),
        h("button", { onclick: leave(() => { S.dirty = false; go(next); }) }, "Throw them away"));
      return;
    }
    here = location.hash;
    const now = here;
    S = null;
    notice("");
    window.scrollTo(0, 0);
    const at = here.replace(/^#\/?/, "");
    if (!web || P) view.replaceChildren(); // else it says that varda starts
    try {
      await load();
      if (here !== now) return;
      view.replaceChildren();
      if (at.startsWith("new/")) make(at.slice(4));
      else if (at === "requirements") requirements();
      else if (at.endsWith(`/${FOLDER}`) && !P.folders.find((f) => f.path === folderOf(at))?.described) await describe(at);
      else if (at.startsWith("at/")) await openAt(decodeURIComponent(at.slice(3)));
      else if (at) {
        await open(at);
        if (S?.file === at) visited(at);
        if (wanted?.file === at) showPlace(wanted.path);
        wanted = null;
      }
      else {
        home();
        offer();
      }
    } catch (error) {
      notice(error.message);
    }
    previewed.then(look); // last, as it reads the project too
  };

  $("save").addEventListener("click", save);
  $("todo").addEventListener("click", toFirst);
  document.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key === "s") {
      e.preventDefault();
      if (S?.dirty) save();
    }
    if ((e.metaKey || e.ctrlKey) && !e.shiftKey && !e.altKey && e.key === "k") {
      e.preventDefault();
      if (!$("dialog").open) openPalette();
    }
    const typing = e.target.closest?.("input, select, textarea");
    if (!typing && !document.querySelector("dialog[open]") && !e.metaKey && !e.ctrlKey && !e.altKey && (e.key === "/" || e.key === "?")) {
      e.preventDefault();
      if (e.key === "/") openPalette();
      else showKeys();
    }
    if (e.key === "F1") {
      const ask = e.target.closest?.("[data-path]")?.querySelector(".ask");
      if (ask) {
        e.preventDefault();
        ask.click();
      }
    }
  });
  window.addEventListener("beforeunload", (e) => { if (S?.dirty) e.preventDefault(); });
  window.addEventListener("hashchange", route);
  // Somebody may have committed, or changed a file by hand, in the meantime.
  window.addEventListener("focus", () => { look(); count(); });
  $("find").addEventListener("click", openPalette);
  $("find").querySelector("kbd").textContent = `${MOD}K`;
  $("changes").addEventListener("click", showChanges);
  for (const node of [$("palette"), $("dialog")]) node.addEventListener("click", (e) => { if (e.target === node) node.close(); });
  // What GitHub has may be newer than what the page shows.
  let told = "";
  const trouble = () => {
    const { problem } = web.state;
    // A save clears what was said, and it may still be so.
    if (problem === told && !(problem && $("notice").hidden)) return;
    told = problem;
    if (!problem) notice("");
    else notice(problem, retry());
  };
  web?.listen(async (again) => {
    bar();
    if (!P) return; // it is still starting
    trouble();
    if (again) {
      await load();
      if (S && !S.dirty) await route();
      await crossing();
    }
    redraw(() => $("dialog").querySelector(".account") && $("account").textContent !== account()?.textContent);
  });
  const crossing = async () => {
    await count();
    const both = (C.crossed || []).map((c) => c.title);
    if (both.length) notice(`${listed(both)} ${both.length > 1 ? "were" : "was"} also changed elsewhere, after you did.`, h("button", { onclick: () => { notice(""); showChanges(); } }, "Look at both"));
  };
  route().then(() => {
    if (!web) return;
    trouble();
    crossing();
    if (web.returned && web.isOn()) showChanges(); // where they left to sign in
  });
})();
