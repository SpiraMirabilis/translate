# Quickstart: T9 in Docker

You need Docker with the Compose plugin (`docker compose version` should work).
Nothing else is required on the host: Python, Node, and the frontend build all
happen inside the image.

## 1. Start it

**From the published image** (no clone needed):

```bash
mkdir -p t9/data && cd t9
curl -fsSLO https://raw.githubusercontent.com/SpiraMirabilis/translate/main/compose.yaml
docker compose pull
docker compose up -d
```

**Or build it from a clone:**

```bash
git clone https://github.com/SpiraMirabilis/translate
cd translate
mkdir -p data
docker compose up -d --build
```

Creating `data/` yourself first means its files belong to you (see
[Your data](#your-data)). The image runs on x86-64 and ARM64. When `docker compose ps` shows `(healthy)`,
open **http://localhost:8000**.

## 2. Set a password and API keys

The first start creates `./data/`, which holds all of T9's state. Edit
`data/.env`:

```env
T9_PASSWORD=choose-a-strong-password
ANTHROPIC_KEY=sk-ant-...
```

Then restart:

```bash
docker compose restart
```

You can also enter API keys on the **Settings** page, which saves them to the
same `data/.env` file.

## 3. Everyday commands

```bash
docker compose logs -f                        # follow logs
docker compose down                           # stop (data/ is kept)
docker compose pull && docker compose up -d   # upgrade (published image)
git pull && docker compose up -d --build      # upgrade (from a clone)
docker compose run --rm t9 python translator.py --list-books   # run a CLI tool
```

To stay on a specific release instead of `latest`, put `T9_VERSION=1.2.0` in a
`.env` file next to `compose.yaml` (not `data/.env`).

## Your data

Everything persists in `./data` on the host:

- `database.db`: the SQLite database
- `settings.json`: settings saved from the Settings page
- `.env`: your secrets
- `covers/`, `illustrations/`, `epub_cache/`, `logs/` and the downloaded
  dictionary
- `scraper/`: the scraper's job database, browser profiles and `.env`, if you
  run it (see [Automated source scraping](#automated-source-scraping))

To back up, stop the container and copy the `data/` directory.

The container runs as whoever owns `data/` (or a mounted `~/.codex`, below), so
the files stay yours and you can edit them without `sudo`. If Docker created
`data/` itself, it's owned by root and the container falls back to uid 1000.
To choose explicitly, set `PUID` and `PGID` in the `.env` file next to
`compose.yaml` (for example `PUID=1001`).

## Install optional coding agents

The image ships without Codex, Antigravity or Claude Code. On the first
admin visit in each browser, choose **Install** for the tools you use, or
close the dialog to use API-key providers. Reopen it under **Settings →
API providers → Manage coding agents**. A translation that needs a missing
tool opens the installer again before starting or entering the queue.
Sign in after installation and retry the request.

The admin downloads the Linux x64 or ARM64 release, verifies its checksum
and stores the executable in `data/harnesses/`. Downloads require outbound
HTTPS and space for both the archive and extracted executable. The data
volume must allow execution. Installed tools and logins survive container
recreation. Upgrading the image leaves existing downloads in place. To
reinstall a tool, stop T9, remove only its executable (`codex`, `agy` or
`claude`) from `data/harnesses/`, then restart and install it again.

## Using Claude Code

After installing Claude Code, run `docker compose exec -it t9 claude auth login`.
The `claudecode` provider (alias `cc`) uses credentials stored in `data/claude/`.

## Using the Codex provider

The `codex` provider (`cx:gpt-6-luna` and
so on) translates on a ChatGPT subscription. It needs a Codex login. Pick one:

- **Reuse the host's login.** If you already use Codex on this machine, add
  this line to the `.env` file next to `compose.yaml` (not `data/.env`) and run
  `docker compose up -d`:

  ```env
  CODEX_HOME_HOST=~/.codex
  ```

  The container then shares your `~/.codex`, the same way a second Codex
  terminal would. Token refreshes stay in sync, and the container runs as your
  user. Don't copy `auth.json` instead: two copies refresh separately and can
  log each other out.

- **Sign in with Codex** in the coding agents dialog. Keep the dialog open,
  follow the OpenAI link and enter the one-time code. Only do this for a
  login you started on a server you trust. The login is stored in `data/codex`.
  You can also start device login from the terminal.

  ```bash
  docker compose exec t9 codex login --device-auth
  ```

Check it with `docker compose exec t9 codex login status`, or with the
**Test** button on the Codex card on the Settings page.

## Using the Antigravity provider

Google's Antigravity CLI (`agy`) provider
(`ag:gemini-4-neon-medium`, `ag:gemini-4-hydrogen-medium` and so on) translates
on an Antigravity sign-in instead of a Gemini API key. agy keeps its sign-in
under its home directory, which in the container is `data/agy`, so it survives
rebuilds.

Sign in once inside the container and follow the prompts:

```bash
docker compose exec -it t9 agy
```

Then check it with `docker compose exec t9 agy models`, which lists the models
your account can use, or with the **Test** button on the agy card on the
Settings page.

## Translation research tools

The standard deployment automatically starts the existing read-only MCP server
alongside T9:

```bash
docker compose up -d --build
docker compose ps
```

Once `t9-research` is healthy, set a book's **Modules → Research tools** to **On**.
Research remains disabled by default; **Auto** follows the existing global setting.
The `t9-research` service runs `python -m mcp_server --read-only` from the same image and data
as T9. It shares T9's network namespace and binds only to loopback, so the existing
`http://127.0.0.1:8766/mcp` endpoint works for both CLI providers without publishing
an unauthenticated MCP port. The separate public reader cannot reach that listener.
Keep the default MCP URL, or restore it in Settings if it points at a host service.

For a published release containing this feature, omit `--build`. Normal Compose
upgrades also update the MCP service. Starting it does not enable research:
translation calls attach tools only when the existing global/per-book settings
allow them. If the service is down, translations proceed without research. A reachable
service with an incompatible scope/health contract raises a translation error with
restart instructions; it never silently switches research off during an upgrade.
Usage logs persist at `data/logs/mcp_usage.log` even though the research container
root is read-only. Scope restrictions
and the legacy setting/module IDs are the same as outside Docker; see
[research tools](README.md#supported-providers).

## Automated source scraping

T9 can keep books' raw chapters current from their source sites, using the
[chapter scraper](https://github.com/SpiraMirabilis/t9-scraper): a real Chrome
browser, run where Cloudflare will tolerate it. Run it on a machine with a
residential IP, such as a home server or desktop. Data-center IPs get
challenged on nearly every page. To run the scraper and T9's scrape worker
alongside T9:

```bash
docker compose --profile scraper up -d
```

Then:

1. The scraper's first start writes `data/scraper/.env` with a random
   `API_TOKEN`. Paste it into **Settings → Scraping → Scraper token** (it is
   saved to `data/.env` as `SCRAPER_TOKEN`):

   ```bash
   grep ^API_TOKEN= data/scraper/.env
   ```

2. Leave **Scraper URL** at its default, `http://scraper:8787`.
3. Optional: to see blocked jobs in T9's activity feed, add
   `SCRAPER_NOTIFY_SECRET=<openssl rand -hex 32>` to `data/.env`, set
   **Blocked-job callback URL** to `http://t9:8000/api/scraper-notify`, and
   restart.

When a site throws a challenge the scraper can't clear, the job turns
`blocked`. Solve it in the scraper's browser at
**http://localhost:6080/vnc.html**. The password is `VNC_PASSWORD` in
`data/scraper/.env`. Books are linked to their source under **Books → Actions
→ Source Scraping**. The scraper's own settings (push notifications, engine,
pacing) go in `data/scraper/.env`; see the scraper's README.

Add `--profile scraper` to the other commands too (`pull`, `down`, `logs`),
or put `COMPOSE_PROFILES=scraper` in the `.env` file next to `compose.yaml`
and leave it off. To stay on a specific scraper release, put
`SCRAPER_VERSION=0.3.0` in that `.env` file too.

**Scraper on another machine:** run it there from its own repo (its
`QUICKSTART-Docker.md`). Here, start only the worker with
`--profile scrape-worker`, and set **Scraper URL** to that machine's address
(a LAN or Tailscale IP, never a public one).

## Exposing it beyond this machine

By default, the port is bound to `127.0.0.1` only. Before opening it up:

1. Set `T9_PASSWORD` (step 2).
2. Put a TLS reverse proxy on the host in front of `127.0.0.1:8000`. There's an
   example in `deploy/nginx-reverse-proxy.conf`.
3. Add `T9_SECURE_COOKIE=true` to `data/.env`.

The container trusts forwarded client IPs from the host. This is what makes
rate limits and comment IP bans see real visitors. If the `172.30.57.0/24`
subnet in `compose.yaml` collides with one of your networks, change the subnet
and the two gateway addresses there.

## Optional: separate public reader

To run the public Library/Reader as its own process (as on the production host),
on port 8001 and sharing the same `data/`:

```bash
docker compose --profile public up -d
```

## Not available in the container

- **AZW3 (Kindle) export**: it needs Calibre's `ebook-convert`. EPUB export
  works.

For installing without Docker, see [INSTALL.md](INSTALL.md).
