# Short lists

The dashboard's lists show what is recent, plus everything that needs you. The limits only change what is shown.
Nothing is deleted, and a button under each list says how many more there are.

| List | Shown at first | Always shown |
|---|---|---|
| Runs (DAG & Loops) | 10 finished runs from the last 14 days | every run that is not finished |
| Notifications (Alerts) | 20 read ones from the last 7 days | every unread one, first |
| Publish requests (Settings, GitHub) | the newest 5 | waiting, running, and failed while the same work was not published later |
| Removed runs | 20 at a time | |
| PCs (Nodes & Tok/s) | seen in the last 7 days | online, holding work, or tied to an unfinished run |
| PCs (Stage) | seen in the last 24 hours | the same |

- Change the limits under **Settings > Lists**. They are the same on all your devices.
- Opening and closing the same alert is one notification, with both times.
- **Nothing has picked this up** marks a run that nobody started and that had no activity for 3 days. It stays in the
  list with a **Remove** button, because a PC may still start it. A run whose plan waits for your approval is never marked.
- The Stage puts the newest unfinished run on show. An unfinished run without activity for 3 days is not put on show
  by itself; open it from the list.
