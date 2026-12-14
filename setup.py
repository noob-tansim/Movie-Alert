"""
One-time setup for the PC copy: saves the address alerts go to, then sends a test.
No password needed: emails are sent by FormSubmit.co (click its one-time
'Activate Form' email the first time).

Run:  python C:\\cinema-alert\\setup.py
"""
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENV = HERE / ".env"

existing = {}
if ENV.exists():
    for line in ENV.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            existing[k.strip()] = v.strip()


def ask(prompt, key):
    cur = existing.get(key, "")
    val = input(f"{prompt}" + (f" [{cur}]" if cur else "") + ": ").strip()
    return val or cur


print("\nCinema Alert setup - only your email address is needed (no password).\n")
email = ask("Email address for alerts (comma-separate several)", "ALERT_EMAIL")
print("\nOptional: loud phone alerts with the free 'ntfy' app. Install it, tap +,")
print("subscribe to a hard-to-guess name (e.g. doomsday-alert-7f3k9q) and enter it here.")
topic = ask("ntfy topic (Enter to skip)", "NTFY_TOPIC")

ENV.write_text(f"ALERT_EMAIL={email}\nNTFY_TOPIC={topic}\n", encoding="utf-8")
print(f"\nSaved to {ENV}. Sending a test alert. The first time, FormSubmit emails you an 'Activate Form' link: click it, then run this again.")
sys.exit(subprocess.call([sys.executable, str(HERE / "watcher.py"), "--test"]))
