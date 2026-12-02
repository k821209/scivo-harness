"""What the briefing tells a session to call, the session has.

The user, 2026-11-29, after the pipeline record learned to say which of its
files are missing: "Gemma4같은 로컬 모델도 알아볼 수 있게 되야함".

Measured from the real tool list: under `full` (40 tools for a local model)
and `video` (35), a local session carried no pipeline tool at all — while the
briefing in front of it said "`get_pipeline(name)` BEFORE running or writing
anything". A Claude session started with `--profile video` was in the same
place. The check for missing files was, besides, an option one had to know to
pass; it is now the first thing in the reply (the MCP's half).
"""
from __future__ import annotations

import re

import pytest

from scivo_harness import preflight, session, toolsets
from tests.test_toolsets import NAMES as _SOME

# The shared list has no pipeline tool in it; a server does.
NAMES = list(dict.fromkeys([*_SOME, "get_pipeline", "list_pipelines", "list_pipeline_versions",
                            "register_pipeline", "register_pipeline_version", "delete_pipeline"]))

CALL = re.compile(r"`([a-z_]+)\(")


def _briefing_calls() -> set[str]:
    """Every tool the pipelines section tells a reader to call, in each of its states."""
    states = [
        {"pipelines": {"count": 1, "pipelines": [{"name": "demo", "for": "x", "latest_version": "1"}]}},
        {"pipelines": {"error": "timed out"}},
        {},                                             # an MCP too old to report an index
    ]
    found: set[str] = set()
    for identity in states:
        found |= set(CALL.findall("\n".join(preflight.pipelines_section(identity))))
    return found


def test_the_briefing_names_tools_and_they_are_the_ones_listed():
    # Derived from the text, so a sentence added to the briefing that sends a
    # session to another tool fails here until that tool is carried too.
    assert _briefing_calls() == set(toolsets.BRIEFED) == {"get_pipeline", "list_pipelines"}


@pytest.mark.parametrize("profile", ["full", "video", "paper", "writing", "pipeline", "video+pipeline", "analysis", "deck"])
def test_a_local_model_has_every_tool_the_briefing_names(profile):
    if profile not in toolsets.PROFILES and "+" not in profile:
        pytest.skip(f"no profile {profile}")
    kit = session.local_kit(tuple(NAMES), profile)
    plan = session.kit_plan(toolsets.plan(NAMES, profile), tuple(NAMES), True)
    for tool in _briefing_calls():
        assert tool in kit and tool in plan.kept, f"{tool} is not in a local {profile} session"


@pytest.mark.parametrize("profile", ["video", "deck", "writing"])
def test_a_claude_session_on_a_narrow_profile_has_them_too(profile):
    if profile not in toolsets.PROFILES:
        pytest.skip(f"no profile {profile}")
    kept = set(toolsets.plan(NAMES, profile).kept)
    assert _briefing_calls() <= kept


def test_they_are_reads_so_a_read_only_session_keeps_them():
    plan = toolsets.plan(NAMES, "video", read_only=True)
    assert set(toolsets.BRIEFED) <= set(plan.kept)


def test_only_the_two_reads_come_along_not_the_registry(profile="full"):
    # Two schemas, not a domain: the reason a local session is cut down at all.
    kit = session.local_kit(tuple(NAMES), "full")
    assert {"get_pipeline", "list_pipelines"} <= kit
    assert not {"register_pipeline", "register_pipeline_version", "delete_pipeline", "list_pipeline_versions"} & kit
    video = set(toolsets.plan(NAMES, "video").kept)
    assert not {"register_pipeline_version", "delete_pipeline"} & video


def test_the_briefing_says_where_the_verdict_is():
    text = "\n".join(preflight.pipelines_section(
        {"pipelines": {"count": 1, "pipelines": [{"name": "demo", "for": "x", "latest_version": "1"}]}}))
    assert "`paths.note` first" in text and "MISSING" in text


# ── GO is a permission, not a job ───────────────────────────────────────────
#
# Feedback 3fbf93a83278 (2026-11-30): a local model on this very order read
# step 5, fetched the start image, and told the user rendering had started.
# Its reasoning: "`render` is already `true`, the system should be handling
# the actual heavy lift." Fifteen minutes on: "it must have entered the
# queue". There is no queue. The step said which rows to generate and never
# said that the reader is the only thing that generates them.

def test_the_video_order_a_local_model_reads_says_who_renders():
    from scivo_harness import prompt
    order = prompt.ORDERS["video"]
    step = order[order.index("5. **When the user says go**"):order.index("6.")]
    assert "permission, not a job" in step
    assert "no queue" in step and "no worker" in step
    assert "YOU run the generator" in step
    assert "only after that command is running" in step
    assert "`next`" in step                       # where the row itself says it
    # Said BEFORE the instruction it was mistaken for: fetching the start image.
    assert step.index("YOU run the generator") < step.index("fetch its start image")


def test_the_video_order_says_where_the_generator_is():
    """Feedback cfd10da11d73 (2026-12-02): the model that now understood it
    had to run the generator went on to say it could not find the config file
    for the video. The command was in a registered pipeline it never opened."""
    from scivo_harness import prompt
    order = prompt.ORDERS["video"]
    assert "generator command is in a registered pipeline" in order
    assert "get_pipeline(name)" in order and "Do not search the disk" in order
    assert order.index("YOU run the generator command") < order.index("get_pipeline(name)")
