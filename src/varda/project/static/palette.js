// The command palette: one box that finds a table, a column or a term, and
// does what somebody types. It knows how to find and to choose; edit.js says
// what there is. The keys and the words are those of termloom's editor.
(() => {
  // How well some words fit: every word has to be somewhere. The name counts
  // most, then another name, then what it says about itself.
  const score = (item, words) => {
    const name = item.title.toLowerCase();
    const starts = name.split(/[^\p{L}\p{N}]+/u);
    let total = item.weight || 0;
    for (const word of words) {
      const other = item.also?.find((n) => n.toLowerCase().includes(word));
      if (name === word) total += 8;
      else if (name.startsWith(word)) total += 5;
      else if (starts.some((s) => s.startsWith(word))) total += 4;
      else if (name.includes(word)) total += 3;
      else if (other) total += 2;
      else if (item.about?.toLowerCase().includes(word)) total += 1;
      else return null;
    }
    // Found by another name, it says which one.
    const by = words.every((w) => !name.includes(w)) && item.also?.find((n) => words.some((w) => n.toLowerCase().includes(w)));
    return { item, total: total + (name === words.join(" ") ? 8 : 0), by: by || "" };
  };

  // One letter wrong, missing, too many, or two the wrong way around.
  const near = (a, b) => {
    if (Math.abs(a.length - b.length) > 1) return false;
    let i = 0;
    while (i < a.length && a[i] === b[i]) i++;
    const rest = (n, m) => a.slice(i + n) === b.slice(i + m);
    return rest(1, 1) || rest(1, 0) || rest(0, 1) || (a[i] === b[i + 1] && a[i + 1] === b[i] && rest(2, 2));
  };
  const misspelled = (item, words) => {
    const known = [item.title, ...(item.also || [])].join(" ").toLowerCase().split(/[^\p{L}\p{N}]+/u);
    return words.every((w) => known.some((k) => k.startsWith(w) || (w.length > 3 && near(w, k))));
  };

  const find = (items, text, most) => {
    const words = text.toLowerCase().split(/\s+/).filter(Boolean);
    const found = items.map((item) => score(item, words)).filter(Boolean).sort((a, b) => b.total - a.total || a.item.title.length - b.item.title.length);
    if (found.length) return found.slice(0, most);
    return items.filter((item) => misspelled(item, words)).slice(0, most).map((item) => ({ item, total: 0, by: "" }));
  };

  // `hits` gives what fits a text: {title, sub, keys, run}.
  const open = (dialog, h, { label, hits, foot }) => {
    if (dialog.open) return dialog.close();
    let found = [];
    let at = 0;
    const list = h("ul", { id: "found", role: "listbox", "aria-label": "What was found" });
    const run = (hit) => { dialog.close(); hit.run(); };
    const mark = () => {
      [...list.querySelectorAll("[role=option]")].forEach((line, n) => line.setAttribute("aria-selected", String(n === at)));
      if (found.length) input.setAttribute("aria-activedescendant", `found-${at}`);
      else input.removeAttribute("aria-activedescendant");
    };
    const draw = () => {
      found = hits(input.value.trim());
      at = 0;
      list.replaceChildren(...found.map((hit, n) =>
        // The mouse goes down before the box loses its place.
        h("li", { id: `found-${n}`, role: "option", onmousedown: (e) => { e.preventDefault(); run(hit); } },
          h("span", {}, hit.title), h("span", { class: "end" },
            hit.sub && h("small", { class: "muted" }, hit.sub), hit.keys && h("kbd", {}, hit.keys)))));
      if (!found.length) list.append(h("li", { class: "muted", role: "presentation" }, "Nothing found."));
      mark();
    };
    const input = h("input", { type: "search", placeholder: `${label}…`, "aria-label": label, role: "combobox",
      "aria-controls": "found", "aria-expanded": "true", oninput: draw, onkeydown: (e) => {
        const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
        if (step && found.length) {
          at = (at + step + found.length) % found.length;
          mark();
          list.children[at].scrollIntoView({ block: "nearest" });
        } else if (e.key === "Enter" && found[at]) run(found[at]);
        else if (e.key === "Escape") dialog.close(); // a search box would only empty itself first
        else return;
        e.preventDefault();
      } });
    dialog.replaceChildren(input, list, h("p", { class: "help" }, foot));
    dialog.showModal();
    draw();
    input.focus();
    return draw; // for what comes in later
  };

  window.palette = { find, open };
})();
