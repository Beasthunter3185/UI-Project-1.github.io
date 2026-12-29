# Say it, build it, open it: a calculator and a snake game

What happens when you say "Build me a calculator" in live mode:

| Step | Who |
|---|---|
| Your words go into a chat of the Ask tab | live mode (`docs/voice.md`) |
| It writes the files, in a copy of your repo | the assistant, **after you press Allow** |
| It starts the page, opens it in a hidden browser, clicks and reads it | the assistant, after a second yes |
| It corrects what does not work, and looks again | the assistant, up to 25 steps |
| The files go into your folder | you, with **Keep** |
| You open it at `http://localhost:8200` | you |

Speaking never allows anything: the yes is a button on the screen.

## Set up once, on the PC with Ollama
1. **A repo for small apps.** In PowerShell, in the folder Agent Worker uses for your repos (step 5 of its window):
   ```powershell
   mkdir my-apps; cd my-apps
   git init -b main
   @'
   # Rules
   - Every app has a folder of its own with an index.html, such as calculator/index.html.
   - Plain HTML, CSS and JavaScript in that folder. Nothing from the internet, no packages, no build step.
   - Every field has a label and every button a name.
   - Show what matters as text on the page too: a result, a score, "Game over". A test reads text, not a canvas.
   - A game starts with a key or a button, never by itself.
   '@ | Set-Content AGENTS.md -Encoding ascii
   '<!doctype html><title>My apps</title><h1>My apps</h1>' | Set-Content index.html -Encoding ascii
   git add -A; git commit -m "Start"
   ```
2. **Allow it:** tick "Let agents change these repos and run their tests" in the same step 5. It runs code a model wrote, with your Windows account.
3. **Add it:** dashboard, **Settings > GitHub**, folder name `my-apps`. It does not have to be on GitHub.
4. **The hidden browser:** see "Looking at the app it built" in `docs/assistant.md`, step 1 there.
5. **How it starts:** Agent Worker, step 9, repo `my-apps`, port `8123`, and this command with the full path of your Python
   (`(Get-Command python).Source` shows it):
   ```
   C:\path\to\python.exe -m http.server 8123 --bind 127.0.0.1
   ```
6. **The model:** **Settings > Models**, list "Assistant (Ask tab), does the steps": the model of your PC. Set its context in Agent Worker, step 2,
   to 32768.

## Ask for it
Type it first. When that works, say it in live mode.

> In my-apps, build a calculator in calculator/index.html. Buttons for 0 to 9, plus, minus, times, divide, equals and clear. Dividing by zero shows
> "Error". Then start the app, open /calculator/, work out 7 times 6 and see whether it shows 42.

> In my-apps, build a snake game in snake/index.html. Arrow keys steer, eating food adds 1 to a score shown as text, hitting a wall or itself shows
> "Game over", and a Restart button starts again. Then start the app, open /snake/, press ArrowRight and see whether it plays.

## Open it yourself
Press **Keep**, then in PowerShell in the `my-apps` folder:
```
python -m http.server 8200 --bind 127.0.0.1
```
Open `http://localhost:8200/calculator/` or `http://localhost:8200/snake/`. Ctrl+C ends it. Use 8200 and not 8123: the assistant needs that port
free. Only this PC can open the page.

## What it cannot do
- **Play well.** The hidden browser presses single keys, a moment apart. It sees that the snake moves and that the game ends, not whether it is fun.
  Play it once yourself, and say what is wrong.
- **See a canvas.** It reads the text on a page; the picture is for you.
- "Tests before the code" (`docs/crew.md`) is for runs with pytest. The assistant does not use it.
