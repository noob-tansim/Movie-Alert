"""
Cinema ticket-release watcher.

Checks GRV Cineplex and Star Cineplex for the movies in config.json and
emails you (via FormSubmit - only your address is needed, no password) and
optionally pushes to your phone (ntfy app) the moment booking opens. On GitHub,
the workflow also opens an issue that @mentions you, so GitHub emails you too.

Run modes:
  python watcher.py              one check (this is what Task Scheduler runs)
  python watcher.py --status     one check, print what it sees, send nothing
  python watcher.py --test       send a test alert to verify email/ntfy
  python watcher.py --loop 15    keep checking every 3 min for 15 min (GitHub)
"""
import json
import os
import re
import sys
import time
import traceback
import urllib.request
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "config.json"
ENV = HERE / ".env"
STATE = HERE / "state.json"
LOG = HERE / "watcher.log"
LOCK = HERE / ".lock"
FLAG = HERE / "alert.flag"   # tells GitHub Actions to fail the run -> GitHub emails you too
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")

STATUS_MODE = "--status" in sys.argv


# --------------------------------------------------------------------- utils
def log(msg):
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S}  {msg}"
    if STATUS_MODE or sys.stdout:
        try:
            print(line)
        except Exception:
            pass
    try:
        if LOG.exists() and LOG.stat().st_size > 2_000_000:
            LOG.replace(LOG.with_suffix(".log.old"))
        with LOG.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def load_env():
    env = {}
    if ENV.exists():
        for raw in ENV.read_text(encoding="utf-8").splitlines():
            raw = raw.strip()
            if raw and not raw.startswith("#") and "=" in raw:
                k, v = raw.split("=", 1)
                env[k.strip()] = v.strip()
    # Environment variables (e.g. GitHub Actions secrets) override the .env file.
    keys = ("ALERT_EMAIL", "NTFY_TOPIC", "WATCHER_LABEL")
    env.update({k: os.environ[k] for k in keys if os.environ.get(k)})
    return env


def load_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)


def fetch(url, timeout=40, tries=3):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", "replace")
        except Exception:
            if attempt == tries - 1:
                raise
            time.sleep(5)


def text_of(html):
    html = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", html)
    txt = re.sub(r"(?s)<[^>]+>", " ", html)
    return re.sub(r"\s+", " ", txt).strip()


def matches(movie, text):
    t = text.lower()
    return any(m in t for m in movie["match"])


# ------------------------------------------------------------------- sources
# Each check returns: {"state": "open" | "closed" | "unknown", "detail": str, "url": str}

def check_grv(src, movie):
    base = src["url"].rstrip("/")
    html = fetch(src["url"])
    cards = re.split(r'(?=<div class="movie-card-pro)', html)
    mine = [c for c in cards[1:] if matches(movie, text_of(c[:4000]))]
    if not mine:
        # Movie no longer listed at all: either removed or the site changed.
        if matches(movie, text_of(html)):
            return {"state": "unknown", "detail": "title on page but card layout changed", "url": src["url"]}
        return {"state": "unknown", "detail": "movie not listed on GRV homepage", "url": src["url"]}

    card = mine[0][:4000]
    ctext = text_of(card)
    badge = re.search(r'class="movie-status-badge"[^>]*>(.*?)</span>', card, re.S)
    badge = text_of(badge.group(1)) if badge else ""
    links = re.findall(r'href="([^"]+)"', card)
    site_links = [l for l in links if "youtube.com" not in l and "youtu.be" not in l]
    raw_buttons = re.findall(r"<(?:a|button)([^>]*)>(.*?)</(?:a|button)>", card, re.S)
    buttons = [text_of(inner) for _, inner in raw_buttons]
    detail = f"badge='{badge}' buttons={buttons}"

    book_words = ("book", "buy", "ticket", "seat")
    has_book_button = any(
        any(w in text_of(inner).lower() for w in book_words) and "disabled" not in attrs
        for attrs, inner in raw_buttons)
    url = (base + site_links[0]) if site_links and site_links[0].startswith("/") else (site_links[0] if site_links else src["url"])

    ended = re.search(r"\bended\b", badge.lower()) or re.search(r"\bended:", ctext.lower())
    if has_book_button or (badge and "coming soon" not in badge.lower() and not ended):
        return {"state": "open", "detail": detail, "url": url}
    if site_links and "coming soon" in badge.lower():
        # A details page appeared for a coming-soon movie: check it for showtimes.
        try:
            d = text_of(fetch(url))
            times = re.findall(r"\b\d{1,2}:\d{2}\s?[AP]M\b", d)
            if times:
                return {"state": "open", "detail": detail + f" showtimes={times[:8]}", "url": url}
        except Exception as e:
            detail += f" (details page error: {e})"
    return {"state": "closed", "detail": detail, "url": src["url"]}


_browser_ctx = {}


def render(url):
    """Render a JS page with headless Chromium and return its visible text."""
    from playwright.sync_api import sync_playwright
    if "pw" not in _browser_ctx:
        pw = sync_playwright().start()
        _browser_ctx["pw"] = pw
        _browser_ctx["browser"] = pw.chromium.launch()
    page = _browser_ctx["browser"].new_page(user_agent=UA)
    try:
        page.goto(url, wait_until="networkidle", timeout=60000)
        page.wait_for_timeout(1500)
        return page.inner_text("body")
    finally:
        page.close()


def close_browser():
    if "browser" in _browser_ctx:
        try:
            _browser_ctx["browser"].close()
            _browser_ctx["pw"].stop()
        except Exception:
            pass
        _browser_ctx.clear()


def check_star(src, movie):
    base = src["base_url"].rstrip("/")
    slug = movie.get("star_cineplex_slug") or re.sub(r"[^a-z0-9]+", "-", movie["title"].lower()).strip("-")
    url = f"{base}/movies/{slug}"
    txt = render(url)
    low = txt.lower()

    if not matches(movie, txt):
        page_state = "unknown"
        detail = "movie page did not load / title missing"
    elif "bookings open closer to release" in low:
        page_state = "closed"
        m = re.search(r"BD release\s*\n?\s*([^\n]+)", txt)
        detail = "page says 'Bookings open closer to release'" + (f"; BD release: {m.group(1).strip()}" if m else "")
    else:
        page_state = "open"
        sect = txt
        a, b = low.find("showtimes by branch"), low.find("the ensemble")
        if a != -1:
            sect = txt[a:b if b > a else a + 1500]
        times = re.findall(r"\b\d{1,2}:\d{2}\s?[AP]M\b", sect)
        branches = [br for br in src.get("branches_of_interest", []) if br.lower() in sect.lower()]
        detail = "'Bookings open closer to release' is GONE"
        if times:
            detail += f"; showtimes: {', '.join(dict.fromkeys(times))}"
        if branches:
            detail += f"; branches: {', '.join(branches)}"

    # Second signal: is the movie on the cross-branch schedule page?
    sched_url = f"{base}/showtimes"
    try:
        sched = render(sched_url)
        if matches(movie, sched):
            return {"state": "open", "detail": detail + "; movie appears on the /showtimes schedule", "url": url}
    except Exception as e:
        detail += f" (schedule check error: {e})"

    return {"state": page_state, "detail": detail, "url": url}


CHECKS = {"grv_cineplex": check_grv, "star_cineplex": check_star}


# ------------------------------------------------------------- notifications
def _post(url, data, headers, tries=3, timeout=40):
    req = urllib.request.Request(url, data=data, headers={"User-Agent": UA, **headers})
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", "replace")
        except Exception:
            if attempt == tries - 1:
                raise
            time.sleep(5)


def send_email(addr, subject, body):
    """Email via FormSubmit.co: only the address is needed (no password/account).
    The very first message triggers a one-time 'Activate Form' email to the address."""
    payload = json.dumps({"_subject": subject, "_template": "box", "message": body}).encode()
    resp = _post(f"https://formsubmit.co/ajax/{addr}", payload, {
        "Content-Type": "application/json", "Accept": "application/json",
        "Origin": "https://github.com", "Referer": "https://github.com/noob-tansim/Movie-Alert"})
    data = json.loads(resp)
    if str(data.get("success")).lower() != "true":
        raise RuntimeError(data.get("message", resp[:200]))


def send_push(topic, title, body, url=None, urgent=True):
    """Phone push through the free ntfy app (subscribe to the same topic)."""
    headers = {"Title": title.encode("ascii", "ignore").decode().strip() or "Cinema alert",
               "Priority": "urgent" if urgent else "default", "Tags": "movie_camera"}
    if url:
        headers["Click"] = url
    _post(f"https://ntfy.sh/{topic}", body.encode("utf-8"), headers)


def github_issue(title, body):
    """Inside GitHub Actions: open an issue that @mentions the repo owner, so
    GitHub emails them (and pushes to the GitHub mobile app). Very reliable."""
    tok, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    owner = os.environ.get("GITHUB_REPOSITORY_OWNER", "")
    if not (tok and repo):
        return False
    payload = json.dumps({"title": title[:250], "body": f"@{owner}\n\n{body}"}).encode()
    _post(f"https://api.github.com/repos/{repo}/issues", payload, {
        "Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json",
        "Content-Type": "application/json"})
    return True


def notify(env, subject, body, url=None, urgent=True):
    """Returns True if at least one channel delivered."""
    subject = f"{subject} [{env.get('WATCHER_LABEL', 'PC')}]"
    emails = [a.strip() for a in env.get("ALERT_EMAIL", "").split(",") if a.strip()]
    topic = env.get("NTFY_TOPIC")
    ok = False
    try:
        if github_issue(subject, body):
            ok = True
            log(f"GITHUB ISSUE created: {subject}")
    except Exception as e:
        log(f"GITHUB ISSUE FAILED: {e}")
    if not emails and not topic and not ok:
        log("NOT SENT: no ALERT_EMAIL configured (run setup.py)")
        return False
    for addr in emails:
        try:
            send_email(addr, subject, body)
            ok = True
            log(f"EMAIL sent to {addr[:3]}***: {subject}")
        except Exception as e:
            log(f"EMAIL FAILED: {e}")
    if topic:
        try:
            send_push(topic, subject, body, url, urgent)
            ok = True
            log("PHONE PUSH sent")
        except Exception as e:
            log(f"PHONE PUSH FAILED: {e}")
    return ok


def alert_body(movie, src_name, res):
    return (
        f"TICKETS LOOK OPEN for {movie['title']} at {src_name}!\n\n"
        f"Book now: {res['url']}\n\n"
        f"What the watcher saw: {res['detail']}\n"
        f"Detected at: {datetime.now():%A %d %b %Y, %I:%M:%S %p}\n\n"
        f"GRV Cineplex:  https://www.grvcineplex.com/\n"
        f"Star Cineplex: https://starcineplex.com/movies/{movie.get('star_cineplex_slug', '')}\n"
        f"GRV Facebook:  https://www.facebook.com/grvcineplex\n"
    )


# ---------------------------------------------------------------------- main
def run_once():
    cfg = load_json(CONFIG, {})
    env = load_env()
    state = load_json(STATE, {})
    now = time.time()

    for movie in cfg.get("movies", []):
        for key, src in cfg.get("sources", {}).items():
            if not src.get("enabled", True) or key not in CHECKS:
                continue
            sid = f"{key}::{movie['title']}"
            st = state.setdefault(sid, {})
            try:
                res = CHECKS[key](src, movie)
            except Exception as e:
                res = {"state": "unknown", "detail": f"error: {e.__class__.__name__}: {e}", "url": ""}
            log(f"[{src['name']}] {movie['title']}: {res['state'].upper()} - {res['detail']}")
            st.update(last_state=res["state"], last_detail=res["detail"], last_check=now)

            if STATUS_MODE:
                continue

            # Alerts are sent ONLY when tickets open: once per cinema, with at
            # most 3 send attempts in total (a slow email service can still
            # deliver after a timeout, so unlimited retries could spam you).
            if res["state"] == "open":
                sent, tries = st.get("alerts_sent", 0), st.get("send_attempts", 0)
                if sent == 0 and tries < 3:
                    subject = f"TICKETS OPEN: {movie['title']} @ {src['name']}"
                    if tries == 0:   # GitHub issue/failed-run email: first time only
                        with FLAG.open("a", encoding="utf-8") as f:
                            f.write(f"{subject} -> {res['url']}\n")
                    st["send_attempts"] = tries + 1
                    if notify(env, subject, alert_body(movie, src["name"], res), res["url"]):
                        st["alerts_sent"] = 1
                        st["last_alert"] = now
            elif res["state"] == "closed":
                st["alerts_sent"] = st["send_attempts"] = 0

    save_json(STATE, state)


def main():
    if "--test" in sys.argv:
        env = load_env()
        ok = notify(env, "Cinema watcher TEST - alerts are working",
                    "If you got this, ticket alerts will reach you.\n\nYou'll get an email like this "
                    "within a few minutes of booking opening at GRV Cineplex or Star Cineplex.",
                    url="https://starcineplex.com/movies/avengers-doomsday")
        print("Test alert sent." if ok else "Test FAILED - see watcher.log")
        return 0 if ok else 1

    # Don't let overlapping runs pile up.
    if LOCK.exists() and time.time() - LOCK.stat().st_mtime < 600:
        log("previous run still active; skipping")
        return 0
    LOCK.write_text(str(os.getpid()))
    FLAG.unlink(missing_ok=True)
    try:
        if "--loop" in sys.argv:
            # Keep checking for N minutes in one process (used on GitHub, whose
            # scheduler is often late): python watcher.py --loop 15
            minutes = float(sys.argv[sys.argv.index("--loop") + 1])
            every = load_json(CONFIG, {}).get("check_every_minutes", 3) * 60
            end = time.time() + minutes * 60
            while True:
                started = time.time()
                try:
                    run_once()
                except Exception:
                    log("CHECK ERROR: " + traceback.format_exc())
                LOCK.write_text(str(os.getpid()))
                if started + every > end:
                    break
                time.sleep(max(0, started + every - time.time()))
        else:
            run_once()
    except Exception:
        log("FATAL: " + traceback.format_exc())
    finally:
        close_browser()
        LOCK.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
