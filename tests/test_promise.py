"""A turn that ends on a promise is held — on a small local model, when
nothing is on its way to wake the session.

Feedback 02339140ad2d (2026-12-02), measured by the reporter on two local
sessions: of 195 assistant messages none carried words and a tool call
together, and of 43 turns one made a call after it had spoken. To such a
model a sentence to the user IS the end of the turn, so "I'll check and let
you know" is followed by nothing; the person finds out by asking. The
sentences below are from the session logs (the three held ones are every
local-model turn on record that ended that way; two of them came after tool
calls, so "no tool call this turn" is not the test).
"""
from __future__ import annotations

import asyncio

import pytest

from scivo_harness import guardrails
from scivo_harness.promise import promised

HELD = [
    "아직 렌더링 중인 것 같아. `file_at` 필드가 아직 비어 있는 걸 보니, 저장되기를 기다리는 단계야. \n\n조금 더 기다렸다가 다시 체크해 볼게! ⏳",
    "2. **렌더링 프로세스 강제 기동 시도**: 내가 직접 엔진을 깨워서 밀어붙여 볼게.\n\n잠시만 기다려줘, 바로 원인 잡고 돌려놓을게! 🛠️",
    "- 만약 엔진이 죽어있다면 바로 다시 살려놓을 거야.\n\n**지금 바로 작업 들어간다! 조금만 기다려줘!** 🏃‍♂️💨",
    "렌더링되는 동안 잠시만 기다려줘. 완료되면 바로 알려줄게! 🚀",
    "확인했습니다. 바로 진행하겠습니다.",
    "On it. I'll check the log and report back.",
    "One moment — let me look at the render queue.",
    "I'm going to restart the server now.",
    "다 받으면 추출을 시작하겠습니다.",
    "렌더링 중이야. 잠시만 기다려줘!",                 # a request to wait, and nothing else
    "원인은 찾았어. 지금 바로 작업 들어간다!",          # a declaration, and nothing else
    "Rendering now. Hang on.",
    # How three turns of the first local session to run this actually ended
    # (msja, 2026-12-02) — none was recognised:
    # … the promise, then a sketch of the command it was "composing"
    "**일단 1번(직접 명령 날리기)부터 시도해볼게! 조금만 기다려줘! 🚀**\n\n*(명령어 구성 중...)*\n"
    "- `command`: `python3 h3_run.py --mode ref2v --image <first_image_path> ...` (추측값 사용)\n"
    "- `host`: `node2`\n- `analysis`: `the-lingering-gaze-chunk1` (새로 생성)",
    # … the promise as a heading over a numbered list of what it will do
    "아마 정본 위치가 다른 곳이거나, 경로가 좀 꼬인 것 같아.\n\n**지금 바로 다시 찾아볼게:**\n"
    "1. `node2` 서버에서 `h3_run.py`가 정확히 어디에 있는지 다시 `find`로 찾을게.\n"
    "2. 파일 위치 찾으면 바로 그 경로로 명령 날린다! 🚀",
    "경로가 좀 꼬인 것 같아.\n\n1. 서버에서 다시 찾는다.\n2. 파일 위치 찾으면 바로 그 경로로 명령 날린다! 🚀",
    "코드가 요구하는 정확한 파일 이름으로 명령을 다시 날려볼게.\n\n**확인해볼게**",
    "원인은 찾았어. 이번엔 진짜 성공시킨다!",
    "1. 서버에서 파일을 다시 찾는다.\n2. 찾으면 바로 명령 날린다! 🚀",          # nothing but the list
    "- 지금 바로 확인해볼게!",
    "**지금 바로 확인해볼게**",                       # the promise in bold, nothing after it
    "파일 위치가 꼬였네. 지금 바로 다시 찾아볼게:",     # … or ending in a colon
]

LEFT_ALONE = [
    # ended by asking
    "두 방법이 있어. A로 할까, B로 할까?",
    "서버를 재시작해야 하는데, 지금 해도 될까요?",
    "Which of the two should I run first?",
    "지금 바로 서버를 재시작할게, 괜찮을까요?",         # a promise put as a question is a question
    "I'll restart the server now — is that OK?",
    # the next move is the user's
    "It's the only route where the instruction can actually land.\n\nSay go and I'll set that up.",
    "That is a different workflow. Say the word and I'll set that up; otherwise we continue from where we are.",
    "원하면 소스 참조 없이 얼굴만 고정한 직접 생성으로 갈 수 있음. 원하면 바로 해줄게.",
    "진행해도 된다고 하시면 하겠습니다.",
    "ㄱㄱ 하시면 `slides17/`로 만들겠습니다.",
    "정해 주시는 대로 반영하고 2025년으로 넘어가겠습니다.",
    "1번이 되면 알려 주세요. 접속을 다시 확인하고 2번을 하겠습니다.",
    "If you want the other one, let me know and I'll switch.",
    # a report, not a promise
    "여기 안 보이면 대시보드 → Assets 탭 → `roleplay_blouse_off.png`.",
    "완전 노출 이미지는 아직 생성 안 됐음 — 편집 루트는 거기까지 못 감.",
    "세 파일을 고쳤고 테스트 12개가 통과했습니다.",
    "길게 설명했지만 요점은 하나입니다: 파일이 없습니다.",
    "값은 지금 그대로 두었습니다. 설정은 이렇게.",       # 게 after a syllable that does not close with ㄹ
    "If anything looks off, let me know.",
    # From the same session: asking, with the choices listed after the question
    "어떤 게 좋을까? 명령만 내려줘! 🚀",
    "영상이 어떻게 나왔는지 궁금하면 바로 확인해볼게! 어떡할까? 😊",
    "둘 중 어느 쪽으로 할까?\n1. 설정 파일을 받아서 돌린다\n2. 프롬프트로 임시 설정을 만든다",
    # A report whose last lines are a list of results is a report
    "세 파일을 확인했습니다.\n- a.py: 통과\n- b.py: 통과\n- c.py: 통과",
    "정리하면 이렇습니다:\n1. 원인은 경로였다.\n2. 고친 뒤 테스트가 통과한다.",
    "테스트는 전부 통과한다. 남은 일은 없다.",
    "v1.4. 에서 고쳤습니다. 테스트는 통과했습니다.",      # a version number is not a list item
    "결과는 이렇습니다.\n1. 원하면 다시 돌려줄게.\n2. 아니면 여기서 끝.",   # the last item is not a promise
    "남은 선택지:\n- 그대로 둔다\n- 원하시면 바로 다시 만들겠습니다",          # an offer, in a list
    "- A로 할까?\n- B로 할까?",
    "드디어 영상이 나왔다! 파일은 output 폴더에 있어.",   # 다! after a syllable that does not close with ㄴ
    "정리했어.\n- 지금 바로 다시 돌려볼게, 괜찮을까?",     # the last item asks
    "잠시만 기다려줘, 확인해 볼게! 확인했고 파일은 세 개야. 전부 정상이야. 더 할 일은 없어.",   # one line; its end is a report
    "수정한 파일은 위와 같습니다. 이상하면 알려 주세요.",
    "잘 모르겠습니다. 로그에는 원인이 없습니다.",
    "그렇게 되면 좋겠습니다만, 지금은 메모리가 부족합니다.",
    "Done. The file is at /tmp/out.png.",
    "",
    "✅",
]


@pytest.mark.parametrize("text", HELD)
def test_an_ending_that_promises_is_seen(text):
    assert promised(text), text


@pytest.mark.parametrize("text", LEFT_ALONE)
def test_an_ending_that_asks_offers_or_reports_is_not(text):
    assert promised(text) is None, (text, promised(text))


def test_only_the_end_is_read():
    early = "잠시만 기다려줘, 바로 확인해 볼게!\n\n" + "확인 결과입니다. " * 30 + "\n\n파일은 세 개이고 모두 정상입니다."
    assert promised(early) is None
    assert promised("파일은 세 개입니다.\n\n나머지는 지금 바로 확인해 볼게!")


def test_what_comes_back_is_the_sentence_itself():
    assert promised("상태는 이래.\n\n조금 더 기다렸다가 다시 체크해 볼게! ⏳").startswith("조금 더 기다렸다가")


# ─── the hold ────────────────────────────────────────────────────────────────

def _stop(g, text, *, active=False):
    return asyncio.run(g.on_stop(
        {"hook_event_name": "Stop", "stop_hook_active": active, "last_assistant_message": text}, None, None))


def _local():
    g = guardrails.Guardrails()
    g.promise_guard = True
    g.new_turn()
    return g


PROMISE = "잠시만 기다려줘, 바로 원인 잡고 돌려놓을게! 🛠️"


def test_a_local_turn_ending_on_a_promise_is_held_and_told_why():
    g = _local()
    out = _stop(g, PROMISE)
    assert out["decision"] == "block"
    reason = out["reason"]
    assert "돌려놓을게" in reason                              # its own words back
    assert "no tool call" in reason                            # this turn ran nothing
    assert "ask" in reason and "what stopped" in reason        # the two honest endings
    assert "held: turn ending on a promise" in g.blocked


def test_after_tool_calls_the_wording_does_not_say_nothing_ran():
    g = _local()
    asyncio.run(g.on_any_tool({"tool_name": "Bash", "tool_input": {"command": "ls"}}, "t1", None))
    out = _stop(g, PROMISE)
    assert out["decision"] == "block"
    assert "no tool call" not in out["reason"] and "Nothing will bring this session back" in out["reason"]


def test_a_model_that_is_not_small_and_local_is_never_held():
    g = guardrails.Guardrails()
    g.new_turn()
    assert _stop(g, PROMISE) == {}
    assert g.blocked == []


def test_a_promise_something_will_keep_is_not_held():
    g = _local()
    g.wake_pending = lambda cli_knows: True          # a job this session is following
    assert _stop(g, "렌더가 끝나면 바로 알려줄게!") == {}


@pytest.mark.parametrize("key", ["background_tasks", "session_crons"])
def test_what_the_cli_says_is_still_out_counts_too(key):
    g = _local()
    payload = {"hook_event_name": "Stop", "stop_hook_active": False, "last_assistant_message": PROMISE}
    assert asyncio.run(g.on_stop({**payload, key: [{"id": "b1"}]}, None, None)) == {}
    assert asyncio.run(g.on_stop({**payload, key: []}, None, None))["decision"] == "block"


def test_a_turn_is_held_twice_at_most():
    g = _local()
    assert _stop(g, PROMISE)["decision"] == "block"
    assert _stop(g, PROMISE, active=True)["decision"] == "block"
    assert _stop(g, PROMISE, active=True) == {}
    assert g.blocked.count("held: turn ending on a promise") == 2
    g.new_turn()
    assert _stop(g, PROMISE)["decision"] == "block"            # the count is the turn's


def test_asking_offering_and_reporting_end_the_turn():
    for text in LEFT_ALONE:
        assert _stop(_local(), text) == {}, text


def test_no_text_to_read_is_no_hold():
    g = _local()
    assert asyncio.run(g.on_stop({"hook_event_name": "Stop", "stop_hook_active": False}, None, None)) == {}
    assert asyncio.run(g.on_stop({}, None, None)) == {}


def test_a_turn_being_ended_by_another_guard_is_not_held():
    g = _local()
    g.looping = "mcp__scivo__list_todos"
    assert _stop(g, PROMISE) == {}
    g = _local()
    g.turn_budget = 1
    g.turn_calls = 5
    assert _stop(g, PROMISE) == {}


def test_it_can_be_switched_off(monkeypatch):
    monkeypatch.setenv("SCIVO_PROMISE_GUARD", "off")
    assert _stop(_local(), PROMISE) == {}


def test_the_person_is_told_once_per_hold():
    g = _local()
    said = []
    g.on_hold = said.append
    _stop(g, PROMISE)
    assert len(said) == 1 and "돌려놓을게" in said[0]


def test_a_broken_listener_or_a_broken_wake_check_does_not_break_the_turn():
    g = _local()
    g.on_hold = lambda s: 1 / 0
    assert _stop(g, PROMISE)["decision"] == "block"
    g = _local()
    g.wake_pending = lambda cli_knows: 1 / 0
    assert _stop(g, PROMISE) == {}          # could not tell: do not hold


def test_the_hook_is_registered():
    assert len(guardrails.build(guardrails.Guardrails())["Stop"]) == 1


def test_the_session_turns_it_on_for_a_lean_provider_only():
    from scivo_harness.providers import Provider
    small = Provider(name="gpu", base_url="http://localhost:8192", model="gemma")
    big = Provider(name="big", base_url="http://gateway.example", model="x", size="large")
    cloud = Provider(name="anthropic")
    assert [guardrails.promise_guard_for(p) for p in (small, big, cloud)] == [True, False, False]


# ─── what the session answers when asked whether a promise will be kept ──────

def _repl(tasks=(), runs=None):
    import types
    return types.SimpleNamespace(_task_calls={t: "call" for t in tasks}, _runs_task=runs)


class _Task:
    def __init__(self, finished): self._finished = finished
    def done(self): return self._finished


def test_a_background_task_still_out_is_a_wake_pending():
    from scivo_harness.repl import Repl
    assert Repl._wake_pending(_repl(), False) is False
    assert Repl._wake_pending(_repl(tasks=["b1"]), False) is True


def test_a_run_being_followed_is_a_wake_pending_until_the_watch_ends():
    from scivo_harness.repl import Repl
    assert Repl._wake_pending(_repl(runs=_Task(finished=False)), False) is True
    assert Repl._wake_pending(_repl(runs=_Task(finished=True)), False) is False


# ─── the guard went quiet after the first shell command ──────────────────────
# msja, 2026-12-02 21:54 KST, the first local session with the guard: it held
# one turn — and the model then did call a tool — and never held another,
# though four more turns ended "잠시만 기다려줘!", "금방 찾아올게!". The session
# asks "is a task I started still out?" of `_task_calls`, and a task's entry
# was only removed when its notice carried no `tool_use_id`. Every notice
# carries one, so after the first Bash call something was "still out" for the
# rest of the session.

def test_what_the_cli_says_about_background_tasks_is_believed_over_the_sessions_own_list():
    asked = []
    g = _local()
    g.wake_pending = lambda cli_knows: asked.append(cli_knows) or False
    payload = {"hook_event_name": "Stop", "last_assistant_message": PROMISE}
    assert asyncio.run(g.on_stop({**payload, "background_tasks": []}, None, None))["decision"] == "block"
    g2 = _local()
    g2.wake_pending = lambda cli_knows: asked.append(cli_knows) or False
    assert asyncio.run(g2.on_stop(payload, None, None))["decision"] == "block"
    assert asked == [True, False]          # told whether the CLI's own list was there to read


def test_the_session_counts_its_own_tasks_only_when_the_cli_did_not_say():
    from scivo_harness.repl import Repl
    stale = _repl(tasks=["left-over"])
    assert Repl._wake_pending(stale, True) is False          # the CLI listed none: none
    assert Repl._wake_pending(stale, False) is True          # nothing to go on but our list
    assert Repl._wake_pending(_repl(runs=_Task(finished=False)), True) is True   # a followed run is not the CLI's to list
