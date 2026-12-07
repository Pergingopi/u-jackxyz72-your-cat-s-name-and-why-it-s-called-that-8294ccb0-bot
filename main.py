#!/usr/bin/env python3
"""Your Cat's Name and Why It's Called That — make.fun entry.

Writes one line of plain text to ``$MAKEFUN_OUTPUT_DIR/entry.txt``:
the cat's name, and the real reason behind it.

The name is Tax. He was never invited in — he walked through an
open door one evening, claimed the warmest chair in the house, and
never gave it back. The rent line is the joke and the truth at once:
the human now pays for a house the cat plainly owns.

23 words, 115 characters — inside the bounty's gate (one line,
1-130 characters, about 20 words).

Python 3, standard library only. Deterministic: the same bytes on
every run, in every environment that can run it.
"""

from __future__ import annotations

import argparse
import os
import stat
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass


@dataclass(frozen=True)
class Gate:
    """The bounty gate for /output/entry.txt.

    One line of plain text: the cat's name, and the real reason
    behind it. The brief asks for about 20 words; the hard limit
    is the character cap, enforced before writing and again on
    read-back.
    """

    max_chars: int = 130
    max_words: int = 25
    output_filename: str = "entry.txt"
    staging_prefix: str = ".cats-name-"
    staging_suffix: str = ".tmp"


GATE = Gate()

# The entry: the cat's name, and why it is called that.
# Uninvited arrival, stolen warm chair, rent — three beats that
# escalate from fact to punchline, and every beat is cat behaviour.
ENTRY = (
    "We named him Tax because he moved in uninvited, claimed "
    "the warmest chair, and now I pay rent to live in his house."
)

# Bounty gate: /output/entry.txt must be UTF-8 text of 1 to 130
# characters, not only whitespace; the brief asks for one line and
# about 20 words. The limits live in GATE above.
OUTPUT_FILENAME = GATE.output_filename
STAGING_PREFIX = GATE.staging_prefix
STAGING_SUFFIX = GATE.staging_suffix


class EntryError(ValueError):
    """The entry text, or the output location, fails the gate."""


def check_text(text: str, gate: Gate = GATE) -> str:
    """Enforce the bounty gate on the entry before it is written.

    Single line, printable ASCII, 1-130 characters, 1-25 words, no
    leading or trailing whitespace. Raises EntryError naming the
    exact failure so a bad entry can never land silently.
    """
    if not isinstance(text, str):
        raise EntryError("entry must be text, got %s" % type(text).__name__)
    if text == "":
        raise EntryError("entry is empty")
    if text.strip() == "":
        raise EntryError("entry is only whitespace")
    if text != text.strip():
        raise EntryError("entry has leading or trailing whitespace")
    if len(text) > gate.max_chars:
        raise EntryError(
            "entry is %d characters, over the %d limit"
            % (len(text), gate.max_chars)
        )
    words = text.split()
    if len(words) > gate.max_words:
        raise EntryError(
            "entry is %d words, over the %d limit"
            % (len(words), gate.max_words)
        )
    if any(ch in text for ch in "\n\r\t"):
        raise EntryError("entry must be a single line without tabs")
    if not text.isascii():
        raise EntryError("entry must be plain ASCII text")
    for ch in text:
        code = ord(ch)
        if code < 0x20 or code == 0x7F:
            raise EntryError(
                "entry contains control character U+%04X" % code
            )
    if not text.isprintable():
        raise EntryError("entry contains a non-printable character")
    return text


def output_directory(explicit=None) -> str:
    """Resolve the output directory, defaulting to /output.

    An explicit --output-dir wins; otherwise $MAKEFUN_OUTPUT_DIR is
    read, and unset, empty and whitespace-only values all fall back
    to the default. An existing non-directory, or a directory that
    cannot be created, is a hard error with a clear message.
    """
    if explicit is not None:
        raw = explicit
    else:
        raw = os.environ.get("MAKEFUN_OUTPUT_DIR", "")
    chosen = raw.strip() or "/output"
    if os.path.exists(chosen) and not os.path.isdir(chosen):
        raise EntryError(
            "output path %r exists and is not a directory" % chosen
        )
    try:
        os.makedirs(chosen, exist_ok=True)
    except OSError as exc:
        raise EntryError(
            "cannot create output directory %r: %s" % (chosen, exc)
        ) from exc
    if not os.path.isdir(chosen):
        raise EntryError("output path %r is not a directory" % chosen)
    return chosen


def sweep_stale_staging(out_dir: str) -> int:
    """Remove staging files left by an earlier crashed run.

    Only our own prefix/suffix inside the output directory, only
    regular files (never symlinks), best effort: a file that cannot
    be removed is reported on stderr, never fatal.
    """
    removed = 0
    try:
        names = os.listdir(out_dir)
    except OSError as exc:
        print("warning: cannot list %s: %s" % (out_dir, exc), file=sys.stderr)
        return 0
    for name in names:
        if not (
            name.startswith(STAGING_PREFIX)
            and name.endswith(STAGING_SUFFIX)
        ):
            continue
        path = os.path.join(out_dir, name)
        try:
            if os.path.islink(path) or not os.path.isfile(path):
                continue
            os.unlink(path)
            removed += 1
        except OSError as exc:
            print(
                "warning: cannot remove stale %s: %s" % (name, exc),
                file=sys.stderr,
            )
    return removed


def _fsync_directory(out_dir: str) -> None:
    """Best-effort directory fsync so the rename is durable.

    A failure here must never mask the real outcome of the write,
    so it is only a warning on stderr.
    """
    try:
        dir_fd = os.open(out_dir, os.O_RDONLY)
    except OSError as exc:
        print(
            "warning: cannot open %s for fsync: %s" % (out_dir, exc),
            file=sys.stderr,
        )
        return
    try:
        os.fsync(dir_fd)
    except OSError as exc:
        print(
            "warning: directory fsync failed for %s: %s" % (out_dir, exc),
            file=sys.stderr,
        )
    finally:
        os.close(dir_fd)


@contextmanager
def staged_write(out_dir: str, gate: Gate = GATE):
    """Yield a staging file inside the output directory.

    The staging file lives in the output directory (never in /tmp,
    so the rename never crosses filesystems). On exit the staging
    file is closed and removed if it still exists — the rename in
    publish() moves it away first, so a surviving file means the
    publish failed and nothing half-written is left behind.
    """
    staging = tempfile.NamedTemporaryFile(
        dir=out_dir,
        prefix=gate.staging_prefix,
        suffix=gate.staging_suffix,
        delete=False,
    )
    staging_path = staging.name
    try:
        yield staging, staging_path
    finally:
        try:
            staging.close()
        except OSError:
            pass
        try:
            if os.path.exists(staging_path):
                os.unlink(staging_path)
        except OSError as exc:
            print(
                "warning: cannot remove %s: %s" % (staging_path, exc),
                file=sys.stderr,
            )
        _fsync_directory(out_dir)


def publish(out_dir: str, text: str, gate: Gate = GATE) -> str:
    """Write entry.txt atomically and verify what landed on disk.

    The payload is written in full to the staging file, fsynced,
    chmodded to 0644, then renamed over the target. The target is
    chmodded to 0644 again, read back, and re-validated together
    with its mode — the grader runs as a different user and cannot
    read a 0600 file. The output directory itself is never removed,
    only its staging files.
    """
    payload = (text + "\n").encode("utf-8")
    target = os.path.join(out_dir, gate.output_filename)
    with staged_write(out_dir, gate) as (staging, staging_path):
        view = memoryview(payload)
        while view:
            written = staging.write(view)
            if written == 0:
                raise OSError("short write: wrote 0 bytes")
            view = view[written:]
        staging.flush()
        os.fsync(staging.fileno())
        os.fchmod(staging.fileno(), 0o644)
        staging.close()
        os.replace(staging_path, target)
        os.chmod(target, 0o644)
        with open(target, "rb") as handle:
            landed = handle.read()
        if landed != payload:
            raise EntryError("read-back mismatch")
        check_text(landed.decode("utf-8").rstrip("\n"), gate)
        mode = stat.S_IMODE(os.stat(target).st_mode)
        if mode != 0o644:
            raise EntryError("entry.txt mode is %o, expected 0644" % mode)
        if os.path.exists(staging_path):
            raise EntryError(
                "staging file %s survived the rename" % staging_path
            )
    return target


def write_entry(text: str, out_dir: str, gate: Gate = GATE) -> str:
    """Validate, sweep stale staging files, and publish the entry.

    The single orchestration point for a write: the gate is checked
    before anything touches the disk, stale staging files from a
    crashed run are swept, and publish() verifies the landing.
    Returns the path of the written entry.txt.
    """
    checked = check_text(text, gate)
    stale = sweep_stale_staging(out_dir)
    if stale:
        print(
            "removed %d stale staging file(s)" % stale, file=sys.stderr
        )
    return publish(out_dir, checked, gate)


def parse_args(argv=None):
    """Parse the entrypoint's command-line options.

    --output-dir overrides $MAKEFUN_OUTPUT_DIR for local runs, and
    --print prints the entry instead of writing it, so the line can
    be eyeballed without touching the output directory.
    """
    parser = argparse.ArgumentParser(
        description="Write the cat's name and its story to entry.txt."
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help="write entry.txt here instead of $MAKEFUN_OUTPUT_DIR",
    )
    parser.add_argument(
        "--print",
        action="store_true",
        help="print the entry instead of writing entry.txt",
    )
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    text = check_text(ENTRY)
    if args.print:
        print(text)
        return 0
    out_dir = output_directory(args.output_dir)
    target = write_entry(text, out_dir)
    print(
        "wrote %s (%d words, %d characters)"
        % (target, len(text.split()), len(text))
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
