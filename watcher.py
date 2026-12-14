"""
Cinema ticket-release watcher.

Checks GRV Cineplex, Star Cineplex and GRV's public Facebook page for the
movies in config.json and
emails you (via FormSubmit - only your address is needed, no password) and
optionally pushes to your phone (ntfy app) the moment booking opens. On GitHub,
the workflow also opens an issue that @mentions you, so GitHub emails you too.

Run modes:
  python watcher.py              one check (this is what Task Scheduler runs)
  python watcher.py --status     one check, print what it sees, send nothing
  python watcher.py --test       send a test alert to verify email/ntfy
  python watcher.py --loop 15    keep checking every 3 min for 15 min (GitHub)
"""
import hashlib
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

def _grv_card_chunks(html):
    """Split the GRV homepage into one HTML chunk per movie card, each cut off
    at the end of its section so page footers/menus never leak into a card."""
    chunks = []
    for c in re.split(r'(?=<div class="movie-card-pro)', html)[1:]:
        c = c[:4000]
        cut = [i for i in (c.find("</section"), c.find("<section"), c.find("<footer")) if i > 0]
        chunks.append(c[:min(cut)] if cut else c)
    return chunks


def check_grv(src, movie):
    html = fetch(src["url"])
    mine = [c for c in _grv_card_chunks(html) if matches(movie, text_of(c))]
    if not mine:
        # Movie no longer listed at all: either removed or the site changed.
        if matches(movie, text_of(html)):
            return {"state": "unknown", "detail": "title on page but card layout changed", "url": src["url"]}
        return {"state": "unknown", "detail": "movie not listed on GRV homepage", "url": src["url"]}
    # GRV may list the same movie more than once (e.g. separate 2D and 3D
    # cards): tickets are open if ANY of its cards is open.
    results = [_grv_card(src, card) for card in mine]
    for r in results:
        if r["state"] == "open":
            return r
    return {"state": "closed", "detail": " | ".join(r["detail"] for r in results), "url": src["url"]}


def _grv_card(src, card):
    base = src["url"].rstrip("/")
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


def _new_page():
    from playwright.sync_api import sync_playwright
    if "pw" not in _browser_ctx:
        pw = sync_playwright().start()
        _browser_ctx["pw"] = pw
        _browser_ctx["browser"] = pw.chromium.launch()
    return _browser_ctx["browser"].new_page(user_agent=UA, locale="en-US")


def render(url):
    """Render a JS page with headless Chromium and return its visible text."""
    page = _new_page()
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


def _star_schedule_times(text, movie):
    """Star's /showtimes lists each film as: title line, 'Formats: ...' line,
    then that film's own showtimes until the next film. Return the movie's
    showtimes (empty if it isn't scheduled; a banner with just the title doesn't count)."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    starts = [i for i, l in enumerate(lines) if l.lower().startswith("formats:") and i > 0]
    found = []
    for n, i in enumerate(starts):
        if any(m in lines[i - 1].lower() for m in movie["match"]):
            end = starts[n + 1] - 1 if n + 1 < len(starts) else len(lines)
            found += re.findall(r"\b\d{1,2}:\d{2}\s?[AP]M\b", "\n".join(lines[i:end]), re.I)
    return found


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
        sect = txt
        a, b = low.find("showtimes by branch"), low.find("the ensemble")
        if a != -1:
            sect = txt[a:b if b > a else a + 1500]
        times = re.findall(r"\b\d{1,2}:\d{2}\s?[AP]M\b", sect)
        if not times:
            # The message vanished but no showtimes are visible: could be a
            # half-loaded page. Look again before raising the alarm.
            time.sleep(5)
            if "bookings open closer to release" in render(url).lower():
                return {"state": "closed", "detail": "page briefly loaded without the bookings message; "
                        "re-check shows 'Bookings open closer to release'", "url": url}
        page_state = "open"
        branches = [br for br in src.get("branches_of_interest", []) if br.lower() in sect.lower()]
        detail = "'Bookings open closer to release' is GONE"
        detail += f"; showtimes: {', '.join(dict.fromkeys(times))}" if times else "; no showtimes visible yet"
        if branches:
            detail += f"; branches: {', '.join(branches)}"

    # Second signal: the movie is on the cross-branch schedule WITH showtimes
    # next to it (a promo banner with just the title doesn't count).
    sched_url = f"{base}/showtimes"
    try:
        if _star_schedule_times(render(sched_url), movie):
            return {"state": "open", "detail": detail + "; movie has showtimes on the /showtimes schedule", "url": url}
    except Exception as e:
        detail += f" (schedule check error: {e})"

    return {"state": page_state, "detail": detail, "url": url}


# Whole-word/phrase rules, so e.g. "advanced projector" or "comfortable seats"
# don't count as ticket news.
TICKET_PATTERNS = [
    r"\btickets?\b", r"\bbookings?\b", r"\bbook (now|your|today|online|tickets?|seats?)\b",
    r"\badvance (booking|ticket|sale)", r"\bpre-?(book|booking|sale|order)", r"\bpresale\b",
    r"\bon sale\b", r"\b(sales?|booking) (is |are )?(now )?(open|live)\b",
    r"টিকিট", r"টিকেট", r"বুকিং", r"অগ্রিম",
]


def mentions_tickets(text):
    return [pat for pat in TICKET_PATTERNS if re.search(pat, text, re.I)]


def check_facebook(src, movie):
    """Read the newest post on a public Facebook page as a logged-out visitor.
    'open' = the post mentions the movie AND tickets/booking. Facebook only shows
    logged-out visitors the latest post, and may show a login wall instead."""
    if not src.get("url"):
        return {"state": "unknown", "detail": "no Facebook page URL configured", "url": ""}
    page = _new_page()
    try:
        page.goto(src["url"], wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(5000)
        page.keyboard.press("Escape")                       # dismiss the login pop-up
        more = page.get_by_text("See more", exact=True)
        if more.count():
            try:
                more.first.dispatch_event("click", timeout=5000)
                page.wait_for_timeout(1500)
            except Exception:
                pass
        msg = page.locator('[data-ad-preview="message"]')
        if not msg.count():
            return {"state": "unknown", "detail": "no post visible (Facebook login wall?)", "url": src["url"]}
        post = msg.first.inner_text().strip()
        links = page.eval_on_selector_all("a[href*='/posts/'], a[href*='story_fbid']", "e => e.map(x => x.href)")
    finally:
        page.close()
    post_url = links[0].split("?")[0] if links else src["url"]
    key = post_url if links else "post:" + hashlib.sha1(post.encode("utf-8")).hexdigest()[:16]
    low = post.lower()
    words = movie.get("facebook_match", movie["match"])
    snippet = re.sub(r"\s+", " ", post)[:300]
    if any(w in low for w in words) and mentions_tickets(post):
        return {"state": "open", "detail": f"latest post: \"{snippet}\"", "url": post_url, "key": key}
    return {"state": "closed", "detail": f"latest post is not about {movie['title']} tickets: \"{snippet[:80]}...\"",
            "url": post_url}


CHECKS = {"grv_cineplex": check_grv, "star_cineplex": check_star, "facebook": check_facebook}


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
    # Text copied from websites/Facebook could contain "@name": neutralise it so
    # the issue only notifies the repo owner, never random GitHub users.
    safe = lambda t: t.replace("@", "@​")
    payload = json.dumps({"title": safe(title)[:250], "body": f"@{owner}\n\n{safe(body)}"}).encode()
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
    head = (f"{src_name} just posted about {movie['title']} tickets - read it now:\n{res['url']}\n\n"
            if res.get("key") else
            f"TICKETS LOOK OPEN for {movie['title']} at {src_name}!\n\nBook now: {res['url']}\n\n")
    return (
        head +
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
            kind = src.get("type", key)
            if not src.get("enabled", True) or kind not in CHECKS:
                continue
            sid = f"{key}::{movie['title']}"
            st = state.setdefault(sid, {})
            # Some sources (Facebook) are checked less often than every run.
            gap = src.get("min_interval_minutes", 0) * 60
            if not STATUS_MODE and gap and now - st.get("last_check", 0) < gap - 30:
                continue
            try:
                res = CHECKS[kind](src, movie)
            except Exception as e:
                res = {"state": "unknown", "detail": f"error: {e.__class__.__name__}: {e}", "url": ""}
            log(f"[{src['name']}] {movie['title']}: {res['state'].upper()} - {res['detail']}")
            st.update(last_state=res["state"], last_detail=res["detail"], last_check=now)

            if STATUS_MODE:
                continue

            # Facebook: alert once per matching post (never twice for the same post).
            if res["state"] == "open" and res.get("key"):
                seen = st.setdefault("alerted_keys", [])
                if res["key"] not in seen:
                    seen.append(res["key"])
                    del seen[:-30]
                    subject = f"{src['name']} posted about {movie['title']} tickets"
                    with FLAG.open("a", encoding="utf-8") as f:
                        f.write(f"{subject} -> {res['url']}\n")
                    notify(env, subject, alert_body(movie, src["name"], res), res["url"])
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
