# SkinBridge

Telegram-controlled Minecraft skins for a small Purpur server.

**Target:** Purpur 26.4.1 + SkinsRestorer 15.12.7.  
**Build:** GitHub Actions. You do not need a PC or a local Java toolchain.

## How it works

1. A player sends `/nick PlayerName` to the Telegram bot. The bot stores the Telegram ID ↔ Minecraft nickname mapping in SQLite.
2. The player sends a **PNG document** (not a compressed Telegram photo) to the bot.
3. The bot validates the image, asks MineSkin to sign the texture, and sends the signed texture to the SkinBridge HTTP API.
4. The Purpur plugin stores the signed property through the public SkinsRestorer API and applies it to the player. If the player is offline, the selection is applied on their next join.

There is deliberately no in-game verification. As requested for a private four-player server, the first Telegram user to claim a nickname owns that mapping. A different user cannot claim the same nickname while it is registered.

## Repository layout

- `plugin/` — Java/Paper plugin with a small authenticated HTTP API and SQLite storage.
- `bot/` — Python 3 + aiogram Telegram bot.
- `.github/workflows/build.yml` — builds the JAR, runs Python tests, and packages a ZIP.

## 1. Install server plugins

Install these JARs in the Purpur `plugins/` directory:

- SkinBridge (from this repository's GitHub Actions artifact or Release ZIP)
- SkinsRestorer 15.12.7

Restart the server once so both plugins create their configuration files.

## 2. Configure the server plugin

Edit `plugins/SkinBridge/config.yml`:

- Set `api-token` to a long random secret.
- Keep `bind-address: 127.0.0.1` if the Telegram bot runs on the same machine as Minecraft.
- If the bot runs elsewhere, expose the API only through a private network or HTTPS reverse proxy. Do not expose port 8765 directly to the public internet without a firewall/reverse proxy.

Generate a secret with Python:

`python -c "import secrets; print(secrets.token_urlsafe(48))"`

Use the same value as `SKINBRIDGE_API_TOKEN` in the bot environment.

## 3. Configure and run the Telegram bot

Python 3.11 or newer is recommended.

Install dependencies from `bot/requirements.txt`, then set these environment variables:

- `BOT_TOKEN` — token from BotFather.
- `SKINBRIDGE_API_URL` — for example `http://127.0.0.1:8765`.
- `SKINBRIDGE_API_TOKEN` — same secret as the plugin config.
- `MINESKIN_API_KEY` — optional MineSkin API key; without it, the public service limits apply.
- `DATABASE_PATH` — optional; defaults to `skinbridge.sqlite3`.

Start with `python -m bot.main` from the repository root, or `python main.py` from the `bot` directory.

Do not commit bot tokens or API secrets. Use environment variables or your hosting provider's secret manager.

## Telegram commands

- `/start` — open the bot.
- `/nick <nickname>` — register/change the Minecraft nickname.
- `/profile` — show the linked nickname.
- `/reset` — remove the custom skin and restore the server's normal skin.
- Send a PNG file as a document to apply it.

Supported skin images: PNG, 64×64 pixels, maximum 1 MiB. Telegram's regular photo upload may recompress the image; send it as a **File/Document**.

## API

The plugin binds to `127.0.0.1:8765` by default.

- `GET /health` — health check.
- `POST /v1/skins/apply` — JSON: `{"nickname":"Steve","value":"...","signature":"..."}`.
- `POST /v1/skins/reset` — JSON: `{"nickname":"Steve"}`.

Protected endpoints require `Authorization: Bearer <api-token>`. Requests are size-limited and nickname/texture fields are validated.

## Compatibility note

SkinsRestorer 15.12.7 release notes list Minecraft 26.4 support for Bukkit/Paper-compatible platforms. Its requirements page has also displayed an older Bukkit version range, so the exact Purpur 26.4.1 combination must be tested on the actual server. The workflow verifies compilation, not live server behavior.

References:
- https://github.com/SkinsRestorer/SkinsRestorer
- https://skinsrestorer.net/docs/development
- https://skinsrestorer.net/docs/reference/commands-permissions
- https://docs.mineskin.org/docs/mineskin-api/queue-skin-generation/
- https://docs.aiogram.dev/
