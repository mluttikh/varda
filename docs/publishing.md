# Publish the site

`varda site` writes plain files, so any web server can host them. This page
puts them on GitHub Pages, together with `bindings.json`. That gives the
manifest a fixed address, which a vocabulary's website can read.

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

`varda doctor` says whether the site and the manifest are there.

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
