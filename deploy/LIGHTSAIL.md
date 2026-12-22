# Running p-forex on AWS Lightsail

> **Historical.** The server described here was shut down in December 2026.
> The steps worked when they were written and are kept as a guide.

Moves the bot from the laptop to a small always-on machine. Written for the
5 USD Linux plan (512 MB, 2 vCPUs, 20 GB), **dual stack**, Ubuntu 24.04 LTS.

> Run for real on 11 November 2026 (demo account): the setup script, build,
> tests and switch-over all worked on the 5 USD plan. The build used about
> 120 MB of swap.

Rules that do not change on the VM: secrets live only in `.env`; live trading
still needs `MODE=live`, `CONFIRM_LIVE=yes` and an allowlisted account, all
set by hand.

**Only one bot may run on an account at a time.** Step 5 stops the laptop bot
before step 7 starts the VM bot. Do not skip or reorder them.

## 1. Create the instance

In the Lightsail console:

- Region: Singapore (`ap-southeast-1`).
- Platform: Linux/Unix. Blueprint: OS only, **Ubuntu 24.04 LTS**.
- Network type: **Dual-stack**. The broker has no IPv6 address, so an
  IPv6-only plan cannot connect.
- Plan: 5 USD a month (512 MB, 2 vCPUs, 20 GB SSD).
- Launch script: leave empty. Never put secrets there.
- Download the default SSH key if you want to connect from the laptop. Keep
  it outside the repository and outside any synced folder.
- Networking tab: attach a static IP, so the address survives a stop and
  start.

## 2. Close the ports

Instance > Networking > IPv4 firewall (and the IPv6 firewall):

- Delete the **HTTP (80)** rule. The bot accepts no incoming connections.
- Keep **SSH (22)**. If your home address is stable, restrict it to that
  address; "Allow Lightsail browser SSH" can stay ticked.

## 3. Run the setup script

Connect with the browser SSH button (or `ssh -i key.pem ubuntu@ADDRESS`), then
paste the script in:

```bash
nano lightsail-setup.sh     # paste the contents of deploy/lightsail-setup.sh, save
bash lightsail-setup.sh
```

It adds swap, installs Docker, caps log size and prints a public key. Add that
key on GitHub: repository > Settings > Deploy keys > Add deploy key, with
"Allow write access" **off**. Then log out and back in.

## 4. Get the code and create `.env`

```bash
git clone https://github.com/Frederic-200/forex-bot-research.git p-forex
cd p-forex
cp .env.example .env
chmod 600 .env
nano .env
```

Fill `.env` with the same values as the laptop's `.env`. Keep `MODE=sandbox`.
Copy them yourself; do not send them through chat or email.

Build now, while nothing is running, so step 7 is quick:

```bash
docker compose build
docker compose run --rm bot pytest -q
```

## 5. Stop the laptop bot

On the laptop, first check that nothing is open:

```powershell
docker compose run --rm bot python -m bot.tools.order status
```

If a position is open, wait for it to close or close it
(`... bot.tools.order close --position-id POSITION_ID`). Then stop and remove the containers
so Docker Desktop cannot restart them:

```powershell
docker compose down
```

## 6. Copy the state

The order journal, the halts and the recorded spreads live in `data/`. From
the VM, create the folder first. It belongs to `ubuntu` (uid 1000), which
is also the user the container runs as:

```bash
mkdir -p ~/p-forex/data
```

Then, from the laptop's project folder (PowerShell):

```powershell
scp -i PATH\TO\key.pem data\state.sqlite data\spread_EURUSD.csv ubuntu@ADDRESS:p-forex/data/
```

Skipping this step is safe but loses the history: the bot starts a fresh
journal and a fresh equity peak, and finds any open position at the broker.

## 7. Start on the VM

```bash
cd ~/p-forex
docker compose up -d
docker compose logs --tail 20 bot
```

Expect `=== p-forex started in SANDBOX mode ===` and a heartbeat line a few
seconds later. If Telegram is set up, a "Bot started" message arrives,
unless one was already sent in the last 30 minutes (the copied state file
remembers it). Send `/status` to check instead.

## Looking at it afterwards

- Telegram: alerts, the daily summary and `/status`.
- Logs: `docker compose logs --tail 50 bot`.
- Status page: it listens only on the VM itself. From the laptop, open a
  tunnel and browse to <http://localhost:8080>:

  ```powershell
  ssh -i PATH\TO\key.pem -L 8080:localhost:8080 ubuntu@ADDRESS
  ```

## Updating the code

```bash
cd ~/p-forex
git pull
docker compose up -d --build
```

## Renewing the broker token

About every 30 days, on the VM:

```bash
docker compose run --rm bot python -m bot.tools.ctrader_auth refresh
nano .env                   # replace the two token lines with the new ones
docker compose up -d
```

The refresh needs no browser, so it works on the VM. Clear the screen
afterwards (`clear`); the tokens were printed on it. The bot sends a reminder
during the last 7 days. Only a full `login` (if the refresh token is ever
lost) has to be done on the laptop, because its redirect goes to `localhost`.

## Good to do in the Lightsail console

- **Snapshots** tab: turn on automatic snapshots (a small extra charge) so
  the journal survives a lost disk.
- **Billing**: set an AWS budget alert at a figure you choose.

## What this does not cover

- A VM that dies cannot send its own alert. Set `WATCHDOG_URL` in `.env`
  (see the README) so an outside service notices; without it, silence past
  the daily summary means go and look.
- Ubuntu installs security updates by itself but does not reboot for them;
  reboot now and then (`sudo reboot`). Docker starts the bot again.
