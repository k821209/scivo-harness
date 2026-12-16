"""Nothing in this repository is a key, a private key, a phone number or a
person's address.

This repository is public, and a commit is public the moment it is pushed:
there is no export step between the two, as there is for the MCP's public
tree (whose publish script scans what it is about to publish). So the scan is
a test, over every file git tracks.

The rules go by shape, never by a value: a test that named the number or the
address it guards would publish it. A placeholder that has the shape is
allowed by name below, and the list of allowances is itself checked — an
entry that no longer matches anything is an allowance for the next real one.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

SHAPES = {
    "a private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "a service-account key": re.compile(r'"private_key"\s*:\s*"'),
    "a Scivo project key": re.compile(r"\bcsk_[A-Za-z0-9]{20,}"),
    "an AWS key id": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "an Anthropic key": re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}"),
    "a GitHub token": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),
    "a mobile number": re.compile(r"\b01[016789][- .]?\d{3,4}[- .]?\d{4}\b"),
    "an address": re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b"),
}

# Addresses that are nobody's: reserved names, and a host's no-reply.
NOBODYS = re.compile(r"@(?:[A-Za-z0-9.-]+\.)?(?:example\.(?:com|org|net)|[A-Za-z0-9-]+\.example|"
                     r"users\.noreply\.github\.com|noreply\.[a-z.]+|localhost\.[a-z]+)$|^noreply@")

# (file, kind) -> why it is not a leak. Checked below: every entry must still
# match something in that file.
ALLOWED: dict[tuple[str, str], str] = {
    ("pyproject.toml", "an address"): "the author's address in the package metadata, put there on purpose",
}


def _tracked() -> list[Path]:
    out = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z"], capture_output=True, check=True)
    return [ROOT / name for name in out.stdout.decode("utf-8").split("\0") if name]


def _hits() -> tuple[list[tuple[str, str, int]], int]:
    """(file, kind, line) for every match that is not a nobody's address, and
    how many files were read as text."""
    found, read = [], 0
    for path in _tracked():
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue  # a picture, or a file removed in the working tree
        read += 1
        rel = path.relative_to(ROOT).as_posix()
        for kind, shape in SHAPES.items():
            for match in shape.finditer(text):
                if kind == "an address" and NOBODYS.search(match.group(0)):
                    continue
                if kind == "an address" and re.fullmatch(r"[\w.-]+@\d[\w.]*", match.group(0)):
                    continue  # a package pin written name@1.2.3
                found.append((rel, kind, text.count("\n", 0, match.start()) + 1))
    return found, read


def test_the_scan_read_the_repository():
    """A scan that read nothing reports no leak. This one must have read the
    sources and this file."""
    files = _tracked()
    assert len(files) > 100 and ROOT / "tests" / "test_no_leaks.py" in files
    assert _hits()[1] > 100


def test_no_tracked_file_holds_a_key_a_number_or_a_persons_address():
    found, _read = _hits()
    leaks = sorted({(rel, kind, line) for rel, kind, line in found if (rel, kind) not in ALLOWED})
    # The value is not printed: a failing run's log is public too.
    assert not leaks, "\n".join(f"{rel}:{line}: looks like {kind}" for rel, kind, line in leaks)


def test_every_allowance_still_matches_something():
    seen = {(rel, kind) for rel, kind, _line in _hits()[0]}
    stale = sorted(set(ALLOWED) - seen)
    assert not stale, f"allowances with nothing left to allow: {stale}"


@pytest.mark.parametrize("kind, text", [
    ("a private key", "-----BEGIN " + "OPENSSH PRIVATE KEY-----"),
    ("a service-account key", '"private_' + 'key": "-----'),
    ("a Scivo project key", "csk" + "_" + "a1B2" * 6),
    ("an AWS key id", "AKIA" + "ABCDEFGHIJKLMNOP"),
    ("an Anthropic key", "sk-" + "ant-" + "x" * 30),
    ("a GitHub token", "ghp" + "_" + "x" * 36),
    ("a mobile number", "010" + "-0000-" + "0000"),
    ("a mobile number", "010" + "00000000"),
    ("an address", "someone" + "@" + "university.ac.kr"),
])
def test_each_shape_is_found_when_it_is_there(kind, text):
    assert SHAPES[kind].search(f"x = '{text}'")


@pytest.mark.parametrize("text", [
    "user@example.com", "a.b@lab.example", "1234+name@users.noreply.github.com",
    "noreply@anthropic.com", "eval@example.org",
])
def test_a_nobodys_address_is_not_a_persons(text):
    assert NOBODYS.search(text)


@pytest.mark.parametrize("text", ["someone" + "@" + "university.ac.kr", "a" + "@" + "notexample.com",
                                  "x" + "@" + "example.com.evil.io"])
def test_a_persons_address_is_not_a_nobodys(text):
    assert not NOBODYS.search(text)
