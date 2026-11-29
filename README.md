# LG ThinQ Laundry Notifier

Get **one** email when your LG washer finishes its cycle, so the clothes don't sit there going musty.

A small Python script that checks LG's servers once a minute. When a wash cycle finishes, it sends a single email:

> **Laundry: the wash cycle has finished**
>
> The wash cycle has finished.
>
> Don't forget to unload the laundry machine and put the clothes in the dryer to dry.

- **No smart-home hub needed.** It talks to LG's official [ThinQ Connect API](https://smartsolution.developer.lge.com/en/apiManage/thinq_connect) directly. Home Assistant, Google Home and SmartThings aren't required.
- **Send-only email.** Mail goes out through the Gmail API with the `gmail.send` permission only, so the script can't read your inbox. Any SMTP server works too.
- **No passwords in files.** Secrets are kept in your operating system's keyring (Windows Credential Manager, macOS Keychain or Linux Secret Service).
- **Small.** One Python file, two dependencies, and an installer that runs it in the background on Windows.

> **Disclaimer:** This is an independent project. It isn't affiliated with, endorsed by or supported by LG Electronics or Google. "LG" and "ThinQ" are trademarks of LG Electronics; "Gmail" is a trademark of Google LLC. LG only allows ThinQ Personal Access Tokens for **personal, non-commercial use**.

---

## Contents

- [How it works](#how-it-works)
- [Requirements](#requirements)
- [Setup](#setup)
  - [1. Download and install packages](#1-download-and-install-packages)
  - [2. Get an LG ThinQ Personal Access Token](#2-get-an-lg-thinq-personal-access-token)
  - [3. Create config.json](#3-create-configjson)
  - [4. Save the ThinQ token](#4-save-the-thinq-token)
  - [5. Set up send-only Gmail access](#5-set-up-send-only-gmail-access)
  - [6. Check the setup](#6-check-the-setup)
  - [7. Run it in the background (Windows)](#7-run-it-in-the-background-windows)
- [Usage](#usage)
- [Configuration reference](#configuration-reference)
- [Verifying it watches the right washer](#verifying-it-watches-the-right-washer)
- [Managing the background task](#managing-the-background-task)
- [Uninstalling](#uninstalling)
- [Running on macOS or Linux](#running-on-macos-or-linux)
- [Troubleshooting](#troubleshooting)
- [Files](#files)
- [Security notes](#security-notes)
- [Alternative: sending through an SMTP server](#alternative-sending-through-an-smtp-server)
- [Development](#development)
- [License](#license)

---

## How it works

1. **Find the washer.** On start-up, the script lists the devices on your ThinQ account (`GET /devices`) and picks your washer. That's any device whose type contains `WASH`, apart from dishwashers and dryers. You can also name one device with `device_id`.
2. **Check once a minute.** It reads the washer's status (`GET /devices/{deviceId}/state`) and looks at `runState.currentState`. LG documents these values: `RUNNING`, `INITIAL`, `RINSING`, `SPINNING`, `FIRMWARE`, `RESERVED`, `PAUSE`, `POWER_OFF`, `DETECTING`, `END`, `SOAKING`, `ERROR`.
3. **Spot the end of a cycle.**
   - A cycle is under way when the state is anything active, for example `RUNNING`, `RINSING`, `SPINNING`, `SOAKING`, `DETECTING` or `PAUSE`.
   - The cycle has **finished** when the state changes to `END`.
   - **Fallback:** some washers switch off between two checks without reporting `END`. So if the washer had **3 minutes or less** left and then reports `POWER_OFF` or `INITIAL`, that also counts as finished.
   - If you cancel a cycle with lots of time left, no email is sent.
4. **Send exactly one email.** After sending, it records "notified" in `notifier_state.json`. It won't email again until a **new** cycle starts, even if the script or the computer restarts while the washer still shows `END`.
5. **Keep running through errors.** Network drops, LG server errors and email errors are logged and retried. The process doesn't crash. If an email fails 3 times in a row, it tries again on the next check.

It works with plain washers, WashTower and WashCombo units. For a WashTower it watches the washer half only.

**Why check every minute instead of waiting for LG's "washing is complete" alert?** LG can push a `WASHING_IS_COMPLETE` alert, and Home Assistant uses it. Receiving it means registering a security certificate with LG and keeping a permanent connection open to LG's messaging service (MQTT). A once-a-minute status check is far simpler, and for laundry a delay of up to a minute doesn't matter.

---

## Requirements

- **Python 3.10 or newer** (tested with 3.13)
- An **LG washer** that's registered and online in the **LG ThinQ** phone app
- A **Google account** (Gmail) to send from, or any SMTP email account
- A computer that stays on. Notifications only arrive while the script is running.

The background-task installer is for **Windows 10 and 11**. The script itself also runs on macOS and Linux; see [Running on macOS or Linux](#running-on-macos-or-linux).

---

## Setup

Run all of the commands below from inside the project folder. On Windows, use PowerShell.

### 1. Download and install packages

```powershell
git clone https://github.com/geoff604/lgThinQNotifier.git   # or download the ZIP from GitHub and extract it
cd lgThinQNotifier
python -m pip install -r requirements.txt
```

The two packages are:

- [`keyring`](https://pypi.org/project/keyring/), which stores secrets in your operating system's keyring
- [`google-auth-oauthlib`](https://pypi.org/project/google-auth-oauthlib/), which handles the one-time Google sign-in and sending through the Gmail API

Everything else comes with Python.

### 2. Get an LG ThinQ Personal Access Token

1. Go to **https://connect-pat.lgthinq.com** and log in with your LG ThinQ account. Use the same account as the phone app.
2. Click **ADD NEW TOKEN** and give it a name, for example "Laundry notifier".
3. Under features, tick **device list** and **device status**. The script needs nothing else, so leave control permissions unticked.
4. Click **CREATE TOKEN** and copy the token. You'll paste it in step 4.

### 3. Create `config.json`

```powershell
Copy-Item config.example.json config.json   # macOS/Linux: cp config.example.json config.json
notepad config.json
```

Fill in at least `country` and `email_to`:

```json
{
  "country": "US",
  "device_id": "",
  "poll_seconds": 60,

  "email_method": "gmail_api",
  "gmail_client_secret_file": "client_secret.json",
  "email_to": ["you@example.com"],

  "email_subject": "Laundry: the wash cycle has finished",
  "email_body": "The wash cycle has finished.\n\nDon't forget to unload the laundry machine and put the clothes in the dryer to dry."
}
```

- **`country`**: the two-letter code ([ISO 3166-1 alpha-2](https://en.wikipedia.org/wiki/ISO_3166-1_alpha-2)) for the country your LG account is registered in, such as `US`, `CA`, `GB` or `DE`. The script picks the LG server for your region from it.
- **`email_to`**: one address, or a list of addresses.

See the [configuration reference](#configuration-reference) for every option. `config.json` is listed in `.gitignore`, so git won't commit it.

### 4. Save the ThinQ token

```powershell
python thinq_laundry_notifier.py --save-secrets
```

Paste the token when asked. What you type stays hidden. It's saved in your system keyring under the service name `thinq_laundry_notifier`, not in any file.

### 5. Set up send-only Gmail access

This gives the script one Google permission, **"Send email on your behalf"** (`gmail.send`). It can't read, delete or change your mail, and it has no access to the rest of your Google account. The setup is free and takes about 10 minutes.

> Prefer not to use Google Cloud? See [Alternative: sending through an SMTP server](#alternative-sending-through-an-smtp-server).
>
> Google sometimes renames these menus, so the labels may differ slightly.

**In Google Cloud Console:**

1. **Create a project.** Go to https://console.cloud.google.com and create a new project, for example "Laundry Notifier".
2. **Turn on the Gmail API.** Go to **APIs & Services → Library**, search for **Gmail API** and click **Enable**.
3. **Set up the sign-in screen.** Open **Google Auth Platform** (called **OAuth consent screen** in some versions).
   - Click **Get started**.
   - Enter an app name ("Laundry Notifier") and your email.
   - Choose **External** for the audience.
   - Under **Audience → Test users**, add your Gmail address.
4. **Create the login file.** Go to **Clients → Create client** and choose **Desktop app**. Name it and click **Create**, then **download the JSON** file. Rename it to `client_secret.json` and put it in the project folder. `.gitignore` keeps it out of git.
5. **Publish the app.** Go to **Audience → Publish app** and confirm, so the status reads **In production**.
   > ⚠️ Don't skip this step. While the app is in "Testing", Google cancels the sign-in every **7 days** and the emails stop.

**Then sign in once from the script:**

```powershell
python thinq_laundry_notifier.py --gmail-auth
```

- Your browser opens on Google's sign-in page.
- Google will warn **"Google hasn't verified this app."** That's expected for an app you created yourself. Click **Advanced → Go to Laundry Notifier (unsafe)**.
- Approve **"Send email on your behalf"**. That's the only permission requested.

The terminal then prints `Gmail send-only access saved to the system keyring.` After that, you can **delete `client_secret.json`**. The script no longer needs it.

### 6. Check the setup

```powershell
python thinq_laundry_notifier.py --list-devices   # should show your washer marked ">> WATCHED"
python thinq_laundry_notifier.py --test-email     # should deliver a "[Test] ..." email to every address in email_to
```

See [Verifying it watches the right washer](#verifying-it-watches-the-right-washer) for what to look for.

### 7. Run it in the background (Windows)

```powershell
powershell -ExecutionPolicy Bypass -File .\install_task.ps1
```

This creates a Windows Scheduled Task named **"LG ThinQ Laundry Notifier"** and starts it straight away. The task:

- runs `pythonw.exe` with no console window, so nothing shows on screen
- starts every time you log in to Windows
- restarts after 1 minute if it ever stops
- keeps running on battery power and has no time limit
- won't start a second copy if one is already running

You're done. Start a wash and you'll get an email when it finishes.

---

## Usage

| Command | What it does |
| --- | --- |
| `python thinq_laundry_notifier.py` | Runs the monitor in the foreground and prints the log to the console. Stop it with Ctrl+C. |
| `pythonw thinq_laundry_notifier.py` | Runs the monitor with no console window (Windows). This is what the scheduled task uses. |
| `python thinq_laundry_notifier.py --list-devices` | Lists every device on your ThinQ account, marks the one being watched and shows its current status. |
| `python thinq_laundry_notifier.py --test-email` | Sends a test email to every address in `email_to`, then exits. |
| `python thinq_laundry_notifier.py --save-secrets` | Saves the ThinQ token (and the SMTP password, if you use SMTP) to the keyring, or replaces it. |
| `python thinq_laundry_notifier.py --gmail-auth` | One-time Google sign-in for send-only Gmail access. Run it again if access is ever revoked. |
| `python thinq_laundry_notifier.py --version` | Shows the version. |
| `python thinq_laundry_notifier.py --help` | Shows all options. |

**Watching the log live:**

```powershell
Get-Content .\notifier.log -Wait -Tail 20     # macOS/Linux: tail -f notifier.log
```

---

## Configuration reference

All settings go in `config.json`, next to the script. The script only reads it at start-up.

| Key | Required | Default | Description |
| --- | --- | --- | --- |
| `country` | yes | — | Two-letter country code of your LG account, such as `US`, `CA`, `GB` or `DE`. The script picks LG's server from it: the Americas get `api-aic`, Europe, the Middle East and Africa get `api-eic`, and Asia and the Pacific get `api-kic`. |
| `region` | no | from `country` | Forces a server: `AIC`, `EIC` or `KIC`. Only needed if your country isn't mapped correctly. |
| `device_id` | no | `""` | Leave empty to watch every washer the script finds. Set it to one ID from `--list-devices` to watch only that one. |
| `poll_seconds` | no | `60` | How often to check, in seconds. The minimum is 30. |
| `email_method` | no | `gmail_api` | `gmail_api` (recommended) or `smtp`. |
| `gmail_client_secret_file` | no | `client_secret.json` | The Google login file used by `--gmail-auth`. It's only needed during that one-time step. |
| `email_to` | yes | — | One address as a string (`"a@example.com"`), several as a list (`["a@example.com", "b@example.com"]`), or a comma-separated string. Every recipient gets the same single email and can see the other addresses. |
| `email_from` | no | sending account | The From address. With `gmail_api`, Gmail fills it in with the signed-in account. Required for `smtp`. |
| `email_subject` | no | see above | The email subject. |
| `email_body` | no | see above | The email text. Use `\n` for line breaks. |
| `smtp_host`, `smtp_port`, `smtp_username` | for `smtp` | — | See [SMTP](#alternative-sending-through-an-smtp-server). |
| `client_id` | no | generated | A unique ID that LG requires for this program. It's generated on first run and saved in `notifier_state.json`. Only set it to override that. |

**Secrets** are kept in the system keyring under the service name `thinq_laundry_notifier`:

| Secret | Keyring entry | How to set it |
| --- | --- | --- |
| ThinQ Personal Access Token | `thinq_pat` | `--save-secrets` |
| Gmail send-only sign-in | `gmail_oauth_token` | `--gmail-auth` |
| SMTP password (SMTP only) | `smtp_password` | `--save-secrets` |

If a keyring entry is missing, the script falls back to the same key in `config.json`, such as `"thinq_pat": "..."`. That's useful on headless machines with no keyring. Never commit such a file.

---

## Verifying it watches the right washer

### 1. List the devices

```powershell
python thinq_laundry_notifier.py --list-devices
```

```
Server: https://api-aic.lgthinq.com   Devices on this ThinQ account: 3

>> WATCHED  Washer
            type:  DEVICE_WASHER
            model: WM4000HWA
            id:    eb8ce6a99e63beb7e2074409bc244f3fd6c534e40ca270b6895371f12b398660
            now:   state=RINSING, remaining=22 min

   ignored  Dishwasher
            type:  DEVICE_DISH_WASHER
            ...
```

Check that:

- the **`>> WATCHED`** name matches your washer's name in the LG ThinQ app
- the **model** matches the app (open the washer → ⚙ → Product info) or the sticker inside the washer door
- **only one** device is marked. If more are marked, copy the right `id` into `device_id` in `config.json`.

### 2. Compare the live status

Run `--list-devices` while a wash is going. The `now:` line should agree with the machine: a status like `RUNNING`, `RINSING` or `SPINNING`, and minutes remaining within about a minute of the washer's display. When the washer is off, it shows `POWER_OFF` or `INITIAL`.

### 3. Watch a full cycle in the log

Start a short cycle, such as Rinse+Spin, and watch `notifier.log`:

```
Notifier started (server https://api-aic.lgthinq.com, polling every 60s)
Watching: Washer (eb8ce6a9...)
Washer: POWER_OFF -> RUNNING (remaining 28 min)
Washer: RUNNING -> RINSING (remaining 15 min)
Washer: RINSING -> SPINNING (remaining 6 min)
Washer: SPINNING -> END (remaining 0 min)
Washer: cycle finished, sending email
Email sent to ['you@example.com']
```

If those lines follow your washer through the wash and one email arrives at the end, everything is working.

---

## Managing the background task

Windows only. Run these in PowerShell.

```powershell
# Is it running?
Get-ScheduledTask -TaskName "LG ThinQ Laundry Notifier" | Select-Object TaskName, State
Get-ScheduledTaskInfo -TaskName "LG ThinQ Laundry Notifier"   # last run time and result

# Stop it
Stop-ScheduledTask -TaskName "LG ThinQ Laundry Notifier"

# Start it again (for example after editing config.json or updating the script)
Start-ScheduledTask -TaskName "LG ThinQ Laundry Notifier"

# Pause it without removing it (it won't start at next login)
Disable-ScheduledTask -TaskName "LG ThinQ Laundry Notifier"
Enable-ScheduledTask  -TaskName "LG ThinQ Laundry Notifier"
```

> The script reads `config.json` only when it starts. After changing settings, **stop and start** the task.

You can do the same in the **Task Scheduler** app: Start menu → *Task Scheduler* → *Task Scheduler Library* → **LG ThinQ Laundry Notifier**. Right-click it to Run, End, Disable or Delete.

To reinstall or update the task, for example after moving the folder, run `install_task.ps1` again. It replaces the existing task.

---

## Uninstalling

**1. Remove the background task (Windows):**

```powershell
powershell -ExecutionPolicy Bypass -File .\uninstall_task.ps1                  # removes the task only
powershell -ExecutionPolicy Bypass -File .\uninstall_task.ps1 -RemoveSecrets   # also deletes the stored token and Gmail sign-in
```

To do it by hand instead:

```powershell
Stop-ScheduledTask -TaskName "LG ThinQ Laundry Notifier"
Unregister-ScheduledTask -TaskName "LG ThinQ Laundry Notifier" -Confirm:$false
```

If a hidden `pythonw.exe` copy is still running, for example one you started by hand, end it in Task Manager → Details → `pythonw.exe`.

**2. Delete the stored secrets** (skip this if you used `-RemoveSecrets`):

```powershell
python -c "import keyring; [keyring.delete_password('thinq_laundry_notifier', k) for k in ('thinq_pat', 'gmail_oauth_token', 'smtp_password') if keyring.get_password('thinq_laundry_notifier', k)]"
```

On Windows you can also open **Control Panel → Credential Manager → Windows Credentials** and remove the entries named `thinq_laundry_notifier`.

**3. Cancel the online access:**

- **Google:** go to https://myaccount.google.com/connections, select your app (for example "Laundry Notifier") and remove its access. You can also delete the project in Google Cloud Console.
- **LG:** go to https://connect-pat.lgthinq.com and delete the token.

**4. Delete the files.** Remove the project folder, including `config.json`, `notifier_state.json` and `notifier.log*`.

**5. Optional: remove the Python packages:**

```powershell
python -m pip uninstall keyring google-auth-oauthlib
```

---

## Running on macOS or Linux

The script is plain Python and works anywhere. Only `install_task.ps1` and `uninstall_task.ps1` are Windows-specific.

- **Keyring:** macOS uses the Keychain. Linux uses Secret Service (GNOME Keyring or KWallet). On a headless Linux box with no keyring, put `thinq_pat` in `config.json` and keep that file private (`chmod 600 config.json`).
- **Gmail sign-in:** `--gmail-auth` needs a browser. On a headless machine, run it on a desktop first. It stores the sign-in in that machine's keyring, though, so for a headless server SMTP is usually easier.
- **Background service (Linux, systemd user service):** save this as `~/.config/systemd/user/thinq-laundry.service`:

  ```ini
  [Unit]
  Description=LG ThinQ Laundry Notifier
  After=network-online.target

  [Service]
  WorkingDirectory=/path/to/lgThinQNotifier
  ExecStart=/usr/bin/python3 /path/to/lgThinQNotifier/thinq_laundry_notifier.py
  Restart=always
  RestartSec=60

  [Install]
  WantedBy=default.target
  ```

  Then run `systemctl --user enable --now thinq-laundry`. To keep it running after you log out, also run `loginctl enable-linger $USER`.

- **macOS:** use a `launchd` LaunchAgent with `KeepAlive` set to `true`, or simply run it in a `tmux` session.

---

## Troubleshooting

All messages are written to `notifier.log` in the project folder. Start there.

| Symptom / log message | Cause and fix |
| --- | --- |
| `'thinq_pat' is not set in config.json or the system keyring` | Run `--save-secrets`. |
| `HTTP 401` / `HTTP 403` / `ThinQ rejected the token` | The token was deleted, has expired, or lacks the right permissions. Create a new one at https://connect-pat.lgthinq.com with device list and device status ticked, then run `--save-secrets`. |
| `No washer found on this ThinQ account` | Run `--list-devices`. Make sure the washer appears in the LG ThinQ app under the same account, and that `country` matches that account. |
| `device_id ... not found on this account` | The ID in `config.json` is wrong. Copy it again from `--list-devices`, or set `"device_id": ""`. |
| The status never changes during a wash | The washer is offline in ThinQ. If the ThinQ app can't see it, the script can't either. Check the washer's Wi-Fi. |
| `Gmail is not authorised yet` | Run `--gmail-auth`. |
| `Gmail access was revoked or expired ... Run --gmail-auth again` | Access was removed, you changed your Google password, or the app is still in **Testing**, which expires every 7 days. Publish the app (setup step 5), then run `--gmail-auth`. You'll need `client_secret.json` again, which you can download from Google Cloud Console → Clients. |
| `Google did not return a refresh token` | Remove the app at https://myaccount.google.com/connections and run `--gmail-auth` again. |
| `Gmail API error 403 ... has not been used / is disabled` | The Gmail API isn't turned on in your Cloud project. See setup step 5. |
| Browser says *"Access blocked: app has not completed verification"* | Add your Gmail address as a **test user**, or publish the app (setup step 5). |
| You got no email but the log shows `END` | Look for `Email attempt ... failed` lines in the log. Also check your spam folder. |
| Two emails for one cycle | Make sure only one copy is running (Task Manager → `pythonw.exe`), because two copies would each send one. |
| The task isn't running after login | Run `Get-ScheduledTaskInfo -TaskName "LG ThinQ Laundry Notifier"` and check `LastTaskResult`. Run `python thinq_laundry_notifier.py` in the foreground to see any start-up error. |

To **reset what the script remembers** about past cycles, stop the script, delete `notifier_state.json`, then start it again. A new LG client ID is generated, which is harmless.

---

## Files

| File | Purpose | In git? |
| --- | --- | --- |
| `thinq_laundry_notifier.py` | The script | ✅ |
| `requirements.txt` | Python dependencies | ✅ |
| `config.example.json` | Template for `config.json` | ✅ |
| `install_task.ps1` / `uninstall_task.ps1` | Create or remove the Windows Scheduled Task | ✅ |
| `tests/` | Offline unit tests | ✅ |
| `README.md`, `LICENSE` | Documentation and license | ✅ |
| `config.json` | Your settings | ❌ ignored |
| `client_secret.json` | Google login file, only needed for `--gmail-auth` and safe to delete afterwards | ❌ ignored |
| `notifier_state.json` | What the script remembers: last status, whether it has already emailed, and the LG client ID | ❌ ignored |
| `notifier.log`, `notifier.log.1`–`.3` | Logs; each file rolls over at 1 MB and 3 old files are kept | ❌ ignored |

---

## Security notes

- **Gmail access is send-only.** The `gmail.send` permission can't read, search, delete or change anything in your mailbox. It doesn't touch the rest of your Google account either. You can cancel it at any time from https://myaccount.google.com/connections.
- **Your own Google app.** You create the Google login yourself (setup step 5), so no third party ever holds your sign-in.
- **Secrets stay out of files.** The ThinQ token and the Gmail sign-in are kept in your operating system's keyring, which is encrypted and tied to your user account.
- **Minimal ThinQ permissions.** Give the ThinQ token only **device list** and **device status**. The script never controls devices.
- **LG's fixed public API key** (`x-api-key`) is in the script. LG publishes it in its documentation for every ThinQ Connect client, so it isn't a secret.
- **Network traffic** goes only to LG's ThinQ servers (`api-*.lgthinq.com`) and Google (`oauth2.googleapis.com`, `gmail.googleapis.com`), or to your own SMTP server. All of it is over HTTPS or TLS.
- **Before you share your fork,** check that `config.json` and `client_secret.json` aren't committed. `.gitignore` covers both.

---

## Alternative: sending through an SMTP server

If you'd rather not set up Google Cloud, the script can send through any email server that accepts a username and password over SMTP. That includes your email or internet provider, or a sending service such as Brevo or SendGrid. Set this in `config.json`:

```json
"email_method": "smtp",
"smtp_host": "smtp.example.com",
"smtp_port": 587,
"smtp_username": "user@example.com",
"email_from": "user@example.com",
```

Then run `--save-secrets`, which will now also ask for the SMTP password. Port `465` uses SSL; any other port uses STARTTLS.

> A Google app password also works with `smtp.gmail.com`. But Google can't limit an app password to sending only: it works for every older mail, calendar and contacts connection on your account. That's why the Gmail API method is the default.

---

## Development

The tests run entirely offline. They make no network calls, don't touch the keyring and send no email:

```powershell
python -m unittest discover tests -v
```

They cover:

- spotting the end of a cycle (normal, skipped `END`, cancelled, paused, back-to-back cycles, restart after a cycle)
- reading the status responses, with layouts taken from LG's official API examples
- picking the washer and the region
- the LG request headers
- building the Gmail API message

Issues and pull requests are welcome. If you have a washer model that reports states differently, please open an issue with the output of `--list-devices` and the relevant lines of `notifier.log`. **Remove your device IDs first.**

---

## License

[MIT](LICENSE) © 2026 Geoff Peters
