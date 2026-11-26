# UCL Study Tracker

Self-hosted study log for UCL. Check in at a desk, pause when you step away, and review the month on a map. The app runs on your own computer. Study history stays in a local database unless you point it at PostgreSQL.

Version 1.0.

## 中文快速上手

1. 安装 [Python 3.11+](https://www.python.org/downloads/)。Windows 安装时勾选 **Add python.exe to PATH**。
2. Windows：双击 `start_windows.bat`。Mac：在终端执行 `chmod +x start_mac.command`，再双击该文件。
3. 浏览器打开 [http://127.0.0.1:8000](http://127.0.0.1:8000)。第一次启动会创建虚拟环境并安装依赖，之后会跳过安装。
4. 需要访问密码时，把 `.env.example` 复制为 `.env`，填写 `ACCESS_PIN`，然后重新启动。
5. 把项目放在本地磁盘上运行。不要放在 OneDrive、iCloud、Dropbox，或会被同步的“桌面 / 文稿”目录里。这些同步会在数据库打开时改写 `study.db`，记录可能损坏。
6. 顶部的 **导出 CSV** 和 **导出 JSON** 可以带走全部自习记录。换电脑时复制 `study.db` 即可。

## What it does

- Ten UCL libraries are preset with building coordinates: Main Library, Science Library, Cruciform Hub, Student Centre, IOE Library, Bartlett Library, Senate House Hub, Language & Speech Science Library, Institute of Archaeology Library, and SSEES Library. Main Library and Science Library share the postcode WC1E 6BT, and the map keeps their buildings apart.
- A new building accepts a UK postcode. Coordinates come from [postcodes.io](https://postcodes.io/). A new room inside a library you already use inherits that building’s coordinates.
- Pause time is removed from the net study total. The live timer marks a pause once it passes 30 minutes, so a long break is visible before checkout.
- Sessions left open from an earlier day, and any extra session still running, show a checkout reminder. You can fill in the London end time and close them in one step.
- The month view lights up a study room the first time a completed session starts there.
- The Leaflet map draws one bubble per library. Bubble area scales with hours studied. Selecting a bubble lists the rooms and desks inside it.
- The page is a PWA. From the phone browser, use **Add to Home Screen** or **Install app** to keep an icon on the home screen. The icon still talks to this server, so the computer (or the tunnel below) has to stay reachable.

Times you type in are read as Europe/London. The database stores UTC.

## Start the app

You need Python 3.11 or newer. The launchers create `.venv` on first run and install `requirements.txt` only when FastAPI is not already installed.

### Windows

Double-click `start_windows.bat`.

The window stays open while the server runs. Close it, or press Ctrl+C, to stop.

### macOS

```bash
chmod +x start_mac.command
```

Then double-click `start_mac.command`. The script moves into its own folder first, so it still works when Terminal starts in your home directory.

If macOS blocks the file, open **System Settings → Privacy & Security** and allow it, or run it once from Terminal with `./start_mac.command`.

### By hand

```bash
python -m venv .venv
```

Windows:

```bat
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000
```

macOS and Linux:

```bash
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000).

### Optional PIN

```bash
copy .env.example .env
```

On macOS or Linux, use `cp .env.example .env`. Set `ACCESS_PIN` to a value only you know, then restart. Every `/api` request, including the export downloads, must send the header `X-Access-Pin`. The page stores the PIN in this browser after you enter it. Leave `ACCESS_PIN` empty to skip the check on your own machine.

## Phone and computer together

The launch scripts listen on `127.0.0.1` only. That address is the computer itself. A phone needs one of the paths below. Set `ACCESS_PIN` before any path that leaves your laptop.

### Home Wi-Fi

Phones and the computer have to be on the same network.

1. Start the server on all interfaces:

   ```bat
   .venv\Scripts\python.exe -m uvicorn main:app --host 0.0.0.0 --port 8000
   ```

   macOS: `.venv/bin/python -m uvicorn main:app --host 0.0.0.0 --port 8000`

2. Find the computer’s LAN address. Windows: `ipconfig` and read the IPv4 address. macOS: **System Settings → Network**, or `ipconfig getifaddr en0`.
3. On the phone, open `http://192.168.x.x:8000` (use the address you just found).
4. Allow Python through the firewall when the operating system asks. Windows Firewall and the macOS firewall both need inbound TCP 8000 for this.

### UCL eduroam

eduroam isolates clients. A phone on campus usually cannot open the laptop’s LAN address, even when both show a UCL network. Use a tunnel or a mesh VPN, and keep the server on `127.0.0.1`.

**Cloudflare Tunnel.** Install [cloudflared](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/), set `ACCESS_PIN`, start the app, then in another terminal:

```bash
cloudflared tunnel --url http://127.0.0.1:8000
```

Open the printed `https://….trycloudflare.com` address on the phone. That address is on the public internet for as long as the command runs. The PIN is what stops other people from opening your log. A quick tunnel URL changes every time you start it.

**Tailscale.** Install [Tailscale](https://tailscale.com/) on the computer and the phone, and sign both in to the same account. Tailscale works on eduroam because the phone reaches the laptop through Tailscale’s network, not through the campus LAN.

With the app already on `127.0.0.1:8000`:

```bash
tailscale serve --bg 8000
```

On the phone, open the HTTPS address Tailscale prints (or the machine name in the Tailscale app). To use the tailnet IP directly instead, start uvicorn with `--host 0.0.0.0` and open `http://100.x.x.x:8000` from the phone. `tailscale ip -4` prints that address.

An HTTPS address (Cloudflare Tunnel, or Tailscale Serve) is the reliable way to get a standalone home-screen icon. Over plain HTTP, the phone can still use the site in the browser.

## Data

### Local file

With `DATABASE_URL` left empty, everything is stored in `study.db` next to the code. The file is created on first launch, together with the ten preset libraries. `study.db` is listed in `.gitignore`.

To move the log to another computer, copy `study.db` into the project folder there. Copy `.env` as well if you use a PIN. Stop the server before copying the file.

### PostgreSQL

Copy `.env.example` to `.env` and set `DATABASE_URL`. A `postgres://` URL is rewritten to `postgresql://` for SQLAlchemy, and the app uses the `psycopg2` driver. Tables are created on startup, and the preset libraries are inserted if they are missing.

The SQLite file and PostgreSQL are separate databases. Changing `DATABASE_URL` does not copy existing rows. Export JSON (or copy `study.db` somewhere safe) before you switch. Clearing `DATABASE_URL` points the app back at `study.db`.

### Export

The header has **导出 CSV** and **导出 JSON**. Both calls go through the same request helper as the rest of the page, so a saved PIN is sent with the download.

- `GET /api/export/csv` — every study session as a spreadsheet. The file is UTF-8 with a BOM, so Windows Excel opens the Chinese headers correctly. Columns: id, London date, library, room, desk, London start, London end, net minutes, net hours, total pause minutes, status, manual entry, note.
- `GET /api/export/json` — a full backup with `locations`, `study_sessions`, and `pause_logs`.

JSON and CSV are copies you keep. Restoring onto a new machine is done by copying `study.db`.

### Keep the database off synced folders

Run the project from a normal local folder, for example `C:\dev\ucl-study-tracker` or `~/ucl-study-tracker`. OneDrive, iCloud Drive, Dropbox, and “Desktop and Documents” syncing can replace `study.db` while it is open and corrupt it. `.env` holds the PIN and the database URL; it is gitignored and should stay on that same local folder.

## License

[MIT](LICENSE).
