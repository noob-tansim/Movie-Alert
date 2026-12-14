# Cinema Alert

Emails you (and optionally pushes a loud phone alert via ntfy) when ticket booking opens.

**Watches, every 3 minutes**
- GRV Cineplex, Rajshahi: https://www.grvcineplex.com/ (the movie's card changes from "Coming Soon"/"Notify Me" to a Book button or a new status)
- Star Cineplex, all 9 branches incl. Chattogram: `starcineplex.com/movies/<slug>` (the "Bookings open closer to release" message disappears) and `/showtimes` (the movie shows up on the schedule)

**Setup (once):** `python C:\cinema-alert\setup.py`, which asks for your Gmail address and Gmail App Password, then sends a test email.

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

**Alerts:** one email when a source opens, then up to 3 reminders 15 minutes apart. You also get a daily "still watching" email after 10:00 so silence never means the watcher is broken, and a warning if a site can't be read 10 times in a row.

**Limits:** runs only while this PC is on, awake and online. It doesn't watch Facebook (that needs a login and Facebook blocks automated reading), so turn on "All posts" notifications for facebook.com/grvcineplex yourself.
