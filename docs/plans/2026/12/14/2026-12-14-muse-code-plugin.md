# Muse Code plugin: hook port + plugin bundle

**Date**: 2026-12-14
**Status**: Done (live status-card check pending one backend restart, see Limits)

This session record covers two same-day steps: first a README-only note that Muse Code
(`which muse` → `/Users/lamnt45/.local/bin/muse`) could push through the shared CLI, then —
after the user asked for a real plugin — the full Muse port mirroring the Claude Code one.
The CLI-only README subsection written in step one was superseded by the plugin section in
step two; both are recorded here so the history reads honestly.

## Module map

Single-repo change. The only submodule (`__submodules__/confstack`) is not present on disk
and was not touched, so the full log lives here in the parent repo; no submodule copies exist.

| Area | Files |
|---|---|
| `src/notifyhub/plugins/muse/` (new) | `notifyhub-muse.py`, `install.py`, `.claude-plugin/plugin.json`, `hooks/hooks.json`, `README.md` |
| `src/notifyhub/backend/` | `models.py` (`STATUS_AGENTS` += `muse`), `README.md` (watcher enumeration) |
| `src/notifyhub/tui/` | `components/WaitingCards.tsx` (`✦ muse` glyph), `__tests__/WaitingCards.test.tsx` |
| Build/rollout | `Makefile` (`install-plugin-muse` / `remove-plugin-muse`, aggregate `install-plugin`), `local/install-plugin-ssh.ts` (`muse` target) |
| Tests | `tests/notifyhub/plugins/test_muse_hooks.py` (new), `test_machine_labels.py` (`muse` param), `tests/notifyhub/backend/test_status.py` (raw Muse payload shape) |
| Docs | `docs/important/muse-code-hooks.md` (new guide), `agent-status.md`, `plugin-installation.md`, `codex-hooks.md`, `notification-machine-labels.md` enumerations; `README.md`; `src/notifyhub/plugins/README.md` |

## Problem

NotifyHub shipped agent integrations for OpenCode, Claude Code, and OpenAI Codex, but not for
Muse Code. Muse sessions therefore produced no notifications and no live waiting cards.
Request: add Muse support "too" — first documented as CLI-only reachability, then, on the
user's follow-up ("yeah, muse plugin"), as a dedicated plugin on par with `plugins/claude/`.

The unknown was Muse's extension surface: which plugin layouts does the binary accept, which
hook events exist, what do the payloads look like, and how are third-party hooks gated?
Answering that without guessing was most of the session's work.

## Design

Muse speaks a Claude-shaped hook protocol (verified live, evidence below), so the port is the
Claude port with three adaptations:

1. **Bundle layout: claude-compatible, not native.** `.claude-plugin/plugin.json` +
   `hooks/hooks.json`, imported by Muse as family `claude-compatible`. The native
   `.muse-plugin/` manifest (`schemaVersion: 1`, `compat.manifestDir`, `capabilities.hooks`
   command arrays) also validates, but Muse rejects two hook capabilities sharing one source
   file (`duplicate-hook-source`) — the Claude port's single-script-many-events shape would
   need per-event wrapper scripts. The compatible layout allows the single script.
2. **Prompt stash instead of transcript recovery.** Claude's `Stop` handler recovers the user
   prompt from the session transcript. Muse's captured `Stop` payload has
   `transcript_path: null` (headless) and the Muse session log is retained-frame JSONL
   (`record_json` strings inside frame wrappers), not the Claude transcript format.
   `UserPromptSubmit` therefore stashes `prompt` per session
   (`$NOTIFYHUB_MUSE_PROMPT_DIR`, else the plugin data dir Muse exports), and `Stop` reads it
   back for `[#tag:@USER]`. The hook is **synchronous** in `hooks/hooks.json` so the stash
   lands before the turn runs. A `stop_hook_active` stop builds no message and must keep the
   stash (self-caught during implementation, before tests — see Trials).
3. **`PostToolUse` is the python hook, asynchronously.** Claude uses a raw curl one-liner for
   the per-tool `running` refresh; Muse's import runs the script directly, so one mechanism
   (python `post_status`, with the shared `HOST_MODEL` → `HOSTNAME` → hostname label) covers it.

Everything else is parity with Claude: tags `[#muse.error]` / `[#muse.permission]` /
`[#muse.question]`, `POST /api/status/muse/<state>`, the detached `--heartbeat` watcher with
lease files under `/tmp/notifyhub-muse-heartbeat/`, sync `Stop`/`StopFailure` (10s handler /
5s push cap) so headless exits cannot cancel the completion, `NOTIFYHUB_SESSION_ID` stamped
on pushes, and the usual mute rules.

The backend edit the user later asked about ("why do you need to edit the backend?") is one
line: `STATUS_AGENTS` in `backend/models.py` is an allowlist for
`POST /api/status/<agent>/<state>` (`opencode|claude|codex`); without `muse` the live-status
half of the plugin is rejected as an unknown agent. Notifications (`POST /api/notify` via the
CLI) never needed it.

### Installer shape

`plugins/muse/install.py` shells out to the `muse` binary (`$MUSE_BIN`, else PATH, else
`~/.local/bin/muse`): `plugins validate` → `plugins install --scope user` (falling back to
`plugins update notifyhub`) → `plugins approve notifyhub`. Approval is not optional polish:
Muse gates third-party hooks behind per-capability review, and unapproved hooks silently
never fire (observed: echo session ran, `Stop` hook never executed, until approval).
`make install-plugin` gained the muse target; the SSH installer gained a `muse` target that
stages the nested bundle (`.claude-plugin/`, `hooks/`) and registers it remotely only when
the host has the `muse` binary — a note-only skip otherwise, since files alone do nothing
for Muse.

## Changes

- `src/notifyhub/plugins/muse/` (new): `notifyhub-muse.py` (adapted copy of the Claude hook
  script), `hooks/hooks.json` (Stop, StopFailure sync; UserPromptSubmit sync for the stash;
  Notification/PostToolUse async), `.claude-plugin/plugin.json`, `install.py`, `README.md`.
- `src/notifyhub/backend/models.py`: `STATUS_AGENTS` += `"muse"` (the only backend code change).
- `src/notifyhub/tui/src/components/WaitingCards.tsx`: `muse: "✦"` glyph; test added.
- `Makefile`: `install-plugin-muse` / `uninstall-plugin-muse` (`remove-plugin-muse` alias),
  added to `.PHONY` and to the aggregate `install-plugin`.
- `local/install-plugin-ssh.ts`: `muse` agent in `SOURCES` (with nested renames +
  `dirname` mkdir in staging), destinations, help text, and a remote block (copy + chmod +
  installer, note-only when the binary or python3 is absent).
- Tests: new `test_muse_hooks.py` (status mapping incl. PostToolUse→running, prompt-stash
  roundtrip + unsafe-id rejection, notification bodies incl. stash/no-stash, `main()` end-to-end
  with seams stubbed, bundle layout incl. the no-`args` rule, installer binary resolution);
  `test_machine_labels.py` gained the `muse` param; `test_status.py` raw-payload shapes gained Muse.
- Docs: new `docs/important/muse-code-hooks.md`; updated `agent-status.md`,
  `plugin-installation.md`, `codex-hooks.md`, `notification-machine-labels.md`,
  `src/notifyhub/backend/README.md`, `src/notifyhub/plugins/README.md`, and top-level
  `README.md` (Muse plugin subsection replacing the earlier CLI-only note, directory tree,
  aggregate-install comments, `✦ muse` pill mention).

## Verification

- `muse plugins validate src/notifyhub/plugins/muse` → valid, family `claude-compatible`,
  zero diagnostics; capabilities listed Stop/StopFailure/UserPromptSubmit (sync, 10s),
  Notification (matcher), PostToolUse (async), all `${CLAUDE_PLUGIN_ROOT}/notifyhub-muse.py`.
- `make test-backend`: **289 passed, 4 failed** — all 4 failures reproduce identically on a
  clean `HEAD` worktree in this sandbox (3× `test_config.py` reading the real user config's
  funnel/e2e/bark values; 1× machine-label hostname case), i.e. pre-existing environmental
  failures, not regressions. Every touched area passes.
- `make tui-test`: **169 pass, 0 fail** (includes the new muse-glyph test).
  `make tui-typecheck` fails only on untouched files (`ErrorBoundary.test.tsx`,
  `utils.test.ts`, `App.test.tsx`); `WaitingCards.*` is clean.
- `make install-plugin-ssh ARGS="--all --dry-run"` → plan lists 4 integrations including the
  nested muse bundle paths; exit 0.
- Live, isolated probe (`HOME` under `/tmp`): bundle installed, approved, echo-provider host
  session fired `UserPromptSubmit` and `Stop` hooks; payloads captured verbatim (Design).
- Live, real store + running backend (unsandboxed, one approval):
  `make install-plugin-muse` installed and approved `plugin:notifyhub:hook:hook-7da96929536efbf1`;
  two echo turns in `/tmp/muse-plugin-live` each pushed exactly one notification
  (backend count 1 → 2). The user's backend has e2e encryption on, so items are AES-256-GCM
  envelopes (kid `39163466`); decrypted with the config key, both items read
  `[#tag:@USER] muse plugin live check turn` + `[#tag:@ASSISTANT] echo: muse plugin live check turn`
  (the second with `delta` in both excerpts), with `pwd=/private/tmp/muse-plugin-live` and the
  top-level `session_id` stamped by the push CLI.
  Status-card acceptance for `muse` is covered by API tests; live TUI confirmation needs the
  prompted backend restart (running server still had the old allowlist).

## Trials and errors

Discovery probed the installed binary (`~/.local/bin/muse` is a launcher script; the real
binary is `muse-bin-1.4.28-R10562.1` beside it) and scratch bundles under `/tmp` before any
repo edit. The repo workflow gate applied: backend had to be user-started and confirmed
before code changes, so all probing was read-only / `/tmp`-only until confirmation arrived.

1. **Layout discovery by validation errors.** `muse plugins validate` on an empty dir:
   `missing-manifest` — root `plugin.json` with the exact Agent Plugins 1.0.0 `$schema`, or
   exactly one nested `.muse-plugin/`/`.codex-plugin/`/`.claude-plugin/` manifest. Validating
   the existing Claude bundle then failed only on `args` (×3: "foreign hook handler field
   `args` is unsupported") plus presentation-only warnings. Validating the Codex bundle:
   rejected outright ("declares no importable skills yet (hooks/MCP/commands are not imported
   in this phase)" for the codex family) — so the Codex layout is a dead end for Muse hooks.
2. **Native manifest shape, learned one error at a time.** `.muse-plugin/plugin.json` needs
   `schemaVersion: 1`, `compat.manifestDir`, and `capabilities`; hook `timeout` is unsupported
   (output normalizes to `timeout_ms`), and `command` must be an array. A minimal native hook
   (`{id, event, command: ["python3", "notify.py"]}`) then validated.
3. **Event surface.** One bundle with 16 candidate events: only `PermissionDenied`,
   `UserPromptCancellation`, and `StopHook` are unsupported; the other 13 (incl. `Stop`,
   `StopFailure`, `Notification`, `UserPromptSubmit`, `PostToolUse`, `PermissionRequest`)
   validate. Only the five Claude-port events were wired.
4. **Sandbox store writes.** `muse plugins install` in the sandbox failed writing
   `~/.local/share/muse/plugins/.installed.lock` (Operation not permitted). Fix for probing:
   isolated `HOME`/`XDG_*` under `/tmp` — a throwaway store, later also the echo-test harness.
5. **Hook-test fixture format, three errors deep.** `fixture event must be 'Stop' or 'stop'`
   → `fixture must contain 'stdin'` → success only with `{"event": …, "stdin": …}`. A string
   `stdin` is JSON-encoded again before delivery (recorded stdin arrived double-quoted), and
   relative command args resolve against the **workspace cwd**, not the plugin root
   (`python3: can't open file '…/proj2/notify.py'`, exit 2 → hook decision `blocked`).
6. **Plugin-root placeholders don't validate as args.** `["python3", "${PLUGIN_ROOT}/notify.py"]`
   → `missing-capability-path` (the validator treats `.py` args as contained plugin files);
   manifest `shell_command` is unsupported as input. What works: executable command
   `["./notify.py"]` (source_path resolves into the bundle; runtime argv is the cached package
   path, cwd is the workspace). Binary strings confirmed the placeholder/env names
   (`${PLUGIN_ROOT}`, `${PLUGIN_DATA}`, `CLAUDE_PLUGIN_ROOT`, `MUSE_PLUGIN_ROOT`, …).
7. **Approval gate (the silent-failure trap).** Installed ≠ active: `inspect` showed
   `runtime_capabilities[].status: review_needed` and the warning "third-party plugin: hooks
   require review before activation". An echo session before approval produced no hook run at
   all and no error. `muse plugins approve <plugin>:hook:<id>` (or plugin-level, approving all)
   flipped it to `trusted_enabled`; the same echo turn then delivered the real `Stop` payload.
8. **Native one-source-per-hook rule.** Adding `UserPromptSubmit` reusing `notify.py` failed
   validation: `duplicate-hook-source … already used by 'stop'`. Native would need a wrapper
   script per hook; the foreign claude-compatible import accepts the single script with
   generated hook ids (`hook-<hash>`). This, plus payload identity, decided the layout.
9. **Foreign field support.** `timeout` (seconds → `timeout_ms`), `matcher`, and `async`
   import fine; `args` is the only rejected field found. The shipped `hooks.json` therefore
   mirrors Claude's minus `args`.
10. **Real payloads (echo provider, isolated HOME).** `Stop`:
    `{cwd, hook_event_name, last_assistant_message, model, permission_mode, session_id,
    stop_hook_active, transcript_path: null, turn_id}`; `UserPromptSubmit` adds `prompt`
    instead of `last_assistant_message`. Claude-shaped, `transcript_path` null — the direct
    cause of the prompt-stash deviation. The Muse session log (`session.jsonl`) turned out to
    be retained-frame JSONL with nested `record_json` strings, confirming transcript parsing
    would be fragile version-chasing.
11. **Self-caught stash bug (pre-test).** First draft cleared the prompt stash on every
    `Stop`/`StopFailure`, including a `stop_hook_active` stop that builds no message — the
    hook-continued turn would then lose its `@USER` excerpt at the real completion. Fixed by
    clearing only when a message was built; covered by a dedicated `main()` test.
12. **Live-check friction.** (a) Sandbox network is proxy-only: `curl` to the running backend
    timed out, so live verification ran unsandboxed under one approval. (b) With the user's
    e2e encryption on, raw notifications are envelopes — verification needed a count delta
    (1 → 2) plus decryption. (c) `load_key()` alone returned `None` (it does not consult the
    app config; the backend passes the confstack value) — `load_key(_config_key())` resolved
    and decrypted both items. (d) First live `session_id` print looked in the wrong nesting
    (`data.session_id`); the CLI stamps it top-level, which the payload showed on re-read.
13. **Pre-existing failures misread risk.** Full suite showed 4 failures; a clean-`HEAD`
    worktree reproduced all 4 identically (real user config leakage into `test_config.py`,
    sandbox hostname in the machine-label curl case). TUI typecheck errors likewise sit only
    in untouched test files. Same lesson as the heartbeat plan, relearned: baseline first.

## Lessons learnt

- **Validate-driven discovery beats docs for a new plugin runtime.** Every unknown (layouts,
  events, fields, placeholders, fixture shape) was answered by a two-minute probe bundle and
  its diagnostic, in `/tmp`, with zero repo risk. The diagnostics are precise enough to steer
  the next iteration — treat the validator as the spec.
- **Compatibility layouts are ports, not shortcuts.** Muse's claude-compatible import made
  the Claude port nearly mechanical, but its constraints (no `args`, generated hook ids,
  `${CLAUDE_PLUGIN_ROOT}` substitution, phased import of foreign families — codex hooks are
  not imported at all) are load-bearing details, now pinned by tests and the bundle README.
- **An approval gate that fails silent is the worst failure mode.** Installed-but-unapproved
  hooks produced no run and no error. Any installer for a gated runtime must approve in the
  same step and make `review_needed` loud in docs and `--dry-run` output.
- **Cached-snapshot plugins change the dev loop.** Claude/Codex hooks run live from the repo;
  Muse runs the store's cached copy. Edits need update + re-approve, so the installer (not
  the developer's memory) owns that cycle, and the docs say so.
- **Don't parse another tool's transcript format on spec.** Muse's session log is an
  internal retained-frame format; the stash (write at turn start, read at turn end, through
  the plugin's own data dir) is smaller, version-proof, and degrades to assistant-only when
  absent. State that travels with the turn beats state excavated from logs.
- **Echo provider + isolated HOME is a free integration harness.** Real hook firing, real
  payloads, real approval flow — with no API spend and no writes to the user's real store.
  The same trick verifies any future Muse capability before touching `~/.local/share/muse`.
- **With e2e on, "check the API" means decrypt or count deltas.** Envelopes hide exactly the
  fields under test (`session_id`, excerpts); the count delta proved delivery, and
  `load_key(_config_key())` proved content. Note `load_key()` alone does not read app config.

## Limits / future

- **Live waiting cards unverified until backend restart.** The running server still had the
  old `STATUS_AGENTS`; the user was prompted to restart `make backend`. API tests prove the
  endpoint accepts Muse reports; the TUI `✦ muse` card during a real long turn was not yet
  observed live.
- **Permission-flow payloads unproven live.** `Notification`, `PermissionRequest`, and
  `PostToolUse` field names are Claude-assumed behind `.get()` guards (echo turns trigger
  none of them). First real permission prompt in a Muse session is the confirmation moment;
  worst case it degrades to generic permission wording.
- **Foreign-import surface may shift.** The claude-compatible path is explicitly phased
  ("not imported in this phase" for codex hooks). If Muse graduates native-only or changes
  foreign handling, the fallback is the native `.muse-plugin/` manifest plus per-hook wrapper
  scripts — the shape was probed and validates today.
- **The motivating session does not benefit retroactively.** This long-running Muse session
  started before the plugin was installed; hooks load at session start, so its own turns
  never notified. New sessions pick the plugin up automatically.
- Inherited from the Claude port, unchanged: the heartbeat watcher's lease rewrite can in
  principle recreate a lease unlinked in the spawn window (inferred from code reading, not
  observed); the age cap bounds any such orphan.
- SSH rollout to hosts without the `muse` binary stages files but registers nothing (by
  design, note-only). `--dry-run` was exercised; no live SSH host was installed to in this
  session.

Not performed: live Muse session against the restarted backend (status cards), permission-flow
capture, native-manifest variant, SSH-host installation, commit/push (left for review).

