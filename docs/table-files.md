# Table files (prototype)

!!! warning "A prototype, to find out whether people can work with it"

    Table files are a second way to write a model, beside LinkML. The format
    may still change after the first tests with people, so don't keep a real
    model in it yet. Everything on the other pages works as it did.

A model is a folder with one small file per table, in the words a domain
expert uses:

```yaml
fact: Shipment
description: A shipment handed to a carrier.
kind: transaction
grain: one row per shipment
unique: [shipment_number]
means: acmeo:Shipment
ownership: {owner: Transport, refreshed: hourly}
dimensions:
  shipped_date: Date
  carrier: Carrier
columns:
  shipment_number: code
measures:
  total_gross_weight_kg: {type: weight, sum: always}
```

There are two ways to write one: a form in the browser, and the file itself in
an editor that completes and explains each word. Both give the same file.

## Try it

You need this repository, on the branch `feat/table-files`, and its `.venv`.
Work on a copy of the example, because the form saves into the folder it opens:

```bash
cp -R examples/logistics ~/varda-try
.venv/bin/varda edit ~/varda-try
```

That opens the form in your browser. *Documentation*, at the top right, is the
site for the same folder. Only your own computer can reach either one.

To write the files by hand, in Visual Studio Code with the *YAML* extension by
Red Hat:

```bash
.venv/bin/varda schema ~/varda-try
code ~/varda-try
```

Run `varda schema` again after you add a table, a type or a field of your own:
it is what the editor completes from.

The other commands:

| Command | What it does |
|---|---|
| `varda check ~/varda-try` | Says what is wrong, with the file and the line |
| `varda site ~/varda-try --out out/site` | Writes the documentation site |
| `varda generate ~/varda-try --out out/gen` | Writes the SQL and the rest, as for a LinkML model |
| `varda convert model.yaml --out ~/my-mart` | Turns a LinkML model into table files, and names what it left behind |

## What is in the folder

| | |
|---|---|
| `varda.yaml` | The name of the model, types to reuse, defaults, and the vocabulary |
| `tables/` | One file per fact, dimension or bridge |
| `codes/` | One file per code list |
| `fields/` | Your own metadata. `fields/ownership.yaml` adds the owner, the steward and the rest to every table |
| `meaning/` | The digest of the vocabulary, as termloom publishes it |

**Your own metadata** needs no Python. A file in `fields/` says what the field
is called, what may be in it and whether it is required. From then on the form
asks for it, the editor completes it, `varda check` checks it and the site shows
it.

**The meaning** of a table or a column is one word, `means:`, with a term from
the vocabulary. If the term is not quite it, say how it relates:
`means: {close: acmeo:grossWeight}`. If the vocabulary has no term yet, say what
is missing, and it goes on a list for whoever keeps the vocabulary:
`means: {wanted: The country a party is established in}`.

## Test it with people

The question is whether somebody who knows the business, and not Varda, can
define a table without help. The set-up is the one termloom uses, so the scores
can be compared.

**Who.** Five people who never saw Varda: three domain experts, and two people
who model data.

**Set-up.** A fresh copy of the example for each person, with the form open in
the browser and the folder open in the editor (`varda schema` run).

**How.** One person at a time, 45 minutes, side by side or with a shared screen.
Ask them to think aloud. Don't help, and don't explain the screen. If somebody
is stuck for two minutes, note it and go on. Write down where they hesitate and
what they expected instead.

**Tasks.** Read each one out; don't use the words on the screen.

| # | For | Task | Done when |
|---|---|---|---|
| 1 | everyone | "Customers report goods that were damaged on the way. For each claim you know the day, the customer, the carrier and the amount in euros. Set this up." | The fact is saved, with nothing left to fill in |
| 2 | everyone | "From now on, questions about carriers go to the warehouse team." | *Carrier* has the owner *Warehousing* |
| 3 | everyone | "For each kind of shipping unit we record the most it may weigh. Make clear what that means, in the company's own vocabulary." | `max_gross_weight_kg` has a `means:`, either a term or what is wanted |
| 4 | everyone | "A colleague wants to add up the stock of all days in March. Is that right?" Start on the documentation site. | They say no, and why |
| 5 | everyone | "Goods come back to a warehouse. For each return you know the day, the warehouse, the article and the number of pieces. Set this up", the *other* way: in the file after the form, or in the form after the file. | The fact is saved, and `varda check` has no errors |
| 6 | modellers | "Every table has to say how many years its data is kept. Make sure nobody can forget it." | A new file in `fields/` with a required field |

Let the first, third and fifth person start with the form, and the other two
with the file, with a domain expert in both groups. They do tasks 1 to 3 that
way. The questionnaire comes after task 4, so it is about the way they started
with. Then do task 5, and ask: *Which of the two would you use? What was the
most confusing moment?*

The questionnaire is the System Usability Scale: the ten statements in
termloom's `docs/contributing/usability-tests.md`, scored with its
`scripts/sus.py`. For `role`, use `expert-form`, `expert-file`, `modeller-form`
and `modeller-file`, so each gets its own average.

**What the result decides:**

| Result | Then |
|---|---|
| Domain experts score 75 or more and do tasks 1 to 4 without help | Build on this format |
| The form works and the file does not | The form becomes the way in, and the file is for storage and review |
| People get stuck on the same words in both | Change the words, and test those with two new people |
| Neither works | Change the format before anything else is built on it |

Five people show where the format goes wrong. They are too few to prove that one
way is better than the other by a few points.

## What the prototype does not do yet

- **Comments.** The form keeps the comment at the top of a file. It loses the
  ones between the lines, and warns you when a file has any.
- **In the form**, you can't delete or rename a table, reorder columns, or edit
  `varda.yaml` and the files in `fields/`. More than one key, and some drill
  paths, can only be written in the file.
- **In the editor**, completion also offers words that belong to another kind of
  table. `varda check` tells you when you take one.
- **The vocabulary.** `varda bind suggest` proposes terms, but doesn't write
  them. `varda bind pull`, `fix` and `enums` don't work on table files.
- **The site** can't be styled or extended yet.
