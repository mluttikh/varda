// The editor on a website: varda answers from a worker in this browser, and
// what somebody changes is kept here, until they send it as a request or sign
// in to GitHub and have it in a draft there.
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
  const python = post({ start: true, needs, work: mine }).catch((error) => {
    view.innerHTML = '<div id="starting" role="alert"><h1>The editor could not start</h1><p></p><p>Try again, or use another browser. '
      + 'You can also change the files on your own computer, with <code>varda edit</code>.</p><p><button class="main">Try again</button></p></div>';
    view.querySelector("p").textContent = `The browser said: ${error.message}`;
    view.querySelector("button").onclick = () => location.reload();
    return new Promise(() => {}); // nothing after this can work
  });

  const put = async (path, body) => {
    const at = new URL(path, "https://varda.invalid/");
    const given = body || Object.fromEntries(at.searchParams);
    const said = await post({ command: body ? "POST" : "GET", path: at.pathname, given });
    if (said.work) keep(said.work);
    if (said.status >= 400) throw Object.assign(new Error(said.found.error), { status: said.status });
    return said.found;
  };

  // --- a draft on GitHub -------------------------------------------------------

  // Who may change the repository signs in, and then every save also goes to a
  // branch of their own (draft.js). The browser keeps what GitHub doesn't have
  // yet, so a line that drops loses nothing. The key is for this tab only.
  const { github } = needs;
  const TOKEN = `varda-token-${github?.repo}`;
  const token = () => { try { return sessionStorage.getItem(TOKEN); } catch { return null; } };
  const setToken = (value) => { try { if (value) sessionStorage.setItem(TOKEN, value); else sessionStorage.removeItem(TOKEN); } catch { /* private window */ } };
  // Instead of a token, a small service can do the signing in, if the project
  // has one: this tab goes there, on to GitHub, and comes back with the key
  // after the #. Only a tab that went there takes it, as a link from
  // elsewhere could hold somebody else's.
  const BACK = `varda-back-${github?.repo}`;
  const service = (github && needs.signIn) || "";
  const leave = () => {
    sessionStorage.setItem(BACK, location.hash);
    location.href = `${service}/auth/login?return=${encodeURIComponent(location.href.split("#")[0])}`;
  };
  const came = location.hash.match(/^#token=([^&]+)/);
  let returned = false;
  let notHere = "";
  if (came) {
    let back = null;
    try { back = sessionStorage.getItem(BACK); sessionStorage.removeItem(BACK); } catch { /* private window */ }
    returned = back !== null;
    if (returned) setToken(decodeURIComponent(came[1]));
    else notHere = "You are not signed in to GitHub: that was not started in this tab. Sign in from here.";
    history.replaceState(null, "", location.pathname + location.search + (back || ""));
  }

  let draft = null;
  let listener = () => {};
  const state = { user: "", pull: null, published: null, conflicted: false, problem: notHere, busy: "", expired: false };
  const tell = (news, again = false) => { Object.assign(state, news); listener(again); };
  const project = async () => (await fetch(needs.project)).json();

  // Take the files as GitHub has them, the draft, and what only is here.
  const sync = async (one) => {
    const found = await one.sync();
    await post({ begin: true, project: JSON.stringify(found.project), draft: found.draft, work: mine });
    await put("/api/sent", { files: {} }); // to know what is still only here
    draft = one;
    tell({ user: one.login, pull: one.pull, published: one.published, conflicted: one.conflicted, problem: "", expired: false }, true);
  };
  const connect = async (key) => {
    const { Draft } = await import(needs.draft);
    const one = new Draft(github, await project(), key);
    one.step = (words) => tell({ busy: words });
    await sync(one);
  };
  const why = async (error) => {
    if (error instanceof TypeError) return "GitHub can't be reached. Look at your connection, and try again.";
    if (error.plain || !error.status) return error.message;
    return (await import(needs.draft)).refusal(error, github);
  };
  const started = python.then(async () => {
    if (!github || !token()) return;
    const words = document.querySelector("#starting .so-far");
    if (words) words.textContent = "Getting your draft from GitHub";
    try {
      await connect(token());
      if (Object.keys(mine).length) send();
    } catch (error) {
      if (error.status === 401 || error.status === 403) setToken("");
      tell({ busy: "", problem: `You are not signed in to GitHub. ${await why(error)}` });
    }
  });
  const ask = async (path, body) => {
    await started;
    const found = await put(path, body);
    if (draft && Object.keys(mine).length && body) send();
    return found;
  };

  // One commit at a time; what is saved meanwhile goes in the next.
  let sending = null;
  let more = false;
  const send = () => {
    more = true;
    sending ||= sendAll().then(() => "", async (error) => {
      if (error.status === 401) { // a key ends: after hours, or months
        setToken("");
        state.expired = true;
      }
      return `Your last changes are kept in this browser, but are not on GitHub yet. ${await why(error)}`;
    })
      .then((problem) => { sending = null; tell({ busy: "", problem }); });
    tell({});
    return sending;
  };
  const sendAll = async () => {
    let tried = false;
    while (more) {
      more = false;
      const { title, files } = await put("/api/unsent", {});
      if (!files.length) continue;
      try {
        await draft.send(title, files);
        await put("/api/sent", { files: Object.fromEntries(files.map((f) => [f.path, f.text])) });
      } catch (error) {
        // Changed by somebody else, or the branch is gone since it was
        // merged: look again, once, and then it is known what is new.
        if (tried || !(error.name === "ConflictError" || error.status === 404 || error.status === 422)) throw error;
        tried = more = true;
        await sync(draft);
      }
    }
  };

  const signIn = async (key) => {
    const { tryToken } = await import(needs.draft);
    const found = await tryToken(github, await project(), key);
    if (!found.ok) return found.problem;
    await started;
    try { await connect(key.trim()); } catch (error) { tell({ busy: "" }); return why(error); }
    setToken(key.trim());
    if (Object.keys(mine).length) send();
    return "";
  };
  const signOut = () => { setToken(""); location.reload(); };
  const newToken = async () => (await import(needs.draft)).newToken(github, await project());

  const propose = async (title, body) => {
    await send();
    if (state.problem) throw new Error(state.problem);
    try {
      await draft.submit(title, body);
    } catch (error) {
      throw new Error(await why(error));
    } finally {
      tell({ busy: "" });
    }
    tell({ pull: draft.pull });
  };

  // What the page says about where things are.
  const says = {
    get saved() {
      if (!draft) return "Saved in this browser";
      if (sending) return state.busy || "Saving on GitHub…";
      return Object.keys(mine).length ? "Not on GitHub yet" : state.pull ? `Saved in proposal #${state.pull.number}` : "Saved in your draft";
    },
    get since() { return draft ? "differ from the main version" : "differ from the website"; },
    get back() { return draft ? "Put back what the main version has" : "Put back what the website has"; },
    none: "No changes yet.",
    deleted: "You can put it back under Changes, at the top.",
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

  return {
    ask, request, started, state, says, send, signIn, signOut, newToken, propose, repo: github?.repo,
    leave: service && leave, returned,
    isFull: () => full, isOn: () => Boolean(draft), listen: (f) => { listener = f; },
  };
})();
