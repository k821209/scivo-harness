"""Stub the Claude Agent SDK so the package imports where the SDK is absent.

Any attribute asked of `claude_agent_sdk` or `claude_agent_sdk.types` is a
throwaway class with that name; the two permission results keep the fields
tests read. Installed before any test module imports the package."""
from __future__ import annotations

import sys
import types


def _module(name: str) -> types.ModuleType:
    mod = types.ModuleType(name)
    mod.__path__ = []  # type: ignore[attr-defined]  # a package, so submodules resolve

    def __getattr__(attr: str):
        if attr.startswith("__"):
            raise AttributeError(attr)
        return type(attr, (), {"__init__": lambda self, *a, **k: None})

    mod.__getattr__ = __getattr__  # type: ignore[attr-defined]
    return mod


if "claude_agent_sdk" not in sys.modules or not hasattr(sys.modules["claude_agent_sdk"], "__path__"):
    sdk = _module("claude_agent_sdk")
    sdk_types = _module("claude_agent_sdk.types")

    class PermissionResultAllow:
        def __init__(self, updated_input=None, **kw):
            self.updated_input = updated_input

    class PermissionResultDeny:
        def __init__(self, message="", **kw):
            self.message = message

    sdk_types.PermissionResultAllow = PermissionResultAllow  # type: ignore[attr-defined]
    sdk_types.PermissionResultDeny = PermissionResultDeny  # type: ignore[attr-defined]
    sdk.types = sdk_types  # type: ignore[attr-defined]
    sdk.HookMatcher = lambda *a, **k: None  # type: ignore[attr-defined]
    sys.modules["claude_agent_sdk"] = sdk
    sys.modules["claude_agent_sdk.types"] = sdk_types


import pytest as _pytest


@_pytest.fixture(autouse=True)
def _netlog_to_tmp(tmp_path, monkeypatch):
    """Never the real log. The MCP's netlog defaults to
    ~/.co-scientist/net.log, which exists to answer a question about REAL
    traffic; a test run must not add to it."""
    monkeypatch.setenv("SCIVO_NETLOG_PATH", str(tmp_path / "net.log"))


@_pytest.fixture(autouse=True)
def _yeses_to_tmp(tmp_path, monkeypatch):
    """Never the real store of what the owner said yes to
    (~/.config/scivo/trusted.json): a test must not add a yes to it."""
    from scivo_harness import folder_trust
    monkeypatch.setattr(folder_trust, "store_path", lambda: tmp_path / "trusted-store" / "trusted.json")
    folder_trust.forget()


@_pytest.fixture(autouse=True)
def _no_compaction_window_from_the_session(monkeypatch):
    """A harness session sets CLAUDE_CODE_AUTO_COMPACT_WINDOW for the CLI it
    starts, and the shell of that session — where these tests are run by the
    agent maintaining them — inherits it. A test that asks what a session is
    told at its start then saw "your own window is in force" and failed there
    while passing in CI (2026-12-12, two tests of the routing note). A test
    that wants either variable sets it itself."""
    monkeypatch.delenv("CLAUDE_CODE_AUTO_COMPACT_WINDOW", raising=False)
    monkeypatch.delenv("SCIVO_COMPACT_AT", raising=False)
