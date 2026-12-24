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
what the visitor saw. Run it after changing the version of Pyodide, or
anything in ``static/``.
"""

from __future__ import annotations

import argparse
import functools
import http.server
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ProcessPoolExecutor
from urllib.parse import parse_qs, urlsplit

TOP = pathlib.Path(__file__).parent.parent
sys.path.insert(0, str(TOP / "src"))

NAME = "Country of registration"
COLUMN = "country_of_registration"
CARRIER = "tables/transport/carrier.yaml"
BROWSERS = ("chromium", "webkit", "firefox")
WAIT = 30_000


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
    if "\ngenerators:" in text:
        sys.exit("the example has generators of its own; change this script")
    there = "https://github.com/acme/mart"
    text += "\nweb_editor: true\n"
    text += f"generators:\n  bindings:\n    repository: {there}\n"
    settings.write_text(text, encoding="utf-8")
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
        page.keyboard.type(NAME)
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
        with ProcessPoolExecutor() as pool:
            visits = [
                pool.submit(visit, b, folder, address, args.shots)
                for b in which
            ]
            said = [one.result() for one in visits]
        made.shutdown()
    print("\n".join(said))
    return 0 if all(line.startswith("ok ") for line in said) else 1


if __name__ == "__main__":
    sys.exit(run())
