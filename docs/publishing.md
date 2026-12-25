# Publish the site

`varda site` writes plain files, so any web server can host them. This page
puts them on GitHub Pages, together with `bindings.json`. That gives the
manifest a fixed address, which a vocabulary's website can read.

Readers of the site don't need to know the words of a star schema. Beside words
such as *Grain* and *Semi-additive* is a question mark. A click says what the word
means, and *Read more* leads to [the building blocks](building-blocks.md).

## On GitHub Pages

A project that `varda init` made with `--repo owner/name` is ready for it:
`varda.yaml` says where the site will be, and `.github/workflows/publish.yml`
checks the tables and publishes the site.

For a project you already have, say in `varda.yaml` where the site will be:

```yaml
site: https://acme.github.io/logistics-mart/
```

And have varda write the workflow:

```console
$ varda upgrade --add
```

The workflow goes in `.github/` at the top of the repository, also when the
project is in a folder of it. Two lines in it are yours to change: `VARDA` is
what it installs, and `MODEL` is the project's folder. Leave the rest as it is,
and `varda upgrade` can renew it for a later varda. Change more, and it stays
yours.

In the repository's settings, under *Pages*, choose *GitHub Actions* as the
source. From then on every change on `main` is on the site within minutes.

The site of a public repository is public too. It holds no rows of your data,
only the example rows and the codes you wrote in the files yourself.

`varda doctor` says whether the site and the manifest are there. If `output:` in
`varda.yaml` puts `bindings.json` somewhere else, `varda site` writes a copy
beside the site too.

## Give the license and the source

Open data often asks for credit, and people who find your mart want to know
what they may do with it. Say both in `varda.yaml`:

```yaml
license:
  title: CC BY 4.0
  url: https://creativecommons.org/licenses/by/4.0/
sources:
  - title: Port calls of the harbour office
    url: https://data.example.org/port-calls
```

They are at the foot of every page of the site, and in `bindings.json`, as
`dcterms:license` and `dcterms:source` for a tool that reads it as RDF. The
`url` may be left out, as in `title: For use inside Acme only`.

This is about the data. The license of a vocabulary you pin comes with its
digest (since termloom 0.15), and stands behind its name at the foot too.

## Let people propose changes on the site

The form of `varda edit` can be on the site too. Then somebody who misses a
column can add it and ask for it, with nothing to install and no Git. Turn it
on in `varda.yaml`:

```yaml
web_editor: true
```

Each table, code list and folder now has *Propose a change* on its page. It
opens the same form, with the same checks and the page beside it as you type.

What somebody changes stays in their own browser, also after they close the
tab. Nobody else sees it until they choose *Changes*, and then *Ask for these
changes*. That opens an issue on GitHub with the changes in words, and the
lines that differ, ready to send. They need a GitHub account for that, but no
rights on the repository. To take an issue over, copy its lines into a file
and give that to Git:

```console
$ git apply change.diff
```

The issue goes to the `repository` under `generators: bindings:`, which `varda
init --repo` fills in. In GitHub Actions, varda also finds it without. On a
site that knows no repository, the button copies the request, to send it in
another way.

### Drafts and proposals from the browser

Somebody who may change the repository can do the whole of it on the site, with
no Git. Under *Changes*, choose *Sign in to GitHub*. The page helps to make a
token: GitHub's form is filled in already, and only the repository is left to
choose.

- **Every save goes to a draft**: a branch of their own, named
  `varda/PROJECT/NAME-DATE`. They can close the page and go on another day, or
  at another computer. A new name that changes ten tables is one commit.
- ***Propose these changes*** opens a pull request, with the changes in words.
  What they save after that is added to it. Your checks and reviews work as for
  any other pull request.
- **Nothing is overwritten.** When a table was also changed elsewhere, the page
  says so, and asks which of the two to keep.
- **Nothing is lost.** What GitHub doesn't have yet stays in the browser, for
  example when the connection drops.

The token stays in that tab, and goes to GitHub only. It is gone when the tab
is closed.

### Sign in without a token

With a small service of your own, people choose *Sign in with GitHub* and need
no token. It is the one that
[termloom's feedback bot](https://mluttikh.github.io/termloom/guides/admins/feedback-bot/#sign-in-with-github-for-the-editor-optional)
has: a web page can't keep the secret that GitHub asks for, so the bot does
that one step. If your vocabulary has the bot already, use the same one:

1. Install its GitHub App on this repository too.
2. Add the address of this site, without a path, to the bot's
   `ALLOWED_ORIGINS`, and deploy it again.
3. Give the bot's address in `varda.yaml`:

```yaml
web_editor:
  sign_in: https://acme-feedback.example.workers.dev
```

The sign-in ends after some hours. The page then asks to sign in again, and
what wasn't on GitHub yet is kept. A token still works too.

### Before you turn it on

- **The files are on the site as they are**, with their comments, drafts and
  the pinned vocabulary. Leave this off if the site has more readers than the
  repository and the files say something those shouldn't read.
- **The first visit downloads about 7 MB**, as varda runs in the browser, with
  [Pyodide](https://pyodide.org/). That takes a few seconds on an ordinary
  connection. After that the browser has most of it, and it takes two.
- **It does not run extensions yet.** With `extensions:` in `varda.yaml`,
  `varda site` stops and says so.

`varda site` downloads Pyodide from npm once and checks that it is the file it
knows. Your visitors get it from your own site, not from anybody else's. Where
the build can't reach npm, unpack that package yourself and name its folder:
`varda site --pyodide FOLDER`.

## Tell the vocabulary

The manifest is now at `https://acme.github.io/logistics-mart/bindings.json`.
In a [termloom](https://mluttikh.github.io/termloom/guides/engineers/data/)
project, list it in `ontology.yaml`:

```yaml
data:
  - name: logistics-mart
    title: Logistics data mart
    manifest: https://acme.github.io/logistics-mart/bindings.json
```

After `termloom data pull`, the page of each term lists the tables that hold
it, with a link to their pages on your site.

## See an example

The [Acme Logistics data mart](https://mluttikh.github.io/acme-logistics-mart-demo/)
is published this way. Its tables link to the
[Acme Logistics vocabulary](https://mluttikh.github.io/acme-logistics-demo/), and
the vocabulary's terms link back.
