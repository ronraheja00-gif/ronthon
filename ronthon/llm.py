"""Claude through Claude Code, signed in with the owner's own Claude plan. No API key. Typed answers, tool loops, plan limits."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, TypeVar

from pydantic import BaseModel, ValidationError

from . import config, db

T = TypeVar("T", bound=BaseModel)
ANSWER_TIMEOUT = 25 * 60
WINDOWS = {"five_hour": "5-hour", "seven_day": "weekly"}


class PlanLimit(RuntimeError):
    """The plan's allowance is used up, or the share the owner set aside for the agent. Work resumes after the reset."""


class ClaudeDown(RuntimeError):
    """Claude could not be reached or Claude Code failed. Worth trying again later."""


class NotSignedIn(RuntimeError):
    """Claude Code is missing, or not signed in to a Claude plan."""


class LLMError(RuntimeError):
    """Claude answered, but the answer cannot be used."""


def image_block(png: bytes | Path) -> dict:
    data = png.read_bytes() if isinstance(png, Path) else png
    return {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                        "data": base64.standard_b64encode(data).decode()}}


# ---------- Claude Code ----------

def find_claude() -> str | None:
    """The real program. The .cmd wrapper npm makes on Windows garbles arguments, so it is not used."""
    exe = "claude.exe" if sys.platform == "win32" else "claude"
    own = Path.home() / ".local" / "bin" / exe
    return shutil.which(exe) or (str(own) if own.exists() else None)


def _env() -> dict:
    """Without API keys, so that work can never be billed to an API account by accident."""
    drop = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY")
    return {**{k: v for k, v in os.environ.items() if k not in drop}, "CLAUDE_CODE_MAX_OUTPUT_TOKENS": "64000"}


HIDE = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
_seen = {"at": 0.0, "ok": False}


def signed_in(fresh: bool = False) -> bool:
    if db.kv_get("claude_refused") == "1":
        return False  # the status command can say yes although Claude has just said no
    if fresh or time.time() - _seen["at"] > (300 if _seen["ok"] else 10):
        ok, exe = False, find_claude()
        if exe:
            try:
                r = subprocess.run([exe, "auth", "status"], capture_output=True, text=True, encoding="utf-8", timeout=30,
                                   env=_env(), **HIDE)
                ok = bool(json.loads(r.stdout).get("loggedIn"))
            except (OSError, ValueError, subprocess.TimeoutExpired):
                pass
        _seen.update(at=time.time(), ok=ok)
    return _seen["ok"]


class Chat:
    """One conversation. Claude gets no access to files, commands or the owner's settings, only what is sent here."""

    def __init__(self, system: str, *, model: str, effort: str, schema: dict | None = None, search: bool = False):
        exe = find_claude()
        if not exe:
            raise NotSignedIn("Claude Code is not installed")
        self.schema, self.dir = schema, tempfile.TemporaryDirectory(prefix="ronthon-", ignore_cleanup_errors=True)
        prompt = Path(self.dir.name) / "system.txt"
        prompt.write_text(system, "utf-8")
        cmd = [exe, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", "--model", model,
               "--effort", effort, "--system-prompt-file", str(prompt), "--tools", "WebSearch" if search else "",
               "--strict-mcp-config", "--safe-mode", "--no-session-persistence"]
        cmd += ["--allowedTools", "WebSearch"] if search else []
        cmd += ["--json-schema", json.dumps(schema)] if schema else []
        self.err = (Path(self.dir.name) / "errors.txt").open("w+", encoding="utf-8")
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.err, text=True, encoding="utf-8",
                                  cwd=self.dir.name, env=_env(), **HIDE)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.p.kill()
        self.p.wait()
        self.p.stdin = self.p.stdin and self.p.stdin.close()
        self.p.stdout.close()
        self.err.close()
        self.dir.cleanup()

    def send(self, content) -> str | dict:
        """Returns the text, or the structured answer when there is a schema."""
        timer = threading.Timer(ANSWER_TIMEOUT, self.p.kill)
        timer.start()
        refused = None
        try:
            self.p.stdin.write(json.dumps({"type": "user", "message": {"role": "user", "content": content}}) + "\n")
            self.p.stdin.flush()
            for line in self.p.stdout:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if d.get("type") == "system" and d.get("subtype") == "init" and d.get("apiKeySource") not in (None, "none"):
                    raise NotSignedIn("Claude Code is signed in with an API account that bills per use. Sign in with your Claude plan")
                if d.get("type") == "rate_limit_event":
                    refused = remember_use(d.get("rate_limit_info") or {}) or refused
                if d.get("type") == "result":
                    return self._result(d, refused)
        except OSError:
            pass  # the program ended early; its own message says why
        finally:
            timer.cancel()
        self.p.wait(10)
        self.err.seek(0)
        raise self._problem(self.err.read().strip()[-400:] or "Claude Code stopped without an answer", refused)

    def _result(self, d: dict, refused):
        if d.get("is_error"):
            raise self._problem(str(d.get("result") or d.get("errors") or d.get("subtype"))[:400], refused, d.get("api_error_status"))
        if d.get("stop_reason") == "refusal":
            raise LLMError("Claude declined this request")
        if not self.schema:
            return d.get("result") or ""
        if d.get("structured_output") is None:
            raise LLMError("No structured answer came back")
        return d["structured_output"]

    @staticmethod
    def _problem(text: str, refused, code=None) -> Exception:
        low = text.lower()
        if refused or "usage limit" in low or "hit your" in low and "limit" in low:
            return PlanLimit("Claude plan limit reached" + (f" until {clock(refused)}" if refused else ""))
        if code in (401, 403) or any(w in low for w in ("not logged in", "/login", "oauth token", "authentication_error", "invalid api key")):
            db.kv_set("claude_refused", "1")
            return NotSignedIn("Claude needs you to sign in again")
        if "structured" in low or "max_turns" in low:
            return LLMError(text)
        return ClaudeDown(text)


# ---------- plan use ----------

def clock(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%d %b, %H:%M")


def remember_use(info: dict) -> float | None:
    """Stores how full the plan is. Returns the reset time if Claude has just refused more work."""
    use = json.loads(db.kv_get("plan_use", "{}"))
    for name, w in (info.get("unifiedWindows") or {}).items():
        if name in WINDOWS and w.get("utilization") is not None:
            use[name] = {"used": round(w["utilization"] * 100), "resets": w.get("resetsAt") or 0}
    db.kv_set("plan_use", json.dumps(use))
    if info.get("status") == "rejected" and not info.get("isUsingOverage"):
        until = info.get("resetsAt") or time.time() + 3600
        db.kv_set("plan_blocked", until)
        return until
    return None


def plan_use() -> list[dict]:
    """Current use per window, for the dashboard and the limit. A window that has reset counts as unused."""
    use = json.loads(db.kv_get("plan_use", "{}"))
    return [{"name": WINDOWS[k], **v} for k, v in use.items() if v["resets"] > time.time()]


# ---------- what the rest of the app uses ----------

class LLM:
    def __init__(self, cfg: dict, chat=Chat):
        s = cfg["settings"]
        self.model, self.cap, self.chat = s["model"], float(s["max_plan_use"]), chat
        self.saved: Path | None = None

    def check_room(self) -> None:
        """Called before starting something new. Work already begun may finish, or it would never get done on a small plan."""
        blocked = float(db.kv_get("plan_blocked", "0"))
        if blocked > time.time():
            raise PlanLimit(f"Claude plan limit reached until {clock(blocked)}")
        for w in plan_use():
            if w["used"] >= self.cap:
                raise PlanLimit(f"{w['used']}% of your {w['name']} Claude limit is used, and the agent stops at {self.cap:.0f}%. "
                                f"Resets {clock(w['resets'])}")

    def keep_answers(self, folder: Path | None) -> None:
        """While set, answers are saved, so work cut off by a plan limit picks up where it stopped."""
        self.saved = folder
        if folder:
            folder.mkdir(parents=True, exist_ok=True)

    def _one(self, system: str, content, *, effort: str, schema: dict | None = None, search: bool = False):
        key = hashlib.sha256(json.dumps([system, content, schema, self.model], sort_keys=True).encode()).hexdigest()[:32]
        file = self.saved / f"{key}.json" if self.saved else None
        if file and file.exists():
            return json.loads(file.read_text("utf-8"))
        with self.chat(system, model=self.model, effort=effort, schema=schema, search=search) as c:
            out = c.send(content)
        if file:
            file.write_text(json.dumps(out, ensure_ascii=False), "utf-8")
        return out

    def ask(self, purpose: str, system: str, content, schema: type[T], *, search: bool = False, effort: str = "medium") -> T:
        """One question, one validated answer."""
        problem = ""
        for attempt in range(2):
            retry = f"\n\nYour last answer was not usable: {problem}" if problem else ""
            try:
                return schema.model_validate(self._one(system + retry, content, effort=effort, schema=schema.model_json_schema(), search=search))
            except (ValidationError, LLMError) as e:
                problem = str(e)[:600]
        raise LLMError(f"No usable answer for '{purpose}' ({problem})")

    def text(self, purpose: str, system: str, content, *, effort: str = "medium") -> str:
        return self._one(system, content, effort=effort)

    def loop(self, purpose: str, system: str, content, tools: list, run: Callable[[str, dict], tuple[list | str, bool]],
             done: Callable[[], bool], *, max_turns: int = 90, effort: str = "medium") -> None:
        """Tool loop. `run(name, input)` returns (content, failed)."""
        about = "\n".join(f"- {t['name']}: {t['description']}" for t in tools)
        system += (f"\n\nYou act by answering with tool calls. They run in order, and their results come back in the next message.\n{about}")
        calls = [{"type": "object", "properties": {"tool": {"const": t["name"]}, "input": t["input_schema"]},
                  "required": ["tool", "input"], "additionalProperties": False} for t in tools]
        schema = {"type": "object", "properties": {"calls": {"type": "array", "minItems": 1, "items": {"anyOf": calls}}},
                  "required": ["calls"], "additionalProperties": False}
        with self.chat(system, model=self.model, effort=effort, schema=schema) as c:
            for _ in range(max_turns):
                results = []
                for call in c.send(content)["calls"]:
                    if done():
                        break
                    out, failed = run(call["tool"], call["input"])
                    head = f"Result of {call['tool']}{' (did not work)' if failed else ''}:"
                    results += [{"type": "text", "text": f"{head}\n{out}"}] if isinstance(out, str) else [{"type": "text", "text": head}, *out]
                if done():
                    return
                content = results
        raise LLMError(f"'{purpose}' used all {max_turns} turns without finishing")
