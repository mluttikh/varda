// What a choice does, under its help. Python says it in words (tryout.py);
// this draws it, and turns a yes or no for each dimension into the term.
(() => {
  const NAMES = { additive: "additive", semi_additive: "semi-additive", non_additive: "non-additive" };

  const grain = (h, given) => [h("p", {}, h("strong", {}, given.say), given.so && ` ${given.so}`, given.rows && ` ${given.rows}`)];

  // With a type chosen, what it leaves in the table; before that, what each
  // would mean for a report.
  const change = (h, given, type) => {
    const found = given.cases[type];
    const say = h("p", {}, h("strong", {}, given.say));
    if (!found) {
      return [say, h("ul", {}, Object.entries(given.cases).map(([name, one]) => h("li", {}, `Type ${name}: ${one.so}`)))];
    }
    const heads = [...given.columns, ...(found.columns || [])];
    return [say, h("p", {}, "The table then has:"),
      h("div", { class: "scroll" }, h("table", { class: "grid" },
        h("thead", {}, h("tr", {}, heads.map((name) => h("th", {}, name)))),
        h("tbody", {}, found.rows.map((row) => h("tr", {}, row.map((value) => h("td", {}, value || h("em", {}, "open")))))))),
      h("p", {}, found.so)];
  };

  // `answers` outlives a drawing, and `choose` writes the term and what goes
  // with it, on a click and never by itself.
  const sum = (h, given, answers, choose) => {
    const roles = given.over.map(([role]) => role);
    const result = h("p", { role: "status" });
    const button = h("button", { type: "button", onclick: () => choose(word(), never()) });
    const never = () => roles.filter((role) => answers[role] === false);
    const word = () => {
      if (roles.some((role) => !(role in answers))) return "";
      return !never().length ? "additive" : never().length === roles.length ? "non_additive" : "semi_additive";
    };
    const say = () => {
      const found = word();
      const left = roles.filter((role) => !(role in answers)).length;
      const names = given.over.filter(([role]) => answers[role] === false).map(([, title]) => title);
      const apart = names.length > 1 ? `${names.slice(0, -1).join(", ")} or ${names.at(-1)}` : names[0];
      result.replaceChildren(...(!found ? [`${left} ${left > 1 ? "questions" : "question"} to go.`]
        : [{ additive: "The sum is right over every dimension", semi_additive: `The sum is right, but not over ${apart}`,
             non_additive: "The sum is never right" }[found], ": that is ", h("strong", {}, NAMES[found]), "."]));
      button.hidden = !found || roles.every((role) => answers[role] === given.now[role]);
      button.textContent = `Choose ${NAMES[found] || ""}`;
    };
    const ask = ([role, title]) => {
      const pair = h("span", { class: "pair", role: "group", "aria-label": title }, [["Yes", true], ["No", false]].map(([label, value]) =>
        h("button", { type: "button", "aria-pressed": String(answers[role] === value), onclick: (e) => {
          answers[role] = value;
          for (const one of pair.children) one.setAttribute("aria-pressed", String(one === e.currentTarget));
          say();
        } }, label)));
      return h("li", {}, h("span", {}, title), pair);
    };
    const list = h("ul", { class: "asks" }, given.over.map(ask));
    say();
    return [h("p", {}, h("strong", {}, given.say), ` ${given.ask}`), list, result, button];
  };

  window.tryout = { grain, change, sum };
})();
