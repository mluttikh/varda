// Search, and the menu on a small screen. Everything else is plain pages.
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

  const score = (item, words) => {
    let total = item.k.startsWith("in ") ? 0 : 1;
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
        link.href = up + item.u;
        link.append(`${item.n} `, kind);
        kind.textContent = item.k;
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
})();
