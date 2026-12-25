# Simulated writers and model comparison

Two tests of the AI side of the app, run together. The cases and the grading are
listed in full in [`cases.md`](cases.md).

- **Writers.** Ten invented writers, aged 13 to 50, use the app five at a time.
  Each gets a separate copy of the app with its own throwaway database. A model
  plays the writer's reactions and fills in an exit survey. It sees the replies
  and the waiting times, not the screen.
- **Models.** Every case runs through the app's own code with only the model
  swapped, then gets graded.

## Run it

MongoDB must be running and `backend/.env` must hold your `ANTHROPIC_API_KEY`.
From the project folder:

```bash
source .venv/bin/activate        # Windows: .venv\Scripts\activate
cd backend
python -m evals.run fake          # free rehearsal, canned replies
python -m evals.run live --pilot  # real models, one writer and one case per task
python -m evals.run live          # everything
```

Results go to `backend/evals/runs/<time>/report.md`. That folder is git-ignored.

**Spending.** Every call passes through a local meter that sets aside the call's
worst-case cost first and refuses it if the total could pass **$25** ($8 for the
writers). All live runs share that $25, tallied in `runs/spend.json`. Prices are
in `app/services/model_pricing.py`; your Anthropic bill is the final word.

**Your data.** Your projects and logs are not read. The writers' databases are
named `bp_sim_*` and are dropped afterward. The comparison runs in memory.

## How to read the result

- Models are compared **at the effort setting shown**, not in general.
- Tasks with a right answer are graded by code. Prose is graded by
  Opus 5.6 or Sonnet 5.6, whichever isn't in the pair. The judge doesn't know who
  wrote what and sees each pair in both orders. If its choice flips with the order,
  that counts as a tie. The two judges may be stricter or looser than each other,
  so don't compare their win counts. No Fable model is used.
- Decided in advance: switch a task to another model only if quality is **not
  worse** and it is cheaper or better. When ranges overlap, the test found no
  difference; that isn't proof there is none.
- These are small sets (5 to 18 cases per task). They can catch large differences,
  not fine ones. Read the judged pairs yourself before changing the prose models.
- Not tested: riff exchanges and pitches, voice digest and proposals, review fixes,
  continuity repair.
- Simulated feedback finds problems early. It is not evidence of what real
  writers want, and says nothing about visual design.

## Speed test

`python -m evals.bench` times common actions with five copies of the app running
and canned AI replies. It costs nothing and measures the app, not the models.
