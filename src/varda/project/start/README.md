# __TITLE__

A data model, as one short file per table, made with
[varda](https://mluttikh.github.io/varda/).

```console
varda check     # say what is wrong
varda serve     # the website, in your browser
varda edit      # write tables in a form
```

`varda.yaml` says what the model is called and what it uses; the tables are in
`tables/`. The workflow in `.github/` checks every pull request, and publishes
the website from `main`.
