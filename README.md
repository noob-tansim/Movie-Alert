# Cinema Alert

Emails you when ticket booking opens. Only your email address is needed, no password:
- **FormSubmit.co** emails the alert to your address (click its one-time "Activate Form" email first).
- On GitHub, the run also **opens an issue that @mentions you**, so GitHub itself emails you (and pushes to the GitHub app),
  and the run **fails on purpose**, which makes GitHub email you again.
- Optional loud phone alerts through the free ntfy app (`NTFY_TOPIC`).
Runs on GitHub Actions continuously, even when this PC is off: each run checks every 3 min for 25 min, then starts the next run itself,
until `watch_until` in `config.json` (start the chain once with Actions → cinema-alert → Run workflow; stop it by disabling the workflow).
Plus every 3 min on this PC while it's on.

**Watches**
- GRV Cineplex website (Rajshahi), every 3 min: every Doomsday card (2D/3D), alerting when a Book/Buy button or a new status like "Now Showing" appears.
- Star Cineplex website (all 9 branches incl. Chattogram), every 3 min: alerts when the movie page's "Bookings open closer to release" disappears (double-checked) or the movie shows up with showtimes on `/showtimes`.
- GRV Cineplex Facebook page, about every 10 min: reads the newest public post without logging in, and alerts once per post that mentions Doomsday AND tickets/booking (English or Bangla).
  Facebook only shows logged-out visitors the newest post, sometimes shows a login wall (then the check is skipped quietly),
  and its terms don't allow automated access, so keep the interval long and treat this as a bonus.
  To add Star Cineplex's Facebook page: put its URL in `config.json` → `star_facebook.url` and set `"enabled": true`.

**Setup (PC copy):** `python C:\cinema-alert\setup.py`, which asks for your email address and sends a test.

**Setup (GitHub copy):** in the repository, go to Settings → Secrets and variables → Actions and add `ALERT_EMAIL` (and optionally `NTFY_TOPIC`), then Actions → cinema-alert → Run workflow with "test" ticked.
As a backup, the GitHub run deliberately fails when tickets open, so GitHub also emails the account owner.

**Commands**
| What | Command |
|---|---|
| See current status | `python C:\cinema-alert\watcher.py --status` |
| Send a test alert | `python C:\cinema-alert\watcher.py --test` |
| Change check frequency | `powershell -ExecutionPolicy Bypass -File C:\cinema-alert\install_task.ps1 -Minutes 10` |
| Stop / remove | `Unregister-ScheduledTask -TaskName CinemaAlert -Confirm:$false` |
| Log | `C:\cinema-alert\watcher.log` |

**Watch another movie:** add an entry to `movies` in `config.json`:
```json
{ "title": "Movie Name", "match": ["movie name"], "star_cineplex_slug": "movie-name" }
```
The slug is the last part of the movie's URL on starcineplex.com.

**Alerts:** sent ONLY when tickets open: one email per cinema (at most 3 tries if the email service is slow) plus one GitHub issue that @mentions you. Nothing is sent while tickets are closed. Check Spam the first time and mark it "Not spam".

**Limits:** the PC copy runs only while this PC is on; the GitHub copy runs anyway, but GitHub's free timer can be 10–30 min late at busy times. It doesn't watch Facebook (that needs a login and Facebook blocks automated reading), so turn on "All posts" notifications for facebook.com/grvcineplex yourself.
