# Presets

A preset is a Markdown file of instructions for the AI: what to ask you first, how to pick the clips and how
to style them. Pick one at the start of a chat; the AI follows it.

| Preset | Use it when |
|---|---|
| [`motion-shorts`](motion-shorts.md) | You want designed shorts: hook headline, animated captions, name tag, end card, your fonts and colours, your bitrate/resolution/loudness. It interviews you first. |
| [`general`](general.md) | You just want good clips quickly. Four questions, sensible defaults. |
| [`_template`](_template.md) | Copy it to make your own. |

## Choosing one

- **Claude Code:** type `/motion-shorts` or `/general` in a chat opened in this folder (they are skills in
  `.claude/skills/`). Or just say "use the motion-shorts preset".
- **Claude Desktop, Cursor and other MCP apps:** the presets are MCP *prompts* of the `supoclip` server, so
  they show up in the app's prompt/attachment menu. Or say "use the general preset": the AI calls
  `studio_list_presets` / `studio_get_preset`.

## Making your own

1. Copy `_template.md` to `presets/<name>.md` and edit it (plain words are fine).
2. `docker compose restart mcp` so MCP apps see the new prompt.
3. Optional, for a Claude Code `/name` command: create `.claude/skills/<name>/SKILL.md`:

   ```markdown
   ---
   name: <name>
   description: <when to use it>
   ---
   Read `presets/<name>.md` in this repository now and follow it step by step.
   ```

Keep the look in a **style** (`studio/styles/<name>.json`, see [docs/studio.md](../docs/studio.md#styles)) and
the process in the **preset**. One preset can then serve several looks, and a style can be reused by any preset.
