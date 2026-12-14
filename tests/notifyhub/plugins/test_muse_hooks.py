import importlib.util
import io
import json
import os
from pathlib import Path

PLUGIN_DIR = Path(__file__).resolve().parents[3] / "src" / "notifyhub" / "plugins" / "muse"

import pytest


def load_module(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, PLUGIN_DIR / filename)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


hook = load_module("notifyhub_muse_hook", "notifyhub-muse.py")
install = load_module("notifyhub_muse_install", "install.py")


class TestStatusEvents:
    """status_event(): hook payload -> lifecycle state mapping."""

    def test_stop_idle(self):
        assert hook.status_event({"hook_event_name": "Stop"}) == "idle"

    def test_stop_hook_active_stays_running(self):
        assert (
            hook.status_event({"hook_event_name": "Stop", "stop_hook_active": True})
            is None
        )

    def test_stop_failure_idle(self):
        assert hook.status_event({"hook_event_name": "StopFailure"}) == "idle"

    def test_handled_notification_types_blocked(self):
        for kind in sorted(hook.HANDLED_NOTIFICATION_TYPES):
            assert (
                hook.status_event(
                    {"hook_event_name": "Notification", "notification_type": kind}
                )
                == "blocked"
            )

    def test_unhandled_notification_types_have_no_state(self):
        for kind in ("idle_prompt", "auth_required", "plugin_error"):
            assert (
                hook.status_event(
                    {"hook_event_name": "Notification", "notification_type": kind}
                )
                is None
            )

    def test_prompt_submit_running(self):
        assert hook.status_event({"hook_event_name": "UserPromptSubmit"}) == "running"

    def test_post_tool_use_running(self):
        # Unlike Claude (raw curl refresh), Muse posts the refresh from the
        # python hook, so PostToolUse flips blocked -> running here.
        assert hook.status_event({"hook_event_name": "PostToolUse"}) == "running"

    def test_permission_request_has_no_state(self):
        assert hook.status_event({"hook_event_name": "PermissionRequest"}) is None


class TestPromptStash:
    """UserPromptSubmit stashes the prompt; Stop reads it back for @USER."""

    def test_roundtrip(self, monkeypatch, tmp_path):
        monkeypatch.setenv("NOTIFYHUB_MUSE_PROMPT_DIR", str(tmp_path))
        payload = {"session_id": "ses-1", "prompt": "fix the login bug"}
        hook.stash_prompt(payload)
        assert hook.stashed_prompt(payload) == "fix the login bug"
        hook.clear_stashed_prompt(payload)
        assert hook.stashed_prompt(payload) == ""

    def test_missing_prompt_stashes_nothing(self, monkeypatch, tmp_path):
        monkeypatch.setenv("NOTIFYHUB_MUSE_PROMPT_DIR", str(tmp_path))
        payload = {"session_id": "ses-1"}
        hook.stash_prompt(payload)
        assert hook.stashed_prompt(payload) == ""
        assert list(tmp_path.iterdir()) == []

    def test_unsafe_session_id_stashes_nothing(self, monkeypatch, tmp_path):
        monkeypatch.setenv("NOTIFYHUB_MUSE_PROMPT_DIR", str(tmp_path))
        for session in ("../escape", "with space/x", "", "semi;colon"):
            payload = {"session_id": session, "prompt": "hi"}
            hook.stash_prompt(payload)
            assert hook.stashed_prompt(payload) == ""
        assert list(tmp_path.iterdir()) == []

    def test_sessions_do_not_collide(self, monkeypatch, tmp_path):
        monkeypatch.setenv("NOTIFYHUB_MUSE_PROMPT_DIR", str(tmp_path))
        hook.stash_prompt({"session_id": "ses-a", "prompt": "prompt a"})
        hook.stash_prompt({"session_id": "ses-b", "prompt": "prompt b"})
        assert hook.stashed_prompt({"session_id": "ses-a"}) == "prompt a"
        assert hook.stashed_prompt({"session_id": "ses-b"}) == "prompt b"


class TestNotificationBody:
    def test_stop_with_stash_has_both_excerpts(self, monkeypatch, tmp_path):
        monkeypatch.setenv("NOTIFYHUB_MUSE_PROMPT_DIR", str(tmp_path))
        payload = {
            "hook_event_name": "Stop",
            "session_id": "ses-1",
            "last_assistant_message": "done",
        }
        hook.stash_prompt({**payload, "prompt": "do the thing"})
        body = hook.notification_body(payload)
        assert body == "[#tag:@USER] do the thing\n[#tag:@ASSISTANT] done"

    def test_stop_without_stash_has_assistant_only(self, monkeypatch, tmp_path):
        monkeypatch.setenv("NOTIFYHUB_MUSE_PROMPT_DIR", str(tmp_path))
        body = hook.notification_body(
            {
                "hook_event_name": "Stop",
                "session_id": "ses-1",
                "last_assistant_message": "done",
                "transcript_path": "/nonexistent",
            }
        )
        assert body == "[#tag:@ASSISTANT] done"

    def test_stop_hook_active_is_not_a_completion(self):
        assert (
            hook.notification_body(
                {"hook_event_name": "Stop", "stop_hook_active": True}
            )
            is None
        )

    def test_stop_failure_tag(self):
        body = hook.notification_body(
            {"hook_event_name": "StopFailure", "error": "boom"}
        )
        assert body == "[#muse.error] boom"

    def test_notification_permission_and_question_tags(self):
        perm = hook.notification_body(
            {
                "hook_event_name": "Notification",
                "notification_type": "permission_prompt",
                "message": "run this?",
            }
        )
        assert perm == "[#muse.permission] run this?"
        ques = hook.notification_body(
            {
                "hook_event_name": "Notification",
                "notification_type": "agent_needs_input",
                "message": "which one?",
            }
        )
        assert ques == "[#muse.question] which one?"

    def test_permission_request_tag(self):
        body = hook.notification_body(
            {"hook_event_name": "PermissionRequest", "tool_name": "bash"}
        )
        assert body == "[#muse.permission] Muse Code needs your permission to use bash"


class TestPostStatus:
    def test_posts_to_muse_agent_and_forwards_prompt(self, monkeypatch):
        requests = []

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

        def capture(request, timeout):
            requests.append(request)
            return Response()

        monkeypatch.setattr(hook._DIRECT_OPENER, "open", capture)
        monkeypatch.setenv("NOTIFYHUB_CLI_ENABLED", "true")
        monkeypatch.setenv("NOTIFYHUB_CLI_HOST", "127.0.0.1")
        payload = {
            "hook_event_name": "UserPromptSubmit",
            "session_id": "ses-1",
            "cwd": "/w",
            "prompt": "fix it",
        }
        hook.post_status(payload, "running")
        assert requests[-1].full_url.endswith("/api/status/muse/running")
        assert json.loads(requests[-1].data)["prompt"] == "fix it"


class TestMain:
    """End-to-end main() with network/spawn seams replaced."""

    def run_main(self, monkeypatch, payload):
        monkeypatch.setattr(hook.sys, "stdin", io.StringIO(json.dumps(payload)))
        hook.main()

    @pytest.fixture
    def seams(self, monkeypatch, tmp_path):
        monkeypatch.setenv("NOTIFYHUB_MUSE_PROMPT_DIR", str(tmp_path / "prompts"))
        monkeypatch.setenv("NOTIFYHUB_HEARTBEAT_DIR", str(tmp_path / "hb"))
        monkeypatch.setenv("NOTIFYHUB_CLI_ENABLED", "true")
        calls = {"status": [], "push": [], "heartbeats": []}
        monkeypatch.setattr(
            hook, "post_status", lambda p, s, heartbeat=False: calls["status"].append(s)
        )
        monkeypatch.setattr(
            hook,
            "push",
            lambda msg, cwd, timeout=None, session_id="": calls["push"].append(msg),
        )
        monkeypatch.setattr(hook, "start_heartbeat", lambda p: calls["heartbeats"].append(p))
        return calls

    def test_prompt_submit_stashes_and_starts_heartbeat(self, seams, monkeypatch):
        self.run_main(
            monkeypatch,
            {
                "hook_event_name": "UserPromptSubmit",
                "session_id": "ses-1",
                "cwd": "/w",
                "prompt": "fix it",
            },
        )
        assert seams["status"] == ["running"]
        assert len(seams["heartbeats"]) == 1
        assert seams["push"] == []
        assert hook.stashed_prompt({"session_id": "ses-1"}) == "fix it"

    def test_stop_pushes_stashed_prompt_and_clears(self, seams, monkeypatch):
        hook.stash_prompt({"session_id": "ses-1", "prompt": "fix it"})
        self.run_main(
            monkeypatch,
            {
                "hook_event_name": "Stop",
                "session_id": "ses-1",
                "cwd": "/w",
                "last_assistant_message": "done",
                "stop_hook_active": False,
            },
        )
        assert seams["status"] == ["idle"]
        assert seams["push"] == ["[#tag:@USER] fix it\n[#tag:@ASSISTANT] done"]
        assert hook.stashed_prompt({"session_id": "ses-1"}) == ""

    def test_stop_hook_active_keeps_stash_and_pushes_nothing(self, seams, monkeypatch):
        hook.stash_prompt({"session_id": "ses-1", "prompt": "fix it"})
        self.run_main(
            monkeypatch,
            {
                "hook_event_name": "Stop",
                "session_id": "ses-1",
                "cwd": "/w",
                "last_assistant_message": "partial",
                "stop_hook_active": True,
            },
        )
        assert seams["status"] == []
        assert seams["push"] == []
        assert hook.stashed_prompt({"session_id": "ses-1"}) == "fix it"


class TestBundleLayout:
    def test_manifest(self):
        manifest = json.loads(
            (PLUGIN_DIR / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8")
        )
        assert manifest["name"] == "notifyhub"
        assert manifest["hooks"] == "./hooks/hooks.json"

    def test_hooks_json_matches_muse_import_rules(self):
        data = json.loads((PLUGIN_DIR / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        events = data["hooks"]
        assert set(events) == {
            "Stop",
            "StopFailure",
            "Notification",
            "UserPromptSubmit",
            "PostToolUse",
        }
        for groups in events.values():
            for group in groups:
                for handler in group["hooks"]:
                    assert handler["command"] == "${CLAUDE_PLUGIN_ROOT}/notifyhub-muse.py"
                    # Muse's claude-compatible import rejects the `args` field.
                    assert "args" not in handler
        # Synchronous so the prompt stash lands before the turn runs.
        assert events["UserPromptSubmit"][0]["hooks"][0]["async"] is False
        assert events["Stop"][0]["hooks"][0]["async"] is False
        assert events["PostToolUse"][0]["hooks"][0]["async"] is True


class TestInstaller:
    def test_find_muse_prefers_env(self, monkeypatch):
        monkeypatch.setenv("MUSE_BIN", "/opt/bin/muse")
        assert install.find_muse() == "/opt/bin/muse"

    def test_plugin_id_matches_manifest_name(self):
        manifest = json.loads(
            (PLUGIN_DIR / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8")
        )
        assert install.PLUGIN_ID == manifest["name"]
