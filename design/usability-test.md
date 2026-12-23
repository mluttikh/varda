# Testing table files with people

Status: done with the first version of the format. The domain experts scored
75 or more, so varda builds on it. Kept for the next change to the format or
the form that is large enough to test.

The question is whether somebody who knows the business and the basics of
dimensional modeling, but not Varda, can define a table without help. The
set-up is the one termloom uses, so the scores can be compared.

**Who.** Five people who never saw Varda: three domain experts who know what a
fact and a dimension are, and two people who model data.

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
| 2 | everyone | "From now on, questions about carriers go to the warehouse team. All other tables of the transport team stay with them." | *Carrier* has the owner *Warehousing*, and the folder still has *Transport* |
| 3 | everyone | "For each kind of shipping unit we record the most it may weigh. Make clear what that means, in the company's own vocabulary." | `max_gross_weight_kg` has a `means:`, either a term or what is wanted |
| 4 | everyone | "A colleague wants to add up the stock of all days in March. Is that right?" Start on the documentation site. | They say no, and why |
| 5 | everyone | "Goods come back to a warehouse. For each return you know the day, the warehouse, the article and the number of pieces. Set this up", the *other* way: in the file after the form, or in the form after the file. | The fact is saved, and `varda check` has no errors |
| 6 | modellers | "Every table has to say how many years its data is kept. Make sure nobody can forget it." | A new file in `fields/`, and the field is required |
| 7 | modellers | "The finance team brings in tables of its own, from SAP. Make a place for them, where a table can't go without an example." | A folder with the owner and the source, and `examples` required |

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
