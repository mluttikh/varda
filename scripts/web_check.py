# /// script
# requires-python = ">=3.11"
# dependencies = ["playwright", "pyyaml"]
# ///
"""Go through the editor on a website, in the browsers people have.

    playwright install chromium webkit firefox
    python scripts/web_check.py                 # all three
    python scripts/web_check.py --only webkit --shots DIR

It makes the website of an example with ``web_editor: true``, serves it from
a folder as GitHub Pages does, and does what a visitor would: add a column,
save, close the tab, come back, and ask for the change. GitHub is a stand-in,
so nothing is sent. Then Git applies the request to the files, which must give
what the visitor saw. And it does what somebody with write access would: sign
in, save drafts, go on at another computer, meet somebody else's change, and
propose. Run it after changing the version of Pyodide, or
anything in ``static/``.
"""

from __future__ import annotations

import argparse
import functools
import http.server
import json
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ProcessPoolExecutor
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlsplit

from fake_github import GitHub

if TYPE_CHECKING:
    from playwright.sync_api import Browser, ConsoleMessage, Page, Route

TOP = pathlib.Path(__file__).parent.parent
sys.path.insert(0, str(TOP / "src"))

NAME = "Country of registration"
COLUMN = "country_of_registration"
CARRIER = "tables/transport/carrier.yaml"
WAREHOUSE = "tables/warehousing/warehouse.yaml"
INSIDE = "marts/logistics/"
BROWSERS = ("chromium", "webkit", "firefox")
WAIT = 20_000
SERVICE = "https://sign-in.example"
CORS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers": "*, Authorization",
    "Access-Control-Allow-Methods": "*",
}
# Keeps back what changed, from ``hold()`` until ``release()``.
SLOW = """(() => {
  let made;
  let held = false;
  let waiting = [];
  window.hold = () => { held = true; };
  window.release = () => {
    held = false;
    waiting.splice(0).forEach((go) => go());
  };
  Object.defineProperty(window, "vardaWeb", {
    get: () => made,
    set: (web) => {
      const ask = web.ask;
      web.ask = async (path, body) => {
        const said = await ask(path, body);
        if (held && path === "/api/changes") {
          await new Promise((go) => waiting.push(go));
        }
        return said;
      };
      made = web;
    },
  });
})()"""


def git(folder: pathlib.Path, *args: str) -> None:
    """Run Git as somebody."""
    who = ["-c", "user.name=a", "-c", "user.email=a@example.com"]
    subprocess.run(["git", *who, *args], cwd=folder, check=True)  # noqa: S603, S607


def make(home: pathlib.Path, pyodide: str | None) -> pathlib.Path:
    """Make a repository with a project in a folder, and its website."""
    root = home / "repository" / "marts" / "logistics"
    shutil.copytree(TOP / "examples" / "logistics", root)
    settings = root / "varda.yaml"
    text = settings.read_text(encoding="utf-8")
    if "\ngenerators:\n" not in text:
        sys.exit("the example has no generators: any more; change this script")
    there = "https://github.com/acme/mart"
    said = f"\ngenerators:\n  bindings: {{repository: {there}}}\n"
    text = text.replace("\ngenerators:\n", said)
    text += f"\nweb_editor: {{sign_in: {SERVICE}}}\n"
    settings.write_text(text, encoding="utf-8")
    # A vocabulary with an editor on its website.
    [digest] = (root / "meaning").glob("*.json")
    held = json.loads(digest.read_text(encoding="utf-8"))
    held["ontology"]["links"] = {
        "edit-form": "edit/#iri={iri}",
        "create-form": "edit/#new=&name={name}&answers={request}",
    }
    digest.write_text(json.dumps(held), encoding="utf-8")
    git(home / "repository", "init", "-q")
    git(home / "repository", "add", ".")
    git(home / "repository", "commit", "-qm", "The example")
    from varda.cli import main  # noqa: PLC0415 - after the path is set

    more = ["--pyodide", pyodide] if pyodide else []
    out = str(home / "www" / "mart")
    if main(["site", str(root), "--out", out, *more]):
        sys.exit("the website could not be made")
    return home


class Quiet(http.server.SimpleHTTPRequestHandler):
    """Serves files and says nothing."""

    def log_message(self, *_args: object) -> None:
        """Say nothing."""


class Server(http.server.ThreadingHTTPServer):
    """Takes as many questions at once as three browsers have."""

    request_queue_size = 128
    daemon_threads = True


def serve(folder: pathlib.Path) -> Server:
    """Serve a folder until this script ends."""
    handler = functools.partial(Quiet, directory=str(folder))
    made = Server(("127.0.0.1", 0), handler)
    threading.Thread(target=made.serve_forever, daemon=True).start()
    return made


def asked(path: str, query: str, home: pathlib.Path, browser: str) -> str:
    """Say what is wrong with a request, once Git has applied its lines."""
    given = {k: v[0] for k, v in parse_qs(query).items()}
    body = given["body"].replace("\r\n", "\n")
    if path != "/acme/mart/issues/new" or "customs report" not in body:
        return f"{browser}: this is not the request: {path} {given}"
    patch = re.search(r"^```diff\n(.*?)^```$", body, re.MULTILINE | re.DOTALL)
    if patch is None:
        return f"{browser}: there are no lines in the request"
    copy = home / browser
    shutil.copytree(home / "repository", copy)
    (copy / "change.diff").write_text(patch.group(1), encoding="utf-8")
    git(copy, "apply", "change.diff")
    text = (copy / "marts" / "logistics" / CARRIER).read_text(encoding="utf-8")
    if COLUMN not in text:
        return f"{browser}: the column is not in the file"
    return ""


def visit(browser: str, home: str, address: str, shots: str | None) -> str:
    """Do what a visitor does, and say how long the start took."""
    from playwright.sync_api import expect, sync_playwright  # noqa: PLC0415

    wrong: list[str] = []
    with sync_playwright() as p:
        context = (
            getattr(p, browser)
            .launch()
            .new_context(viewport={"width": 1280, "height": 900})
        )
        context.set_default_timeout(WAIT)
        expect.set_options(timeout=WAIT)
        context.route(
            "https://github.com/**",
            lambda r: r.fulfill(body="GitHub", content_type="text/html"),
        )

        def shot(name: str) -> None:
            if shots:
                page.screenshot(path=f"{shots}/{browser}-{name}.png")

        def open_editor() -> float:
            page.goto(f"{address}/mart/tables/carrier.html")
            began = time.monotonic()
            page.get_by_role("link", name="Propose a change").click()
            add = page.get_by_role("button", name="Add an attribute")
            expect(add).to_be_visible()
            return time.monotonic() - began

        page = context.new_page()
        page.on("pageerror", lambda e: wrong.append(str(e)))
        first = open_editor()
        shot("open")
        page.get_by_role("button", name="Add an attribute").click()
        # Drawn again just after a space, which was lost.
        first_word, rest = NAME.split(" ", 1)
        page.keyboard.type(f"{first_word} ")
        page.evaluate(
            "document.activeElement.dispatchEvent(new Event('change'))"
        )
        page.wait_for_timeout(200)
        page.keyboard.type(rest)
        page.locator("#save").click()
        expect(page.locator("#changes")).to_contain_text("1")
        page.close()

        page = context.new_page()
        page.on("pageerror", lambda e: wrong.append(str(e)))
        second = open_editor()
        expect(page.locator("#view")).to_contain_text(NAME)
        page.locator("#changes").click()
        page.get_by_label("Why is it needed?").fill("For the customs report.")
        shot("changes")
        page.set_viewport_size({"width": 390, "height": 780})
        wide = page.evaluate("document.documentElement.scrollWidth")
        if wide > 390:  # noqa: PLR2004 - a phone
            wrong.append(f"{wide} wide on a phone")
        shot("phone")
        with context.expect_page() as opened:
            page.get_by_role("button", name="Ask for these changes").click()
        opened.value.wait_for_url("https://github.com/**")
        at = urlsplit(opened.value.url)
        shot("asked")
    if wrong:
        return f"{browser}: errors on the page: {wrong}"

    if said := asked(at.path, at.query, pathlib.Path(home), browser):
        return said
    return f"ok {browser}: started in {first:.1f} s, then in {second:.1f} s"


class Maintainer:
    """Somebody who may change the repository, at two computers."""

    def __init__(
        self, browser: Browser, home: pathlib.Path, address: str, shots: str
    ) -> None:
        """Begin with a repository that is newer than its website."""
        self.browser = browser
        self.address = address
        self.shots = shots
        self.wrong: list[str] = []
        repository = home / "repository"
        files = {
            p.relative_to(repository).as_posix(): p.read_text(encoding="utf-8")
            for p in sorted((repository / "marts").rglob("*"))
            if p.is_file()
        }
        self.github = GitHub("acme/mart", {**files, "README.md": "Not ours\n"})
        newer = files[INSIDE + WAREHOUSE] + "# Newer.\n"
        self.github.change("main", INSIDE + WAREHOUSE, newer)
        self.key = "good"
        self.asked: list[str] = []

    def answer(self, route: Route) -> None:
        """Answer the page as GitHub does."""
        asks, github = route.request, self.github
        if github.is_down:
            route.abort()
        elif asks.method == "OPTIONS":
            route.fulfill(status=204, headers=CORS)
        elif asks.headers.get("authorization") != f"Bearer {self.key}":
            route.fulfill(status=401, json={"message": "no"}, headers=CORS)
        else:
            status, said = github.answer(asks.method, asks.url, asks.post_data)
            route.fulfill(status=status, json=said, headers=CORS)

    def serve(self, route: Route) -> None:
        """Sign somebody in as termloom's service does, and send them back."""
        at = urlsplit(route.request.url)
        [back] = parse_qs(at.query)["return"]
        self.asked.append(f"{at.path} {back}")
        route.fulfill(
            body=f"<script>location.replace('{back}#token={self.key}')</script>",
            content_type="text/html",
        )

    def computer(self, script: str = "") -> Page:
        """Open the editor in a browser that knows nothing yet."""
        context = self.browser.new_context(
            viewport={"width": 1280, "height": 900}
        )
        context.set_default_timeout(WAIT)
        context.route("https://api.github.com/**", self.answer)
        context.route(f"{SERVICE}/**", self.serve)
        if script:
            context.add_init_script(script)
        page = context.new_page()
        page.on("pageerror", lambda e: self.wrong.append(str(e)))
        page.on("console", self.hear)
        page.goto(f"{self.address}/mart/edit/index.html#/{CARRIER}")
        page.get_by_role("button", name="Rename").wait_for()
        return page

    def hear(self, said: ConsoleMessage) -> None:
        """Keep what the page was not allowed to do."""
        if "Content Security" in said.text or "Content-Security" in said.text:
            self.wrong.append(said.text)

    def sees(self, page: Page, where: str, text: str) -> None:
        """Wait until something is said there."""
        there = page.locator(where).filter(has_text=text)
        try:
            there.first.wait_for(state="attached", timeout=10_000)
        except Exception:  # noqa: BLE001 - say what there is instead
            now = page.locator(where).all_inner_texts()
            msg = f"{where} says {now}, not {text!r}"
            raise AssertionError(msg) from None

    def check(self, what: str, *, holds: bool) -> None:
        """Keep what is not as it should be."""
        if not holds:
            self.wrong.append(what)

    def sign_in(self, page: Page, token: str) -> None:
        """Sign in, from the list of changes."""
        page.locator("#changes").click()
        page.get_by_role("button", name="Sign in to GitHub").click()
        page.get_by_text("Or use an access token").click()
        page.get_by_label("Token").fill(token)
        page.get_by_role("button", name="Sign in", exact=True).click()

    def describe(self, page: Page, text: str) -> None:
        """Write what a carrier is, and save it."""
        page.keyboard.press("Escape")
        page.locator("#view textarea").first.fill(text)
        page.locator("#save").click()

    def shot(self, page: Page, name: str) -> None:
        """Keep a picture."""
        if self.shots:
            page.screenshot(path=f"{self.shots}/{name}.png")

    @property
    def draft(self) -> str:
        """The branch the drafts are on."""
        return next((r for r in self.github.refs if r != "main"), "main")

    def has(self, ref: str, text: str) -> bool:
        """Say whether the carrier is described so on GitHub."""
        return text in self.github.files(ref)[INSIDE + CARRIER]

    def presses(self, _: Page) -> None:
        """Press a button while the list it is in gets another change."""
        page = self.computer(SLOW)
        page.evaluate("hold()")
        self.describe(page, "Written before the press.")
        self.sees(page, "#status", "Saved in this browser")
        page.locator("#changes").click()
        page.get_by_role("button", name="Sign in to GitHub").hover()
        page.mouse.down()
        page.evaluate("release()")
        page.wait_for_timeout(300)
        page.mouse.up()
        self.sees(page, "#dialog-title", "Sign in to GitHub")
        page.context.close()

    def drafts(self, page: Page) -> None:
        """Sign in: what was changed before goes to a branch."""
        self.describe(page, "Written before signing in.")
        self.sees(page, "#status", "Saved in this browser")
        self.sign_in(page, "bad")
        self.sees(page, "#dialog", "accept this token")
        page.get_by_label("Token").fill("good")
        self.shot(page, "sign-in")
        page.get_by_role("button", name="Sign in", exact=True).click()
        self.sees(page, "#dialog", "Signed in to GitHub as ann")
        self.sees(page, "#status", "Saved in your draft")
        self.shot(page, "draft")
        was = self.github.files("main")
        now = self.github.files(self.draft)
        changed = [f for f in {**was, **now} if now.get(f) != was.get(f)]
        self.check(f"changed: {changed}", holds=changed == [INSIDE + CARRIER])
        said = self.github.messages
        self.check(f"commits: {said}", holds=said == ["Change Carrier"])
        self.check(self.draft, holds=self.draft.startswith("varda/logistics"))

    def renames(self, page: Page) -> None:
        """Give a table another name: one commit, with all that use it."""
        page.keyboard.press("Escape")
        page.evaluate(
            """async () => {
              const file = "tables/warehousing/sku.yaml";
              const { hash } = await vardaWeb.ask(`/api/table?file=${file}`);
              await vardaWeb.ask("/api/rename",
                { file, name: "StockUnit", title: "", hash });
              await vardaWeb.send();
            }"""
        )
        said = self.github.messages
        self.check(f"commits: {said}", holds=len(said) == 2)  # noqa: PLR2004
        files = self.github.files(self.draft)
        self.check(
            "the old name is there", holds=not any("sku." in f for f in files)
        )
        [stock] = [f for f in files if "inventory_snapshot" in f]
        self.check(
            "a table has the old name", holds="StockUnit" in files[stock]
        )

    def meets(self, page: Page) -> None:
        """Change one table at two computers."""
        other = self.computer()
        self.sign_in(other, "good")
        self.sees(other, "#dialog", "Stock unit")
        self.describe(other, "From the other computer.")
        self.sees(other, "#status", "Saved in your draft")
        self.describe(page, "From the first computer.")
        self.sees(page, "#notice", "also changed elsewhere")
        self.check(
            "a save went over it", holds=self.has(self.draft, "the other")
        )
        page.get_by_role("button", name="Look at both").click()
        self.shot(page, "both")
        page.get_by_role("button", name="Keep mine").click()
        self.sees(page, "#status", "Saved in your draft")
        self.check(
            "the choice is lost", holds=self.has(self.draft, "the first")
        )
        other.context.close()

    def loses_the_line(self, page: Page) -> None:
        """Save without a line: it says so until it is sent."""
        press = "document.querySelector('#notice button')?.click()"
        self.github.is_down = True
        self.describe(page, "Without a line.")
        self.sees(page, "#notice", "GitHub can't be reached")
        page.evaluate(press)
        page.wait_for_timeout(500)
        self.sees(page, "#notice:not([hidden])", "GitHub can't be reached")
        self.describe(page, "Still without a line.")
        self.sees(page, "#status", "Not on GitHub yet")
        page.wait_for_timeout(500)
        self.sees(page, "#notice:not([hidden])", "GitHub can't be reached")
        self.github.is_down = False
        # At once, as the editor tries by itself too and then it is gone.
        page.evaluate(press)
        self.sees(page, "#status", "Saved in your draft")
        page.locator("#notice").wait_for(state="hidden")
        self.check("it is lost", holds=self.has(self.draft, "Still without"))

    def proposes(self, page: Page) -> None:
        """Propose the draft, and add to the proposal."""
        page.locator("#changes").click()
        page.get_by_label("Why is it needed?").fill("For the customs report.")
        page.get_by_role("button", name="Propose these changes").click()
        self.sees(page, "#dialog", "in review: #1")
        self.shot(page, "proposed")
        said = [p["body"] for p in self.github.pulls]
        whole = len(said) == 1 and "customs" in said[0] and "Carrier" in said[0]
        self.check(f"proposed: {said}", holds=whole)
        self.describe(page, "Added to the proposal.")
        self.sees(page, "#status", "Saved in proposal #1")
        self.check("it is lost", holds=self.has(self.draft, "Added to"))

    def is_accepted(self, page: Page) -> None:
        """Go on after it was accepted: the next save is a new draft."""
        self.github.merge(1)
        self.describe(page, "After it was accepted.")
        self.sees(page, "#status", "Saved in your draft")
        after = self.has(self.draft, "After it"), self.has("main", "After it")
        self.check("the next draft", holds=after == (True, False))
        files = self.github.files("main")
        kept = files["README.md"] == "Not ours\n"
        self.check("another file changed", holds=kept)
        newer = "# Newer." in files[INSIDE + WAREHOUSE]
        self.check("a newer change is lost", holds=newer)

    def ends(self, page: Page) -> None:
        """Save with a key that has ended, and sign in with one click."""
        self.key = "newer"
        self.describe(page, "Written after eight hours.")
        self.sees(page, "#notice", "Sign in again")
        page.locator("#notice button", has_text="Sign in").click()
        self.shot(page, "service")
        page.get_by_role("button", name="Sign in with GitHub").click()
        self.sees(page, "#dialog", "Signed in to GitHub as ann")
        self.sees(page, "#status", "Saved in your draft")
        self.shot(page, "back")
        self.check("it is lost", holds=self.has(self.draft, "eight hours"))
        there = f"{self.address}/mart/edit/index.html"
        self.check(page.url, holds=page.url == f"{there}#/{CARRIER}")
        asked = self.asked == [f"/auth/login {there}"]
        self.check(f"the service: {self.asked}", holds=asked)

    def is_sent_a_link(self, _: Page) -> None:
        """Open a link with somebody else's key in it: nobody signs in."""
        page = self.computer()
        page.goto("about:blank")
        page.goto(f"{self.address}/mart/edit/index.html#token={self.key}")
        self.sees(page, "#notice", "not started in this tab")
        signed = page.evaluate("vardaWeb.isOn()")
        self.check("signed in by a link", holds=not signed)
        page.context.close()

    def follows(self, page: Page) -> None:
        """Go from a table to what it means, in the vocabulary's editor."""
        page.keyboard.press("Escape")
        link = page.get_by_role("link", name="Open the term").first
        to = link.get_attribute("href") or ""
        there = "https://mluttikh.github.io/acme-logistics-demo/edit/#iri="
        self.check(to, holds=to.startswith(there) and "Carrier" in to)


def maintain(browser: str, home: str, address: str, shots: str | None) -> str:
    """Do what somebody does who may change the repository."""
    from playwright.sync_api import sync_playwright  # noqa: PLC0415

    with sync_playwright() as p:
        started = getattr(p, browser).launch()
        where = f"{shots}/{browser}" if shots else ""
        if where:
            pathlib.Path(where).mkdir(exist_ok=True)
        somebody = Maintainer(started, pathlib.Path(home), address, where)
        page = somebody.computer()
        for step in (
            somebody.presses,
            somebody.drafts,
            somebody.renames,
            somebody.meets,
            somebody.loses_the_line,
            somebody.proposes,
            somebody.is_accepted,
            somebody.ends,
            somebody.is_sent_a_link,
            somebody.follows,
        ):
            try:
                step(page)
            except Exception as exc:  # noqa: BLE001 - said with the step
                somebody.wrong.append(str(exc))
            if somebody.wrong:
                said = "; ".join(somebody.wrong)
                return f"{browser}, signed in, {step.__name__}: {said}"
    return f"ok {browser}, signed in: {len(somebody.github.messages)} commits"


def run() -> int:
    """Make the website, and visit it with each browser."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--only", choices=BROWSERS)
    parser.add_argument("--shots", help="a folder for pictures")
    parser.add_argument("--pyodide", help="where Pyodide is, unpacked")
    args = parser.parse_args()
    if args.shots:
        pathlib.Path(args.shots).mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        home = make(pathlib.Path(folder), args.pyodide)
        made = serve(home / "www")
        address = f"http://127.0.0.1:{made.server_address[1]}"
        which = [args.only] if args.only else BROWSERS
        with ProcessPoolExecutor(3) as pool:
            visits = [
                pool.submit(way, b, folder, address, args.shots)
                for way in (visit, maintain)
                for b in which
            ]
            said = [one.result() for one in visits]
        made.shutdown()
    print("\n".join(said))
    return 0 if all(line.startswith("ok ") for line in said) else 1


if __name__ == "__main__":
    sys.exit(run())
