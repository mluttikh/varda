"""As much of GitHub as the editor on a website asks, in memory.

For ``web_check.py``: a repository with branches, commits through GraphQL and
pull requests. It answers as GitHub's API does, for the questions in
``static/kit/github.js`` and ``static/draft.js``, and fails on any other.
"""

from __future__ import annotations

import base64
import hashlib
import json
from typing import Any
from urllib.parse import SplitResult, parse_qs, unquote, urlsplit

Files = dict[str, str]
Answer = tuple[int, Any]
GONE: Answer = (404, {"message": "Not Found"})


def sha_of(text: str) -> str:
    """Give Git's id of a file."""
    raw = text.encode()
    return hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest()  # noqa: S324


class GitHub:
    """One repository, and the person who asks."""

    def __init__(self, repo: str, files: Files) -> None:
        """Begin with one commit on ``main``."""
        self.repo = repo
        self.login = "ann"
        self.may_write = True
        self.is_down = False
        self.commits: dict[str, tuple[Files, str]] = {}
        self.refs = {"main": self.commit(files, "")}
        self.pulls: list[dict[str, Any]] = []
        self.messages: list[str] = []

    def commit(self, files: Files, parent: str) -> str:
        """Make a commit, and give its id."""
        said = json.dumps([files, parent, len(self.commits)])
        sha = hashlib.sha1(said.encode()).hexdigest()  # noqa: S324
        self.commits[sha] = (dict(files), parent)
        return sha

    def files(self, ref: str) -> Files:
        """Give the files of a branch or a commit."""
        return self.commits[self.refs.get(ref, ref)][0]

    def change(self, branch: str, path: str, text: str) -> None:
        """Commit a change of somebody else's."""
        files = self.files(branch) | {path: text}
        self.refs[branch] = self.commit(files, self.refs[branch])

    def merge(self, number: int) -> None:
        """Accept a pull request, and remove its branch."""
        [pull] = [p for p in self.pulls if p["number"] == number]
        ref = pull["head"]["ref"]
        self.refs["main"] = self.commit(self.files(ref), self.refs["main"])
        del self.refs[ref]
        pull |= {"state": "closed", "merged_at": "2999-01-01T00:00:00Z"}

    def _above(self, sha: str) -> list[str]:
        out = []
        while sha:
            out.append(sha)
            sha = self.commits[sha][1]
        return out

    def answer(self, method: str, url: str, body: str | None) -> Answer:
        """Answer one request."""
        at = urlsplit(url)
        given = json.loads(body) if body else {}
        if at.path == "/graphql":
            return 200, self._graphql(given["variables"]["input"])
        if at.path == "/user":
            return 200, {"login": self.login}
        return self._route(method, at, given)

    def _route(self, method: str, at: SplitResult, given: Any) -> Answer:
        route = unquote(at.path).removeprefix(f"/repos/{self.repo}")
        query = {k: v[0] for k, v in parse_qs(at.query).items()}
        name, _, rest = route.removeprefix("/").partition("/")
        if name == "":
            may = {"push": self.may_write}
            return 200, {"default_branch": "main", "permissions": may}
        if name == "pulls":
            return self._pulls(method, rest, query, given)
        if name == "contents":
            text = self.files(query["ref"]).get(rest)
            return GONE if text is None else (200, self._blob(text))
        if name == "compare":
            return 200, self._compare(*rest.split("..."))
        kind, _, rest = rest.partition("/")
        return self._git(kind, rest, query, given)

    def _blob(self, text: str) -> dict[str, Any]:
        content = base64.encodebytes(text.encode()).decode()
        return {"sha": sha_of(text), "content": content}

    def _git(
        self, kind: str, rest: str, query: dict[str, str], given: dict[str, Any]
    ) -> Answer:
        branch = rest.removeprefix("heads/")
        if kind == "ref":
            sha = self.refs.get(branch)
            return (200, {"object": {"sha": sha}}) if sha else GONE
        if kind == "refs":
            self.refs[given["ref"].removeprefix("refs/heads/")] = given["sha"]
            return 201, {}
        if kind == "matching-refs":
            found = [r for r in self.refs if r.startswith(branch)]
            return 200, [{"ref": f"refs/heads/{r}"} for r in found]
        if kind == "blobs":
            texts = (
                t for files, _ in self.commits.values() for t in files.values()
            )
            return 200, self._blob(next(t for t in texts if sha_of(t) == rest))
        if kind == "trees":
            return 200, self._tree(rest, deep=query.get("recursive") == "1")
        msg = f"the stand-in for GitHub does not know git/{kind}"
        raise AssertionError(msg)

    def _tree(self, sha: str, *, deep: bool) -> dict[str, Any]:
        # A folder's id here is its commit and where it is in it.
        commit, _, inside = sha.partition(":")
        files = {
            path.removeprefix(inside): text
            for path, text in self.files(commit).items()
            if path.startswith(inside)
        }
        blobs = [
            {"path": p, "type": "blob", "sha": sha_of(t)}
            for p, t in files.items()
            if deep or "/" not in p
        ]
        folders = {p.partition("/")[0] for p in files if "/" in p}
        trees = [
            {"path": f, "type": "tree", "sha": f"{commit}:{inside}{f}/"}
            for f in folders
        ]
        return {"tree": [*trees, *blobs], "truncated": False}

    def _compare(self, base: str, head: str) -> dict[str, Any]:
        mine = self._above(self.refs[head])
        above = self._above(self.refs[base])
        began = next(sha for sha in mine if sha in above)
        was, now = self.files(began), self.files(head)
        changed = [
            {
                "filename": p,
                "status": "added"
                if p not in was
                else "removed"
                if p not in now
                else "modified",
            }
            for p in sorted({*was, *now})
            if was.get(p) != now.get(p)
        ]
        # A file that went and came with the same content is one that moved.
        for new in [f for f in changed if f["status"] == "added"]:
            for old in [f for f in changed if f["status"] == "removed"]:
                if was[old["filename"]] == now[new["filename"]]:
                    changed.remove(old)
                    new |= {
                        "status": "renamed",
                        "previous_filename": old["filename"],
                    }
        return {"files": changed, "merge_base_commit": {"sha": began}}

    def _pulls(
        self,
        method: str,
        rest: str,
        query: dict[str, str],
        given: dict[str, Any],
    ) -> Answer:
        if method == "POST":
            pull = {
                "number": len(self.pulls) + 1,
                "title": given["title"],
                "body": given["body"],
                "state": "open",
                "user": {"login": self.login},
                "html_url": f"https://github.com/{self.repo}/pull/1",
                "head": {
                    "ref": given["head"],
                    "repo": {"full_name": self.repo},
                },
                "merged_at": None,
            }
            self.pulls.append(pull)
            return 201, pull
        if rest:
            return 200, self.pulls[int(rest) - 1]
        head = query.get("head", "").partition(":")[2]
        return 200, [
            p
            for p in self.pulls
            if p["state"] == query["state"]
            and (not head or p["head"]["ref"] == head)
        ]

    def _graphql(self, given: dict[str, Any]) -> dict[str, Any]:
        branch = given["branch"]["branchName"]
        if self.refs[branch] != given["expectedHeadOid"]:
            return {"errors": [{"message": "Expected branch to point to it"}]}
        files = dict(self.files(branch))
        for gone in given["fileChanges"]["deletions"]:
            del files[gone["path"]]
        for new in given["fileChanges"]["additions"]:
            files[new["path"]] = base64.b64decode(new["contents"]).decode()
        sha = self.commit(files, self.refs[branch])
        self.refs[branch] = sha
        self.messages.append(given["message"]["headline"])
        return {"data": {"createCommitOnBranch": {"commit": {"oid": sha}}}}
