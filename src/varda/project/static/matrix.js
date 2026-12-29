// A large bus matrix, on the site and in the editor: boxes to filter it, and
// the names stay in view while it scrolls. A small one is left as it is, and
// without this script a large one is only long.
(() => {
  const ROWS = 20;
  const COLUMNS = 12;
  const said = { fact: "", dimension: "" }; // the editor draws its page again

  const fits = (name, words) => words.every((word) => name.includes(word));
  const wordsOf = (text) => text.toLowerCase().split(/\s+/).filter(Boolean);

  window.matrix = (table) => {
    const heads = [...table.tHead.rows[0].cells].slice(1);
    const rows = [...table.tBodies[0].rows];
    if (rows.length <= ROWS && heads.length <= COLUMNS) return;
    const nameOf = (cell) => cell.textContent.trim().toLowerCase();
    const dimensions = heads.map(nameOf);
    for (const head of heads) head.title = head.textContent.trim(); // a long one is cut off
    const facts = rows.map((row) => nameOf(row.cells[0]));
    const uses = rows.map((row) => heads.map((_, i) => Boolean(row.cells[i + 1].querySelector(".dot"))));

    const around = table.parentElement;
    around.classList.add("large");
    around.tabIndex = 0; // to scroll it with the keyboard
    around.setAttribute("role", "region");
    around.setAttribute("aria-label", "Bus matrix");

    const count = document.createElement("span");
    count.className = "muted";
    count.setAttribute("role", "status");
    // A fact stays if it fits and uses a dimension that fits. A dimension
    // stays if one of those facts uses it, so few facts make few columns.
    const filter = () => {
      const [fact, dimension] = [wordsOf(said.fact), wordsOf(said.dimension)];
      const wide = dimensions.map((name) => fits(name, dimension));
      const high = facts.map((name, r) => fits(name, fact) && (!dimension.length || uses[r].some((used, c) => used && wide[c])));
      const shown = wide.map((fit, c) => fit && (!fact.length || uses.some((used, r) => high[r] && used[c])));
      rows.forEach((row, r) => {
        row.hidden = !high[r];
        shown.forEach((yes, c) => { row.cells[c + 1].hidden = !yes; });
      });
      heads.forEach((head, c) => { head.hidden = !shown[c]; });
      const of = (all) => `${all.filter(Boolean).length} of ${all.length}`;
      count.textContent = fact.length || dimension.length ? `${of(high)} rows, ${of(shown)} dimensions` : "";
      around.hidden = !high.some(Boolean);
    };
    const box = (key, label) => {
      const made = document.createElement("input");
      Object.assign(made, { type: "search", className: "input", placeholder: label, autocomplete: "off", value: said[key] });
      made.setAttribute("aria-label", `${label} in the bus matrix`);
      made.addEventListener("input", () => { said[key] = made.value; filter(); });
      return made;
    };
    const bar = document.createElement("div");
    bar.className = "filter";
    bar.append(box("fact", "Filter facts"), box("dimension", "Filter dimensions"), count);
    around.before(bar);
    filter();
  };
  for (const table of document.querySelectorAll("table.matrix")) window.matrix(table);
})();
