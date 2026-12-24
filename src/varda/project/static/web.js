// The editor on a website: varda answers from a worker in this browser, and
// what somebody changes is kept here until they send it as a request.
window.vardaWeb = (() => {
  "use strict";
  const needs = window.VARDA_WEB;
  const MB = 1024 * 1024;
  const all = Object.values(needs.sizes).reduce((a, b) => a + b, 0);

  // --- what is kept ----------------------------------------------------------

  // By the address of the website, as more than one can be on a domain.
  const KEY = `varda-work-${location.pathname}`;
  const kept = () => { try { return JSON.parse(localStorage.getItem(KEY)) || {}; } catch { return {}; } };
  let mine = kept(); // as this tab knows it
  let full = false;
  const keep = (work) => {
    // Another tab may have kept something since, so only what changed here.
    const now = kept();
    const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
    for (const file of new Set([...Object.keys(mine), ...Object.keys(work)])) {
      if (same(mine[file], work[file])) continue;
      if (work[file]) now[file] = work[file];
      else delete now[file];
    }
    mine = work;
    try {
      if (Object.keys(now).length) localStorage.setItem(KEY, JSON.stringify(now));
      else localStorage.removeItem(KEY);
      full = false;
    } catch { full = true; }
  };

  // --- varda -----------------------------------------------------------------

  const worker = new Worker(needs.worker, { type: "module" });
  const waiting = new Map();
  let last = 0;
  const post = (message) => new Promise((done, fail) => {
    waiting.set(++last, { done, fail });
    worker.postMessage({ id: last, ...message });
  });
  const progress = (came) => {
    const bar = document.querySelector("#starting progress");
    if (!bar) return;
    bar.value = Math.min(came, all);
    document.querySelector("#starting .so-far").textContent = came < all * 0.98
      ? `${Math.round(came / MB)} of ${Math.round(all / MB)} MB` : "Almost there";
  };
  worker.onmessage = ({ data }) => {
    if (data.came) { progress(data.came); return; }
    const { done, fail } = waiting.get(data.id);
    waiting.delete(data.id);
    if (data.failed) fail(new Error(data.failed));
    else done(data.found || data.said);
  };
  worker.onerror = (event) => {
    event.preventDefault();
    for (const { fail } of waiting.values()) fail(new Error(event.message || "this browser can't run it"));
    waiting.clear();
  };

  const view = document.getElementById("view");
  view.innerHTML = '<div id="starting" role="status"><h1>Getting the editor ready</h1>'
    + "<p>It runs in your browser. The first time takes longest: the browser keeps most of it.</p>"
    + '<progress max="1" value="0" aria-label="Loading"></progress><p class="so-far muted"></p></div>';
  view.querySelector("progress").max = all;
  progress(0);
  const started = post({ start: true, needs, work: mine }).catch((error) => {
    view.innerHTML = '<div id="starting" role="alert"><h1>The editor could not start</h1><p></p><p>Try again, or use another browser. '
      + 'You can also change the files on your own computer, with <code>varda edit</code>.</p><p><button class="main">Try again</button></p></div>';
    view.querySelector("p").textContent = `The browser said: ${error.message}`;
    view.querySelector("button").onclick = () => location.reload();
    return new Promise(() => {}); // nothing after this can work
  });

  const ask = async (path, body) => {
    await started;
    const at = new URL(path, "https://varda.invalid/");
    const given = body || Object.fromEntries(at.searchParams);
    const said = await post({ command: body ? "POST" : "GET", path: at.pathname, given });
    if (said.work) keep(said.work);
    if (said.status >= 400) throw Object.assign(new Error(said.found.error), { status: said.status });
    return said.found;
  };

  // --- sending it --------------------------------------------------------------

  // GitHub refuses a longer address.
  const LONGEST = 7500;
  const { repository } = needs;
  const copy = async (text) => { try { await navigator.clipboard.writeText(text); return true; } catch { return false; } };
  // Write what is asked for, and give back what sends it: all in one go, as a
  // browser opens a tab only for the click itself.
  const request = async () => {
    const { title, body } = await ask("/api/request", {});
    return (why) => {
      const whole = why.trim() ? `${why.trim()}\n\n${body}` : body;
      if (!repository) {
        const text = `${title}\n\n${whole}`;
        return { text, copying: copy(text) };
      }
      const to = (parts) => `${repository}/issues/new?${new URLSearchParams(parts)}`;
      const filled = to({ title, body: whole });
      if (filled.length > LONGEST) return { text: whole, to: to({ title }), copying: copy(whole) };
      window.open(filled, "_blank", "noopener");
      return { opened: true };
    };
  };

  return { ask, request, started, isFull: () => full };
})();
