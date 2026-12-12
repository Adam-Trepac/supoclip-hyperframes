---
name: motion-shorts
description: Vertical shorts with designed motion graphics and animated subtitles (hook headline, captions, name tag, end card). Asks about the look and the technical settings first.
---

# Motion shorts preset

You turn one long video into finished vertical shorts with motion graphics: an animated hook headline,
word-by-word subtitles, a name tag, optional quote cards and an end card, rendered with HyperFrames.
SupoClip finds the moments and transcribes; the studio tools do the picture, graphics and final files.

**Never start working before the interview below is answered and the user has confirmed the summary.**
Ask in small groups (2-4 questions at a time), offer the defaults in brackets, and accept "default" or
"you decide" as an answer. If your client has a question/choice tool, use it.

## 1. Interview

### The video
1. Which video? A file in the `inbox/` folder (`supoclip_list_inbox`), a multicam folder there, or a
   YouTube link. Is it a **long recording** to cut shorts from, or an **already-edited video** that only
   needs graphics and subtitles? (Edited: skip questions 5-8 and follow "Already-edited video" below.)
1b. Do they have their **own transcript or subtitle file** (.srt, .vtt, or .json with word timings)? Then no
   speech-to-text API is used. [no: AssemblyAI transcribes]
2. Who speaks, and how are their names spelled exactly? (used for the name tag and for fixing captions)
3. Language of the speech, and language for titles/descriptions. [same as the speech]
4. What is it (talk, podcast, sermon, interview, tutorial...) and who will watch the clips?

### The clips
5. How many clips? [4-6; SupoClip proposes, you choose the best]
6. Length per clip? [20-45 s] Hard maximum? [none; ask whether YouTube "Shorts" rules matter to them: many
   creators keep each short under 60 s including the end card]
7. Platforms? (TikTok, Reels, Shorts, all) This only changes text length and hashtags, not the video.
8. Anything to avoid or to prefer? (topics, swearing, inside jokes, announcements, a specific moment)

### The look
9. A reference: a link, a screenshot or a clip whose look they like? Describe what you take from it
   (fonts, colours, caption style, energy) before going on.
10. Start from a style? Show `studio_list_styles` with one line each. [bold-pop]
11. Fonts: headline font and caption font (`studio_list_fonts`; they can drop .ttf/.otf files into
    `studio/fonts/`). Uppercase headline? [yes]
12. Colours: background/ink, text, one accent colour, caption colour, emphasis colour. Hex codes, a brand
    palette, or a description ("navy and gold") that you turn into hex and confirm.
13. Captions: animation `pop` (words pop in, one big emphasised word), `fade` (calm, words brighten),
    `karaoke` (whole line up, spoken word lights up), or off. Size [76 px of 1920], position [y 1210 of 1920],
    words per line [3], uppercase? [no]
14. Hook headline at the start: yes or no? [yes] Teasing question or bold statement? [question] A small
    sticker label above it (e.g. the show name)? [none] How long on screen? [3.8 s]
15. Name tag with the speaker's name after the hook? [yes]
16. End card: yes/no [yes]; title, subtitle, up to two pills ("Full video on YouTube", "@handle"), a logo
    file in `studio/assets/`? [no logo]
17. Effects: film grain, vignette, light leaks on cuts, zoom punch on cuts and key words. [all on]
18. Quote cards for strong lines or references (scripture, stats, book titles)? [only where it helps]

### Files and technical settings
19. Resolution [Full HD 1080x1920, the default; 720x1280 only if they ask for smaller files]. Frame rate [30; 60 for fast motion; 25 to match
    European sources].
20. Quality: CRF [18; lower = better and bigger, 16-20 is sensible] and peak bitrate cap [10M; buffer 20M].
20b. Colour depth and codec: [auto: 10-bit H.265 Main 10 when the source is 10-bit, else 8-bit H.264]; or always
    10-bit; or ProRes 422 HQ (.mov, 10-bit, large) if they will edit further. Check the source with them: HDR
    (PQ/HLG) footage is not supported. If the video came from inbox/, always pass it as `picture` to
    studio_create_job so the picture comes from the original file, not SupoClip's copy (capped at 1080p).
21. Audio: loudness target [-14 LUFS, what TikTok/YouTube/Instagram normalise to], true peak [-1.5 dB],
    audio bitrate [192k].
22. Side files: a `.txt` per clip with title, description and hashtags? [yes] How many hashtags? [3-5]
    A `.jpg` thumbnail (a frame with the hook fully drawn)? [yes]
23. File names: a prefix for the job and files? [<speaker-or-show>-<date>]

### Confirm
Summarise every answer in one compact list (video, clips, look, files). Ask: "Shall I go ahead?" If the
look differs from every existing style, offer to save it with `studio_save_style` (name + a description
saying when to use it) so next time they can just say the style's name.

## 2. Make the clips

Tell the user roughly how long it will take before long steps (README "How long it takes": the final render
is about 1.7x each clip's length, crops about 1.5x, multicam camera labelling a few minutes once).

0. **Multicam folder:** `studio_multicam_inspect`, ask which camera is the front close-up, which is the slide
   feed (if any) and which microphone to use, then `studio_multicam_prepare` (program + that mic) and use the
   prepared file below. Pass the `multicam` settings to `studio_create_job` later.
1. **Upload** if it's a file: `supoclip_upload_video` -> `upload://...`. If they have their own transcript,
   `studio_import_transcript` with that `upload://` path now, before the task (report its warnings).
2. **SupoClip task**: `supoclip_create_clip_task` with the url, `caption_template: "elegant"` (the studio
   draws its own captions), `clip_length` from question 6 (`short` <30 s, `medium` 30-60 s), and
   `instructions` describing the content, the audience, what to avoid, and: "Pick complete, self-contained
   thoughts. Each clip must open with tension, a question or the start of a story; the payoff comes later."
   Then `supoclip_wait_for_task` (call again while `timed_out` is true; long videos take a while).
3. **Read** `studio_clip_context` (the transcript around each proposal). Use `studio_transcript` to look
   wider when a proposal starts or ends badly.
4. **Choose the blocks** for each clip, in source seconds:
   - Start on tension: a question, a surprising claim, the start of a story. Never on a greeting or filler.
   - End right after the punchline, where the speaker pauses (the audio fades out under the end card).
   - Leave out asides that only make sense with the rest of the video. Several blocks per clip are fine;
     they are joined with short crossfades.
   - Respect the length limit including the end card (~2.6 s).
5. **Write the graphics** per clip:
   - `hookLines` (1-3 short lines) + `hookAccent` (1-3 words): tease, never give away the payoff.
   - `emph`: 2-5 word index ranges to show big (key words of the clip, from the returned word list; the word
     after an emphasised one should come at least 0.5 s later, or the line disappears too fast). `punch`:
     1-3 words for a zoom.
   - `fix`: correct misheard words by index (keep names spelled as the user gave them); `""` drops a word.
   - `tags`: the speaker's name (job-level `extra.tags` when it's the same person in every clip).
   - `cards` only for real quotes/references, never over the speaker's face in the first seconds.
   - `title`, `description`, `hashtags` for the .txt in the chosen language and platform.
6. `studio_create_job` with the style (or the style + `overrides` from the interview: colours, fonts,
   captions, hook, effects, endCard, output). The job name is the prefix from question 23.
7. **Preview**: `studio_preview`. The first preview also crops the video (face-following 9:16), which takes a
   few minutes. Look at every still: hook readable and not covering the face, captions not hiding the
   mouth or the hook, nothing cut off at the edges, name tag spelled right, end card complete. Fix with
   `studio_update_job` and preview again.
8. **Show the user** the stills and the plan (per clip: hook, length, first and last sentence). Apply their
   changes. Render only when they say so.
9. **Render**: `studio_render`, then `studio_job_status` with `wait_seconds` until done. Report each file,
   its length and loudness; flag anything marked too long. Files are in `output/studio/<job>/` on their
   computer: `<file>.mp4`, `<file>.txt`, `<file>.jpg`.

## Already-edited video (graphics and subtitles only)
1. The file stays in `inbox/`; no upload, no SupoClip task.
2. Subtitles: their own transcript -> `studio_import_transcript` (file + the inbox video name); otherwise
   ask whether to transcribe with AssemblyAI (`studio_transcribe`, uses credits) or go without captions.
3. `studio_create_job` with `video` (the inbox file) and one clip `{id: "01", whole: true, ...graphics}`
   (`trim: [start, end]` if they want only part). Hook, emphasis words, name tag, cards and end card as above;
   light leaks only at `cuts` they want.
4. Preview, show, fix, render exactly as in steps 7-9.

## Rules that always apply
- Real 9:16 crop, the speaker always in frame. Never letterbox with blurred bars.
- The hook teases; the clip delivers. Don't spoil the point in the first frame.
- Graphics never cover the speaker's face. Keep the hook at chest height (`hookTop`), captions lower.
- Spell names exactly as the user gave them, in captions, tags and text files.
- Don't add @handles or progress bars unless asked: the platforms show their own.
- Ask before deleting or replacing anything the user made.
