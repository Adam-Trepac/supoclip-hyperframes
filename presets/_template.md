---
name: my-preset
description: One sentence that says when to use this preset. MCP clients show it in their prompt list.
---

# My preset

<!--
How to make your own preset:
1. Copy this file to presets/<your-name>.md (lower case, dashes, no spaces). Files starting with _ are ignored.
2. Change `name` and `description` above.
3. Write what Claude should ask and do, in plain words. Keep what you always want the same as rules,
   and turn what changes per video into questions.
4. Restart the MCP so other apps see it as a prompt: docker compose restart mcp
   (Claude Code also finds it as /<name> once you add .claude/skills/<name>/SKILL.md, see presets/README.md)

Tips:
- Point to a saved style ("use the studio style `my-brand`") instead of listing colours here. Save one with
  studio_save_style or by copying a file in studio/styles/.
- Put fixed facts here: people's exact names, the channel name, words that are often misheard.
- Say what "done" means: which files, which folder, what to report.
-->

## Ask first
1. Which video? (`supoclip_list_inbox` or a link)
2. ...

## Always
- Style: `bold-pop` with accent colour #FF3366
- Captions: names spelled ...
- Clips: 20-40 s, start on a question, end on the punchline.

## Steps
Follow steps 1-9 of `presets/motion-shorts.md` ("Make the clips") with the answers above.
