---
name: general
description: Everyday clipping with sensible defaults. Asks only what it must (video, how many clips, which look), then makes clips with SupoClip and optionally adds a studio style.
---

# General preset

Use this for any project where the user wants clips without designing a look: podcasts, streams, lectures,
interviews, product demos, meetings. Keep questions short and few; use defaults for the rest and say which
defaults you used at the end.

## 1. Ask (only these, in one message)
1. Which video? A YouTube/Twitch/Kick link, or a file in `inbox/` (`supoclip_list_inbox`).
2. What do they want out of it? e.g. "the 5 best moments", "everything about pricing" (a topic), "one recap",
   "a trailer", "a numbered series". [the best moments]
3. Look: SupoClip's built-in captions (fast, `supoclip_list_caption_templates`) or a studio style with motion
   graphics (`studio_list_styles`)? [SupoClip captions]
4. Anything to avoid, or anything specific to include? Do they have their own transcript/subtitle file
   (.srt/.vtt/.json)? [no]

If the video is already edited and only needs subtitles/graphics, follow "Already-edited video" in the
`motion-shorts` preset with the default style instead.

If an answer is missing, use the default in brackets. Don't ask about resolution, bitrate or fonts: the
defaults are Full HD 1080x1920, 30 fps, CRF 18 with a 10 Mbps cap, -14 LUFS. If the user brings these up, follow the
`motion-shorts` preset instead.

## 2. Make the clips
1. Upload a file if needed (`supoclip_upload_video`). With their own transcript, run
   `studio_import_transcript` on the `upload://` path before the task: then no speech-to-text API is used.
2. `supoclip_list_workflows` if they asked for a topic, recap, trailer or series; then
   `supoclip_create_clip_task` with the matching `workflow`, `caption_template` (their choice or `default`;
   `elegant` if a studio style comes later) and `instructions` built from questions 2 and 4.
3. `supoclip_wait_for_task` (call again while `timed_out` is true).
4. **SupoClip captions:** `supoclip_download_clip` for each clip with a readable filename
   (`<video>-01-<hook-words>.mp4`). Files land in `output/supoclip/`.
5. **Studio style:** follow steps 3-9 of the `motion-shorts` preset with the chosen style and no extra
   questions: take blocks straight from SupoClip's picks (`studio_clip_context` ranges), write a hook and
   2-3 emphasised words per clip, preview, show the stills, render on their OK.

## 3. Report
List the clips (title, length, file). Name the defaults you used and offer the one change most likely to
improve the result (e.g. "want me to try a calmer style?").
