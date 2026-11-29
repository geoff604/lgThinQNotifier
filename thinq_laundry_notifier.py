"""
LG ThinQ laundry notifier.

Polls the LG ThinQ Connect API once a minute and sends ONE email when the
washer finishes its cycle. No Home Assistant or other smart-home hub required.

Usage:
    python thinq_laundry_notifier.py                 # run the monitor (foreground)
    pythonw thinq_laundry_notifier.py                # run the monitor (Windows, no console window)
    python thinq_laundry_notifier.py --list-devices  # show your ThinQ devices + current state
    python thinq_laundry_notifier.py --test-email    # send a test email and exit
    python thinq_laundry_notifier.py --save-secrets  # store the ThinQ token in the system keyring
    python thinq_laundry_notifier.py --gmail-auth    # one-time Google sign-in (send-only Gmail access)

Configuration lives in config.json next to this script (see config.example.json).
Secrets live in the system keyring (Windows Credential Manager on Windows).
Email is sent through the Gmail API with only the gmail.send permission, or via SMTP.
Requires: pip install -r requirements.txt

Not affiliated with or endorsed by LG Electronics or Google. See README.md for full documentation.
"""

from __future__ import annotations

import argparse
import base64
import json
import logging
import smtplib
import ssl
import sys
import time
import urllib.error
import urllib.request
import uuid
from email.message import EmailMessage
from logging.handlers import RotatingFileHandler
from pathlib import Path

__version__ = "1.0.0"

HERE = Path(__file__).resolve().parent
CONFIG_PATH = HERE / "config.json"
STATE_PATH = HERE / "notifier_state.json"
LOG_PATH = HERE / "notifier.log"

# Public API key used by every ThinQ Connect client (also used by LG's own SDK).
THINQ_API_KEY = "v6GFvkweNo7DK7yD3ylIZ9w52aKBU0eJ7wLXkSR3"

# Region -> API server. AIC = Americas, EIC = Europe/Middle East/Africa, KIC = Asia/Pacific.
REGION_URLS = {
    "AIC": "https://api-aic.lgthinq.com",
    "EIC": "https://api-eic.lgthinq.com",
    "KIC": "https://api-kic.lgthinq.com",
}
AMERICAS = {"US", "CA", "MX", "BR", "AR", "CL", "CO", "PE", "PR", "PA", "CR", "GT", "DO", "EC", "UY", "PY", "BO", "VE", "HN", "SV", "NI", "JM", "TT"}
ASIA_PACIFIC = {"KR", "JP", "CN", "TW", "HK", "SG", "MY", "TH", "VN", "PH", "ID", "IN", "AU", "NZ", "BD", "LK", "PK", "NP", "MM", "KH", "MN"}

# Washer runState.currentState values that mean "not in a cycle".
IDLE_STATES = {"POWER_OFF", "INITIAL", "END", "ERROR", "SLEEP", "RESERVED", "DISPLAY_LOADSIZE", "FIRMWARE"}
DONE_STATE = "END"

DEFAULT_SUBJECT = "Laundry: the wash cycle has finished"
DEFAULT_BODY = (
    "The wash cycle has finished.\n\n"
    "Don't forget to unload the laundry machine and put the clothes in the dryer to dry."
)

log = logging.getLogger("thinq_notifier")


# --------------------------------------------------------------------------- config / state

KEYRING_SERVICE = "thinq_laundry_notifier"
SECRET_KEYS = ("thinq_pat", "smtp_password")
GMAIL_SCOPES = ["https://www.googleapis.com/auth/gmail.send"]  # send-only: cannot read, delete or modify mail
GMAIL_TOKEN_KEY = "gmail_oauth_token"


def get_secret(cfg: dict, key: str) -> str | None:
    """Secrets come from the system keyring; config.json is only a fallback."""
    try:
        import keyring
        value = keyring.get_password(KEYRING_SERVICE, key)
        if value:
            return value
    except Exception as e:  # keyring missing or vault unavailable
        log.debug("keyring lookup for %s failed: %s", key, e)
    return cfg.get(key) or None


def save_secrets() -> None:
    import getpass
    import keyring
    method = "gmail_api"
    if CONFIG_PATH.exists():
        method = json.loads(CONFIG_PATH.read_text(encoding="utf-8")).get("email_method", "gmail_api")
    prompts = {"thinq_pat": "ThinQ Personal Access Token"}
    if method == "smtp":
        prompts["smtp_password"] = "Email (SMTP) password"
    for key, label in prompts.items():
        value = getpass.getpass(f"{label} (input hidden, blank = leave unchanged): ").strip()
        if value:
            keyring.set_password(KEYRING_SERVICE, key, value)
            print(f"  saved {key} to the system keyring")
    print("Done. Make sure config.json does not also contain these values.")


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        sys.exit(f"Missing {CONFIG_PATH}. Copy config.example.json to config.json and fill it in.")
    cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    for key in SECRET_KEYS:
        cfg[key] = get_secret(cfg, key)
    cfg.setdefault("email_method", "gmail_api")
    if cfg["email_method"] not in ("gmail_api", "smtp"):
        sys.exit("email_method must be 'gmail_api' or 'smtp'.")
    required = ["thinq_pat", "country", "email_to"]
    if cfg["email_method"] == "smtp":
        required += ["smtp_host", "smtp_port", "smtp_username", "smtp_password", "email_from"]
    for key in required:
        if not cfg.get(key):
            hint = " Run: python thinq_laundry_notifier.py --save-secrets" if key in SECRET_KEYS else ""
            sys.exit(f"'{key}' is not set in config.json or the system keyring.{hint}")
    cfg["country"] = cfg["country"].upper()
    cfg.setdefault("poll_seconds", 60)
    cfg.setdefault("device_id", "")
    return cfg


def ensure_client_id(cfg: dict) -> str:
    """
    ThinQ wants a stable, unique x-client-id per client. Generate one on first run and keep it
    in the state file (config.json is never rewritten). A client_id already in config.json wins.
    """
    if cfg.get("client_id"):
        return cfg["client_id"]
    state = load_state()
    if not state.get("_client_id"):
        state["_client_id"] = f"laundry-notifier-{uuid.uuid4()}"
        save_state(state)
    return state["_client_id"]


def load_state() -> dict:
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_state(state: dict) -> None:
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(STATE_PATH)


# --------------------------------------------------------------------------- ThinQ API

class ThinQError(Exception):
    pass


class ThinQClient:
    def __init__(self, pat: str, country: str, client_id: str, region: str | None = None):
        self.pat = pat
        self.country = country
        self.client_id = client_id
        region = (region or self._region_for(country)).upper()
        self.base_url = REGION_URLS[region]

    @staticmethod
    def _region_for(country: str) -> str:
        if country in AMERICAS:
            return "AIC"
        if country in ASIA_PACIFIC:
            return "KIC"
        return "EIC"

    def _headers(self) -> dict:
        message_id = base64.urlsafe_b64encode(uuid.uuid4().bytes).decode().rstrip("=")  # 22 chars
        return {
            "Authorization": f"Bearer {self.pat}",
            "x-country": self.country,
            "x-message-id": message_id,
            "x-client-id": self.client_id,
            "x-api-key": THINQ_API_KEY,
            "x-service-phase": "OP",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def _get(self, path: str):
        req = urllib.request.Request(self.base_url + path, headers=self._headers(), method="GET")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")
            raise ThinQError(f"HTTP {e.code} on {path}: {detail}") from e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise ThinQError(f"Network error on {path}: {e}") from e
        return body.get("response", body)

    def devices(self) -> list[dict]:
        return self._get("/devices") or []

    def device_state(self, device_id: str):
        return self._get(f"/devices/{device_id}/state")


def is_washer(device: dict) -> bool:
    dtype = device.get("deviceInfo", {}).get("deviceType", "")
    return "WASH" in dtype and "DISH" not in dtype and not dtype.endswith("DRYER")


def device_label(device: dict) -> str:
    info = device.get("deviceInfo", {})
    return info.get("alias") or info.get("modelName") or device.get("deviceId", "?")


def washer_status(state) -> tuple[str | None, int | None]:
    """
    Pull (currentState, remaining_minutes) out of a /state response.

    Handles the shapes ThinQ returns:
      - plain washer:   {"runState": {"currentState": "RUNNING"}, "timer": {...}}
      - per-location:   [{"location": {"locationName": "MAIN"}, "runState": {...}}, ...]
      - wash tower:     {"washer": {"runState": {...}}, "dryer": {...}}
    """
    if isinstance(state, list):
        # Prefer the main/upper tub; fall back to the first entry with a runState.
        entries = [s for s in state if isinstance(s, dict) and "runState" in s]
        entries.sort(key=lambda s: 0 if s.get("location", {}).get("locationName") in ("MAIN", "UPPER") else 1)
        state = entries[0] if entries else {}
    if isinstance(state, dict) and "washer" in state and "runState" not in state:
        state = state["washer"]
    if not isinstance(state, dict):
        return None, None

    current = state.get("runState", {}).get("currentState")
    timer = state.get("timer", {}) or {}
    remain = None
    if "remainHour" in timer or "remainMinute" in timer:
        remain = int(timer.get("remainHour", 0) or 0) * 60 + int(timer.get("remainMinute", 0) or 0)
    return current, remain


# --------------------------------------------------------------------------- cycle detection

def cycle_finished(prev: dict, current: str, remain: int | None) -> bool:
    """
    Decide whether this poll marks the end of a cycle.

    prev holds what we saw last poll: {"state": ..., "remain": ..., "in_cycle": bool}.
    - Normal case: state changes into END.
    - Fallback: the machine was mid-cycle with <= 3 minutes left and is now POWER_OFF/INITIAL
      (some washers jump past END, or auto power off between polls). A cancelled cycle with
      lots of time left does NOT count.
    """
    if not prev.get("in_cycle"):
        return False
    if current == DONE_STATE:
        return True
    if current in ("POWER_OFF", "INITIAL"):
        last_remain = prev.get("remain")
        return last_remain is not None and last_remain <= 3
    return False


def process_poll(dev_state: dict, current: str | None, remain: int | None) -> bool:
    """Update the per-device state in place. Returns True if an email should be sent."""
    if current is None:
        return False
    notify = False
    if current not in IDLE_STATES:
        # Running (RUNNING, RINSING, SPINNING, PAUSE, DETECTING, ...). Arm for the next finish.
        dev_state["in_cycle"] = True
        dev_state["notified"] = False
    elif cycle_finished(dev_state, current, remain) and not dev_state.get("notified"):
        notify = True
        dev_state["notified"] = True
        dev_state["in_cycle"] = False
    elif current in IDLE_STATES:
        dev_state["in_cycle"] = False
    dev_state["state"] = current
    dev_state["remain"] = remain
    return notify


# --------------------------------------------------------------------------- email

def build_message(cfg: dict, subject: str, body: str) -> EmailMessage:
    msg = EmailMessage()
    if cfg.get("email_from"):
        msg["From"] = cfg["email_from"]
    to = cfg["email_to"]
    msg["To"] = ", ".join(to) if isinstance(to, list) else to
    msg["Subject"] = subject
    msg.set_content(body)
    return msg


def gmail_authorize(cfg: dict) -> None:
    """One-time browser sign-in. Stores a send-only refresh token in the system keyring."""
    import keyring
    from google_auth_oauthlib.flow import InstalledAppFlow

    secret_file = HERE / cfg.get("gmail_client_secret_file", "client_secret.json")
    if not secret_file.exists():
        sys.exit(f"Missing {secret_file}. Download your OAuth 'Desktop app' client JSON from Google Cloud Console "
                 "and save it there (see the setup steps).")
    flow = InstalledAppFlow.from_client_secrets_file(str(secret_file), GMAIL_SCOPES)
    creds = flow.run_local_server(port=0, prompt="consent", access_type="offline",
                                  authorization_prompt_message="Opening your browser to sign in to Google...\n")
    if not creds.refresh_token:
        sys.exit("Google did not return a refresh token. Remove the app's access at "
                 "https://myaccount.google.com/connections and run --gmail-auth again.")
    stored = {"client_id": creds.client_id, "client_secret": creds.client_secret,
              "refresh_token": creds.refresh_token, "token_uri": creds.token_uri}
    keyring.set_password(KEYRING_SERVICE, GMAIL_TOKEN_KEY, json.dumps(stored))
    print("Gmail send-only access saved to the system keyring.")
    print(f"You can now delete {secret_file.name}; it is no longer needed.")


_gmail_creds = None


def gmail_credentials():
    global _gmail_creds
    import keyring
    from google.oauth2.credentials import Credentials

    if _gmail_creds is None:
        raw = keyring.get_password(KEYRING_SERVICE, GMAIL_TOKEN_KEY)
        if not raw:
            raise RuntimeError("Gmail is not authorised yet. Run: python thinq_laundry_notifier.py --gmail-auth")
        _gmail_creds = Credentials.from_authorized_user_info(json.loads(raw), GMAIL_SCOPES)
    return _gmail_creds


def send_via_gmail_api(cfg: dict, msg: EmailMessage) -> None:
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import AuthorizedSession

    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    try:
        session = AuthorizedSession(gmail_credentials())
        resp = session.post("https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
                            json={"raw": raw}, timeout=30)
    except RefreshError as e:
        raise RuntimeError(f"Gmail access was revoked or expired ({e}). Run --gmail-auth again.") from e
    if resp.status_code >= 400:
        raise RuntimeError(f"Gmail API error {resp.status_code}: {resp.text[:500]}")


def send_email(cfg: dict, subject: str, body: str) -> None:
    msg = build_message(cfg, subject, body)
    if cfg["email_method"] == "gmail_api":
        send_via_gmail_api(cfg, msg)
        return

    port = int(cfg["smtp_port"])
    ctx = ssl.create_default_context()
    if port == 465:
        with smtplib.SMTP_SSL(cfg["smtp_host"], port, context=ctx, timeout=30) as s:
            s.login(cfg["smtp_username"], cfg["smtp_password"])
            s.send_message(msg)
    else:
        with smtplib.SMTP(cfg["smtp_host"], port, timeout=30) as s:
            s.starttls(context=ctx)
            s.login(cfg["smtp_username"], cfg["smtp_password"])
            s.send_message(msg)


def send_with_retry(cfg: dict, subject: str, body: str, attempts: int = 3) -> bool:
    for i in range(1, attempts + 1):
        try:
            send_email(cfg, subject, body)
            log.info("Email sent to %s", cfg["email_to"])
            return True
        except Exception as e:  # SMTP, network, or Gmail API errors
            log.warning("Email attempt %d/%d failed: %s", i, attempts, e)
            if i < attempts:
                time.sleep(10)
    return False


# --------------------------------------------------------------------------- main loop

def pick_washers(client: ThinQClient, cfg: dict, devices: list[dict] | None = None) -> list[dict]:
    if devices is None:
        devices = client.devices()
    if cfg.get("device_id"):
        chosen = [d for d in devices if d.get("deviceId") == cfg["device_id"]]
        if not chosen:
            raise ThinQError(f"device_id {cfg['device_id']} not found on this account.")
        return chosen
    washers = [d for d in devices if is_washer(d)]
    if not washers:
        raise ThinQError("No washer found on this ThinQ account. Run with --list-devices.")
    return washers


def run(cfg: dict) -> None:
    client = ThinQClient(cfg["thinq_pat"], cfg["country"], ensure_client_id(cfg), cfg.get("region"))
    subject = cfg.get("email_subject", DEFAULT_SUBJECT)
    body = cfg.get("email_body", DEFAULT_BODY)
    poll = max(30, int(cfg["poll_seconds"]))
    state = load_state()
    washers: list[dict] = []

    log.info("Notifier started (server %s, polling every %ss)", client.base_url, poll)
    while True:
        try:
            if not washers:
                washers = pick_washers(client, cfg)
                log.info("Watching: %s", ", ".join(f"{device_label(w)} ({w['deviceId']})" for w in washers))

            for w in washers:
                dev_id = w["deviceId"]
                current, remain = washer_status(client.device_state(dev_id))
                dev_state = state.setdefault(dev_id, {})
                if current != dev_state.get("state"):
                    log.info("%s: %s -> %s (remaining %s min)", device_label(w), dev_state.get("state"), current, remain)
                if process_poll(dev_state, current, remain):
                    log.info("%s: cycle finished, sending email", device_label(w))
                    if not send_with_retry(cfg, subject, body):
                        log.error("Could not send email; will retry on next poll.")
                        dev_state["notified"] = False
                        dev_state["in_cycle"] = True
                save_state(state)
        except ThinQError as e:
            log.warning("%s", e)
            if "HTTP 401" in str(e) or "HTTP 403" in str(e):
                log.error("ThinQ rejected the token. Check/regenerate your PAT at https://connect-pat.lgthinq.com")
            washers = [] if "not found" in str(e) else washers
        except Exception:  # keep the background process alive no matter what
            log.exception("Unexpected error")
        time.sleep(poll)


def list_devices(cfg: dict) -> None:
    client = ThinQClient(cfg["thinq_pat"], cfg["country"], ensure_client_id(cfg), cfg.get("region"))
    devices = client.devices()
    try:
        watched = {w["deviceId"] for w in pick_washers(client, cfg, devices)}
    except ThinQError as e:
        watched = set()
        print(f"WARNING: {e}\n")
    print(f"Server: {client.base_url}   Devices on this ThinQ account: {len(devices)}\n")
    for d in devices:
        info = d.get("deviceInfo", {})
        marker = ">> WATCHED" if d.get("deviceId") in watched else "   ignored"
        print(f"{marker}  {info.get('alias', '(no nickname)')}")
        print(f"            type:  {info.get('deviceType')}")
        print(f"            model: {info.get('modelName', '?')}")
        print(f"            id:    {d.get('deviceId')}")
        if d.get("deviceId") in watched:
            current, remain = washer_status(client.device_state(d["deviceId"]))
            print(f"            now:   state={current}, remaining={remain} min")
        print()


def setup_logging() -> None:
    handler = RotatingFileHandler(LOG_PATH, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(handler)
    if sys.stdout is not None:  # pythonw has no console
        log.addHandler(logging.StreamHandler(sys.stdout))
    log.setLevel(logging.INFO)


def main() -> None:
    parser = argparse.ArgumentParser(description="Email when the LG ThinQ washer finishes.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--list-devices", action="store_true", help="list ThinQ devices and exit")
    parser.add_argument("--test-email", action="store_true", help="send a test email and exit")
    parser.add_argument("--save-secrets", action="store_true",
                        help="store the ThinQ token (and SMTP password, if used) in the system keyring")
    parser.add_argument("--gmail-auth", action="store_true",
                        help="one-time Google sign-in granting send-only Gmail access")
    args = parser.parse_args()

    if args.save_secrets:
        save_secrets()
        return
    setup_logging()
    cfg = load_config()
    if args.gmail_auth:
        gmail_authorize(cfg)
    elif args.list_devices:
        list_devices(cfg)
    elif args.test_email:
        send_email(cfg, "[Test] " + cfg.get("email_subject", DEFAULT_SUBJECT), cfg.get("email_body", DEFAULT_BODY))
        print("Test email sent.")
    else:
        run(cfg)


if __name__ == "__main__":
    main()
