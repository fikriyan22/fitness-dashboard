# Deploying to a VPS with HTTPS

This guide runs the dashboard on a small Linux VPS (Ubuntu 22.04/24.04 or Debian 12) behind Caddy, which provides HTTPS with automatically renewed certificates. It suits personal use or a small group of trusted people. Read [Limits](#limits) before inviting anyone.

The ready-made files are in `deploy/`:

| File | Purpose |
| --- | --- |
| `deploy/Caddyfile` | HTTPS reverse proxy, security headers, 10 MB request limit |
| `deploy/fitness-dashboard.service` | systemd service with a sandbox; writes only to the data directory |
| `deploy/fitness-backup.sh` | Consistent backup of the database and state files; keeps the newest 14 |
| `deploy/fitness-backup.service`, `deploy/fitness-backup.timer` | Runs the backup daily at about 03:30 |

Commands below run on the VPS as a user with `sudo`. Replace `fitness.example` with your domain everywhere.

## 1. What you need

- A VPS with 1 vCPU and 1 GB RAM, Python 3.10 or newer (included in the releases above), and a public IPv4 address.
- A domain or subdomain. Create a DNS `A` record (and `AAAA` for IPv6) pointing to the VPS IP. A free dynamic-DNS subdomain also works. Check with `dig +short fitness.example` before continuing: Caddy can only get a certificate once DNS resolves to this server.
- SSH access with a key.

## 2. Prepare the server

```sh
sudo apt update && sudo apt -y upgrade
sudo apt -y install python3 git caddy unattended-upgrades
sudo dpkg-reconfigure -plow unattended-upgrades   # automatic security updates

# Firewall: SSH and web only. Port 8090 stays closed; the app listens on loopback.
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw enable
```

Create a dedicated user and directories:

```sh
sudo useradd --system --home-dir /var/lib/fitness-dashboard --shell /usr/sbin/nologin fitness
sudo install -d -o fitness -g fitness -m 700 /var/lib/fitness-dashboard /var/backups/fitness-dashboard
sudo git clone <your repository URL> /usr/local/lib/fitness-dashboard
```

The code directory stays owned by root, so the service cannot modify its own code.

## 3. Configure the app

Create `/etc/fitness-dashboard.env` (root-only, read by systemd; the server itself never reads files for configuration):

```sh
sudo install -m 600 /dev/null /etc/fitness-dashboard.env
sudo nano /etc/fitness-dashboard.env
```

```ini
FITNESS_HOST=127.0.0.1
FITNESS_PORT=8090
FITNESS_DATA_DIR=/var/lib/fitness-dashboard
# Required behind HTTPS: session cookies are sent only over HTTPS.
FITNESS_SECURE_COOKIES=1
# Must be explicit. Behind a proxy the app binds to loopback, where the
# default would let anyone on the internet create an account.
FITNESS_OPEN_REGISTRATION=0
# Optional: enables coach sign-up at /master. Generate a long random value,
# for example with: python3 -c "import secrets; print(secrets.token_urlsafe(32))"
FITNESS_COACH_REGISTRATION_KEY=
```

Leave the AI variables out unless you have a provider; see `.env.example` for them.

## 4. Start the service

```sh
sudo cp /usr/local/lib/fitness-dashboard/deploy/fitness-dashboard.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now fitness-dashboard
sudo systemctl status fitness-dashboard      # should be "active (running)"
journalctl -u fitness-dashboard -n 20        # startup lines, incl. "Secure session cookies (HTTPS only): on"
curl -sI 127.0.0.1:8090/ | head -1           # HTTP/1.0 200 OK
```

## 5. Turn on HTTPS with Caddy

```sh
sudo cp /usr/local/lib/fitness-dashboard/deploy/Caddyfile /etc/caddy/Caddyfile
sudo sed -i 's/fitness.example/your-real-domain/' /etc/caddy/Caddyfile
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl reload caddy
journalctl -u caddy -n 30                     # look for "certificate obtained successfully"
```

Open your domain over HTTPS in a browser. The padlock confirms the certificate.

## 6. Create accounts

Registration is closed by default on the VPS. Pick one way:

- **Just you (and a few friends you sign up yourself):** set `FITNESS_OPEN_REGISTRATION=1`, run `sudo systemctl restart fitness-dashboard`, create the accounts, then set it back to `0` and restart again.
- **Coach and invites:** set `FITNESS_COACH_REGISTRATION_KEY`, restart, open `/master`, register as a coach with that key, then generate an invite code for each client. Clients enter the code under **Create Account**.

Do not leave open registration on while the site is public.

## 7. Install on Android

With HTTPS no Chrome flags are needed: open the site in Chrome, sign in, and tap **Pasang** on the banner (or menu ⋮ → **Install app**).

## 8. Backups

```sh
sudo cp /usr/local/lib/fitness-dashboard/deploy/fitness-backup.service \
        /usr/local/lib/fitness-dashboard/deploy/fitness-backup.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now fitness-backup.timer
sudo systemctl start fitness-backup.service   # run once now
ls -l /var/backups/fitness-dashboard
```

Each archive holds `fitness.db` (an online SQLite copy) and `files.tar` (per-user state files and archives). Backups on the same VPS do not survive losing the VPS: copy them elsewhere regularly, for example from your own computer with `scp` or `rsync` over SSH. They contain account and health data, so store them privately.

Restore:

```sh
sudo systemctl stop fitness-dashboard
cd "$(mktemp -d)" && sudo tar -xzf /var/backups/fitness-dashboard/fitness-<STAMP>.tar.gz
sudo find /var/lib/fitness-dashboard -mindepth 1 -delete
sudo tar -C /var/lib/fitness-dashboard -xf files.tar
sudo install -o fitness -g fitness -m 600 fitness.db /var/lib/fitness-dashboard/fitness.db
sudo chown -R fitness:fitness /var/lib/fitness-dashboard
sudo systemctl start fitness-dashboard
```

## 9. Updating

```sh
cd /usr/local/lib/fitness-dashboard
sudo git pull
sudo systemctl restart fitness-dashboard
```

Take a backup first (`sudo systemctl start fitness-backup.service`). Installed phone apps pick up the new version on their next online launch.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Browser shows a certificate error | DNS must point to this VPS and ports 80/443 must be open; read `journalctl -u caddy`. |
| `502 Bad Gateway` | The app is not running: `systemctl status fitness-dashboard` and `journalctl -u fitness-dashboard`. |
| Login works but you are logged out at once | The site was opened over plain HTTP while `FITNESS_SECURE_COOKIES=1`; use the HTTPS address. |
| Service fails to start with a `ValueError` | A setting in `/etc/fitness-dashboard.env` has an invalid value; the message names it. |
| No **Pasang** banner on Android | It appears only on HTTPS, in Chrome, and not after **Nanti** was tapped (clear site data to reset). |

## Limits

This setup adds HTTPS, secure cookies, a request-size limit, security headers, a sandboxed service, and daily backups. The application server is still a development-grade Python server, and these remain open:

- No login throttling: someone can keep guessing passwords. The 12-character minimum and PBKDF2 hashing slow this down; share accounts only with people you trust and use long passwords.
- One process with simple state synchronization; intended for a handful of users, not public sign-up.
- No CSRF tokens; the session cookie is `SameSite=Lax` and HTTPS-only.
- Privacy duties (data export, deletion, consent) for other people's health data are yours as the operator.

For anything beyond a small trusted group, arrange an independent security review first (see the deployment limitations in `README.md`).
