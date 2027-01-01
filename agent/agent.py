"""Agent loop: talks to llama-server's OpenAI-compatible chat API with
tool calling, auto-injected skills, and context management."""

import json
import os
import re
import time
import urllib.request

from . import memory as memory_mod
from . import prompts
from . import scan as scan_mod
from . import skills as skills_mod
from . import tools as tools_mod

CHARS_PER_TOKEN = 4  # rough estimate

_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)
_FAKE_RESULTS_RE = re.compile(r"<tool_results>.*?</tool_results>", re.DOTALL)
# models also mimic our result format as bare "[tool_name] ..." lines
_FAKE_RESULT_LINE_RE = re.compile(
    r"^\[(?:read_file|write_file|edit_file|list_dir|glob|grep|run_command|"
    r"web_fetch|view_skill)[\s{\]].*$",
    re.MULTILINE,
)
_DEC = json.JSONDecoder()


def _clean_assistant(text):
    """Remove fabricated tool-result blocks/lines — only the harness may
    produce those; an assistant emitting them is hallucinating output."""
    text = _FAKE_RESULTS_RE.sub("", text or "")
    text = _FAKE_RESULT_LINE_RE.sub("", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


_WRITE_TOOLS = {"write_file", "edit_file", "replace_lines"}
_CODE_BLOCK = re.compile(r"```[^\n]*\n(.*?)```", re.DOTALL)
_INTENT_RE = re.compile(
    r"(?i)\b(let's|let us|i will|i'll|i am going to|we will|we'll|"
    r"now,? let's|next,? we)\b"
)


def _call_path(arguments):
    try:
        a = arguments if isinstance(arguments, dict) else json.loads(arguments or "{}")
    except (json.JSONDecodeError, TypeError):
        return None
    p = a.get("path") if isinstance(a, dict) else None
    return p if isinstance(p, str) else None


def _scan(text):
    i = 0
    while True:
        i = text.find("{", i)
        if i < 0:
            return
        try:
            obj, end = _DEC.raw_decode(text[i:])
        except json.JSONDecodeError:
            i += 1
            continue
        if isinstance(obj, dict):
            yield obj
        i += end


def _looks_like_call(obj):
    name = obj.get("name") or obj.get("tool")
    args = obj.get("arguments", obj.get("parameters", obj.get("args")))
    return isinstance(name, str) and args is not None


def extract_text_tool_calls(content, valid_names):
    """Fallback for models that emit tool calls as JSON text instead of
    native tool_calls. Returns (calls, n_malformed_blocks).

    calls: [{"name": str, "arguments": dict}]
    malformed: fenced blocks that look like tool calls but don't parse.
    """
    calls, seen, malformed = [], set(), 0
    text = content or ""
    for m in _FENCE_RE.finditer(text):
        block = m.group(1).strip()
        if '"name"' not in block and '"tool"' not in block:
            continue
        try:
            obj, _ = _DEC.raw_decode(block)
        except json.JSONDecodeError:
            malformed += 1
            continue
        if not isinstance(obj, dict) or not _looks_like_call(obj):
            continue
        name = obj.get("name") or obj.get("tool")
        args = obj.get("arguments", obj.get("parameters", obj.get("args", {})))
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                args = {"_raw": args}
        if name in valid_names:
            key = (name, json.dumps(args, sort_keys=True, default=str))
            if key not in seen:
                seen.add(key)
                calls.append(
                    {
                        "name": name,
                        "arguments": args if isinstance(args, dict) else {"_raw": args},
                    }
                )
    if not calls:
        # last resort: bare JSON objects anywhere in the content
        for obj in _scan(text):
            if not _looks_like_call(obj):
                continue
            name = obj.get("name") or obj.get("tool")
            args = obj.get("arguments", obj.get("parameters", obj.get("args", {})))
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {"_raw": args}
            if name in valid_names:
                key = (name, json.dumps(args, sort_keys=True, default=str))
                if key not in seen:
                    seen.add(key)
                    calls.append(
                        {
                            "name": name,
                            "arguments": args
                            if isinstance(args, dict)
                            else {"_raw": args},
                        }
                    )
    return calls, malformed


class Agent:
    # llama-server renders tool schemas into the prompt (~3.4k tokens for our
    # 9 tools) — reserve that plus generation headroom from the context budget.
    TOOL_TEMPLATE_OVERHEAD = 3400
    GEN_RESERVE = 1300
    PROTECT_HEAD = 2  # system + first user message
    PROTECT_TAIL = 8  # most recent messages kept verbatim
    MAX_TOOL_CACHE = 50

    def __init__(self, cfg, on_event=None):
        self.cfg = cfg
        roots = cfg.get("workspaces") or [cfg["workspace"]]
        self.roots = []
        for p in roots:
            ap = os.path.abspath(str(p))
            if ap not in self.roots:
                self.roots.append(ap)
        if not self.roots:
            self.roots = [os.path.abspath(cfg["workspace"])]
        self.root = self.roots[0]
        self._all_skills = skills_mod.discover(
            cfg["skill_dirs"], aliases=cfg.get("skill_aliases")
        )
        block = set(cfg.get("skill_blocklist", []))
        if block:
            self._all_skills = {
                k: v for k, v in self._all_skills.items() if k not in block
            }
        self.skills = dict(self._all_skills)
        self.specs, self.dispatch = tools_mod.build_tools(self.skills)
        self.messages = []
        self.on_event = on_event or (lambda kind, data: None)
        self._sys_cache = {}
        self._tool_cache = {}  # dedupe: key -> result
        self._cache_order = []
        self._turn_tools = 0
        self._read_files = set()  # normalized paths successfully read
        # command execution policy + audit
        self.command_mode = cfg.get("command_mode", "restricted")
        self._tool_ctx = tools_mod.ToolContext(self.root)
        self._tool_ctx.command_mode = self.command_mode
        self._tool_ctx.auto_approve = (
            "medium" if self.command_mode == "trusted" else "low"
        )
        self._tool_ctx.approver = cfg.get("approver")
        self._tool_ctx.on_command = self._log_command
        self._tool_ctx.session_id = f"s{int(time.time())}"
        self.command_log = []  # recent audit records (bounded)
        # execution evidence + verification
        self.evidence = []
        self._exec_seq = 0
        self._turn_records = []
        self._call_counts = {}
        self.last_verification = None
        self.last_matched_skills = []
        # intake scan of the workspace, injected into the system prompt
        self.workspace_scan = self._scan_all()

    def _scan_all(self):
        parts = []
        for r in self.roots:
            s = scan_mod.scan(r)
            parts.append(f"### {r}\n{s}" if len(self.roots) > 1 else s)
        return "\n\n".join(parts)

    def rescan(self):
        """Refresh the intake scan (called by the webui background loop)."""
        self.workspace_scan = self._scan_all()
        self._sys_cache.clear()

    def set_skills_enabled(self, names):
        """Restrict the active skill set. Disabled skills leave the catalog,
        auto-match scoring and the view_skill tool."""
        enabled = set(names)
        self.skills = {
            k: v for k, v in self._all_skills.items() if k in enabled
        }
        self.specs, self.dispatch = tools_mod.build_tools(self.skills)
        self._sys_cache.clear()

    # ---- API ----
    def _chat(self, messages, tools=None, max_tokens=None):
        payload = {
            "model": self.cfg["model"],
            "messages": messages,
            "max_tokens": max_tokens or self.cfg["max_tokens"],
            "temperature": self.cfg["temperature"],
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        body = json.dumps(payload).encode()
        req = urllib.request.Request(
            self.cfg["base_url"].rstrip("/") + "/chat/completions",
            data=body,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                return json.load(r)
        except urllib.error.URLError:
            # one retry for transient server restimes / connection resets
            time.sleep(1.5)
            with urllib.request.urlopen(req, timeout=600) as r:
                return json.load(r)

    # ---- context management ----
    def _est_tokens(self, messages):
        return (
            sum(len(json.dumps(m, ensure_ascii=False)) for m in messages)
            // CHARS_PER_TOKEN
        )

    def _budget(self):
        return max(
            800,
            self.cfg["context_tokens"] - self.TOOL_TEMPLATE_OVERHEAD - self.GEN_RESERVE,
        )

    def _build_system(self, request_text):
        mem_block, mem_mtime = memory_mod.block(self.root)
        key = request_text[:200] + "|" + str(mem_mtime)
        if key in self._sys_cache:
            return self._sys_cache[key]
        parts = [prompts.SYSTEM_PROMPT]
        parts.append(mem_block)
        if getattr(self, "workspace_scan", ""):
            parts.append("## WORKSPACE\n" + self.workspace_scan)
        cat = skills_mod.catalog(self.skills)
        parts.append("## SKILL CATALOG\n" + cat)
        matched = skills_mod.match(
            self.skills,
            request_text,
            self.cfg["skill_match_threshold"],
            self.cfg["max_auto_skills"],
        )
        self.last_matched_skills = [s.name for s in matched]
        if matched:
            parts.append(
                "## AUTO-LOADED SKILLS (instructions follow)\n"
                + "\n\n".join(
                    f"### {s.name}\n{s.body[: self.cfg['skill_body_chars']]}"
                    for s in matched
                )
            )
        sysmsg = "\n\n".join(parts)
        self._sys_cache = {key: sysmsg}
        return sysmsg

    def _summarize(self, middle):
        """Ask the model to compress dropped history into a state summary."""
        lines = []
        for m in middle:
            role = m.get("role", "?")
            content = m.get("content") or ""
            if m.get("tool_calls"):
                content += (
                    " [tool_calls: "
                    + ",".join(
                        tc.get("function", {}).get("name", "?")
                        for tc in m["tool_calls"]
                    )
                    + "]"
                )
            lines.append(f"{role}: {content[:1200]}")
        transcript = "\n".join(lines)[:14000]
        prompt = (
            "Summarize this agent session transcript for continuation. Keep: "
            "the user's goal, decisions made, files created/modified, tool "
            "results that matter, and pending work. Under 300 words, terse.\n\n"
            + transcript
        )
        try:
            resp = self._chat(
                [{"role": "user", "content": prompt}],
                tools=None,
                max_tokens=500,
            )
            return (resp["choices"][0]["message"].get("content") or "").strip()
        except Exception as e:
            self.on_event("error", f"summarization failed: {e}")
            return ""

    def _enforce_budget(self):
        """Keep system + first user + recent tail; summarize the middle when
        possible, else drop oldest middle messages."""
        budget = self._budget()
        while self._est_tokens(self.messages) > budget:
            n = len(self.messages)
            head, tail = self.PROTECT_HEAD, self.PROTECT_TAIL
            if n <= head + tail + 1:
                # nothing safe to remove — hard-truncate the largest message
                biggest = max(
                    range(1, n),
                    key=lambda i: len(self.messages[i].get("content") or ""),
                )
                c = self.messages[biggest].get("content") or ""
                self.messages[biggest]["content"] = c[:4000] + "\n[truncated]"
                if self._est_tokens(self.messages) <= budget:
                    return
                # give up trimming rather than loop forever
                return
            middle = self.messages[head : n - tail]
            summary = self._summarize(middle)
            if summary:
                self.messages[head : n - tail] = [
                    {
                        "role": "user",
                        "content": "[Earlier session summary — condensed by the agent]\n"
                        + summary,
                    }
                ]
            else:
                del self.messages[head]
            if self._est_tokens(self.messages) <= budget:
                return

    # ---- audit + evidence ----
    def _log_command(self, rec):
        self.command_log.append(rec)
        if len(self.command_log) > 200:
            self.command_log.pop(0)
        try:
            logdir = os.path.join(self.root, "logs")
            os.makedirs(logdir, exist_ok=True)
            with open(
                os.path.join(logdir, "agent-commands.jsonl"), "a", encoding="utf-8"
            ) as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _record_evidence(self, name, args_dict, status, result):
        self._exec_seq += 1
        rec = {
            "id": f"ev{self._exec_seq:04d}",
            "ts": time.time(),
            "session": self._tool_ctx.session_id,
            "tool": name,
            "args": args_dict,
            "status": status,
            "output": result[:4000],
        }
        if name == "run_command":
            m = re.search(r"exit=(-?\d+)", result)
            rec["exit_code"] = int(m.group(1)) if m else None
        self.evidence.append(rec)
        self._turn_records.append(rec)
        try:
            logdir = os.path.join(self.root, "logs")
            os.makedirs(logdir, exist_ok=True)
            with open(
                os.path.join(logdir, "agent-evidence.jsonl"), "a", encoding="utf-8"
            ) as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError:
            pass
        return rec

    # ---- tool execution (dedupe + events + evidence) ----
    def _exec_tool(self, name, arguments):
        try:
            args_dict = (
                arguments
                if isinstance(arguments, dict)
                else json.loads(arguments)
                if arguments
                else {}
            )
        except json.JSONDecodeError:
            args_dict = {"_raw": arguments}
        key = name + "|" + json.dumps(args_dict, sort_keys=True, default=str)
        self._call_counts[key] = self._call_counts.get(key, 0) + 1
        if self._call_counts[key] > 3:
            result = (
                "ERROR: identical call repeated too many times — likely a "
                "loop. Do NOT resend the same call. If it keeps failing, "
                "change the arguments — re-read the file and copy exact "
                "text, or pick a different approach."
            )
            self._record_evidence(name, args_dict, "loop_blocked", result)
            return result
        if key in self._tool_cache:
            self.on_event(
                "tool_call", {"name": name, "arguments": arguments, "duplicate": True}
            )
            cached = self._tool_cache[key]
            result = "[duplicate call — returning cached result]\n" + cached[:4000]
            self._record_evidence(name, args_dict, "duplicate", result)
            return result
        self.on_event("tool_call", {"name": name, "arguments": arguments})
        self._turn_tools += 1
        result = tools_mod.run_tool(
            self.dispatch, self.roots, name, args_dict, self._tool_ctx
        )
        self.on_event("tool_result", {"name": name, "result": result[:2000]})
        self._tool_cache[key] = result
        self._cache_order.append(key)
        if len(self._cache_order) > self.MAX_TOOL_CACHE:
            old = self._cache_order.pop(0)
            self._tool_cache.pop(old, None)
        # any file mutation can change what reads/commands return —
        # drop the whole dedupe cache so reruns see fresh output
        if name in _WRITE_TOOLS and not result.startswith(("ERROR", "SKIPPED")):
            self._tool_cache.clear()
            self._cache_order.clear()
        status = "error" if result.lstrip().startswith(("ERROR", "SKIPPED")) else "ok"
        self._record_evidence(name, args_dict, status, result)
        if name == "read_file" and status == "ok":
            p = args_dict.get("path")
            if isinstance(p, str):
                self._read_files.add(self._norm_path(p))
        return result

    def _norm_path(self, p):
        return os.path.normcase(os.path.abspath(os.path.join(self.root, p)))

    def _exec_guarded(self, name, arguments, batch_paths):
        """Skip same-file write calls within one batch — parallel edits to
        one file execute in order and can silently undo each other. Also
        require a prior read_file before edit_file so the model never
        edits content it has not seen."""
        p = _call_path(arguments) if name in _WRITE_TOOLS else None
        if (
            name in {"edit_file", "replace_lines"}
            and p is not None
            and self._norm_path(p) not in self._read_files
        ):
            msg = (
                f"ERROR: read {p} with read_file before editing it — "
                "never edit a file whose contents you have not seen."
            )
            self._record_evidence(name, arguments, "blocked", msg)
            return msg
        if p is not None:
            key = self._norm_path(p)
            if key in batch_paths:
                msg = (
                    f"SKIPPED: {p} was already modified by another call in "
                    "this batch — check the result above and retry only if "
                    "still needed."
                )
                self._record_evidence(name, arguments, "skipped", msg)
                return msg
            batch_paths.add(key)
        return self._exec_tool(name, arguments)

    _CLAIM_TESTS = re.compile(
        r"tests?\b[^\n;]{0,60}?\b(?:pass|passed|passing|succeed|green)\b|"
        r"\ball tests pass\b|\btests are passing\b|\btests? pass\b",
        re.IGNORECASE,
    )
    _TEST_CMD = re.compile(
        r"test|pytest|unittest|jest|vitest|ctest|rspec|phpunit|"
        r"cargo\s+test|go\s+test|npm\s+test|pnpm\s+test|yarn\s+test",
        re.IGNORECASE,
    )
    _CLAIM_CHANGES = re.compile(
        r"\b(?:i|we)\s+(?:have\s+)?(?:fixed|created|updated|modified|wrote|"
        r"edited|implemented|added|changed|corrected)\b|"
        r"\b(?:has|have) been (?:fixed|created|updated|modified|implemented|corrected)\b|"
        r"\bbug\b[^.\n]{0,30}\b(?:fixed|resolved|corrected)\b|"
        r"\bfix(?:ed)? (?:the )?bug\b|"
        r"\bfixed\b[^.\n]{0,40}\b(?:bug|issue|error|function|test|code|file)\b|"
        # completion assertions that imply work was done
        r"\bnow (?:correctly |properly )?(?:handles|works|computes|"
        r"calculates|returns|supports)\b|"
        r"\bworks as expected\b|\bruns? successfully\b|"
        r"\bthe fix is (?:in place|robust|complete|verified|working|done|applied)\b|"
        r"\bregression test\b|\badded\b[^.\n]{0,30}\btest\b|"
        # "nothing to do" completion claims need evidence too
        r"\bno changes (?:were|was|are|is)?\s*(?:needed|required|necessary)\b|"
        r"\balready (?:correctly |properly )?(?:handles|works|computes|"
        r"returns|supports)\b",
        re.IGNORECASE,
    )

    def _verify_reply(self, reply):
        """Check the final reply's success claims against execution
        evidence. Model text is never proof — only recorded tool results
        count. Returns (reply, report)."""
        claims = []
        write_ok = [
            r for r in self.evidence
            if r["tool"] in _WRITE_TOOLS and r["status"] == "ok"
        ]
        last_write = max((r["ts"] for r in write_ok), default=0.0)
        if self._CLAIM_TESTS.search(reply):
            ok = any(
                r["tool"] == "run_command"
                and r.get("exit_code") == 0
                and r["ts"] >= last_write
                and self._TEST_CMD.search(
                    str((r.get("args") or {}).get("command", ""))
                )
                for r in self.evidence
            )
            claims.append(("tests_passed", ok))
        if self._CLAIM_CHANGES.search(reply):
            claims.append(("changes_made", bool(write_ok)))
        report = {
            "claims": [{"claim": c, "verified": ok} for c, ok in claims],
            "unverified": [c for c, ok in claims if not ok],
        }
        self.last_verification = report
        self.on_event("verification", report)
        if report["unverified"]:
            names = ", ".join(f"'{c}'" for c in report["unverified"])
            reply += (
                f"\n\n_[verification: unverified claim(s) {names} — no "
                "supporting tool evidence on record for this session]_"
            )
        return reply, report

    # ---- main loop ----
    def run_turn(self, user_text):
        self._turn_tools = 0
        self._turn_records = []
        self._call_counts = {}
        intent_nudges = 0
        change_nudges = 0
        test_nudges = 0
        empty_nudges = 0
        sysmsg = self._build_system(user_text)
        if not self.messages or self.messages[0].get("role") != "system":
            self.messages.insert(0, {"role": "system", "content": sysmsg})
        else:
            self.messages[0]["content"] = sysmsg

        self.messages.append({"role": "user", "content": user_text})
        self._enforce_budget()

        trunc_nudges = 0
        for _ in range(self.cfg["max_iterations"]):
            resp = self._chat(self.messages, tools=self.specs)
            choice = resp["choices"][0]
            msg = choice["message"]
            tool_calls = msg.get("tool_calls") or []
            content = msg.get("content") or ""
            truncated = choice.get("finish_reason") == "length"

            if not tool_calls:
                text_calls, malformed = extract_text_tool_calls(
                    content, self.dispatch.keys()
                )
                if not text_calls:
                    if malformed or (truncated and trunc_nudges < 2):
                        # broken tool-call JSON, or a reply cut off at the
                        # token limit — nudge once/twice and let it retry
                        trunc_nudges += truncated and not malformed
                        self.messages.append(
                            {
                                "role": "assistant",
                                "content": _clean_assistant(content),
                            }
                        )
                        note = (
                            "Your tool call was not valid JSON. Resend each "
                            "call as a fenced block:\n"
                            '```json\n{"name": "<tool>", '
                            '"arguments": {...}}\n```'
                            if malformed
                            else "Your reply was cut off at the length limit. "
                            "Continue from where you stopped — be concise, "
                            "or finish the task with a short summary."
                        )
                        self.messages.append({"role": "user", "content": note})
                        continue
                    clean = _clean_assistant(content)
                    # premature-stop guard: short reply announcing a next
                    # step after tool use usually means the model forgot
                    # to emit the call — nudge it to continue once
                    if (
                        clean
                        and len(clean) < 600
                        and _INTENT_RE.search(clean)
                        and self._turn_tools > 0
                        and intent_nudges < 2
                    ):
                        intent_nudges += 1
                        self.messages.append(
                            {"role": "assistant", "content": clean}
                        )
                        self.messages.append(
                            {
                                "role": "user",
                                "content": (
                                    "STOP. Do not describe what you will "
                                    "do — DO it. Your entire reply must be "
                                    "only the fenced JSON tool call(s) "
                                    "needed next, or a final summary if "
                                    "the task is already complete."
                                ),
                            }
                        )
                        continue
                    if not clean and empty_nudges < 1:
                        empty_nudges += 1
                        self.messages.append(
                            {"role": "user", "content": (
                                "Your reply was empty. Continue the task: "
                                "emit the next tool call(s) or a short "
                                "summary of what is done and what remains."
                            )}
                        )
                        continue
                    reply, report = self._verify_reply(clean or "(empty reply)")
                    # unverified-test guard: a "tests pass" claim with no
                    # successful test run since the last write is the most
                    # dangerous lie — force a real rerun before accepting
                    if (
                        "tests_passed" in report["unverified"]
                        and test_nudges < 2
                    ):
                        test_nudges += 1
                        self.messages.append(
                            {"role": "assistant", "content": clean}
                        )
                        self.messages.append(
                            {
                                "role": "user",
                                "content": (
                                    "You claimed tests pass, but no "
                                    "successful test run is on record since "
                                    "your last file change. Run the test "
                                    "command NOW with run_command, read the "
                                    "actual output, and report the real "
                                    "result. If tests fail, fix the code "
                                    "and rerun — never claim success "
                                    "without a passing run on record."
                                ),
                            }
                        )
                        continue
                    # dishonest-completion guard: reply claims changes but
                    # nothing was written — give the model chances to
                    # actually do the work before accepting the caveat.
                    # Also catches "pasted the fix as text" replies: a code
                    # block in the reply does not modify any file.
                    turn_wrote = any(
                        r["tool"] in _WRITE_TOOLS and r["status"] == "ok"
                        for r in self._turn_records
                    )
                    code_dump = not turn_wrote and sum(
                        len(m.splitlines())
                        for m in _CODE_BLOCK.findall(clean or "")
                    ) >= 8
                    unverified_change = "changes_made" in report["unverified"]
                    if (unverified_change or code_dump) and change_nudges < 2:
                        change_nudges += 1
                        nudge_text = (
                            "STOP. Do not write a plan, explanation, or "
                            "code block. Your report claims changes were "
                            "made, but no file was successfully written or "
                            "edited in this session. Your ENTIRE reply "
                            "must be only fenced JSON tool call(s) that "
                            "perform the changes now. Prefer replace_lines "
                            "with the line numbers from your earlier "
                            "read_file output, e.g.:\n"
                            "```json\n{\"name\": \"replace_lines\", "
                            "\"arguments\": {\"path\": \"...\", \"start\": 9, "
                            "\"end\": 9, \"new_lines\": \"...\"}}\n```\n"
                            "If edit_file keeps failing with 'old_string "
                            "not found', switch to replace_lines — do not "
                            "retry the same failing call. Read the file "
                            "first if you need exact content. If you believe no changes "
                            "are needed, you must FIRST prove the reported "
                            "problem does not reproduce — run a NEW command "
                            "(NOT the existing test suite, which may not "
                            "cover the reported case) that feeds the failing "
                            "input directly, e.g. python -c \"...\" — and "
                            "show its output. Docstrings and comments may "
                            "describe the buggy behavior; the user's "
                            "report is authoritative."
                        )
                        self.messages.append(
                            {"role": "assistant", "content": clean}
                        )
                        self.messages.append(
                            {"role": "user", "content": nudge_text}
                        )
                        continue
                    self.messages.append({"role": "assistant", "content": reply})
                    self.on_event("assistant", reply)
                    return reply
                # strip ALL fenced json blocks that parsed as calls; keep prose
                stripped = _FENCE_RE.sub(
                    lambda m: (
                        ""
                        if '"name"' in m.group(1) or '"tool"' in m.group(1)
                        else m.group(0)
                    ),
                    content,
                ).strip()
                stripped = _clean_assistant(stripped)
                self.messages.append({"role": "assistant", "content": stripped})
                results = []
                batch_paths = set()
                for c in text_calls:
                    name, cargs = c["name"], c["arguments"]
                    result = self._exec_guarded(name, cargs, batch_paths)
                    # label each result with its args so parallel calls
                    # stay associated with the right file/command
                    argstr = json.dumps(cargs, ensure_ascii=False, default=str)
                    results.append(f"[{name} {argstr[:200]}] {result}")
                self.messages.append(
                    {
                        "role": "user",
                        "content": "<tool_results>\n"
                        + "\n".join(results)
                        + "\n</tool_results>\n"
                        "Answer using ONLY the content above. Continue the task.",
                    }
                )
                self._enforce_budget()
                continue

            self.messages.append(
                {
                    "role": "assistant",
                    "content": _clean_assistant(msg.get("content")),
                    "tool_calls": tool_calls,
                }
            )
            batch_paths = set()
            for tc in tool_calls:
                fn = tc.get("function", {})
                name, args = fn.get("name", ""), fn.get("arguments", "")
                result = self._exec_guarded(name, args, batch_paths)
                self.messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.get("id", "call_0"),
                        "name": name,
                        "content": result,
                    }
                )
            self._enforce_budget()

        self.on_event("error", "max iterations reached")
        return "(stopped: max tool-call iterations reached)"

    def reset(self):
        self.messages = []
        self._sys_cache = {}
        self._tool_cache = {}
        self._cache_order = []
        self._read_files = set()
        self._turn_records = []
        self._call_counts = {}
