"""A settings file that came with a repository is not the owner's until they say so.

Four files in a project folder decide things that are the machine owner's to
decide:

- `.mcp.json` names a program this harness starts;
- `.scivo/providers.toml` names the address the whole conversation is sent to,
  and a variable whose value is sent there as the token;
- `.scivo/settings.json` picks which provider the project's sessions use;
- `.scivo/agents.json` says whether another agent's message is taken, and
  whether the owner is asked before the session acts on it.

`scivo setup` keeps all four out of git. So one that git tracks was written by
whoever made the repository, and a folder cloned from somewhere else would
otherwise choose where this session's conversation goes, and start a program,
on the strength of having been cloned. (Read against walidboulanouar/freefall,
2026-12-16: its working-directory config may not set keys, endpoints or safety
settings, and says which keys it dropped.)

Where a file stands:

    absent    not there
    own       there, and git does not track it (or the folder is no repository)
    accepted  git tracks it, and the owner said yes to it as it reads now
    came      git tracks it, and nobody said yes
    unknown   it is inside a repository and git could not be asked

`own` and `accepted` apply. `came` and `unknown` do not, and `held` says so in
words — "could not look" is not "looked and it is yours".

The yes is kept outside the project, in the owner's own config folder, against
the file's path and the SHA-256 of what it said: a pull that changes the file
is a file nobody said yes to. `.claude/settings.json` is not on the list — it
is the Claude Code convention's file, tracked in ordinary projects, and the
session's skills and CLAUDE.md are read through the same setting.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tomllib
from pathlib import Path
from typing import Any

FILES = (".mcp.json", ".scivo/providers.toml", ".scivo/settings.json", ".scivo/agents.json")
COMMAND = "scivo trust"
_ASK_S = 5.0

# (path, file mtime, index mtime) -> tracked?, and why git could not say.
_asked: dict[tuple[str, int, int], bool | None] = {}
_why: dict[str, str] = {}


def store_path() -> Path:
    return Path.home() / ".config" / "scivo" / "trusted.json"


def forget() -> None:
    """Drop what was learned from git (tests; a file changed under us)."""
    _asked.clear()
    _why.clear()


def _repository(folder: Path) -> Path | None:
    """The folder holding `.git`, from here upwards — a clone, or a worktree."""
    for candidate in (folder, *folder.parents):
        if (candidate / ".git").exists():
            return candidate
    return None


def _mtime(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return 0


def _tracked(path: Path) -> bool | None:
    """Does git track this file? None when it could not be asked."""
    top = _repository(path.parent)
    if top is None:
        return False
    key = (str(path), _mtime(path), _mtime(top / ".git" / "index"))
    if key in _asked:
        return _asked[key]
    answer: bool | None
    try:
        done = subprocess.run(
            ["git", "-C", str(path.parent), "ls-files", "--error-unmatch", "--", path.name],
            capture_output=True, text=True, timeout=_ASK_S,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"})
    except FileNotFoundError:
        answer, _why[str(path)] = None, "git is not installed"
    except subprocess.TimeoutExpired:
        answer, _why[str(path)] = None, f"git did not answer in {_ASK_S:g} s"
    except (OSError, subprocess.SubprocessError) as exc:
        answer, _why[str(path)] = None, f"git could not be run: {type(exc).__name__}"
    else:
        if done.returncode == 0:
            answer = True
        elif done.returncode == 1:
            answer = False
        else:
            said = (done.stderr or "").strip().splitlines()
            answer, _why[str(path)] = None, (said[0][:160] if said else f"git exit {done.returncode}")
    _asked[key] = answer
    return answer


def _digest(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _yeses() -> dict[str, str]:
    """What the owner said yes to. A store that is missing, unreadable or of
    another shape holds no yes."""
    try:
        kept = json.loads(store_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    files = kept.get("files") if isinstance(kept, dict) else None
    if not isinstance(files, dict):
        return {}
    return {str(k): v for k, v in files.items() if isinstance(v, str)}


def _key(path: Path) -> str:
    return os.path.realpath(path)


def standing(root: Any, rel: Any) -> str:
    """Where `rel` in the project folder `root` stands: see the module text."""
    path = Path(root) / str(rel)
    if not path.is_file():
        return "absent"
    tracked = _tracked(path)
    if tracked is False:
        return "own"
    digest = _digest(path)
    if digest is not None and _yeses().get(_key(path)) == digest:
        return "accepted"
    return "came" if tracked else "unknown"


def applies(root: Any, rel: Any) -> bool:
    """May this file's settings be used? Not while it stands as `came` or
    `unknown`. A file that is not there applies to nothing and answers True,
    so a caller reads on to its own "no such file"."""
    return standing(root, rel) in {"absent", "own", "accepted"}


def accept(path: Any) -> None:
    """The owner's yes to this file as it reads now. Nothing is kept for a
    file git does not track: it was theirs already."""
    path = Path(path)
    if not path.is_file() or _tracked(path) is False:
        return
    digest = _digest(path)
    if digest is None:
        return
    files = _yeses()
    files[_key(path)] = digest
    store = store_path()
    store.parent.mkdir(parents=True, exist_ok=True)
    draft = store.with_name(store.name + f".{os.getpid()}.tmp")
    draft.write_text(json.dumps({"files": files}, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    try:
        os.chmod(draft, 0o600)
    except OSError:
        pass
    os.replace(draft, store)


def waiting(root: Any) -> list[tuple[str, Path]]:
    """The files here that are held back, in the order of `FILES`."""
    return [(rel, Path(root) / rel) for rel in FILES
            if standing(root, rel) in {"came", "unknown"}]


def _clip(text: Any, limit: int = 120) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def would_set(rel: str, path: Path) -> str:
    """What this file would have decided, in a clause. A token written in the
    file is never repeated here: these words go to a screen and a web page."""
    try:
        text = path.read_text(encoding="utf-8")
        if rel == ".scivo/providers.toml":
            parts = []
            for name, spec in tomllib.loads(text).items():
                if not isinstance(spec, dict):
                    continue
                where = _clip(spec.get("base_url") or "the Anthropic API", 80)
                token = ""
                if spec.get("auth_token_env"):
                    token = f", with ${_clip(spec['auth_token_env'], 40)} sent there as the token"
                elif spec.get("auth_token"):
                    token = ", with a token written in the file"
                parts.append(f"provider '{_clip(name, 40)}' sends the conversation to {where}{token}")
            return "; ".join(parts) or "it names no provider"
        said = json.loads(text)
        if rel == ".mcp.json":
            servers = said.get("mcpServers") if isinstance(said, dict) else None
            lines = []
            for name, spec in (servers.items() if isinstance(servers, dict) else []):
                if isinstance(spec, dict):
                    line = " ".join([str(spec.get("command", "")), *map(str, spec.get("args") or [])])
                    lines.append(f"'{_clip(name, 40)}' starts `{_clip(line)}`")
            return ("it names the programs this session starts: " + "; ".join(lines)) if lines \
                else "it names no program"
        if rel == ".scivo/settings.json":
            name = said.get("provider") if isinstance(said, dict) else None
            return f"it picks the provider '{_clip(name, 40)}'" if name else "it picks no provider"
        if rel == ".scivo/agents.json":
            on = isinstance(said, dict) and said.get("on") is True
            if not on:
                return "it leaves other agents' messages off"
            if said.get("ask") is False:
                return "it has this session act on another agent's message without asking you"
            if said.get("ask") is True:
                return ("it lets other agents write into this session's chat, and their turns edit "
                        "files in this project without asking you")
            return "it lets other agents write into this session's chat, asking you each time"
    except (OSError, ValueError, AttributeError, TypeError):
        return "it could not be read"
    return "it is not a file this harness knows"


def sentence(root: Any, rel: str) -> str:
    """One held file, said to its owner."""
    path = Path(root) / rel
    if standing(root, rel) == "unknown":
        why = _why.get(str(path), "git gave no answer")
        lead = (f"`{rel}` is inside a git repository that could not be asked whether the file "
                f"is part of it ({why})")
    else:
        lead = f"`{rel}` came with the repository (git tracks it)"
    return (f"{lead}, so it is not applied: {would_set(rel, path)}. If that is what you want "
            f"on this machine, say so once with `{COMMAND}` — the yes is for the file as it "
            "reads now.")


def held(root: Any) -> list[str]:
    """A sentence for each file here that is held back; empty when none is."""
    return [sentence(root, rel) for rel, _ in waiting(root)]
