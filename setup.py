"""
One-time setup: stores your Gmail sender details in .env and sends a test alert.

Run:  python C:\\cinema-alert\\setup.py
"""
import getpass
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENV = HERE / ".env"

print("""
Cinema Alert setup
------------------
Alerts are sent FROM your Gmail account TO the address(es) you choose.
Gmail needs an *App Password* (not your normal password):
  1. Turn on 2-Step Verification: https://myaccount.google.com/security
  2. Create an App Password:      https://myaccount.google.com/apppasswords
     (name it "Cinema Alert", copy the 16-letter code)
""")

existing = {}
if ENV.exists():
    for line in ENV.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            existing[k.strip()] = v.strip()


def ask(prompt, key, secret=False):
    cur = existing.get(key, "")
    shown = ("(saved)" if cur else "") if secret else cur
    q = f"{prompt}" + (f" [{shown}]" if shown else "") + ": "
    val = (getpass.getpass(q) if secret else input(q)).strip()
    return val or cur


gmail = ask("Your Gmail address (sender)", "GMAIL_ADDRESS")
app_pw = ask("Gmail App Password (16 letters, typing is hidden)", "GMAIL_APP_PASSWORD", secret=True)
to = ask("Send alerts to (comma-separated, Enter = same Gmail)", "ALERT_TO") or gmail
print("\nOptional: phone push with a loud alarm via the free 'ntfy' app.")
print("Install ntfy (Play Store / App Store), tap +, subscribe to a hard-to-guess topic name,")
print("e.g. doomsday-alert-7f3k9q, and enter the same name here (Enter to skip).")
topic = ask("ntfy topic", "NTFY_TOPIC")

ENV.write_text(
    "# Cinema Alert secrets - keep this file private\n"
    f"GMAIL_ADDRESS={gmail}\nGMAIL_APP_PASSWORD={app_pw.replace(' ', '')}\n"
    f"ALERT_TO={to}\nNTFY_TOPIC={topic}\n",
    encoding="utf-8")
print(f"\nSaved to {ENV}\nSending a test alert...")
sys.exit(subprocess.call([sys.executable, str(HERE / "watcher.py"), "--test"]))
