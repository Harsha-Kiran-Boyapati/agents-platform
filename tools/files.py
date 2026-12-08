"""write_file and edit_file: change files without going through shell quoting.

`bash` can write files, but a heredoc breaks on the first line that matches its
delimiter or needs escaping, and rewriting a whole file to change one line costs
the whole file in output tokens every time. These two fix both.

They are built on the sandbox contract's `execute` alone, so they work on every
backend with no new verb: content travels as base64, which has no characters a
shell can misread. An agent gets them by naming them in its `tools` list.
"""
from __future__ import annotations

import base64
import posixpath
import shlex

from harness.tools import ToolResult
import sandbox


def _bad_path(path: str) -> str | None:
    """Paths stay inside the working directory: relative, no climbing out."""
    if not path or path.startswith("/"):
        return "path must be relative to the working directory, e.g. app/src/App.jsx"
    norm = posixpath.normpath(path)
    if norm == "." or norm.startswith(".."):
        return f"path {path!r} leaves the working directory"
    return None


def _write(instance: str, path: str, content: str) -> tuple[str, bool]:
    b64 = base64.b64encode(content.encode()).decode()
    parent = posixpath.dirname(posixpath.normpath(path)) or "."
    return sandbox.backend().execute(
        instance,
        f"mkdir -p {shlex.quote(parent)} && printf %s {b64} | base64 -d > {shlex.quote(path)}")


class WriteFile:
    NAME = "write_file"
    DESCRIPTION = ("Create a file, or replace its whole content. Creates missing "
                   "directories. For a small change to an existing file use edit_file.")
    SCHEMA = {"type": "object",
              "properties": {"path": {"type": "string", "description": "relative path"},
                             "content": {"type": "string", "description": "the full file"}},
              "required": ["path", "content"]}

    def __init__(self, instance: str):
        self.instance = instance

    def run(self, path: str, content: str) -> ToolResult:
        if bad := _bad_path(path):
            return ToolResult(bad, is_error=True)
        out, err = _write(self.instance, path, content)
        if err:
            return ToolResult(f"could not write {path}: {out}", is_error=True)
        return ToolResult(f"wrote {path} ({content.count(chr(10)) + 1} lines)")


class EditFile:
    NAME = "edit_file"
    DESCRIPTION = ("Replace one exact piece of text in a file. old_text must appear "
                   "exactly once: include enough surrounding lines to make it unique. "
                   "Read the file first (cat) so old_text matches character for character.")
    SCHEMA = {"type": "object",
              "properties": {"path": {"type": "string", "description": "relative path"},
                             "old_text": {"type": "string", "description": "text to replace"},
                             "new_text": {"type": "string", "description": "replacement"}},
              "required": ["path", "old_text", "new_text"]}

    def __init__(self, instance: str):
        self.instance = instance

    def run(self, path: str, old_text: str, new_text: str) -> ToolResult:
        if bad := _bad_path(path):
            return ToolResult(bad, is_error=True)
        if not old_text:
            return ToolResult("old_text is empty; use write_file to create a file",
                              is_error=True)
        # read as base64 so the exact bytes survive (execute strips the output);
        # the marker keeps an empty file from reading as "(exit 0, no output)"
        out, err = sandbox.backend().execute(
            self.instance, f"base64 < {shlex.quote(path)} | tr -d '\\n' | sed 's/^/B64:/'; "
                           f"test -f {shlex.quote(path)}")
        if err or "B64:" not in out and out.strip() != "(exit 0, no output)":
            return ToolResult(f"could not read {path}: {out}", is_error=True)
        try:
            text = base64.b64decode(out.split("B64:", 1)[1].strip()).decode() if "B64:" in out else ""
        except Exception:
            return ToolResult(f"{path} is not a text file", is_error=True)
        n = text.count(old_text)
        if n != 1:
            hint = ("not found; cat the file and copy the text exactly" if n == 0
                    else f"found {n} times; include more surrounding lines")
            return ToolResult(f"old_text {hint}", is_error=True)
        out, err = _write(self.instance, path, text.replace(old_text, new_text, 1))
        if err:
            return ToolResult(f"could not write {path}: {out}", is_error=True)
        return ToolResult(f"edited {path}")
