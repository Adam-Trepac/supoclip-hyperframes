# SupoClip Studio: setup and use

SupoClip Studio is SupoClip plus a motion-graphics layer, run together in Docker and driven by an AI
assistant over MCP:

```
 you ── chat ──> Claude Code / Claude Desktop / Cursor ── MCP ──> supoclip-mcp (localhost:9100)
                                                                  │
            ┌─────────────────────────────────────────────────────┴───────────────┐
            v                                                                      v
   SupoClip (web app :3107, API :8000, worker)                    studio (:9200, HyperFrames)
   downloads/uploads, transcribes, AI picks moments      reads SupoClip's video + transcript, plans clips,
                                                         crops 9:16, draws hook/captions/name tag/end card,
                                                         renders MP4 + .txt + .jpg
```

- **SupoClip** (AGPL-3.0, by FujiwaraChoki) finds the moments: it transcribes with word timings and asks an
  LLM for the best clips. Its web app works on its own too.
- **Studio** (`studio/`) turns chosen moments into finished shorts with [HyperFrames](https://github.com/heygen-com/hyperframes)
  (Apache-2.0, by HeyGen): a smooth face-following 9:16 crop, an animated hook headline, word-by-word captions,
  name tags, quote cards, light leaks on cuts, an end card, loudness normalisation, a title/description `.txt`
  and a thumbnail. Every visual and technical setting lives in a **style** file.
- **Presets** (`presets/*.md`) tell the AI how to run a job: what to ask you first and how to pick and style
  the clips. See [presets/README.md](../presets/README.md).

> **macOS:** the steps below are written for Mac too but have **not yet been tested on a Mac**. Please report
> what happens (an issue on GitHub is perfect).

## 1. What you need

| | |
|---|---|
| Computer | 16 GB RAM or more, 30 GB free disk, a recent 64-bit CPU. No graphics card needed (everything runs on the CPU). |
| Docker Desktop | [Windows](https://docs.docker.com/desktop/setup/install/windows-install/) (with WSL 2) or [Mac](https://docs.docker.com/desktop/setup/install/mac-install/) (Apple Silicon or Intel) |
| Git | Windows: [Git for Windows](https://git-scm.com/download/win). Mac: run `xcode-select --install` in Terminal. |
| AssemblyAI key | Speech to text with word timings. [assemblyai.com](https://www.assemblyai.com/) (new accounts get free credits) |
| One LLM key | Picks the clips: Google Gemini (free tier), OpenAI, Anthropic or OpenRouter |
| An MCP app | [Claude Code](https://claude.com/claude-code), Claude Desktop, Cursor, or any app that can connect to an MCP server |

In Docker Desktop, open **Settings → Resources** and give Docker at least 8 GB of memory (12 GB is better).
On a Mac with Apple Silicon also turn on **Settings → General → Use Rosetta for x86_64/amd64 emulation**:
SupoClip's images and the renderer run as Intel images there.

## 2. Install

### Windows (PowerShell)

Open **PowerShell** (Start menu → "PowerShell") and run, one line at a time:

```powershell
git clone https://github.com/Adam-Trepac/supoclip-hyperframes.git
```

```powershell
cd supoclip-hyperframes
```

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

```powershell
.\scripts\studio-setup.ps1 init
```

`init` creates `.env` with fresh random secrets, asks for your AssemblyAI key and which LLM to use (keys are
typed hidden and never printed), and creates the `inbox/` and `output/` folders.

Start Docker Desktop, wait until it shows **Engine running**, then:

```powershell
.\scripts\studio-setup.ps1 start
```

The first start builds everything and takes 15-30 minutes. Later starts take seconds.

### Mac (Terminal)

```bash
git clone https://github.com/Adam-Trepac/supoclip-hyperframes.git
cd supoclip-hyperframes
chmod +x scripts/studio-setup.sh
./scripts/studio-setup.sh init
./scripts/studio-setup.sh start
```

### Make your account and link the AI to it

1. Open <http://localhost:3107> and **sign up** (the account lives only on your computer; no email is sent).
2. Link the MCP server to that account and switch on workflows:

   Windows: `.\scripts\studio-setup.ps1 connect` · Mac: `./scripts/studio-setup.sh connect`

3. Check: <http://localhost:9100/health> should say ok, and `.\scripts\studio-setup.ps1 status` (Mac:
   `./scripts/studio-setup.sh status`) should list `frontend`, `backend`, `worker`, `mcp`, `studio`,
   `postgres` and `redis` as running.

## 3. Connect your AI app

The MCP server is `http://localhost:9100/mcp` (streamable HTTP, only reachable from your computer).

- **Claude Code:** open a terminal in the repo folder and run `claude`. It finds `.mcp.json` and asks once
  to approve the `supoclip` server: approve it. Type `/mcp` to see it connected. The presets are the
  commands `/motion-shorts` and `/general`.
- **Claude Desktop:** Settings → Developer → Edit Config, and add (needs [Node.js](https://nodejs.org)):

  ```json
  {
    "mcpServers": {
      "supoclip": { "command": "npx", "args": ["-y", "mcp-remote", "http://localhost:9100/mcp"] }
    }
  }
  ```

  Restart Claude Desktop. The presets appear under the **+** menu as prompts of `supoclip`.
- **Cursor:** Settings → MCP → Add new MCP server, or put this in `.cursor/mcp.json`:

  ```json
  { "mcpServers": { "supoclip": { "url": "http://localhost:9100/mcp" } } }
  ```

- **Other apps:** add an MCP server of type "HTTP" / "streamable HTTP" with the URL above. Apps that only run
  local commands can use the same `npx mcp-remote http://localhost:9100/mcp` bridge as Claude Desktop.

## 4. Use it

1. Put a video in the repo's `inbox/` folder (or have a YouTube link ready).
2. In your AI app say for example: *"Use the motion-shorts preset. The video is talk.mp4 in the inbox."*
3. Answer its questions (look, fonts, colours, hook, files, bitrate, resolution...). It shows you still
   frames before rendering anything.
4. Finished files appear in `output/studio/<job>/`: `<name>.mp4`, `<name>.txt` (title, description, hashtags)
   and `<name>.jpg` (thumbnail). Plain SupoClip clips downloaded through the AI land in `output/supoclip/`.

You can also use the SupoClip web app at <http://localhost:3107> directly for quick clips with its own
caption templates and editor.

### Tools the AI gets

| Tool | What it does |
|---|---|
| `supoclip_list_inbox`, `supoclip_upload_video` | Files in `inbox/`, upload one to SupoClip |
| `supoclip_create_clip_task`, `supoclip_wait_for_task`, `supoclip_get_task`, `supoclip_download_clip`, ... | SupoClip itself (see [mcp/README.md](../mcp/README.md)) |
| `studio_list_presets`, `studio_get_preset` | The presets, for apps without prompt support |
| `studio_list_styles`, `studio_get_style`, `studio_save_style`, `studio_list_fonts` | Looks |
| `studio_clip_context`, `studio_transcript` | The transcript around SupoClip's picks, or any part of the video |
| `studio_create_job`, `studio_update_job`, `studio_get_job`, `studio_list_jobs` | Plan the clips and their graphics |
| `studio_preview`, `studio_show_previews` | Still frames, shown to the AI so it can check its work |
| `studio_render`, `studio_job_status` | Final files |
| `studio_multicam_inspect`, `studio_multicam_prepare` | Multicam recordings (below) |
| `studio_import_transcript`, `studio_transcribe` | Your own transcript (no API), or AssemblyAI for edited videos (below) |

How long each step takes: see [How long it takes](../README.md#how-long-it-takes).

## 5. Styles

A style is a JSON file in `studio/styles/`. It lists only what differs from
[`_defaults.json`](../studio/styles/_defaults.json), which shows every setting. Built in:

| Style | Look |
|---|---|
| `bold-pop` | Anton headline, yellow accent, words pop in. Podcasts, creators. |
| `warm-editorial` | Bricolage Grotesque, warm paper/ink, one orange accent, teasing question hook, under 59 s. Talks, sermons, lectures. |
| `clean-minimal` | No hook, no effects, no end card; calm Inter captions. |
| `karaoke-neon` | Violet and cyan, karaoke captions. Gaming, reactions. |

Ask the AI to make one ("save this look as `my-brand`") or copy a file and edit it. Everything is measured on
a 1080x1920 canvas.

| Group | Settings |
|---|---|
| `fonts.display` / `fonts.text` | `file` (a .ttf/.otf in `studio/fonts/` or `backend/fonts/`), `weight`, `stretch` (e.g. `"75%"` for condensed variable fonts), `uppercase` |
| `colors` | `background`, `text`, `accent`, `onAccent` (text on the accent), `card`, `shadow`, `caption`, `emphasis` (hex) |
| `hook` | `enabled`, `top` (px), `duration` (s), `lineSize`, `accentSize`, `accentUppercase`, `sticker`, `scrim` |
| `captions` | `enabled`, `animation` (`pop`, `fade`, `karaoke`), `top`, `size`, `weight`, `emphasisSize`, `maxWords`, `maxChars`, `uppercase` |
| `effects` | `grain`, `vignette`, `lightLeak`, `zoomPunch` |
| `nameTag` | `top`, `start`, `duration`, `tone` (`paper` or `accent`) |
| `endCard` | `enabled`, `duration`, `title`, `subtitle`, `titleSize`, `pills` (max 2), `logo` (file in `studio/assets/`) |
| `crop` | `follow` (`face` or `center`), `speakerOnlyUntil` (s: no slide composite while the hook is up) |
| `output` | `width`/`height` (9:16; default Full HD 1080x1920, or 720x1280), `fps`, `bitDepth` (`"auto"`, `8`, `10`), `codec` (`"auto"`, `"h264"`, `"hevc"`, `"prores"`; see [10-bit colour](../README.md#10-bit-colour)), `crf`, `maxBitrate`, `bufferSize`, `audioBitrate`, `loudness` (LUFS), `truePeak`, `maxSeconds` (0 = no limit) |
| `deliverables` | `text` (.txt), `thumbnail` (.jpg), `thumbnailAt` (s) |
| `css` | Extra CSS for advanced tweaks |

Fonts: put `.ttf`/`.otf` files in `studio/fonts/` (only fonts you may redistribute if you share your fork;
Google Fonts are fine). Logos: put images in `studio/assets/`.

## 6. Special sources

**Your own transcript (no speech-to-text API).** Put the transcript next to the video in `inbox/`:
`.json` with word timings (Whisper, WhisperX, faster-whisper, an AssemblyAI export, or SupoClip's own cache)
gives exact captions; `.srt` / `.vtt` subtitles work too, with each cue's words spread over the cue by length
(captions stay on the right line, single words can be a fraction of a second off). The AI uploads the video,
runs `studio_import_transcript` with the `upload://...` path, and only then creates the SupoClip task:
SupoClip then picks clips from your transcript and never calls AssemblyAI. A plain `.txt` without times is
not enough; for free local transcription set `TRANSCRIPTION_PROVIDER=whisper` in `.env` instead (slower, runs
on your CPU).

**Already-edited videos (graphics and subtitles only).** Put the finished cut in `inbox/`. The studio uses it
directly, without SupoClip: `studio_create_job` with `video` and a clip with `whole: true` keeps the video
exactly as it is (optionally `trim: [start, end]`). Subtitles come from your own transcript
(`studio_import_transcript` with the inbox file name) or from AssemblyAI (`studio_transcribe`); with neither,
the clip gets graphics only. A vertical video stays as it is; a horizontal one gets the face-following 9:16
crop. Light leaks are only added where you ask (`cuts`), since an edited video has its own cuts.

**Multicam recordings** (a video switcher's ISO folder: a program cut, one file per camera, one WAV per
microphone). Copy the whole folder into `inbox/`. The AI runs `studio_multicam_inspect` (shows every camera
and mic), asks which camera is the front close-up, which is the slide feed and which microphone to use, then
`studio_multicam_prepare` builds `program + chosen mic` as one MP4 for SupoClip. When cropping, the studio
looks up which camera the program showed at each moment and cuts the 9:16 frame from that camera's own sharp
file. Slide composites in the program become the speaker on top and the clean slide feed below.

**Slide or screen composites in a single video** (a speaker box next to a slide box): give the job a
`layout` with the two boxes in source pixels, and a `detect` box where the composite's plain background
is, e.g. `{"speaker": [32,166,527,911], "slide": [556,166,1889,911], "detect": {"box": [200,30,1700,130], "max_luma": 45}}`.

**YouTube links** work when SupoClip kept the whole video. If the studio says it only has parts, download the
video yourself and put it in `inbox/`.

## 7. Everyday commands

| | Windows (PowerShell) | Mac (Terminal) |
|---|---|---|
| Start | `docker compose up -d` | same |
| Stop | `docker compose stop` | same |
| Status | `docker compose ps` | same |
| Logs | `docker compose logs -f worker` (or `studio`, `mcp`, `backend`) | same |
| Update | `git pull` then `docker compose up -d --build` | same |
| Backup the database | `docker exec supoclip-postgres pg_dump -U supoclip supoclip > backup.sql` | same |

**Never run `docker compose down -v`**: `-v` deletes the database, your account and every clip.

## 8. Troubleshooting

| Problem | Fix |
|---|---|
| `docker` not found / "cannot connect to the Docker daemon" | Start Docker Desktop and wait for "Engine running". |
| The AI app says the `supoclip` server failed to connect | Docker wasn't running when the app started. Start it, then reconnect (Claude Code: `/mcp`). |
| MCP tools answer "No credentials configured" | Run the `connect` step after signing up. |
| A port is already in use | Set `FRONTEND_PORT`, `SUPOCLIP_MCP_PORT` or `STUDIO_PORT` in `.env`, then `docker compose up -d`. |
| The web app shows 500 errors after heavy file copying (`ENOMEM` in `docker compose logs frontend`) | `docker compose restart frontend` |
| A task sits at "processing" after the worker restarted | `docker exec supoclip-redis redis-cli keys "arq:in-progress:*"`, then `docker exec supoclip-redis redis-cli del <that key>` |
| Studio preview/render failed | `studio_job_status` shows the error; `docker compose logs studio` has details. |
| Everything is slow on a Mac | Expected under emulation (Rosetta). Give Docker more CPUs and memory. |
| Uploads refused after many files | `MEDIA_UPLOAD_DAILY_LIMIT` in `.env` (a rolling 24 h cap), then `docker compose up -d`. |
| Long videos are refused | `MAX_VIDEO_DURATION` (seconds) and `MAX_VIDEO_UPLOAD_BYTES` in `.env`. Long videos use more AssemblyAI credit. |

## 9. Licences

- SupoClip: AGPL-3.0 ([LICENSE](../LICENSE)). If you share a changed version, share its source under the same licence.
- HyperFrames: Apache-2.0, installed from npm when the studio image is built.
- GSAP: free under GreenSock's [standard no-charge licence](https://gsap.com/standard-license), installed from npm at build.
- Fonts in `studio/fonts/` and `backend/fonts/`: SIL Open Font License (Google Fonts).
