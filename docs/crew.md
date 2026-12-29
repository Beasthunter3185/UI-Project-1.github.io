# Several models on one PC, and how long they think

One PC can use a different local model for each kind of work. They run **one after another**: the worker takes the last
one out of graphics memory before it loads the next. Everything stays on the PC. Without a crew file nothing changes.

```
 task -> 1. sort        rules; a small router model only if the rules cannot tell
      -> 2. see         describes pictures the task names            (repo tasks)
      -> 3. plan        a short plan by a second model               (hard work only)
      -> 4. answer      the model for code, review or chat, with a thinking level
      -> checks, review and approval, exactly as before
```

## Set it up
1. Save a file named `crew.json`:
   - **Worker app:** in `%LOCALAPPDATA%\AgentWorker`, next to `settings.json`.
   - **Started by hand:** anywhere, with its full path in `WORKER_CREW_FILE`.
2. Set the context (`WORKER_CONTEXT_TOKENS`, or *Context in tokens* in the app). Without it steps 2 and 3 are left out.
3. Restart the worker, then run `python -m worker_node.preflight` (`--app` for the app). It names models that are missing,
   too large or unable to see pictures.

Only the thinking level, with the one model you already use:
```json
{}
```

An example for a 20 GB card. Use the names `ollama list` shows on your PC:
```json
{
  "router": "qwen3.5:4b",
  "models": {
    "see": "gemma4:12b",
    "plan": "qwen3.8:27b",
    "code": "muse-glimmer-1.5",
    "review": "gemma4:12b",
    "chat": "gemma4:12b"
  }
}
```

| Setting | Meaning |
|---|---|
| `router` | the small model that sorts what the rules leave open. Leave it out to use rules only |
| `models` | who does `see`, `plan`, `code`, `review`, `chat`. Anything not listed is done by the PC's normal model |
| `tests_first` | `true`: before the code, the same model writes tests from the words of the task. Default: `false` |
| `thinking` | `false` leaves every model at its own setting. Default: `true` |
| `levels` | fixed levels, such as `{"code": "high"}`: `off`, `low`, `medium`, `high` or `max` |

- **A model named on the task or in a model list of the dashboard always writes the answer.** The file fills in only where
  the dashboard leaves the model to the PC.
- `plan` is used only for hard work, and only if it is another model than the one that writes. It also answers planning
  chats that are left to this PC, and there it writes the answer itself.
- For `see`, choose a model that describes pictures. Pure text readers such as GLM-OCR copy text but explain little.

- **Is it worth it?** Measure it on your own PC first: `docs/compare.md`.

## Tests before the code
With `"tests_first": true` the model that writes the code first writes tests, from the words of the task only. They are committed, the checks
run them, and then the code is written.
- Only on the first try, only in repo tasks whose checks include pytest, and only if the task may add a test file.
- A test that contradicts the task may be corrected while the code is written, but not simply deleted.
- If nothing usable comes back, the task goes on without it and no attempt is lost. It costs one more answer of the model.
- It can misread the task the same way twice. Measure it first: `python -m compare ... --ways one,tests` (`docs/compare.md`).

## How the thinking level is chosen
| | easy | normal | hard |
|---|---|---|---|
| code, review, plan | low | medium | high |
| chat | off | low | medium |
| see, sorting | off | off | off |

- **After a failed attempt** it goes one step up, at most two.
- **After an answer that ran out of room** it goes one step down: thinking uses the same context as the answer.
- Models name their levels differently. The worker asks Ollama which ones a model has and takes the nearest. If Ollama
  lists none, it only switches thinking on or off, and it sends nothing to a model that cannot think.
- Many downloads from Hugging Face do not tell Ollama where the thinking ends, so it arrives as part of the answer. The worker then takes
  everything up to `</think>` out, so that drafts and notes in it are never used.

**What counts as hard:** a second attempt, a merge conflict, four or more files, or a task over 3,000 characters. A short task for one named
file is easy, and one to three named files are otherwise normal. A review goes by the length of the work: easy under 2,000 characters,
hard over 20,000. The router model decides the rest, and without one it counts as normal.

## What it costs
- Loading another model takes time, for large ones often many seconds. The router model is asked only on a first attempt
  whose plan names no files, or when it is unclear whether a text is about code. Use one model for several kinds of work to load less.
- If a step fails, the task goes on without it, and no attempt is lost.
- Which model did what is in the worker's log and as `steps` in the task's result file. The token numbers on the
  dashboard count the final answer only.
- Pictures: at most 3 per task, 5 MB each, PNG, JPG or WebP, and only files git tracks.
