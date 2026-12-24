// Somebody's draft on GitHub: a branch of their own, that every save goes to,
// and a pull request once they propose it. What every such editor does is in
// github.js, which is termloom's; this adds which files a data mart has.
import { blobSha, checkToken, ConflictError, fromBase64, refusal, Repository, tokenUrl } from "./github.js";

export { ConflictError, refusal };

// A branch of its own for each project: a repository can have several, and a
// vocabulary beside them.
const prefixOf = (project) => `varda/${(project.name || "data").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "data"}/`;
const SAYS = {
  conflict: "It was changed elsewhere in the meantime.",
  readOnly: "Your account may read these tables but not change them. You can still ask for your changes, without signing in.",
};

const lines = (text) => text.replace(/\r\n/g, "\n");
const place = (path) => path === "varda.yaml" || (/^tables\/.+\.yaml$/.test(path)) || /^(codes|fields)\/[^/]+\.yaml$/.test(path);
const folder = (path) => path.slice(0, path.lastIndexOf("/") + 1);

export const newToken = (github, project) => tokenUrl(github, project.title);
export const tryToken = (github, project, token) => checkToken(github, token, (...given) => fetch(...given), prefixOf(project));

export class Draft extends Repository {
  constructor(github, project, token) {
    super({ ...github, path: project.origin.inside }, token, { prefix: prefixOf(project), says: SAYS });
    this.project = project;
    this.shas = new Map(); // what GitHub has of each file, to see that nobody changed it
  }

  /** The files as this person's branch began with them, and what is different on it now. */
  async sync() {
    Object.assign(this, { branch: "", pull: null, conflicted: false });
    this.step("Looking for your draft on GitHub…");
    const { canWrite, note } = await this.start();
    if (!canWrite) throw Object.assign(new Error(note), { status: 403, plain: true });
    const [changed, pull] = await Promise.all([this.compare(), this.pull && this.api("GET", `pulls/${this.pull.number}`)]);
    this.conflicted = pull?.mergeable_state === "dirty";
    const commit = this.began || (await this.api("GET", `git/ref/heads/${encodeURIComponent(this.base)}`)).object.sha;
    this.shas = new Map();
    const files = await this.filesAt(commit);
    const draft = {};
    await Promise.all(changed.filter((f) => place(f.path)).map(async (f) => {
      const now = f.status === "removed" ? null : await this.readAt(f.path, this.branch);
      draft[f.path] = now && lines(now.text);
      if (now) this.shas.set(f.path, now.sha);
      else this.shas.delete(f.path);
    }));
    this.step("");
    return { draft, project: { ...this.project, files, origin: { ...this.project.origin, commit } } };
  }

  /** Every file of the project at a commit. The website has most of them already. */
  async filesAt(commit) {
    const { files, root, origin } = this.project;
    const own = root === "." ? "" : `${root}/`;
    const out = { ...files };
    // With files from elsewhere, only the project's own are in this repository.
    const known = origin.top !== null;
    const roots = known ? Object.keys(files).filter((f) => f === "varda.yaml" || f.endsWith("/varda.yaml")).map(folder) : [own];
    await Promise.all(roots.map(async (at) => {
      const there = new Map(await this.tree(commit, known ? origin.top + at : origin.inside));
      const pinned = new Set(Object.keys(files).filter((f) => f.startsWith(at) && f.endsWith(".json")).map((f) => folder(f.slice(at.length))));
      const ours = (path) => place(path) || (path.endsWith(".json") && pinned.has(folder(path)));
      for (const file of Object.keys(files)) {
        if (file.startsWith(at) && ours(file.slice(at.length)) && !there.has(file.slice(at.length))) delete out[file];
      }
      await Promise.all([...there].filter(([path]) => ours(path)).map(async ([path, sha]) => {
        const file = at + path;
        if (at === own) this.shas.set(path, sha);
        if (files[file] !== undefined && await blobSha(files[file]) === sha) return;
        out[file] = lines(fromBase64((await this.api("GET", `git/blobs/${sha}`)).content));
      }));
    }));
    return out;
  }

  /** The files in a folder at a commit: [path in it, Git's id of what it holds]. */
  async tree(commit, inside) {
    let at = commit;
    for (const name of inside.split("/").filter(Boolean)) {
      const found = (await this.api("GET", `git/trees/${at}`)).tree.find((e) => e.path === name && e.type === "tree");
      if (!found) return [];
      at = found.sha;
    }
    const { tree, truncated } = await this.api("GET", `git/trees/${at}?recursive=1`);
    if (truncated) throw new Error("This repository has more files than GitHub lists.");
    return tree.filter((e) => e.type === "blob").map((e) => [e.path, e.sha]);
  }

  /** One commit with these files, unless somebody else changed one of them. */
  async send(title, files) {
    await this.commit(files.map(({ path, text }) => ({ path, text, sha: this.shas.get(path) || null })), title);
    for (const { path, text } of files) {
      if (text === null) this.shas.delete(path);
      else this.shas.set(path, await blobSha(text));
    }
    this.step("");
  }
}
