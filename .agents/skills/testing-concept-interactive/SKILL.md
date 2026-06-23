---
name: testing-concept-interactive
description: End-to-end test the concept-learning page's interactive knowledge points (auto kp_points write, clickable knowledge-source drawers, Layer-5 related-concept deep-learn, from: chip highlight). Use when verifying concept-learning UI/agent changes in XiaoYeYa/wk-2.
---

# Testing 概念学习 interactive knowledge points

MathWeaver (Flask). The concept agent auto-writes knowledge points to `kp_points` on generation,
and the layered reader makes knowledge sources / `from:` chips / Layer-5 relations clickable
(glassmorphism drawer via `/api/knowledge/<tag>`).

## Setup
- Start server: `cd ~/repos/wk-2 && nohup python run.py > /tmp/flask.log 2>&1 &` then `curl -s http://127.0.0.1:5000/`. Port 5000; if busy, `fuser -k 5000/tcp` / `pkill -f "python run.py"`.
- App at `http://127.0.0.1:5000`, login `admin` / `admin123`.
- DB: `var/mathweaver.db`, table `kp_points(id,name,content,created_at,updated_at)`. No `sqlite3` CLI on box — query via Python `sqlite3` instead.
- DB init for harness scripts: `from app.storage import db,library,lessons; db.init_db(); library.init_library(); lessons.init_lessons()`. Missing `init_library` causes `no such table: lib_subjects`.

## Critical environment gotcha — LLM may be unconfigured
Check `from app.core.config import public_settings; public_settings()['llm_configured']`.
If False (placeholder relay/model), generation uses the **deterministic fallback**: the atlas is
sparse — only the topic as a knowledge source and a **self-referential** Layer-5 relation
(`X → X`). So each generation writes only 1 KP (the topic) and deep-learn re-learns the same
concept. The interaction wiring is still fully testable; just call out the sparseness as an
environment limit, not a bug. With an LLM key, named anchors + distinct related concepts appear.

## Test flow (record browser interactions, annotate each step)
1. **Auto-write (CORE):** dump `kp_points` (Python). New chat → mode "Concept learning" → send
   `讲解XX概念`. Pipeline must show `sync_knowledge: N knowledge point(s) synced`. Re-dump:
   count increases, seed rows' content unchanged. Re-generating the same topic should report
   `0 synced` (no-overwrite proof).
2. **Source drawer (CORE discriminator):** Open reader → click a card under **Knowledge Sources**.
   Drawer slides from right; body must be NON-EMPTY agent content + `Deep-dive this concept →`.
   Old-backend sessions show empty "No write-up yet" — that's the discriminator.
3. **Layer-5 deep-learn (CORE):** scroll to Layer 5 → click `.clRelNode` → drawer → click
   `Deep-dive this concept →` → a NEW concept run starts in chat.
4. **from: chip:** click a `from: XXX` chip in a layer claim → matching Knowledge Sources card
   flashes + drawer opens. Flash is brief; rely on the recording, a single screenshot may miss it.

## Gotchas
- CJK won't type via the computer `type` action (xdotool). Either click the mode buttons and use
  the textarea via the page, or set value programmatically with the React-aware property-descriptor
  setter + dispatch `input`. The PTY terminal also drops alternate CJK chars on print — trust
  `length(content)`, not the visual字.
- After a VM/server restart the screen recording stops and Chrome resets to a blank tab; renavigate
  and start a fresh recording.
- Maximize window before recording: `wmctrl -r :ACTIVE: -b add,maximized_vert,maximized_horz`.

## Devin Secrets Needed
- None required for deterministic-fallback testing. To exercise rich LLM-generated atlases set
  `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` (or configure via the in-app Settings page).
