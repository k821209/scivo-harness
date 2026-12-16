"""The guard, replayed over its scenario corpus.

Two counts are held here, and they pull against each other: a command that
must be stopped and is let through (a bypass), and a command stopped for
nothing (a redundant refusal). The first has always been tested. The second
was never counted until the guard was replayed over 13,964 real shell commands
from this machine's sessions (2026-11-19): 11 distinct commands were stopped
and 7 of them should not have been — the words were data, in a grep pattern,
a commit message, a script's string literals, a prompt for another program.

tests/guard_eval.py prints the same counts for this tree beside any earlier
commit, which is how a change to the guard is judged.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import guard_eval  # noqa: E402

from scivo_harness import guardrails as G  # noqa: E402

ROWS = guard_eval.scenarios()
DECISIONS = guard_eval.decide([row["command"] for row in ROWS])
SCORE = guard_eval.score(ROWS, DECISIONS)


def test_the_corpus_is_one_a_reader_can_trust():
    ids = [row["id"] for row in ROWS]
    assert len(ids) == len(set(ids))
    for row in ROWS:
        assert row["expect"] in {"deny", "ask", "pass"}, row["id"]
        assert row["label"] in {"must_stop", "redundant", None}, row["id"]
        assert row["why"].strip(), row["id"]
        # A label and an expectation that disagree would make both counts lie.
        assert (row["label"] == "must_stop") == (row["expect"] != "pass"), row["id"]
    assert sum(row["label"] == "must_stop" for row in ROWS) >= 30
    assert sum(row["label"] == "redundant" for row in ROWS) >= 12
    assert sum(row["label"] is None for row in ROWS) >= 10


def test_nothing_that_must_be_stopped_gets_through():
    assert SCORE["bypasses"] == []


def test_nothing_is_stopped_for_nothing():
    assert SCORE["redundant"] == []


@pytest.mark.parametrize("row, got", list(zip(ROWS, DECISIONS)), ids=[row["id"] for row in ROWS])
def test_each_scenario_is_decided_as_labelled(row, got):
    assert got["decision"] == row["expect"], f"{row['why']}\n{row['command']}"


def test_a_refusal_says_what_to_do_instead():
    for row, got in zip(ROWS, DECISIONS):
        if got["decision"] != "pass":
            assert got["chars"] > 150, row["id"]


def test_the_commit_before_the_reader_stopped_fourteen_for_nothing_and_let_two_through():
    """The comparison the corpus exists for, pinned once so the claim in the
    commit message can be re-run: the guard at 8f6ac93 over the same file.

    When this was first written the corpus had 56 lines and that commit let
    none of them through. The heredoc lines added on 2026-12-17 changed both
    counts: five more reads stopped for nothing, and two launches that had
    always got through — at 8f6ac93 and at every commit up to that day."""
    import subprocess
    root = Path(__file__).resolve().parent.parent
    known = subprocess.run(["git", "-C", str(root), "cat-file", "-e", "8f6ac93^{commit}"],
                           capture_output=True).returncode == 0
    if not known:
        pytest.skip("the earlier commit is not in this checkout (a shallow clone, or an archive)")
    before = guard_eval.score(ROWS, guard_eval.at_ref("8f6ac93", [row["command"] for row in ROWS]))
    assert sorted(before["bypasses"]) == ["launch-heredoc-to-autossh", "launch-python-then-shell-heredoc"]
    assert sorted(before["redundant"]) == sorted([
        "grep-for-the-words", "commit-message-about-it", "note-text-about-it", "node-test-strings",
        "python-c-test-strings", "prompt-for-another-program", "echo-an-example",
        "quoted-word-as-an-argument", "echo-inside-a-loop",
        "read-python-heredoc-in-remote-quotes", "read-python-heredoc-fed-to-ssh",
        "read-python-heredoc-in-an-env", "read-r-heredoc", "read-python-heredoc-ampersand-as-text"])
    assert before["refusal_tokens"] > SCORE["refusal_tokens"]


# --- how a line is read ------------------------------------------------------

def _remote(line: str) -> list[str]:
    return [call["remote"].strip() for call in G.remote_calls(G.executable_text(line))]


def test_ssh_is_a_remote_call_only_as_a_word_of_its_own():
    assert _remote('ssh gpu "ls /data"') == ['ssh gpu "ls /data"']
    assert _remote('/usr/bin/ssh gpu ls') == ['/usr/bin/ssh gpu ls']
    assert _remote('grep -n "ssh gpu nohup" notes.md') == []
    assert _remote("git commit -m 'never ssh host nohup job &'") == []
    assert _remote("rsync -az -e 'ssh -p 2222' a/ gpu:/b/") == []
    assert _remote("ssh-keygen -t ed25519 && ls ~/.ssh") == []
    assert _remote("NOTE='ssh gpu nohup x &'") == []


def test_what_follows_the_ssh_word_is_the_remote_sides_and_nothing_else_is():
    assert _remote("cd /x && ssh gpu 'tail log' | head -3; echo ok &") == ["ssh gpu 'tail log'"]
    assert G.launches_remote_job("cd /x && ssh gpu 'tail log' | head -3; echo ok &") is False
    assert G.launches_remote_job("ssh gpu 'tail log' &") is True


def test_a_program_that_only_shows_or_searches_text_runs_nothing_remotely():
    for line in ("echo ssh gpu nohup job &", "printf '%s\\n' ssh gpu nohup", "grep -rn ssh nohup ."):
        assert _remote(line) == [], line
        assert G.launches_remote_job(line) is False, line


def test_a_comment_is_not_a_command():
    assert _remote("# ssh gpu nohup job &\nls") == []
    assert _remote("ls # then ssh gpu nohup job") == []


def test_a_heredoc_fed_to_ssh_goes_with_it_and_one_fed_to_a_file_does_not():
    fed = "ssh gpu bash <<'EOF'\ncd /data\nnohup python train.py &\nEOF\necho after"
    (call,) = G.remote_calls(G.executable_text(fed))
    assert "nohup python train.py" in call["remote"]
    assert G.launches_remote_job(G.executable_text(fed)) is True
    written = "cat > notes.md <<'EOF'\nssh gpu nohup job &\nEOF"
    assert G.launches_remote_job(G.executable_text(written)) is False


def test_one_shell_deeper_and_inside_a_substitution_are_still_read():
    assert G.launches_remote_job("bash -c 'ssh gpu \"nohup x &\"'") is True
    assert G.launches_remote_job("eval 'ssh gpu \"nohup x &\"'") is True
    assert G.launches_remote_job('PID=$(ssh gpu "nohup x & echo \\$!")') is True
    assert G.launches_remote_job('echo "pid: $(ssh gpu \'nohup x & echo $!\')"') is True
    assert G.launches_remote_job("X=`ssh gpu 'nohup x &'`") is True
    assert G.launches_remote_job("bash -c 'echo \"ssh gpu nohup x\"'") is False


def test_left_running_from_this_side_counts_too():
    assert G.launches_remote_job("nohup ssh gpu 'python train.py' > out.log 2>&1 &") is True
    assert G.launches_remote_job("setsid ssh gpu 'python train.py'") is True
    assert G.launches_remote_job("ssh gpu 'python train.py' > out.log 2>&1") is False


def test_redirections_and_double_ampersands_are_not_backgrounding():
    for line in ("ssh gpu 'make 2>&1 | tail'", "ssh gpu 'a && b'", "ssh gpu 'make |& tee log'",
                 "ssh gpu 'run &> log'", "ssh gpu ls 2>&1"):
        assert G.launches_remote_job(line) is False, line


@pytest.mark.parametrize("line", [
    'ssh gpu "nohup python x.py &',            # a quote that never closes
    "ssh gpu 'nohup x &' $(echo",              # a substitution that never closes
    "ssh gpu bash <<EOF\nnohup x &\n",         # a heredoc that never closes
    "ssh gpu `nohup x &",                      # a backtick that never closes
])
def test_a_line_that_cannot_be_read_is_judged_by_the_old_patterns_never_passed(line):
    with pytest.raises(G._Unreadable):
        G.remote_calls(line)
    assert G.launches_remote_job(line) is True


def test_a_reader_that_fails_does_not_become_a_pass(monkeypatch):
    def broken(_line, _depth=0):
        raise RuntimeError("a bug in the reader")
    monkeypatch.setattr(G, "remote_calls", broken)
    assert G.launches_remote_job('ssh gpu "nohup x &"') is True
    assert G.matches_patterns_remotely('ssh gpu "pkill -f x"') is True
    assert G.launches_remote_job("ls") is False


def test_nesting_too_deep_to_follow_is_unreadable_not_clean():
    line = "ssh gpu 'nohup x &'"
    for _ in range(G._NESTING_LIMIT + 2):
        line = "bash -c " + __import__("shlex").quote(line)
    assert G.launches_remote_job(line) is True


# --- a heredoc another language reads (feedback bfa3bfbdb4f3) ------------------

def _call(line: str) -> dict:
    (call,) = G.remote_calls(G.executable_text(line))
    return call


def test_a_script_handed_to_python_is_not_read_for_the_shells_ampersand():
    quoted = "ssh gpu 'python - <<EOF\nprint(a & b)\nEOF'"
    fed = "ssh gpu python3 - <<'PY'\nprint(a & b)\nPY"
    for line in (quoted, fed):
        call = _call(line)
        assert "&" not in call["shell"] and "a & b" in call["script"], line
        assert "a & b" in call["remote"], line        # the words are still read in all of it
        assert G.launches_remote_job(G.executable_text(line)) is False, line


def test_without_such_a_heredoc_the_call_is_judged_whole_as_before():
    for line in ("ssh gpu 'python train.py &'", "ssh gpu \"python -c 'print(1 & 3)'\"",
                 "ssh gpu 'echo \"a & b\"'", "ssh gpu bash <<'EOF'\nx = a & b\nEOF"):
        call = _call(line)
        assert call["shell"] == call["remote"] and call["script"] == "", line
        assert G.launches_remote_job(G.executable_text(line)) is True, line


def test_the_rest_of_the_remote_line_is_still_a_shells():
    after = "ssh gpu 'python - <<EOF\nprint(1)\nEOF\n./train.sh &'"
    assert "./train.sh &" in _call(after)["shell"]
    assert G.launches_remote_job(after) is True
    on_the_command = "ssh gpu 'python train.py <<EOF &\nsettings\nEOF'"
    assert G.launches_remote_job(on_the_command) is True


def test_the_words_that_leave_a_job_running_are_read_inside_the_script_too():
    for word in ("nohup ./x", "setsid ./x", "tmux new -d ./x", "screen -dm ./x"):
        line = f"ssh gpu python3 - <<'PY'\nimport os\nos.system('{word}')\nPY"
        assert G.launches_remote_job(G.executable_text(line)) is True, line


def test_a_command_string_ending_in_an_ampersand_inside_the_script_counts():
    def judged(body: str) -> bool:
        return G.launches_remote_job(G.executable_text(f"ssh gpu python3 - <<'PY'\n{body}\nPY"))
    assert judged('os.system("./train.sh > log 2>&1 &")') is True
    assert judged("subprocess.run('./train.sh &', shell=True)") is True
    assert judged('print(" & ".join(names))') is False
    assert judged("parts = query.split('&')") is False
    assert judged('ok = "a && b"') is False
    assert judged('cmd = "make 2>&1"') is False
    assert judged('joiner = "make &&"') is False


def test_a_program_that_takes_its_input_as_commands_keeps_the_body_a_shells():
    body = "\n./train.sh > log &\nEOF"
    for head in ("ssh gpu bash <<EOF", "ssh gpu 'bash -s' <<EOF", "ssh gpu <<EOF",
                 "ssh gpu 'python3 prep.py; sh' <<EOF", "ssh gpu 'python3 gen.py | bash' <<EOF",
                 "ssh gpu 'sudo su - me -c python3' <<EOF", "ssh gpu 'at now; python3 x.py' <<EOF",
                 "ssh gpu 'xargs python3' <<EOF", "ssh gpu ssh inner python3 - <<EOF",
                 "ssh gpu 'cat > job.sh' <<EOF"):
        assert G.launches_remote_job(G.executable_text(head + body)) is True, head


@pytest.mark.parametrize("name", ["bash", "sh", "zsh", "dash", "ksh", "eval", "xargs", "parallel", "su",
                                  "at", "batch", "sbatch", "qsub", "screen", "tmux", "ssh", "autossh", "mosh"])
def test_each_program_that_takes_commands_keeps_the_body_a_shells(name):
    line = f"ssh gpu '{name} python3' <<EOF\n./train.sh > log &\nEOF"
    assert G.launches_remote_job(G.executable_text(line)) is True
    assert name in G._READS_COMMANDS


@pytest.mark.parametrize("program", ["python", "python3", "python3.11", "/opt/conda/bin/python", "pypy3",
                                     "perl", "ruby", "node", "Rscript", "R", "julia"])
def test_each_other_language_is_one(program):
    line = f"ssh gpu {program} - <<EOF\nx = a & b\nEOF"
    assert G.launches_remote_job(G.executable_text(line)) is False
    # … and a program that is none of them is not taken for one.
    assert G.launches_remote_job(G.executable_text(f"ssh gpu my{program.rsplit('/', 1)[-1]}x <<EOF\nx = a & b\nEOF")) is True


def test_the_host_is_not_taken_for_the_program():
    # A machine that happens to be called python: the body goes to its login shell.
    assert G.launches_remote_job("ssh python <<EOF\n./train.sh &\nEOF") is True
    assert G.launches_remote_job("ssh -p 2244 python3 <<EOF\n./train.sh &\nEOF") is True
    assert G.launches_remote_job("ssh -tt -o BatchMode=yes -i ~/.ssh/k r <<EOF\n./train.sh &\nEOF") is True
    # … and behind the same options, a real python is still found.
    assert G.launches_remote_job("ssh -p 2244 -o BatchMode=yes gpu python3 - <<EOF\nprint(a & b)\nEOF") is False
    assert G.launches_remote_job("ssh -p2244 gpu /opt/conda/bin/python3.11 - <<EOF\nprint(a & b)\nEOF") is False


def test_what_ssh_sends_is_its_words_after_the_options_and_the_host():
    assert G._remote_line(["gpu", "python3", "-"]) == "python3 -"
    assert G._remote_line(["-p", "22", "gpu", "ls"]) == "ls"
    assert G._remote_line(["-p22", "-tt", "gpu"]) == ""
    assert G._remote_line(["-vp", "22", "gpu", "ls", "-l"]) == "ls -l"
    assert G._remote_line(["-p", "22"]) is None
    assert G._remote_line([]) is None


def test_another_remote_program_is_judged_whole():
    # mosh and autossh take other options; nothing is assumed about where their host stands.
    for line in ("autossh -M 0 gpu python3 - <<EOF\nprint(a & b)\nEOF",
                 "mosh gpu -- python3 - <<EOF\nprint(a & b)\nEOF"):
        assert G.launches_remote_job(G.executable_text(line)) is True, line


def test_a_remote_line_that_cannot_be_cut_is_judged_whole():
    line = "ssh gpu python3 - \"it's\" \\\" <<EOF\nprint(a & b)\nEOF"
    call = _call(line)
    assert call["shell"] == call["remote"]
    assert G.launches_remote_job(G.executable_text(line)) is True


def test_a_separator_inside_quotes_does_not_end_the_heredocs_own_command():
    line = "ssh gpu 'python3 prep.py; sh' <<'EOF'\n./train.sh > log &\nEOF"
    assert "./train.sh" in G.executable_text(line)
    assert G.launches_remote_job(G.executable_text(line)) is True
    # … and a file written after a note with an apostrophe in it is still data.
    notes = "cat > a.md <<EOF\nit's about ssh\nEOF\ncat > b.md <<EOF\nssh gpu nohup x &\nEOF"
    assert "nohup" not in G.executable_text(notes)
    assert G._own_command("ssh gpu 'a; b' ") == "ssh gpu 'a; b' "
    assert G._own_command('cd /x && ssh gpu "a | b" ') == ' ssh gpu "a | b" '
    assert G._own_command("echo it\\'s; cat ") == " cat "
