// A project's files in a GitHub repository, for an editor that runs in a browser: signing in with a token, a draft on a
// branch of one's own, saving several files as one commit unless somebody else changed one, and a pull request.
//
// It knows nothing of what the files say. termloom's editor adds that (backends.js), and varda's editor for data has a
// copy of this file, which comes with the design kit (scripts/design_kit.py). So it imports nothing, and what it says
// to people about the files comes from the one who uses it (`says`).
//
// `gh` is where the files are: { repo: "owner/name", path: the project's folder or "", branch: "" for the usual one,
// webUrl, apiUrl }.

/** What the branches of drafts start with; another editor in the same repository has its own. */
export const BRANCH_PREFIX = "edit/";

/** GitHub's page for a new fine-grained token, with name, description, owner, lifetime and the three
 *  permissions the editor needs already filled in (GitHub's template URLs); the person picks the
 *  repository and clicks Generate. An editor that also decides on suggestions asks for `issues: "write"`. */
export function tokenUrl(gh, title, { issues = "read" } = {}) {
  const owner = gh.repo.split("/")[0];
  const q = new URLSearchParams({
    name: `${title || "Vocabulary"} editor`.slice(0, 40),
    description: `For the editor of ${gh.repo}: save drafts and submit them for review.`,
    target_name: owner, expires_in: "90", contents: "write", pull_requests: "write", issues,
  });
  return `${gh.webUrl}/settings/personal-access-tokens/new?${q}`;
}

/** Whether a pasted token will do, before it is kept: { ok, login } or { ok: false, problem } in plain
 *  words. It checks the token works and can see the repository, that the account may write to it, and that
 *  the token may do what the editor does when it starts (Repository.start): list the pull requests and
 *  look for drafts. (GitHub doesn't say which permissions a token was given; a missing write permission
 *  shows when saving.) */
export async function checkToken(gh, token, fetchFn = fetch, prefix = BRANCH_PREFIX) {
  token = (token || "").trim();
  if (!token) return { ok: false, problem: "Paste the token first." };
  if (/\s/.test(token)) return { ok: false, problem: "That has spaces in it; copy just the token, which starts with github_pat_." };
  const get = (url) => fetchFn(url, { headers: { Authorization: `Bearer ${token}`, Accept: "application/vnd.github+json" } });
  let r;
  try { r = await get(`${gh.apiUrl}/user`); } catch { return { ok: false, problem: "Could not reach GitHub. Check your connection and try again." }; }
  if (r.status === 401) return { ok: false, problem: "GitHub doesn't accept this token. Check you copied all of it and that it hasn't expired." };
  if (!r.ok) return { ok: false, problem: `GitHub answered with an error (${r.status}). Try again in a minute.` };
  const login = (await r.json()).login;
  r = await get(`${gh.apiUrl}/repos/${gh.repo}`);
  if (r.status === 404 || r.status === 403) return { ok: false, problem: `This token can't see ${gh.repo}. On GitHub, edit the token and choose that repository under Repository access.` };
  if (!r.ok) return { ok: false, problem: `GitHub answered with an error (${r.status}). Try again in a minute.` };
  const repo = await r.json();
  if (repo.permissions && !repo.permissions.push) return { ok: false, login, problem: `Your account (${login}) may read ${gh.repo} but not change it. Ask a maintainer to add you; your token is fine.` };
  for (const [step, path] of [["pulls", "pulls?state=open&per_page=1"], ["branches", `git/matching-refs/heads/${prefix}`]]) {
    r = await get(`${gh.apiUrl}/repos/${gh.repo}/${path}`);
    if (!r.ok) return { ok: false, login, problem: refusal(await refused(r, step), gh) };
  }
  return { ok: true, login };
}

/** What the editor asks GitHub when it starts, in words people know, and the token permission it needs
 *  (as GitHub's token page names it). */
const STEPS = {
  user: { doing: () => "read your account" },
  repo: { doing: (repo) => `open ${repo}` },
  pulls: { doing: (repo) => `list the pull requests of ${repo}`, needs: "Pull requests: Read and write" },
  branches: { doing: (repo) => `look for your drafts in ${repo}`, needs: "Contents: Read and write" },
};
const PERMISSIONS = { contents: "Contents", pull_requests: "Pull requests", issues: "Issues", metadata: "Metadata" };

/** The permission a refused request needed, from GitHub's X-Accepted-GitHub-Permissions header
 *  ("contents=write" or "pull_requests=read; contents=read"), as the token page names it: "Contents: Read
 *  and write". "" when GitHub doesn't say. */
export function neededPermission(header) {
  const first = String(header || "").split(";")[0];
  return first.split(",").map((x) => x.trim()).filter(Boolean).map((x) => {
    const [name, level] = x.split("=");
    return `${PERMISSIONS[name] || name.replace(/_/g, " ")}: ${level === "write" ? "Read and write" : level === "read" ? "Read-only" : level}`;
  }).join(", ");
}

/** Why GitHub refused a token, in plain words: what the editor was doing, what GitHub said, and what to do.
 *  `e` has the status, the step (STEPS) and GitHub's message (check). */
export function refusal(e, gh) {
  const step = STEPS[e.step];
  const what = step ? `GitHub refused to ${step.doing(gh.repo)}.` : `GitHub refused a request (${e.status}).`;
  const said = e.github ? ` It said: "${e.github}".` : "";
  if (e.status === 401) return `${what}${said} The token isn't accepted any more: it may have expired or been revoked. Sign in again with a new token.`;
  const needs = (step && step.needs) || e.needs;
  const advice = /SAML|SSO|single sign-on/i.test(e.github || "")
    ? "Your organization uses single sign-on: on GitHub's list of your tokens, authorize this one for the organization (Configure SSO), then sign in again."
    : needs ? `The token needs the permission ${needs}: on GitHub, edit the token, give it that permission and sign in again. If your organization approves new tokens first, ask an owner to approve it.`
    : "The token may lack a permission, or your organization may not allow it yet: ask an owner of the organization.";
  return `${what}${said} ${advice}`;
}

export class ConflictError extends Error {
  /** @param {string} message */
  constructor(message) {
    super(message);
    this.name = "ConflictError";
  }
}

export async function check(r, what) {
  if (r.ok) return r;
  throw await refused(r, "", what);
}

/** The error for a refused request: its status, GitHub's own message and the permission it needed. */
async function refused(r, step, what = "") {
  let message = "";
  try { message = (await r.json()).message || ""; } catch (e) { /* not JSON */ }
  return Object.assign(new Error(`${what || step} failed: ${r.status} ${message}`.trim()), {
    status: r.status, step, github: message,
    needs: neededPermission(r.headers && r.headers.get ? r.headers.get("x-accepted-github-permissions") : ""),
  });
}

const enc = new TextEncoder();
const dec = new TextDecoder();

function toBase64(text) {
  const bytes = enc.encode(text);
  let s = "";
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s);
}
export function fromBase64(b64) {
  return dec.decode(Uint8Array.from(atob(b64.replace(/\s/g, "")), (c) => c.charCodeAt(0)));
}

/** Git's object id for a file's content, as GitHub reports it for files. */
export async function blobSha(text) {
  const body = enc.encode(text);
  const head = enc.encode(`blob ${body.length}\0`);
  const all = new Uint8Array(head.length + body.length);
  all.set(head);
  all.set(body, head.length);
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-1", all));
  return [...digest].map((b) => b.toString(16).padStart(2, "0")).join("");
}

export class Repository {
  constructor(gh, token, { prefix = BRANCH_PREFIX, says = {} } = {}) {
    this.gh = gh;
    this.token = token;
    this.prefix = prefix;
    this.says = {
      conflict: "Someone else changed this in the meantime. Reload it, and make your change again.",
      readOnly: "You can't change this repository. Ask its maintainers for write access.",
      ...says,
    };
    this.branch = "";
    this.pull = null;
    this.began = ""; // the commit it began from (compare)
    this.step = () => {}; // told each slow step, in words, for the status bar
  }

  repoPath(path) {
    return (this.gh.path ? this.gh.path.replace(/\/+$/, "") + "/" : "") + path;
  }

  fromRepoPath(p) {
    const prefix = this.gh.path ? this.gh.path.replace(/\/+$/, "") + "/" : "";
    return p.startsWith(prefix) ? p.slice(prefix.length) : null;
  }

  async api(method, path, body, ok = []) {
    const repo = `${this.gh.apiUrl}/repos/${this.gh.repo}`;
    const url = path.startsWith("/") ? this.gh.apiUrl + path : path ? `${repo}/${path}` : repo;
    const r = await fetch(url, {
      method,
      headers: {
        Authorization: `Bearer ${this.token}`,
        Accept: "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        ...(body ? { "Content-Type": "application/json" } : {}),
      },
      body: body ? JSON.stringify(body) : undefined,
      cache: "no-store",
    });
    if (ok.includes(r.status)) return { status: r.status };
    await check(r, `${method} ${path.split("?")[0]}`);
    return r.status === 204 ? {} : r.json();
  }

  async start() {
    // Each request says what it was for, so that a refusal can be explained (refusal).
    const step = (name, p) => p.catch((e) => { if (!e.step) e.step = name; throw e; });
    const me = await step("user", this.api("GET", "/user"));
    this.login = me.login;
    const repo = await step("repo", this.api("GET", ""));
    this.base = this.gh.branch || repo.default_branch;
    const canWrite = !!(repo.permissions && repo.permissions.push);
    // Continue the editing session of an open pull request of mine, if there is one.
    const owner = this.gh.repo.split("/")[0];
    const pulls = await step("pulls", this.api("GET", `pulls?state=open&base=${encodeURIComponent(this.base)}&per_page=100`));
    const mine = pulls.find((p) => p.user && p.user.login === this.login && p.head.ref.startsWith(this.prefix) &&
      p.head.repo && p.head.repo.full_name === this.gh.repo);
    if (mine) {
      this.branch = mine.head.ref;
      this.pull = { number: mine.number, url: mine.html_url, title: mine.title };
    } else {
      // An unsubmitted branch from earlier (not yet merged, no pull request).
      const refs = await step("branches", this.api("GET", `git/matching-refs/heads/${this.prefix}${encodeURIComponent(this.login)}-`));
      const candidates = refs.map((r) => r.ref.replace("refs/heads/", "")).sort().reverse();
      for (const b of candidates) {
        const closed = await step("pulls", this.api("GET", `pulls?state=closed&head=${encodeURIComponent(owner + ":" + b)}`));
        if (!closed.length) { this.branch = b; break; }
      }
    }
    this.published = null;
    if (!this.pull && !this.branch) {
      // Changes of mine that were accepted recently: the editor says so once they are published.
      const closed = await step("pulls", this.api("GET", `pulls?state=closed&base=${encodeURIComponent(this.base)}&sort=updated&direction=desc&per_page=30`));
      const last = closed.find((p) => p.user && p.user.login === this.login && p.head && p.head.ref.startsWith(this.prefix) && p.merged_at);
      if (last && Date.now() - Date.parse(last.merged_at) < 14 * 864e5) {
        this.published = { number: last.number, title: last.title, url: last.html_url, mergedAt: last.merged_at };
      }
    }
    return {
      user: this.login,
      canWrite,
      note: canWrite ? "" : this.says.readOnly,
    };
  }

  ref() {
    return this.branch || this.base;
  }

  async ensureBranch() {
    if (this.branch) return;
    // To the second: a branch with the name of one that was merged would be taken for finished (start).
    const stamp = new Date().toISOString().slice(0, 19).replace(/[-:T]/g, "");
    const name = `${this.prefix}${this.login}-${stamp}`;
    this.step("Starting your changes on GitHub…");
    const head = await this.api("GET", `git/ref/heads/${encodeURIComponent(this.base)}`);
    await this.api("POST", "git/refs", { ref: `refs/heads/${name}`, sha: head.object.sha });
    this.branch = name;
  }

  graphqlUrl() {
    // github.com and ghe.com: <api>/graphql; Enterprise Server: https://host/api/graphql
    return /\/api\/v3\/?$/.test(this.gh.apiUrl) ? this.gh.apiUrl.replace(/\/v3\/?$/, "/graphql") : this.gh.apiUrl + "/graphql";
  }

  /** Several files in one commit on this person's branch: [{ path, text (null: delete) or base64, sha }], where `sha`
   * is what each must be now (null: not there). GraphQL makes it, so GitHub signs it. */
  async commit(changes, message) {
    await this.ensureBranch();
    for (let attempt = 0; attempt < 3; attempt++) {
      this.step("Checking that nobody else changed it…");
      const head = (await this.api("GET", `git/ref/heads/${encodeURIComponent(this.branch)}`)).object.sha;
      const now = await Promise.all(changes.map((c) => this.readAt(c.path, head)));
      if (changes.some((c, i) => (now[i] ? now[i].sha : null) !== (c.sha || null))) throw new ConflictError(this.says.conflict);
      this.step("Saving on GitHub…");
      const { errors } = await this.commitOn(this.branch, head, changes, message);
      if (!errors) return {};
      if (!/expected|head/i.test(errors)) throw new Error(`Saving failed: ${errors}`);
      // The branch moved (a save from another tab); check the files again and retry.
    }
    throw new Error("Saving failed: the branch keeps changing. Please reload the editor.");
  }

  /** One commit on `branch`, which must be at `head`: the errors' text ("" when it worked) and the commit's sha. */
  async commitOn(branch, head, changes, message) {
    const r = await fetch(this.graphqlUrl(), {
      method: "POST",
      headers: { Authorization: `Bearer ${this.token}`, "Content-Type": "application/json" },
      body: JSON.stringify({
        query: "mutation($input: CreateCommitOnBranchInput!) { createCommitOnBranch(input: $input) { commit { oid } } }",
        variables: { input: {
          branch: { repositoryNameWithOwner: this.gh.repo, branchName: branch },
          expectedHeadOid: head,
          message: { headline: message },
          fileChanges: {
            additions: changes.filter((c) => c.text !== null || c.base64).map((c) => ({ path: this.repoPath(c.path), contents: c.base64 || toBase64(c.text) })),
            deletions: changes.filter((c) => c.text === null && !c.base64).map((c) => ({ path: this.repoPath(c.path) })),
          },
        } },
      }),
    });
    const result = await (await check(r, "Saving")).json();
    return { errors: (result.errors || []).map((e) => e.message).join(" "), oid: result.data?.createCommitOnBranch?.commit?.oid || "" };
  }

  /** A file at a branch or commit: { text, sha }, or with `bytes` { base64, sha }; null when there is none. */
  async readAt(path, ref, bytes = false) {
    const r = await fetch(`${this.gh.apiUrl}/repos/${this.gh.repo}/contents/${encodeURI(this.repoPath(path))}?ref=${encodeURIComponent(ref)}`, {
      headers: { Authorization: `Bearer ${this.token}`, Accept: "application/vnd.github+json" },
      cache: "no-store",
    });
    if (r.status === 404) return null;
    const data = await (await check(r, "Reading " + path)).json();
    if (bytes) {
      let b64 = (data.content || "").replace(/\s/g, "");
      if (!b64 && data.size) b64 = (await this.api("GET", `git/blobs/${data.sha}`)).content.replace(/\s/g, ""); // over 1 MB
      return { base64: b64, sha: data.sha };
    }
    return { text: fromBase64(data.content), sha: data.sha };
  }

  /** The files that differ between where this person's branch began (`began`, a commit) and what it is now. Git's own
   * word for a file that moved is one file less and one more, as whoever keeps the files needs both. */
  async compare() {
    this.began = "";
    if (!this.branch) return [];
    const c = await this.api("GET", `compare/${encodeURIComponent(this.base)}...${encodeURIComponent(this.branch)}`);
    this.began = c.merge_base_commit?.sha || "";
    return (c.files || []).flatMap((f) => (f.status === "renamed"
      ? [{ path: this.fromRepoPath(f.previous_filename), status: "removed" }, { path: this.fromRepoPath(f.filename), status: "added" }]
      : [{ path: this.fromRepoPath(f.filename), status: f.status }])).filter((f) => f.path);
  }

  /** Every item of a list, in as many pages of 100 as it takes (GitHub itself stops at 3,000 files). */
  async every(path) {
    const out = [];
    for (let page = 1; page <= 30; page++) {
      const r = await this.api("GET", `${path}?per_page=100&page=${page}`);
      out.push(...r);
      if (r.length < 100) break;
    }
    return out;
  }

  async submit(title, body) {
    if (this.pull) return this.pull;
    this.step("Opening your proposal on GitHub…");
    const p = await this.api("POST", "pulls", { title, body, head: this.branch, base: this.base });
    this.pull = { number: p.number, url: p.html_url, title: p.title };
    return this.pull;
  }
}
