# Is a crew of small models better than one?

`python -m compare` lets your models solve the same 20 small coding tasks in up to four ways and counts what really works:

| Way | What it is |
|---|---|
| One model | the model listed for `code` in your crew file, alone, with tests and up to three attempts |
| One model, tests first | the same model, but it writes tests from the words of the task before the code. Only with `--ways one,tests` |
| Crew on this PC | the whole crew file, one model after another, with reviews if it lists `review` |
| Crew on two PCs | the same, but every model except the one that writes runs on your other PC |

The real coordinator and worker run inside the command, with a temporary database and temporary repos. Your own ones are not touched, and
nothing goes to the internet. Both sides use the same thinking levels, so only the team differs.

## Run it
1. Write a crew file (`docs/crew.md`) that lists at least `code` and one other model, and download the models.
2. Switch compute off for this PC in the dashboard, so that other work does not use the graphics card meanwhile.
3. In PowerShell, from the project folder:
   ```
   python -m compare --crew C:\path\crew.json --context 32768 --allow-checks
   ```
   **`--allow-checks` means that tests run code the models wrote, under your Windows account and without a sandbox**, as in repo tasks.
4. Try `--tasks mean,leap` first: two tasks show whether everything is set up.

Ctrl+C stops it. The same command goes on where it stopped. After changing the crew file it starts again for what changed.
The table is saved in `compare/results/summary.md`. Answers the app could not use are in `compare/results/refused/`.

## With the second PC
The other PC's Ollama listens only to itself. On that PC, open it to your own Tailscale devices, and close it again afterwards:
```
tailscale serve --bg --tcp 11434 tcp://localhost:11434
tailscale serve --tcp 11434 off
```
Then add `--second-pc http://100.x.y.z:11434` with that PC's Tailscale address; its name may be refused by Ollama. While it is open, every device
in your tailnet can use that Ollama. This is only for the comparison: the app itself does not share a crew between PCs yet.

## Read the result
- **Solved** means that a hidden test passes, which no model ever saw. **Finished but wrong** is the worst case: the app would have called it done.
  **Gave up** used all attempts, or a reviewer stopped it.
- It names a winner only if luck is an unlikely reason. With 20 tasks that needs a clear lead, such as 6 better and none worse. If it says "too close
  to call", add `--rounds 3`; the results you have are kept. If it stays so, use one model: it is simpler and usually faster.
- The tasks are small Python tasks without pictures. They say little about large repos, other languages or how well a model sees.
