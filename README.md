# SupoClip Studio

Turn long videos into finished vertical shorts: an AI finds the best moments, and a motion-graphics engine
adds an animated hook headline, word-by-word subtitles, name tags, quote cards and an end card. Everything
runs on your own computer in Docker, and you drive it by chatting with an AI assistant (Claude Code, Claude
Desktop, Cursor or any other MCP app).

It combines two open-source projects:

- **[SupoClip](https://github.com/FujiwaraChoki/supoclip)** by FujiwaraChoki (AGPL-3.0): downloads or takes
  your upload, transcribes it with word timings, and lets an LLM pick and score the best clips. Its web app
  and editor are included unchanged apart from the small additions listed below.
- **[HyperFrames](https://github.com/heygen-com/hyperframes)** by HeyGen (Apache-2.0): renders HTML/GSAP
  motion graphics over video, frame-exact.

The glue (`studio/`, the MCP tools, the presets and the setup scripts) is new in this fork.

## What you can do

- **Shorts from a long video:** a YouTube/Twitch/Kick link or a file, SupoClip proposes the moments, the AI
  refines the start and end points, and the studio renders them with your look.
- **Your own look:** fonts, colours, hook on or off, caption animation (pop, fade, karaoke), name tag, end
  card, logo, grain, light leaks, zoom punches. Saved as reusable **styles**.
- **Your technical settings:** resolution (Full HD 1080x1920 by default), frame rate, quality (CRF), bitrate cap, loudness (LUFS), maximum
  length, plus a `.txt` with title, description and hashtags and a `.jpg` thumbnail per clip.
- **10-bit colour:** 10-bit footage (4:2:2 or 4:2:0, Rec.709) stays 10-bit from start to finish. It never
  drops to 8 bits on the way. Output is H.265 Main 10 by default, or ProRes 422 HQ for further
  editing. Details in [10-bit colour](#10-bit-colour).
- **Your own transcript:** import an `.srt`, `.vtt` or word-timed `.json` (Whisper, WhisperX, AssemblyAI
  export). No speech-to-text API is called, and SupoClip uses it to pick clips too.
- **Already-edited videos:** bring a finished cut and only add graphics and subtitles. Nothing is cut or
  re-ordered.
- **Multicam recordings:** a switcher's ISO folder (program + every camera + every microphone). The crop is
  taken from the sharp camera file the program showed at each moment, with the microphone you choose.
- **Presets:** the AI follows a Markdown preset that interviews you before it does anything. Pick
  `motion-shorts` (full control), `general` (quick, sensible defaults) or write your own.

## How long it takes

Measured on a Windows 11 desktop (AMD Ryzen 7 9800X3D, 8 cores, CPU only, Docker Desktop):

| Step | Time |
|---|---|
| First install (`start` builds every image) | about 15-40 min, mostly downloads (estimate: depends on your internet) |
| Later starts | about a minute |
| SupoClip on a 3-minute video, own transcript imported | 52 s (2 clips proposed) |
| SupoClip transcription with AssemblyAI | depends on the cloud service; longer videos take longer |
| Camera labelling for a multicam recording (once per recording) | 3.5 min for 24 minutes of video |
| 9:16 crop of one clip (face following) | about 1.5x the clip's length for one video file, about 2x for multicam |
| Preview stills (4 per clip) | 10-15 s per clip (after its crop) |
| **Final render of one clip** (HyperFrames + loudness + thumbnail) | **about 1.7x the clip's length**: 58 s for a 35 s clip at 1080p30 |
| **10-bit job** (crop + graphics + H.265 Main 10) | **about 2.5x as long as 8-bit**: 152 s vs 62 s for the same 20 s clip, crop included; ProRes 132 s |

Rule of thumb for a job of five 40-second clips from one video file: roughly 12 minutes for crops, previews
and renders, on top of the SupoClip task. Clips render one after another.

Slower or older computers take proportionally longer. **On a Mac with Apple Silicon** the images run under
Intel emulation, so expect it to be noticeably slower (not yet measured). 60 fps output should take about twice
as long to render, and 720p output saves only a little, because graphics are always drawn at 1080x1920 first
(both expected, not measured).

## 10-bit colour

Yes: a 10-bit source is processed in 10 bits all the way, with no 8-bit step.

- **Crop:** the picture is read at 16 bits per channel, cropped and scaled, and kept as a lossless 10-bit
  4:2:2 file.
- **Graphics:** HyperFrames draws the graphics as a separate transparent layer, and FFmpeg lays it over the
  10-bit footage in 10-bit. The browser that draws the graphics only shows 8-bit video, so it never touches
  your footage; it only gets a light 8-bit copy for the preview stills. Zoom punches and grain are done in
  FFmpeg too, and light leaks are a soft flash rather than a screen blend.
- **Output:** H.265 Main 10 (`.mp4`, plays on phones, YouTube, TikTok and Instagram accept it), or ProRes 422
  HQ 10-bit (`.mov`) when you want to keep editing. Every edit needs one final encode, as with any editor;
  ProRes keeps that encode practically lossless.
- **Check:** in a test with a 10-bit gradient, the 10-bit output kept 193-196 distinct levels where the 8-bit
  path kept 52.

**Setup option** (`output` in a style, or ask the AI; the `motion-shorts` preset asks):

| `bitDepth` | |
|---|---|
| `"auto"` (default) | 10-bit when the source is 10-bit or more, 8-bit otherwise |
| `10` | Always 10-bit (an 8-bit source gains smoother gradients in the graphics, not more colour) |
| `8` | Always 8-bit H.264: fastest, plays everywhere |

| `codec` | |
|---|---|
| `"auto"` (default) | H.264 for 8-bit, H.265 Main 10 for 10-bit |
| `"hevc"` | H.265 (8- or 10-bit) |
| `"prores"` | ProRes 422 HQ, 10-bit 4:2:2, `.mov`, PCM audio: large files, for editing |

Good to know:
- **Use your original file.** SupoClip itself shrinks uploads above 1080p to 1080p. The studio cuts the
  picture from your original in `inbox/` when the job names it (`picture`, the AI does this when the video
  came from the inbox). Multicam folders always use the original camera files.
- **HDR is not supported.** HDR (PQ/HLG) footage is treated as ordinary 10-bit SDR, so its colours will look
  wrong. 10-bit SDR (Rec.709, log converted to Rec.709) is what this is for.
- On Windows, the built-in Films & TV app may need Microsoft's HEVC extension to play H.265; VLC plays it
  as is.

## Quick start

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/), Git, an
[AssemblyAI](https://www.assemblyai.com/) key (not needed if you always bring your own transcripts) and one
LLM key (Google Gemini has a free tier). The full step-by-step guide, with
troubleshooting and every setting: **[docs/studio.md](docs/studio.md)**.

**Windows** (PowerShell):

```powershell
git clone https://github.com/Adam-Trepac/supoclip-hyperframes.git
cd supoclip-hyperframes
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\scripts\studio-setup.ps1 init
.\scripts\studio-setup.ps1 start
```

**Mac** (Terminal), *not yet tested on a Mac*:

```bash
git clone https://github.com/Adam-Trepac/supoclip-hyperframes.git
cd supoclip-hyperframes
chmod +x scripts/studio-setup.sh
./scripts/studio-setup.sh init
./scripts/studio-setup.sh start
```

Then open <http://localhost:3107>, sign up (the account stays on your computer), and run `connect`
(`.\scripts\studio-setup.ps1 connect` or `./scripts/studio-setup.sh connect`).

## Connect your AI

The MCP server runs at `http://localhost:9100/mcp`.

- **Claude Code:** run `claude` in this folder and approve the `supoclip` server from `.mcp.json`. Then type
  `/motion-shorts` or `/general`.
- **Claude Desktop, Cursor, others:** see [docs/studio.md#3-connect-your-ai-app](docs/studio.md#3-connect-your-ai-app).

Then put a video in `inbox/` and say: *"Use the motion-shorts preset with talk.mp4 from the inbox."*
Finished files land in `output/studio/<job>/`.

## Presets and styles

| | Where | What |
|---|---|---|
| Presets | [`presets/`](presets/README.md) | How the AI runs a job: questions first, then steps. `motion-shorts`, `general`, `_template` for your own. |
| Styles | [`studio/styles/`](studio/styles/) | How clips look and which file settings they use: `bold-pop`, `warm-editorial`, `clean-minimal`, `karaoke-neon`, or yours. |

A real example of a weekly workflow built on them: [docs/studio-case-study.md](docs/studio-case-study.md).

## Folders

| Folder | |
|---|---|
| `inbox/` | Put videos, transcripts (.srt/.vtt/.json) and multicam folders here |
| `output/studio/` | Finished shorts with `.txt` and `.jpg` |
| `output/supoclip/` | Plain SupoClip clips downloaded through the AI |
| `studio/styles/`, `studio/fonts/`, `studio/assets/` | Your styles, fonts (.ttf/.otf) and logos |
| `presets/` | Your presets |

## Changes to SupoClip in this fork

- `studio` service and MCP tools (`studio_*`, `supoclip_upload_video`, `supoclip_list_inbox`), presets as MCP prompts.
- Final clip encodes use CRF 18, preset slow, 10 Mbps peak cap (`FINAL_VIDEO_*` in `.env` to change).
- `elegant` caption template (no burned hook title, for clips that get studio graphics).
- SupoClip uses an imported transcript instead of calling a transcription provider.
- A database migration so sign-up works on fresh self-hosted installs.

The original SupoClip README is kept at [docs/supoclip-upstream-README.md](docs/supoclip-upstream-README.md);
its other guides are in [docs/](docs/README.md).

## License

AGPL-3.0, like SupoClip ([LICENSE](LICENSE)). If you share a changed version, share its source too.
HyperFrames (Apache-2.0) and GSAP ([standard no-charge licence](https://gsap.com/standard-license)) are
installed from npm when the studio image is built. Bundled fonts are under the SIL Open Font License.
