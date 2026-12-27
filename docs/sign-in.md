# Sign in to the dashboard

One https address for all your devices, no tokens to paste. Tailscale tells the dashboard which account
is visiting (your Google or Microsoft sign-in), and a passkey (fingerprint, face or PIN) confirms risky
changes.

The dashboard then runs on the coordinator machine. That machine is the only one that holds the
dashboard token. Without the `signin` part in its settings, the dashboard still works as a local page on
one PC, as before.

## Set up once, on the coordinator machine

Run these in the project folder. Back up `state.db` first if you also update the coordinator.

1. **Tailscale.** In the admin console, on the DNS page, turn on **MagicDNS** and **HTTPS Certificates**.
   The machine's name then appears in a public list of certificates, so rename the machine first if its
   name says too much. Its address is `https://<machine>.<your network>.ts.net`; `tailscale status` shows
   the machine's name.

2. **Package.** Use the same Python that runs the coordinator (see `ExecStart` in
   `systemctl cat agent-coordinator`):

   ```bash
   /path/to/that/python -m pip install -r dashboard/requirements.txt
   ```

3. **Settings.** Create `dashboard/dashboard_config.json` (git ignores it) and make it readable by you
   only: `chmod 600 dashboard/dashboard_config.json`.

   ```json
   {
     "coordinator_url": "http://COORDINATOR_HOST:8000",
     "auth_header": "Authorization",
     "auth_value": "Bearer YOUR_DASHBOARD_AUTH_TOKEN",
     "listen_host": "127.0.0.1",
     "listen_port": 8080,
     "poll_interval_ms": 4000,
     "signin": {
       "origin": "https://MACHINE.NETWORK.ts.net",
       "allowed_users": ["the account you use for Tailscale"]
     }
   }
   ```

   Use the same address for `COORDINATOR_HOST` as the workers do. `listen_host` must stay `127.0.0.1`:
   anyone who reached the dashboard directly could claim to be you.

4. **Run it as a service.** Copy `User`, `WorkingDirectory` and the Python path from
   `systemctl cat agent-coordinator` into `/etc/systemd/system/agent-dashboard.service`:

   ```ini
   [Unit]
   Description=Agent dashboard
   After=network-online.target agent-coordinator.service

   [Service]
   User=SAME_AS_COORDINATOR
   WorkingDirectory=/SAME/AS/COORDINATOR
   ExecStart=/path/to/that/python dashboard/server.py
   Restart=on-failure

   [Install]
   WantedBy=multi-user.target
   ```

   ```bash
   sudo systemctl daemon-reload
   sudo systemctl enable --now agent-dashboard
   sudo tailscale serve --bg --https=443 http://127.0.0.1:8080
   tailscale serve status
   ```

   `--bg` keeps it on after a restart. Never use `tailscale funnel` here: that opens it to the internet
   (the dashboard would refuse everyone, but there is no reason to expose it).

5. **First passkey.** Run `python dashboard/admin.py passkey-code`, as the same user as the service. Open
   the address on your device and enter the code under **Settings > Sign-in and passkeys**.

## On each device

- **Windows:** run `CommandCenter.exe` and enter the address once. After that it opens the dashboard
  straight away. To change the address, start it with `--setup`. Build it with
  `powershell -ExecutionPolicy Bypass -File apps\dashboard\build.ps1`; the file is `dist\CommandCenter.exe`.
  It is not signed, so another PC may warn before it runs.
- **Phone or tablet:** install Tailscale, sign in, open the address, and use "Add to Home screen".
- **Its own passkey:** press **Get a code for another device** on a device that has one.

When it works everywhere, stop the old local dashboard and delete its `dashboard_config.json`. While that
file is there, any program on that PC can use the token in it, without a passkey.

## What needs the passkey

Approving plans and roles, runs on a repo, provider keys, repos, settings, publishing, letting cloud models
read a private repo's plan, and anything new that is not on the free list (`_FREE` in
`dashboard/signin.py`). Everyday actions such as chatting about a plan, turning compute on or off and
removing runs do not. One confirmation counts for 5 minutes, in that browser only.

## If something is wrong

| What you see | What to do |
|---|---|
| "No Tailscale account came with this request" | You opened it another way than the https address, or the device is tagged and has no account |
| "This Tailscale account may not use the dashboard" | Add the account to `allowed_users` and restart the service |
| "Changes are accepted only from the dashboard's own page" | `origin` differs from the address you open |
| "The passkey was not accepted" | `origin` changed. Passkeys belong to one address: reset them |
| Lost your devices | `python dashboard/admin.py reset-passkeys`, then `passkey-code` |

## Limits

- Tailscale's account header names the device, not the person using it. Everyday actions are therefore open
  to any program on a device that is signed in as you.
- A harmful program that controls your browser itself could use an open 5-minute window. **Lock now** closes it.
