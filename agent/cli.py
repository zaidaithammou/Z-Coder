"""Codex-like interactive CLI for the local agent.

Usage:
    python -m agent [--base-url URL] [--model NAME] [--workspace DIR]

Slash commands:
    /quit or /exit     leave
    /clear             reset conversation
    /save              persist conversation to agent_sessions/
    /resume [file]     restore latest (or named) saved session
    /sessions          list saved sessions
    /skills            list discovered skills
    /skill <name>      print a skill's description + load hint
    /model [name]      show or change model
    /mode [restricted|trusted]  show or set run_command execution mode
    /status            show config + context estimate
    /security          command policy, mode, recent blocks/violations
    /tools             list available tools + workspace
    /history           recent tool executions (from evidence records)
    /verify            verification status of the last agent reply
    /diagnostics       model/server/context/skills/evidence overview
    /transcript on|off toggle JSONL event log to logs/agent-events.jsonl
    /help              this list
"""

import argparse
import json
import os
import sys
import time

for stream in (sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from . import config as cfgmod
from . import session as session_mod
from .agent import Agent


def _event_printer(kind, data):
    if kind == "tool_call":
        try:
            import json

            args = (
                json.loads(data["arguments"])
                if isinstance(data["arguments"], str)
                else data["arguments"]
            )
            brief = {k: (str(v)[:80]) for k, v in (args or {}).items()}
            print(f"  \033[36m⚙ {data['name']}\033[0m {brief}")
        except Exception:
            print(f"  \033[36m⚙ {data['name']}\033[0m")
    elif kind == "tool_result":
        r = data["result"].replace("\n", " ")[:160]
        print(f"  \033[90m→ {data['name']}: {r}\033[0m")
    elif kind == "error":
        print(f"\033[31m! {data}\033[0m")
    # "assistant" final text is printed by caller


def main(argv=None):
    ap = argparse.ArgumentParser(prog="zcoder", description="Z Coder — local agentic CLI")
    ap.add_argument("--base-url", default=None)
    ap.add_argument("--model", default=None)
    ap.add_argument("--workspace", default=None)
    ap.add_argument("--context", type=int, default=None, dest="context_tokens")
    ap.add_argument("--max-tokens", type=int, default=None)
    args = ap.parse_args(argv)

    cfg = cfgmod.load_config(
        {
            "base_url": args.base_url,
            "model": args.model,
            "workspace": args.workspace,
            "context_tokens": args.context_tokens,
            "max_tokens": args.max_tokens,
        }
    )

    transcript_on = {"v": False}
    transcript_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "logs",
        "agent-events.jsonl",
    )

    def on_event(kind, data):
        _event_printer(kind, data)
        if transcript_on["v"]:
            try:
                os.makedirs(os.path.dirname(transcript_path), exist_ok=True)
                with open(transcript_path, "a", encoding="utf-8") as f:
                    f.write(
                        json.dumps(
                            {"ts": time.time(), "kind": kind, "data": data},
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
            except OSError:
                pass

    def approve(risk, reasons, cmd):
        print(f"  \033[33m⚠ run_command [{risk}]\033[0m {cmd[:140]}")
        for r in reasons[:4]:
            print(f"    - {r}")
        if risk == "critical":
            print("    CRITICAL risk — refuse unless you are certain.")
        try:
            ans = input("  allow? [y/N] ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return False
        return ans in ("y", "yes")

    cfg["approver"] = approve
    agent = Agent(cfg, on_event=on_event)
    print(f"Z Coder — model={cfg['model']} api={cfg['base_url']}")
    print(f"workspace={agent.root}")
    print(
        f"skills={len(agent.skills)} discovered — /skills to list, /help for commands\n"
    )

    while True:
        try:
            line = input("\033[32myou>\033[0m ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not line:
            continue
        if line.startswith("/"):
            cmd, _, rest = line.partition(" ")
            cmd = cmd.lower()
            if cmd in ("/quit", "/exit"):
                break
            if cmd == "/clear":
                agent.reset()
                print("(conversation cleared)")
            elif cmd == "/skills":
                for name in sorted(agent.skills):
                    s = agent.skills[name]
                    print(
                        f"  {name}: {s.description.splitlines()[0][:100] if s.description else ''}"
                    )
            elif cmd == "/skill":
                s = agent.skills.get(rest.strip())
                if s:
                    print(f"{s.name}: {s.description}\n(path: {s.path})")
                else:
                    print("unknown skill — try /skills")
            elif cmd == "/model":
                if rest.strip():
                    cfg["model"] = rest.strip()
                    print(f"model -> {cfg['model']}")
                else:
                    print(f"model = {cfg['model']}")
            elif cmd == "/mode":
                new = rest.strip().lower()
                if new in ("restricted", "trusted"):
                    agent.command_mode = new
                    agent._tool_ctx.command_mode = new
                    agent._tool_ctx.auto_approve = (
                        "medium" if new == "trusted" else "low"
                    )
                    print(
                        f"command mode -> {new} "
                        f"(auto-approve: {agent._tool_ctx.auto_approve}+, "
                        "all commands logged)"
                    )
                else:
                    print(
                        f"command mode = {agent.command_mode} "
                        f"(auto-approve: {agent._tool_ctx.auto_approve}+) — "
                        "/mode restricted|trusted to change"
                    )
            elif cmd == "/status":
                est = agent._est_tokens(agent.messages) if agent.messages else 0
                print(
                    f"api={cfg['base_url']} model={cfg['model']} "
                    f"ctx~{est}/{cfg['context_tokens']}tok msgs={len(agent.messages)} "
                    f"skills={len(agent.skills)} mode={agent.command_mode}"
                )
            elif cmd == "/security":
                print(f"command mode: {agent.command_mode}")
                print(f"auto-approve ceiling: {agent._tool_ctx.auto_approve}+")
                print(f"workspace: {agent.root}")
                recent = agent.command_log[-10:]
                blocked = [
                    r for r in agent.command_log if r.get("decision") == "denied"
                ]
                print(f"commands logged: {len(agent.command_log)} "
                      f"(denied: {len(blocked)})")
                for r in recent[-5:]:
                    print(
                        f"  [{r.get('decision','?'):8s}] {r.get('risk','?'):8s} "
                        f"{str(r.get('command'))[:80]}"
                    )
            elif cmd == "/tools":
                print(f"workspace: {agent.root}")
                for name in sorted(agent.dispatch):
                    print(f"  {name}")
                print(f"{len(agent.dispatch)} tools, "
                      f"{len(agent.skills)} skills discovered")
            elif cmd == "/history":
                for r in agent.evidence[-15:]:
                    args = json.dumps(r.get("args", {}), ensure_ascii=False)[:60]
                    print(
                        f"  {r['id']} {r['tool']:12s} {r['status']:8s} {args}"
                    )
                if not agent.evidence:
                    print("(no tool executions recorded yet)")
            elif cmd == "/verify":
                rep = agent.last_verification
                if not rep:
                    print("(no verification report yet — ask the agent something)")
                else:
                    for c in rep["claims"]:
                        mark = "OK " if c["verified"] else "!! "
                        print(f"  {mark}{c['claim']}: "
                              f"{'verified' if c['verified'] else 'UNVERIFIED'}")
                    if not rep["claims"]:
                        print("  (no success claims in last reply)")
                    print(f"evidence records: {len(agent.evidence)}")
            elif cmd == "/diagnostics":
                est = agent._est_tokens(agent.messages) if agent.messages else 0
                print(f"model={cfg['model']} api={cfg['base_url']}")
                print(f"workspace={agent.root} mode={agent.command_mode}")
                print(f"context~{est}/{cfg['context_tokens']}tok "
                      f"msgs={len(agent.messages)}")
                print(f"skills={len(agent.skills)} "
                      f"last_matched={agent.last_matched_skills or '[]'}")
                print(f"evidence={len(agent.evidence)} "
                      f"commands_logged={len(agent.command_log)}")
                try:
                    import urllib.request as _u
                    h = _u.urlopen(
                        cfg["base_url"].rsplit("/v1", 1)[0] + "/health",
                        timeout=3,
                    ).status
                    print(f"server health: HTTP {h}")
                except Exception as e:
                    print(f"server health: unreachable ({e})")
            elif cmd == "/save":
                path = session_mod.save(
                    agent.root, agent.messages, meta={"model": cfg["model"]}
                )
                print(f"saved -> {os.path.relpath(path, agent.root)}")
            elif cmd == "/resume":
                if rest.strip():
                    path = os.path.join(
                        session_mod.sessions_dir(agent.root), rest.strip()
                    )
                else:
                    path = session_mod.latest(agent.root)
                if path and os.path.isfile(path):
                    data = session_mod.load(path)
                    agent.messages = data["messages"]
                    print(
                        f"resumed {len(agent.messages)} messages "
                        f"from {os.path.basename(path)}"
                    )
                else:
                    print("no saved session found — /sessions to list")
            elif cmd == "/sessions":
                for fname, meta in session_mod.list_sessions(agent.root):
                    print(f"  {fname}  model={meta.get('model', '?')}")
            elif cmd == "/transcript":
                transcript_on["v"] = rest.strip().lower() not in ("off", "0", "no")
                print(
                    f"transcript {'-> ' + transcript_path if transcript_on['v'] else 'off'}"
                )
            elif cmd == "/help":
                print(__doc__)
            else:
                print("unknown command — /help")
            continue

        try:
            reply = agent.run_turn(line)
        except Exception as e:
            print(f"\033[31merror: {type(e).__name__}: {e}\033[0m")
            print(
                "(is the model server running? scripts\\startup\\start-coder-server.bat)"
            )
            continue
        if reply:
            print(f"\033[34mzcoder>\033[0m {reply}\n")

    print("bye")
    return 0


if __name__ == "__main__":
    sys.exit(main())
