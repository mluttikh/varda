// varda in the visitor's browser, beside the page so that typing never waits
// for it. It starts Python once, and then answers one question at a time.
let session = null;
let browser = null;
let homes = 0;
let answer = null;

// Files come through here, to show how much there is already and to ask again
// when the line drops. Pyodide waits for ever for a file that never comes, so
// that is said here (`lost`).
let needs = {};
const usual = self.fetch.bind(self);
const TRIES = 3;
let came = 0;
let lose;
const lost = new Promise((_, fail) => { lose = fail; });
const once = async (...given) => {
  const found = await usual(...given);
  const name = new URL(found.url).pathname.split("/").pop();
  if (!found.ok) throw new Error(`${name} is not there (${found.status})`);
  const parts = [];
  let size = 0;
  try {
    for (const from = found.body.getReader(); ;) {
      const { done, value } = await from.read();
      if (done) break;
      parts.push(value);
      size += value.byteLength;
      self.postMessage({ came: came += value.byteLength });
    }
    // Firefox calls a file that was cut off done.
    if (size !== (needs.sizes[name] ?? size)) throw new Error(`${name} came only in part`);
  } catch (error) {
    came -= size;
    throw error;
  }
  return new Response(new Blob(parts), { headers: { "Content-Type": found.headers.get("Content-Type") || "" } });
};
const surely = async (...given) => {
  for (let tried = 1; ; tried += 1) {
    try {
      return await once(...given);
    } catch (error) {
      if (tried === TRIES) { lose(error); throw error; }
      await new Promise((done) => { setTimeout(done, 300 * tried); });
    }
  }
};

const start = async (given) => {
  needs = given.needs;
  self.fetch = surely;
  const { loadPyodide } = await import(`${needs.python}pyodide.mjs`);
  const [python, varda, project] = await Promise.race([lost, Promise.all([
    loadPyodide({ indexURL: new URL(needs.python, self.location.href).href }),
    surely(needs.varda).then((r) => r.arrayBuffer()),
    surely(needs.project).then((r) => r.text())])]);
  self.fetch = usual;
  python.unpackArchive(varda, "zip", { extractDir: "/varda" });
  python.runPython("import sys; sys.path.insert(0, '/varda')");
  browser = python.pyimport("varda.project.browser");
  answer = browser.ask;
  return begin({ project, work: given.work, draft: {} });
};

// Begin with these files: the website's, or later what GitHub has.
const begin = ({ project, work, draft }) => {
  homes += 1;
  const last = session;
  session = browser.start(`/project-${homes}`, project, JSON.stringify(work), JSON.stringify(draft));
  last?.destroy();
  return {};
};

self.onmessage = async ({ data }) => {
  try {
    if (data.begin) self.postMessage({ id: data.id, found: begin(data) });
    else if (data.start) self.postMessage({ id: data.id, found: await start(data) });
    else self.postMessage({ id: data.id, said: JSON.parse(answer(session, data.command, data.path, JSON.stringify(data.given))) });
  } catch (error) {
    self.postMessage({ id: data.id, failed: String(error.message || error) });
  }
};
