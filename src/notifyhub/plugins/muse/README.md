# Muse Code Plugin (Hooks)

This directory contains NotifyHub's integration for
[Muse Code](https://api.meta.ai/muse-code/channels/muse-stable) — the counterpart of
[`plugins/claude/notifyhub-claude.py`](../claude/notifyhub-claude.py). Muse Code speaks a
Claude-shaped hook protocol (verified against Muse Code 1.4.28): it spawns hook scripts per
lifecycle event, passing the event as JSON on stdin, and exposes the same env markers
(`CLAUDE_PLUGIN_ROOT`, `PLUGIN_ROOT`, `MUSE_PLUGIN_ROOT`).

So this port is:

- `notifyhub-muse.py` — the hook script Muse spawns per event (side-effect only, always exits 0)
- `.claude-plugin/plugin.json` + `hooks/hooks.json` — the bundle in the layout Muse imports as
  "claude-compatible" (a native `.muse-plugin/` manifest also works in Muse, but its
  one-source-per-hook rule would force wrapper scripts; the compatible layout is the smaller port)
- `install.py` — registers the bundle with `muse plugins install --scope user` and approves the
  hook capabilities Muse gates behind review (`muse plugins approve notifyhub`)

Two import rules shape `hooks/hooks.json`: Muse **rejects the `args` field** in foreign hook
handlers (Claude's layout carries `args: []`; this bundle omits it), and it substitutes
`${CLAUDE_PLUGIN_ROOT}` with the cached plugin package path at runtime.

## Event mapping

| Muse hook | Notification |
|---|---|
| `Stop` | `[#tag:@USER] …` + `[#tag:@ASSISTANT] …` message excerpts |
| `StopFailure` | `[#muse.error] <error message>` |
| `Notification` (`permission_prompt`) | `[#muse.permission] <message>` |
| `Notification` (elicitation / `agent_needs_input`) | `[#muse.question] <message>` |
| `PermissionRequest` | handled by the script, not wired by default (same rationale as Claude) |

Captured Muse payloads (Muse Code 1.4.28, echo provider):

- `UserPromptSubmit`: `{cwd, hook_event_name, model, permission_mode, prompt, session_id, transcript_path, turn_id}`
- `Stop`: `{cwd, hook_event_name, last_assistant_message, model, permission_mode, session_id, stop_hook_active, transcript_path, turn_id}`

`PermissionRequest` / `Notification` / `PostToolUse` payloads were not captured from a live
permission flow; the script reads the same field names the Claude port uses (`message`,
`notification_type`, `tool_name`) behind `.get()` guards, so an unexpected field degrades to the
generic permission/question wording instead of failing.

## Status mapping

Besides notifications, the hooks report live session state to the backend's
`POST /api/status/muse/<state>` endpoint (operator guide:
`docs/important/agent-status.md`):

| Muse hook | Status |
|---|---|
| `UserPromptSubmit` (python hook, **synchronous**) | `running` — posts the prompt as the body task excerpt, stashes it for Stop (see below), and spawns the detached `--heartbeat` watcher |
| `PostToolUse` (python hook, async) | `running` (refresh; flips `blocked` → `running` after an answered permission) |
| `Notification` (`permission_prompt`, elicitation, `agent_needs_input`) | `blocked` |
| `Stop` / `StopFailure` | `idle` (ends the heartbeat first; a `stop_hook_active` stop is not a completion: state untouched, stash kept) |

**Heartbeats** mirror the Claude port: turn start spawns
`notifyhub-muse.py --heartbeat <lease>` — a detached watcher re-posting `running` with
`heartbeat: true` every `NOTIFYHUB_HEARTBEAT_INTERVAL_SECONDS` (default 60, 5s floor) until the
turn's `Stop`/`StopFailure` removes the lease (SIGTERM with `/proc` pid proof), or the orphan cap
`NOTIFYHUB_HEARTBEAT_MAX_MINUTES` (default 120, `0` disables) fires. Leases live in
`$NOTIFYHUB_HEARTBEAT_DIR` (default `/tmp/notifyhub-muse-heartbeat/`).

### Deviations from the Claude port

- **Prompt stash**: Muse's `Stop` payload carries `last_assistant_message` but no user prompt,
  and `transcript_path` is `null` in headless runs (the session log is Muse's retained-frame
  JSONL, not the Claude transcript). So `UserPromptSubmit` stashes `prompt` per session
  (`$NOTIFYHUB_MUSE_PROMPT_DIR`, else the plugin data dir) and `Stop` reads it back for the
  `[#tag:@USER]` excerpt. The hook is therefore **synchronous** in `hooks/hooks.json`
  (the status POST inside it is capped at 2s and the stash write is first-order cheap).
  With no stash — e.g. a session that predates this plugin — the completion carries only the
  `[#tag:@ASSISTANT]` excerpt. The stash is cleared by the `Stop`/`StopFailure` that builds a
  notification; a `stop_hook_active` stop keeps it for the real completion.
  A Claude-shaped `transcript_path` is still parsed as a fallback if a future Muse build sets one.
- **`PostToolUse` is the python hook**, not Claude's raw curl one-liner: Muse's import runs the
  script directly, and a single-mechanism port keeps the machine-label logic in one place.
  The cost is one interpreter startup per tool call (async, so it never delays the turn).

`Stop`/`StopFailure` run `async: false` (10s handler / 5s push timeout): headless `muse exec`
exits right after the turn and cancels unfinished async hooks, which would lose the idle report
and the completion notification (the same failure mode the Claude/Codex installers document).
Completion pushes stamp `NOTIFYHUB_SESSION_ID`, which the push CLI forwards as
`data.session_id` so consumers can resolve the running row when the card lands.

## Installation

```bash
make install-plugin                  # installs OpenCode, Claude, Codex, and Muse together

# To update only this integration (shared push CLI already installed):
make install-plugin-muse

# restart running Muse sessions to pick the plugin up
make remove-plugin-muse              # uninstall (`muse plugins remove notifyhub`)
```

Manual equivalent (what `install.py` runs; binary from `which muse`, override with `MUSE_BIN`):

```bash
muse plugins validate src/notifyhub/plugins/muse
muse plugins install src/notifyhub/plugins/muse --scope user
muse plugins approve notifyhub       # trust the hook capabilities (review gate)
muse plugins inspect notifyhub       # verify: runtime_capabilities trusted_enabled
```

Re-running `make install-plugin-muse` after editing the bundle runs
`muse plugins update notifyhub` (the cached copy goes stale otherwise) and re-approves, because
a changed hook definition is a new capability revision that returns to `review_needed`.

## Configuration

Same environment variables as the Claude port, read by the hook script:

| Variable | Default | Purpose |
| --- | --- | --- |
| `NOTIFYHUB_CLI_HOST` | `0.0.0.0` | NotifyHub host |
| `NOTIFYHUB_CLI_PORT` | `9080` | NotifyHub port |
| `NOTIFYHUB_PUSH_SCRIPT` | `~/.config/opencode/plugin/notifyhub-push.py` | Override the CLI path (shared with the OpenCode install) |
| `NOTIFYHUB_CLI_ENABLED` | unset | `false`-like value mutes, without spawning the CLI |
| `NOTIFYHUB_HEARTBEAT_INTERVAL_SECONDS` | `60` | Watcher ping cadence (5s floor) |
| `NOTIFYHUB_HEARTBEAT_MAX_MINUTES` | `120` | Watcher orphan cap; `0` disables watchers |
| `NOTIFYHUB_HEARTBEAT_DIR` | `/tmp/notifyhub-muse-heartbeat` | Lease directory for the watcher protocol |
| `NOTIFYHUB_MUSE_PROMPT_DIR` | plugin data dir | Per-session prompt stash directory |
| `MUSE_BIN` | `which muse` | Only used by `install.py` to locate the binary |

Exporting `NOTIFYHUB_CLI_HOST` or `NOTIFYHUB_CLI_PORT` as an empty string mutes too.
Hooks inherit the **Muse process environment**: set the variables before launching `muse`.

## Testing

Hook-test a fixture against the installed plugin (fixture shape:
`{"event": "<hook-id>", "stdin": "<payload JSON string>"}`):

```bash
muse plugins hook test notifyhub:hook-<generated-id> --fixture fixture.json
```

Simpler: pipe a payload straight into the script with a stub push script:

```bash
echo '{"hook_event_name":"Stop","session_id":"s1","cwd":"/tmp","last_assistant_message":"done","stop_hook_active":false,"transcript_path":null}' \
  | NOTIFYHUB_PUSH_SCRIPT=./stub.py python3 notifyhub-muse.py
```

Manual verification against a running server: `make backend`, then run a Muse turn and watch
the TUI — a `✦ muse` waiting card while running, then the completion notification.

## Troubleshooting

- Hooks silently absent: `muse plugins inspect notifyhub` — capabilities stuck at
  `review_needed` mean the approve step has not run (restarting a session does not help).
- Shell `NOTIFYHUB_CLI_*` exports do not reach hooks: Muse spawns hook handlers with a
  constructed environment (plugin and session variables only), so an exported
  `NOTIFYHUB_CLI_HOST` never arrives. The hook script therefore resolves its target through
  the NotifyHub config (`cli.host`, `cli.port`, `cli.scheme`, `cli.proxy`, `cli.enabled` in
  `~/.config/notifyhub/config.jsonl`) and stamps it into the push CLI's environment. Set
  `cli.host` in the config file on machines where the backend is not local; env vars still
  win whenever a spawn does inherit them.
- `muse plugins validate` rejects the bundle: the usual cause is an `args` field sneaking back
  into `hooks/hooks.json`, which Muse's import does not support.
- Hook stderr goes to the session debug/trace output (`muse trace` / the session log); the
  script never writes stdout and always exits 0, so it can never block or alter a turn.
- `install.py` reports `muse` not found: run `which muse` (this machine:
  `/Users/lamnt45/.local/bin/muse`) or set `MUSE_BIN`.

## Related

- [NotifyHub](../../../..) — the notification server (repo root)
- [Claude Code hooks](../claude/notifyhub-claude.py) — the port this one mirrors
- [Muse Code hooks guide](../../../../docs/important/muse-code-hooks.md) — install, config, gotchas
- [Agent status guide](../../../../docs/important/agent-status.md) — live waiting cards
- [Session record](../../../../docs/plans/2026/12/14/2026-12-14-muse-code-plugin.md) — discovery trials, errors, and lessons learnt (2026-12-14)
