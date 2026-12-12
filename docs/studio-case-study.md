# Case study: weekly sermon shorts for a local church

How one volunteer turns each Sunday sermon into five or six short vertical videos with this repo. Names and
branding are left out; the workflow, rules and numbers are real. The `warm-editorial` style is a neutral
version of the look.

## The input

The church records with a video switcher that saves ISO files: after the service there is a folder with the
program cut (`Program.mp4`), one file per camera (front close-up, wide shot, a side angle that is only used
for part of the service, the slide feed) and one WAV per microphone. All files are frame-aligned and about
25 minutes long. The program mixes camera shots with slide composites (speaker in a box next to the slide).

## The rules the volunteer settled on

These came out of several rounds of feedback and are now part of the preset that is used every week:

- **Picture:** a real 9:16 crop that keeps the preacher in frame and glides instead of twitching. No blurred
  bars. Slides become speaker on top, the whole slide below.
- **No slide while the hook is up.** If a clip opens on a slide, the first 4 seconds show only the speaker,
  then the slide arrives with a light leak (`crop.speakerOnlyUntil: 4.0`).
- **The hook teases, the clip pays off.** Open on a question, tension or the start of a story. The headline
  is a question ("What made Jesus angry?"), never the answer.
- **The hook never covers the face:** compact headline at chest height, a soft local shadow instead of a band.
- **Captions:** a short white line plus one big emphasised word in the accent colour, popping in word by word.
  Names are spelled exactly; misheard words are fixed by index.
- **No @handle and no progress bar** (the platforms add both). The preacher's name tag appears after the hook
  for 4.6 seconds.
- **Length:** at most 59 seconds including the end card.
- **Audio:** the preacher's own lapel microphone instead of the program mix, normalised to -14 LUFS, and a
  gentle fade under the end card instead of a hard cut: clips end where the preacher pauses.

## The weekly run

1. Copy the recording folder into `inbox/` and say: *"Sermon shorts like last week, folder Sunday-12-06,
   preacher Jane Doe."* (`/motion-shorts` with the saved answers, or a custom preset made from `_template.md`.)
2. `studio_multicam_inspect` shows each camera. The volunteer confirms: front = CAM 1, side = CAM 3, slides =
   CAM 8, audio = MIC 2. `studio_multicam_prepare` writes `Sunday-12-06-mic2.mp4`.
3. Upload and a SupoClip task with `caption_template: elegant`, `clip_length: medium` and instructions:
   *"Sermon. Pick complete, self-contained thoughts. Each clip must open with tension, a question or the start
   of a story; the payoff comes later. Skip greetings and announcements."*
4. The AI reads `studio_clip_context` around SupoClip's picks and chooses blocks by hand: start on tension, end
   after the punchline at a pause, drop asides that need the rest of the sermon. Typical clip: 4-6 blocks,
   30-47 seconds.
5. `studio_create_job` with `warm-editorial`, the preacher's name tag and the end card text. The returned
   word lists are used for emphasis words and caption fixes.
6. `studio_preview`: the volunteer checks hook placement, captions, name spelling and the end card on the
   stills. One or two rounds of `studio_update_job`.
7. `studio_render`: five or six MP4s with `.txt` and `.jpg`, each about 35-50 seconds at -14 LUFS.

## Numbers from one week (25-minute sermon, Ryzen 7 desktop, CPU only)

| Step | Time |
|---|---|
| Camera labelling (once per sermon) | ~3.5 min |
| Multicam crop of a 33 s clip (8 blocks) | ~65 s |
| Render of that clip (HyperFrames + loudness) | ~60 s |

The SupoClip task itself (transcription + AI picks) depends mostly on AssemblyAI and the LLM's speed.

The automatic light-leak cuts (camera changes, scene changes and joins that skip more than 4 seconds of the
sermon) matched the volunteer's hand-placed cuts in the reference clip exactly.
