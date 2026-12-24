// Search, the menu on a small screen, and the cards of terms. Everything else
// is plain pages.
(() => {
  const up = document.body.dataset.up || "";
  const menu = document.querySelector(".menu");
  const small = matchMedia("(max-width: 820px)");
  const fold = () => { menu.open = !small.matches; };
  small.addEventListener("change", fold);
  fold();

  const box = document.getElementById("q");
  const list = document.getElementById("hits");
  const all = (window.VARDA_SEARCH || []).map((item) => ({
    ...item,
    name: item.n.toLowerCase(),
    rest: `${item.a} ${item.d}`.toLowerCase(),
  }));
  let chosen = 0;

  const elsewhere = (item) => /^https?:\/\//.test(item.u);
  // A table comes before the term it is named after, and both before a column.
  const score = (item, words) => {
    let total = item.k.startsWith("in ") ? 0 : elsewhere(item) ? 0.5 : 1;
    for (const word of words) {
      if (item.name === word) total += 8;
      else if (item.name.startsWith(word)) total += 5;
      else if (item.name.includes(word)) total += 3;
      else if (item.rest.includes(word)) total += 1;
      else return 0;
    }
    return total;
  };

  const show = () => {
    const words = box.value.toLowerCase().split(/\s+/).filter(Boolean);
    list.hidden = !words.length;
    if (!words.length) return;
    const found = all
      .filter((item) => !item.c)
      .map((item) => [score(item, words), item])
      .filter(([points]) => points)
      .sort((a, b) => b[0] - a[0])
      .slice(0, 12);
    chosen = 0;
    list.replaceChildren(
      ...(found.length ? found : [[0, null]]).map(([, item], i) => {
        const line = document.createElement("li");
        if (!item) {
          line.className = "none";
          line.textContent = `Nothing is called ${box.value.trim()}`;
          return line;
        }
        const link = document.createElement("a");
        const kind = document.createElement("span");
        link.href = elsewhere(item) ? item.u : up + item.u;
        link.append(`${item.n} `, kind);
        kind.textContent = elsewhere(item) ? `${item.k} in the vocabulary` : item.k;
        line.setAttribute("aria-selected", i === 0);
        line.append(link);
        return line;
      }),
    );
  };

  const choose = (step) => {
    const lines = [...list.children];
    lines[chosen]?.setAttribute("aria-selected", false);
    chosen = (chosen + step + lines.length) % lines.length;
    lines[chosen].setAttribute("aria-selected", true);
    lines[chosen].scrollIntoView({ block: "nearest" });
  };

  box.addEventListener("input", show);
  box.addEventListener("focus", show);
  box.addEventListener("keydown", (event) => {
    if (event.key === "ArrowDown") choose(1);
    else if (event.key === "ArrowUp") choose(-1);
    else if (event.key === "Enter") list.children[chosen]?.querySelector("a")?.click();
    else if (event.key === "Escape") { list.hidden = true; box.blur(); }
    else return;
    event.preventDefault();
  });
  document.addEventListener("click", (event) => {
    if (!event.target.closest(".search")) list.hidden = true;
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "/" && !/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName)) {
      menu.open = true;
      box.focus();
      event.preventDefault();
    }
  });

  // A term's card: its status, module and definition, when someone points at
  // the link or moves to it with the keyboard. The pointer can go onto the
  // card, and Escape closes it (WCAG 1.4.13). Not on a touch screen.
  const terms = new Map(all.filter(elsewhere).map((item) => [item.u, item]));
  const main = document.getElementById("main");
  const mouse = matchMedia("(hover: hover) and (pointer: fine)");
  const card = document.createElement("div");
  card.className = "hovercard";
  card.id = "hovercard";
  card.setAttribute("role", "tooltip");
  card.hidden = true;
  document.body.append(card);
  let on = null;
  let opening = 0;
  let closing = 0;

  const part = (tag, look, text) => {
    const made = document.createElement(tag);
    made.className = look;
    made.textContent = text;
    return made;
  };
  const linked = (from) => {
    const link = from.closest?.("a.term");
    return link && terms.has(link.getAttribute("href")) ? link : null;
  };
  // The definition is on the card, so the browser's own tooltip goes.
  if (mouse.matches) {
    for (const link of main.querySelectorAll("a.term")) {
      if (linked(link)) link.closest("[title]")?.removeAttribute("title");
    }
  }
  const place = () => {
    const at = on.getBoundingClientRect();
    card.style.left = "0";
    card.style.top = "0";
    const left = Math.max(8, Math.min(at.left, innerWidth - card.offsetWidth - 8));
    const below = at.bottom + 8 + card.offsetHeight <= innerHeight;
    card.style.left = `${left + scrollX}px`;
    card.style.top = `${(below ? at.bottom + 8 : at.top - card.offsetHeight - 8) + scrollY}px`;
  };
  const close = () => {
    clearTimeout(opening);
    clearTimeout(closing);
    card.hidden = true;
    on?.removeAttribute("aria-describedby");
    on = null;
  };
  const open = (link) => {
    close();
    const term = terms.get(link.getAttribute("href"));
    const old = term.s === "deprecated" || term.s === "withdrawn";
    const name = part("p", "hc-name", `${term.n} `);
    if (term.s) name.append(part("span", `tag${old ? " old" : term.s === "approved" ? " key" : ""}`, term.s));
    const lines = [part("p", "muted", [term.w, term.k].filter(Boolean).join(" \u203a ")), name];
    if (old) lines.push(part("p", "hc-old", term.r ? `Use ${term.r} instead.` : "No longer in use."));
    lines.push(part("p", term.d ? "" : "muted", term.d || "No definition yet."));
    card.replaceChildren(...lines);
    card.hidden = false;
    on = link;
    place();
    link.setAttribute("aria-describedby", "hovercard");
  };
  const later = () => { clearTimeout(closing); closing = setTimeout(close, 200); };

  main.addEventListener("pointerover", (event) => {
    const link = mouse.matches && event.pointerType !== "touch" && linked(event.target);
    if (!link) return;
    clearTimeout(closing);
    if (link === on) return;
    clearTimeout(opening);
    opening = setTimeout(() => open(link), 350);
  });
  main.addEventListener("pointerout", (event) => {
    if (!linked(event.target)) return;
    clearTimeout(opening);
    if (on && !card.contains(event.relatedTarget)) later();
  });
  card.addEventListener("pointerenter", () => clearTimeout(closing));
  card.addEventListener("pointerleave", later);
  main.addEventListener("focusin", (event) => {
    const link = linked(event.target);
    if (link?.matches(":focus-visible")) open(link);
  });
  main.addEventListener("focusout", (event) => { if (on && linked(event.target) === on) close(); });
  document.addEventListener("keydown", (event) => { if (event.key === "Escape" && on) close(); });
  addEventListener("scroll", () => { if (on) place(); }, { passive: true });
})();
