# Muse Code Hooks

> How NotifyHub integrates with Muse Code — install, behavior, configuration, and the development loop.

Muse Code has no in-process plugin event stream like OpenCode v2. Instead it **spawns hook scripts**
per lifecycle event, passing a Claude-shaped JSON payload on stdin. NotifyHub's integration is a single
Python hook script — `src/notifyhub/plugins/muse/notifyhub-muse.py` — registered as a Muse plugin
bundle, which spawns the **same** `notifyhub-push.py` (the NotifyHub CLI) the OpenCode plugin uses.

Muse imports the bundle in the Claude-compatible layout (`.claude-plugin/plugin.json` +
`hooks/hooks.json`); `muse plugins validate src/notifyhub/plugins/muse` reports family
`claude-compatible`, valid. A native `.muse-plugin/` manifest (schemaVersion 1,
`capabilities.hooks` with command arrays) also validates, but Muse rejects two hooks sharing one
source file there, which would force per-event wrapper scripts for no benefit. Two import rules from
probing Muse Code 1.4.28 are baked into the bundle and worth knowing before editing it:

- Foreign hook handlers must **not** carry an `args` field — Muse rejects it
  (`foreign hook handler field 'args' is unsupported`). Claude's own `hooks.json` has `args: []`;
  do not copy it back in.
- `${CLAUDE_PLUGIN_ROOT}` in handler commands is substituted with the cached plugin package path
  at runtime (Muse also exports `PLUGIN_ROOT` / `MUSE_PLUGIN_ROOT` to the hook process).

The Claude Code counterpart lives at `src/notifyhub/plugins/claude/` — see
[`claude-code-hooks.md`](claude-code-hooks.md). The port mirrors it with the deviations below.

## Requirements

- Muse Code binary on PATH (`which muse` → `/Users/lamnt45/.local/bin/muse` on this machine),
  with plugin support (`muse plugins --help`)
- `notifyhub-push.py` on disk — installed by `make install-plugin` (all integrations) or
  `make install-plugin-copy` (OpenCode and shared CLI)
- NotifyHub server reachable per your `~/.config/notifyhub` config; the backend must know the
  `muse` agent (`STATUS_AGENTS` in `src/notifyhub/backend/models.py`) — restart `make backend`
  after upgrading the backend code

## Install & verify

```bash
make install-plugin          # installs OpenCode, Claude, Codex, and Muse together
make backend                 # start the local server, if yours runs locally
```

The Muse installer registers the bundle in Muse's plugin store and approves its hook
capabilities — Muse gates third-party plugin hooks behind review, so `muse plugins install` alone
leaves hooks at `review_needed` and they never fire:

```bash
make install-plugin-muse     # validate + install + approve (update + re-approve on re-run)
muse plugins inspect notifyhub   # runtime_capabilities should read trusted_enabled
```

Then **restart running Muse sessions** (new sessions pick the plugin up automatically).

- Re-running `make install-plugin-muse` after editing the bundle runs `muse plugins update` —
  the store caches a snapshot of the bundle, so edits do nothing until the update/approve cycle.
- `make remove-plugin-muse` runs `muse plugins remove notifyhub` and deletes the cached copy.
- `install.py --dry-run` prints the command sequence without touching the store.
- Unlike Claude/Codex, hooks run from the **cached snapshot**, not live from the repo file.

## Behavior

| Muse hook | Notification sent to NotifyHub |
|---|---|
| `Stop` | `[#tag:@USER] …` + `[#tag:@ASSISTANT] …` (stashed prompt + `last_assistant_message`) |
| `StopFailure` | `[#muse.error] <error message>` |
| `Notification` (`permission_prompt`) | `[#muse.permission] <message>` |
| `Notification` (`elicitation_dialog` / `elicitation_url_dialog` / `agent_needs_input`) | `[#muse.question] <message>` |

Payloads captured from Muse Code 1.4.28 (echo provider): `UserPromptSubmit` carries
`{prompt, session_id, cwd, turn_id, …}`; `Stop` carries `{last_assistant_message, stop_hook_active,
session_id, cwd, turn_id, transcript_path: null, …}`. `Notification`/`PermissionRequest`/`PostToolUse`
payloads follow the Claude field names (`message`, `notification_type`, `tool_name`) but were not
captured from a live permission flow; the script guards every read with `.get()` and falls back to
generic wording.

Deviations from the Claude port (each is documented at its code site):

- **Prompt stash instead of transcript**: Muse's `Stop` has no user prompt and `transcript_path`
  is null headless (the session log is Muse's retained-frame JSONL, not a Claude transcript).
  `UserPromptSubmit` stashes `prompt` per session (`$NOTIFYHUB_MUSE_PROMPT_DIR`, else the plugin
  data dir); `Stop` reads it for the `[#tag:@USER]` excerpt and clears it. A `stop_hook_active`
  stop keeps the stash for the real completion. No stash → completion carries only
  `[#tag:@ASSISTANT]`. The hook is **synchronous** (`async: false`) so the stash lands before the
  turn runs; the status POST inside it is capped at 2s.
- **`PostToolUse` is the python hook** (async), posting the same `running` refresh Claude's curl
  one-liner sends. One mechanism, one machine-label implementation; the cost is an interpreter
  startup per tool call that never delays the turn. The refresh is gated on the session
  heartbeat lease, so an async refresh landing after `Stop` cannot resurrect the card.
- **`async: false` on `Stop`/`StopFailure`** (10s handler / 5s push timeout): headless
  `muse exec` exits right after the turn and cancels unfinished async hooks.

Live status mirrors the other reporters: `UserPromptSubmit` → `running` (+ detached
`--heartbeat` watcher, lease under `notifyhub-muse-heartbeat/` in the temp dir), handled `Notification`
types → `blocked`, `PostToolUse` → `running`, `Stop`/`StopFailure` → `idle`. See
[`agent-status.md`](agent-status.md).

## Configuration

Same environment as the Claude port, plus `NOTIFYHUB_MUSE_PROMPT_DIR` (stash dir) and `MUSE_BIN`
(installer only). Full table: [`src/notifyhub/plugins/muse/README.md`](../src/notifyhub/plugins/muse/README.md).
Hooks inherit the **Muse process environment** — set variables before launching `muse`.

## Development loop

```bash
python -m pytest tests/notifyhub/plugins/test_muse_hooks.py -v   # parser/stash/bundle tests, no live agent
muse plugins validate src/notifyhub/plugins/muse                 # bundle shape gate
make install-plugin-muse                                         # refresh the cached snapshot + approval
```

For a no-API smoke test against the real runtime, use the echo provider in a scratch workspace
with an isolated `HOME` (so the probe install never touches your real plugin store), then point
`NOTIFYHUB_CLI_HOST` at your backend and watch the TUI for a `✦ muse` waiting card followed by the
completion notification. `muse plugins hook test <plugin>:<hook> --fixture <file>` replays one
fixture (`{"event": …, "stdin": "<payload JSON>"}`) through an installed hook.

Note: Muse spawns hooks with a constructed environment, so shell `NOTIFYHUB_CLI_*` exports
do not reach the handler. Point a probe at a backend through the `cli` section of the
NotifyHub config file (`cli.host`/`cli.port`/`cli.scheme`/`cli.proxy`) instead. The hook
resolves the same config the push CLI uses and stamps it into the push environment.

Troubleshooting: hooks absent → `muse plugins inspect notifyhub` (stuck at `review_needed` =
approve never ran); bundle rejected → check for an `args` field; edits have no effect → re-run
`make install-plugin-muse` (cached snapshot).
