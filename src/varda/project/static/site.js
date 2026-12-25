// Search, the menu on a small screen, what you are reading, what a word means,
// and the cards of terms. Everything else is plain pages; the theme is in theme.js, of the kit.
(() => {
  const up = document.body.dataset.up || "";
  const menu = document.querySelector(".menu");
  const small = matchMedia("(max-width: 860px)");
  const fold = () => { menu.open = !small.matches; };
  small.addEventListener("change", fold);
  fold();
  const here = menu.querySelector("[aria-current]");
  if (here) menu.scrollTop = here.offsetTop - menu.clientHeight / 2;

  const part = (tag, look, text) => {
    const made = document.createElement(tag);
    made.className = look;
    made.textContent = text;
    return made;
  };
  const box = document.getElementById("q");
  const list = document.getElementById("results");
  const pop = list.closest(".search-pop");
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

  const open = (yes) => {
    pop.hidden = !yes;
    box.setAttribute("aria-expanded", String(yes));
    if (!yes) box.removeAttribute("aria-activedescendant");
  };
  const mark = () => {
    [...list.children].forEach((line, i) => {
      const on = i === chosen && line.id !== "";
      line.setAttribute("aria-selected", String(on));
      line.querySelector("a")?.classList.toggle("active", on);
      if (on) box.setAttribute("aria-activedescendant", line.id);
    });
  };
  const show = () => {
    const words = box.value.toLowerCase().split(/\s+/).filter(Boolean);
    open(words.length > 0);
    if (!words.length) return;
    const found = all
      .filter((item) => !item.c)
      .map((item) => [score(item, words), item])
      .filter(([points]) => points)
      .sort((a, b) => b[0] - a[0])
      .slice(0, 12);
    chosen = 0;
    list.replaceChildren(
      ...found.map(([, item], i) => {
        const line = document.createElement("li");
        line.id = `result-${i}`;
        line.setAttribute("role", "option");
        const link = document.createElement("a");
        link.tabIndex = -1;
        link.href = elsewhere(item) ? item.u : up + item.u;
        const name = part("span", "r-name", item.n);
        const kind = part("span", "r-meta", elsewhere(item) ? `${item.k} in the vocabulary` : item.k);
        link.append(name, kind);
        line.append(link);
        return line;
      }),
    );
    if (!found.length) list.append(part("li", "r-note muted", `Nothing is called ${box.value.trim()}`));
    mark();
  };

  const choose = (step) => {
    const count = list.querySelectorAll("a").length;
    if (!count) return;
    chosen = (chosen + step + count) % count;
    mark();
    list.children[chosen].scrollIntoView({ block: "nearest" });
  };

  box.addEventListener("input", show);
  box.addEventListener("focus", show);
  box.addEventListener("keydown", (event) => {
    if (event.key === "ArrowDown") choose(1);
    else if (event.key === "ArrowUp") choose(-1);
    else if (event.key === "Enter") list.children[chosen]?.querySelector("a")?.click();
    else if (event.key === "Escape") { open(false); box.blur(); }
    else return;
    event.preventDefault();
  });
  document.addEventListener("click", (event) => {
    if (!event.target.closest(".search")) open(false);
  });
  // The keys termloom's website has.
  document.addEventListener("keydown", (event) => {
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName);
    const command = (event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k";
    if (command || (event.key === "/" && !typing)) {
      box.focus();
      box.select();
      event.preventDefault();
    }
  });

  // On this page: the part being read is the last one whose heading has
  // passed the top bar, and at the end of the page the last one there is.
  const parts = [...document.querySelectorAll(".rail a")].map((link) => [
    link, document.getElementById(link.hash.slice(1)),
  ]);
  const read = () => {
    const end = scrollY > 0 && innerHeight + scrollY >= document.documentElement.scrollHeight - 2;
    let now = 0;
    parts.forEach(([, to], i) => { if (end || to.getBoundingClientRect().top < 140) now = i; });
    parts.forEach(([link], i) => {
      if (i === now) link.setAttribute("aria-current", "location");
      else link.removeAttribute("aria-current");
    });
  };
  for (const [link, to] of parts) {
    link.addEventListener("click", () => { if (to.tagName === "DETAILS") to.open = true; });
  }
  if (parts.length) {
    addEventListener("scroll", read, { passive: true });
    read();
  }

  // What a word means. The question mark beside it is a link to the
  // documentation, so it works without this. Here it opens the short text
  // below the word (assets/words.js, loaded at the first click).
  const loaded = () => new Promise((yes, no) => {
    if (window.VARDA_WORDS) { yes(); return; }
    const script = document.createElement("script");
    script.src = `${up}assets/words.js`;
    script.onload = yes;
    script.onerror = no;
    document.head.append(script);
  });
  const explained = (ask) => {
    const [text, formal] = window.VARDA_WORDS[ask.dataset.word];
    const said = part("div", "explained", "");
    said.id = `explained-${ask.dataset.word}`;
    const more = part("a", "", "Read more");
    Object.assign(more, { href: ask.href, target: "_blank", rel: "noopener" });
    const line = part("p", "", formal ? `${formal} · ` : "");
    line.append(more);
    said.append(part("p", "", text), line);
    // With the value in a list of names and values, and otherwise below.
    const name = ask.closest("dt");
    if (name) name.nextElementSibling.append(said);
    else ask.closest("h2, p").after(said);
    ask.setAttribute("aria-controls", said.id);
    return said;
  };
  for (const ask of document.querySelectorAll("a.explain[data-word]")) {
    let said = null;
    ask.setAttribute("role", "button");
    ask.setAttribute("aria-expanded", "false");
    ask.addEventListener("click", (event) => {
      if (event.ctrlKey || event.metaKey || event.shiftKey) return;
      event.preventDefault();
      loaded().then(() => {
        if (said) said.hidden = !said.hidden;
        else said = explained(ask);
        ask.setAttribute("aria-expanded", String(!said.hidden));
      }, () => { location.href = ask.href; });
    });
    ask.addEventListener("keydown", (event) => {
      if (event.key === " ") { event.preventDefault(); ask.click(); }
    });
  }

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
  const openCard = (link) => {
    close();
    const term = terms.get(link.getAttribute("href"));
    const old = term.s === "deprecated" || term.s === "withdrawn";
    const name = part("p", "hc-name", `${term.n} `);
    if (term.s) name.append(part("span", `badge s-${term.s}`, term.s));
    const lines = [part("p", "hc-where", [term.w, term.k].filter(Boolean).join(" \u203a ")), name];
    if (old) lines.push(part("p", "hc-note", term.r ? `Use ${term.r} instead.` : "No longer in use."));
    lines.push(part("p", term.d ? "hc-def" : "muted", term.d || "No definition yet."));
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
    opening = setTimeout(() => openCard(link), 350);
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
    if (link?.matches(":focus-visible")) openCard(link);
  });
  main.addEventListener("focusout", (event) => { if (on && linked(event.target) === on) close(); });
  document.addEventListener("keydown", (event) => { if (event.key === "Escape" && on) close(); });
  addEventListener("scroll", () => { if (on) place(); }, { passive: true });
})();
