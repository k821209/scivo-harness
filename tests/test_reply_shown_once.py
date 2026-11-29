"""A reply that was streamed is not printed again when its message arrives.

2026-11-29, a session on a local reasoning model (user: "큐웬은 안그랬는데
여기서는 같은 답을 두번하는듯"). The session's log holds the reply twice, as
two events with byte-identical text: the first created as the text began to
stream, the second 8.3 s later and 47 ms before the turn's result — so the
second was not generated again, it was the finished message printed whole.

The guard against exactly that is `block.text not in self._streamed`, and the
only thing that empties `_streamed` was the end of `_on_assistant`. So some
assistant message arrived between the last delta and the message carrying the
text, and wiped what the deltas had recorded. Claude's own stream never does
that: a block's message arrives as the block closes, before the next block's
deltas. A server that closes its blocks together at the end of the reply
delivers [thinking], then [text], after every delta — and the first of those
two used to cost the second its match.

Inferred, not read: that the message in between carried the thinking block.
The transcript is on the machine the session ran on.
"""
from __future__ import annotations

from types import SimpleNamespace

from scivo_harness.repl import AssistantMessage, Repl, StreamEvent, TextBlock, ThinkingBlock, ToolUseBlock

REPLY = "하이! 수정이에요.\n\n오늘 일정은 못 봤어. 새 요청 있으면 바로 이어서 할게."


class Page:
    """What the control page would be sent."""
    def __init__(self):
        self.events, self._open = [], None

    active = True

    def delta(self, text):
        if self._open is None:
            self.events.append("")
            self._open = len(self.events) - 1
        self.events[self._open] += text

    def end_assistant(self):
        self._open = None

    def tool(self, *_a, **_k):
        self.end_assistant()

    def focus(self, **_k):
        pass


def _session():
    page = Page()
    seam = SimpleNamespace(
        _streamed="", control=page, tool_calls=0, _tool_started={}, _tool_asked={},
        _mark_output=lambda: None, _note_run_home=lambda *_a: None, _watch_runs=lambda: None)
    return seam, page


def _event(kind, **body):
    event = StreamEvent()
    event.event = {"type": kind, **body}
    return event


def _stream(seam, text, step=7):
    for at in range(0, len(text), step):
        Repl._on_stream(seam, _event("content_block_delta",
                                     delta={"type": "text_delta", "text": text[at:at + step]}))


def _message(*blocks):
    message = AssistantMessage()
    message.content = list(blocks)
    return message


def _text(text):
    block = TextBlock()
    block.text = text
    return block


def _thinking():
    block = ThinkingBlock()
    block.thinking = "the user said hi"
    return block


def _tool():
    block = ToolUseBlock()
    block.id, block.name, block.input = "t1", "Bash", {"command": "date"}
    return block


def test_the_incident_thinking_and_text_messages_both_after_the_deltas(capsys):
    seam, page = _session()
    Repl._on_stream(seam, _event("message_start"))
    _stream(seam, REPLY)
    Repl._on_assistant(seam, _message(_thinking()))       # used to wipe what was streamed
    Repl._on_assistant(seam, _message(_text(REPLY)))
    assert capsys.readouterr().out.count("수정이에요") == 1
    assert page.events == [REPLY]


def test_a_message_with_only_a_tool_call_in_between_does_not_cost_the_match_either(capsys):
    seam, page = _session()
    Repl._on_stream(seam, _event("message_start"))
    _stream(seam, REPLY)
    Repl._on_assistant(seam, _message(_tool()))
    Repl._on_assistant(seam, _message(_text(REPLY)))
    assert capsys.readouterr().out.count("수정이에요") == 1
    assert page.events == [REPLY]


def test_claudes_own_order_is_as_it_was(capsys):
    seam, page = _session()
    Repl._on_stream(seam, _event("message_start"))
    Repl._on_assistant(seam, _message(_thinking()))       # the block's message, as the block closes
    _stream(seam, REPLY)
    Repl._on_assistant(seam, _message(_text(REPLY)))
    assert capsys.readouterr().out.count("수정이에요") == 1
    assert page.events == [REPLY]


def test_the_same_words_said_again_in_a_later_reply_are_shown_again(capsys):
    # What is matched is used up: "Done." after one tool call and "Done."
    # after the next are two things the model said.
    seam, page = _session()
    Repl._on_stream(seam, _event("message_start"))
    _stream(seam, "Done.")
    Repl._on_assistant(seam, _message(_text("Done.")))
    Repl._on_assistant(seam, _message(_text("Done.")))    # whole, with no deltas of its own
    assert capsys.readouterr().out.count("Done.") == 2
    assert page.events == ["Done.", "Done."]


def test_a_new_reply_starts_with_nothing_streamed(capsys):
    # A reply whose text never matched what was streamed for it (a server
    # that trims the finished block) must not leave its deltas behind to
    # swallow something a later reply says whole.
    seam, page = _session()
    Repl._on_stream(seam, _event("message_start"))
    _stream(seam, "  ok, and Done. ")
    Repl._on_assistant(seam, _message(_tool()))
    Repl._on_stream(seam, _event("message_start"))
    Repl._on_assistant(seam, _message(_text("Done.")))
    assert capsys.readouterr().out.count("Done.") == 2
    assert page.events[-1] == "Done."


def test_with_no_streaming_at_all_a_reply_is_printed_once(capsys):
    seam, page = _session()
    Repl._on_assistant(seam, _message(_thinking()))
    Repl._on_assistant(seam, _message(_text(REPLY)))
    assert capsys.readouterr().out.count("수정이에요") == 1
    assert page.events == [REPLY]


def test_an_empty_text_block_prints_nothing(capsys):
    seam, page = _session()
    Repl._on_assistant(seam, _message(_text("  \n")))
    assert capsys.readouterr().out == "" and page.events == []
