# Publish the site

`varda site` writes plain files, so any web server can host them. This page
puts them on GitHub Pages, together with `bindings.json`. That gives the
manifest a fixed address, which a vocabulary's website can read.

## On GitHub Pages

Say in `varda.yaml` where the site will be:

```yaml
site: https://acme.github.io/logistics-mart/
```

Then add this file to the repository, as `.github/workflows/publish.yml`. It
expects `varda.yaml` at the top of the repository. If yours is in a folder,
write that folder in place of the dot after each `varda` command.

```yaml
name: Publish

on:
  push:
    branches: [main]
  pull_request:
  workflow_dispatch:

permissions:
  contents: read

concurrency:
  group: publish-${{ github.ref }}
  cancel-in-progress: true

jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: actions/setup-python@v7
        with:
          python-version: "3.12"
      - run: python -m pip install varda
      - run: varda check . --strict
      - run: varda site . --out public
      - run: varda generate . --out public --only bindings --strict
      - uses: actions/upload-pages-artifact@v5
        with:
          path: public/

  deploy:
    # A pull request shows that everything still builds; main publishes it.
    if: github.ref == 'refs/heads/main' && github.event_name != 'pull_request'
    needs: build
    runs-on: ubuntu-latest
    environment:
      name: github-pages
      url: ${{ steps.deployment.outputs.page_url }}
    permissions:
      pages: write
      id-token: write
    steps:
      - id: deployment
        uses: actions/deploy-pages@v5
```

In the repository's settings, under *Pages*, choose *GitHub Actions* as the
source. From then on every change on `main` is on the site within minutes.

The site of a public repository is public too. It holds no rows of your data,
only the example rows and the codes you wrote in the files yourself.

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
