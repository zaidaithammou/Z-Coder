"""Command risk classification and workspace-path screening for run_command.

Restricted mode is best-effort screening + approval gates, NOT an OS
sandbox: a determined command can still escape via interpreters
(`python -c`, `powershell -Command`). The scanner therefore (a) classifies
risk, (b) extracts and validates path-like arguments against the workspace,
and (c) recursively inspects inline-code payloads (-c/-Command/-e). Anything
ambiguous or high-impact requires explicit approval; trusted mode skips
approval for low/medium but still classifies and logs everything.
"""

import os
import re

# ---------------------------------------------------------------- risk rules
# Ordered: first matching class wins. Patterns are lowercase regexes.

_CRITICAL = [
    r"\bformat\b",  # format.com / format fs
    r"\bdiskpart\b",
    r"\bbcdedit\b",
    r"\bcipher\s+/w\b",
    r"\bmkfs\b",
    r"\bshutdown\b|\brestart-computer\b|\bstop-computer\b",
    r"\bnet\s+user\b",
    r"\breg\s+delete\b",
    r"\b(?:remove-item|rm|del|erase|rmdir|rd)\b[^|&;]*(?:/s\b|-rf\b|-fr\b|recurse\b)",
    r"\.ssh|id_rsa|id_dsa|id_ed25519|\.aws/credentials|\.gnupg|netrc\b",
    r"(api[_-]?key|secret[_-]?key|access[_-]?token|password|passwd)\s*=",
]

_HIGH = [
    r"\bdel\b|\berase\b|\brm\b|\bremove-item\b|\brmdir\b|\brd\b",
    r"\bgit\s+push\b|\bgit\s+reset\s+--hard\b|\bgit\s+clean\b[^|]*-[a-z]*f",
    r"\bgit\s+checkout\s+--\b|\bgit\s+restore\b",
    r"\breg\s+(add|import)\b|\bregedit\b|\bnetsh\b",
    r"\bsetx\b|\bset-itemproperty\b.*(env:|registry)",
    r"\bschtasks\b|\bat\s+\d|Register-ScheduledTask",
    r"\bicacls\b|\btakeown\b|\bcacls\b",
    r"\bset-executionpolicy\b",
    r"\bssh\b|\bscp\b|\bsftp\b|\bftp\s+\S+\s+put\b",
    r"\bstart-process\b[^|]*(-verb\s+runas|sudo)",
    r"\b(runas|sudo)\b",
    r"\bformat-[a-z]+\b.*(disk|volume|drive)",
]

_MEDIUM = [
    r"\bpip(3)?\s+install\b|\bpip(3)?\s+uninstall\b",
    r"\bnpm\s+(i|install|uninstall|ci|add|remove)\b|\byarn\s+(add|remove|install)\b",
    r"\bpnpm\s+(add|remove|install|i)\b|\buv\s+(add|pip\s+install|sync|tool\s+install)\b",
    r"\bcargo\s+(add|install|remove)\b|\bgo\s+(get|install)\b",
    r"\bwinget\b|\bchoco\b|\bscoop\b|\bapt(-get)?\b|\bbrew\b",
    r"\bgit\s+(commit|add|merge|rebase|stash|tag|branch\s+-[dD])\b",
    r"\bgit\s+checkout\b|\bgit\s+switch\b|\bgit\s+restore\b",
    r"\bcurl\b|\bwget\b|\binvoke-webrequest\b|\binvoke-restmethod\b|\biwr\b|\birm\b",
    r"\bmove\b|\bmv\b|\bcopy\b|\bxcopy\b|\brobocopy\b|\brename\b|\bren\b",
    r"\b(set-content|out-file|add-content|new-item|ni|mkdir|md)\b[^|]*[>]",
    r"\bsetx\b|\b[gs]et-item\b.*env:",
]

# tokens that look like paths / navigation
_PATHISH = re.compile(r"([A-Za-z]:[\\/]|\\\\|\.\.[\\/]|[\w.\-]+[\\/][\w.\-\\/]+|~[\\/])")
_DRIVE = re.compile(r"^[A-Za-z]:($|[\\/])")
_UNC = re.compile(r"^\\\\")

_INLINE_CODE = re.compile(
    r"(?:python\d*|py|node|deno|bun|powershell|pwsh|cmd|bash|sh)\s+"
    r"(?:-[a-zA-Z]+\s+)*?(?:-c|-command|-e|-enc|-encodedcommand|/c)\s+"
    r"(?P<quote>['\"])(?P<code>.*?)(?P=quote)",
    re.IGNORECASE | re.DOTALL,
)

_WS_OK_ALWAYS = {".", "..", "~"}


def _roots(root):
    rs = root if isinstance(root, (list, tuple)) else [root]
    return [os.path.normcase(os.path.abspath(r)) for r in rs]


def _norm(path, root):
    # os.path.join discards the base when path is absolute, so this
    # resolves relative paths against the primary root and keeps
    # absolute paths as-is for the inside-any-root check.
    return os.path.normcase(
        os.path.abspath(os.path.join(_roots(root)[0], path))
    )


def _inside(path, root):
    p = _norm(path, root)
    for r in _roots(root):
        try:
            if os.path.commonpath([p, r]) == r:
                return True
        except ValueError:
            continue
    return False


def _iter_pathish(cmd):
    """Yield (raw_token, kind) for path-like substrings in a command."""
    # strip quoted segments? no — quoted args are exactly where paths hide
    for m in re.finditer(r'"([^"]*)"|\'([^\']*)\'|(\S+)', cmd):
        tok = next(g for g in m.groups() if g is not None)
        t = tok.strip().strip('"').strip("'")
        if not t:
            continue
        yield t


# path fragments embedded inside larger tokens (code, quotes, parens)
_INNER_PATH = re.compile(
    r"[A-Za-z]:[\\/][^\s'\"),\]]*|\\\\[^\s'\"),\]]+|\.\.[\\/][^\s'\"),\]]*"
)


def scan_paths(cmd, root):
    """Return list of (token, resolved, inside_workspace) for pathish args.

    Skips argv[0]-ish bare words and pure flags. Relative paths resolve
    against the workspace root. Also extracts path fragments embedded in
    larger tokens so `python -c "...open('C:/x')..."` cannot hide them.
    """
    findings = []
    seen = set()
    candidates = []
    for tok in _iter_pathish(cmd):
        candidates.append(tok)
        for m in _INNER_PATH.finditer(tok):
            candidates.append(m.group(0))
    for tok in candidates:
        t = tok.strip().strip('"').strip("'")
        if not t or t in seen:
            continue
        seen.add(t)
        low = t.lower()
        if low.startswith(("-", "/?")) or low in ("&&", "||", "|", ";", ">", ">>"):
            continue
        is_path = bool(_PATHISH.search(t)) or _DRIVE.match(t) or _UNC.match(t)
        # bare '..' or '.' navigation tokens
        if not is_path and low in ("..", "."):
            is_path = True
        if not is_path:
            continue
        # skip URLs and pure flags
        if "://" in t:
            continue
        resolved = _norm(t, root)
        inside = _inside(resolved, root)
        # junction/symlink redirection: if the path exists, its real
        # location may live outside the workspace even though the lexical
        # path looks inside
        if inside and os.path.exists(resolved):
            real = os.path.normcase(os.path.realpath(resolved))
            real_ok = False
            for r in _roots(root):
                rr = os.path.normcase(os.path.realpath(r))
                try:
                    if os.path.commonpath([real, rr]) == rr:
                        real_ok = True
                        break
                except ValueError:
                    continue
            inside = real_ok
        findings.append((t, resolved, inside))
    return findings


def _classify_text(text):
    """Return (risk, matched_pattern) for a command string."""
    low = text.lower()
    for pat in _CRITICAL:
        if re.search(pat, low):
            return "critical", pat
    for pat in _HIGH:
        if re.search(pat, low):
            return "high", pat
    for pat in _MEDIUM:
        if re.search(pat, low):
            return "medium", pat
    return "low", None


def _inline_payloads(cmd):
    """Extract code passed via -c/-Command/-e style flags (one level deep)."""
    out = []
    for m in _INLINE_CODE.finditer(cmd):
        out.append(m.group("code"))
    return out


_RISK_ORDER = {"low": 0, "medium": 1, "high": 2, "critical": 3}


def evaluate(cmd, root):
    """Classify a command and screen its paths.

    Returns dict:
      risk: low|medium|high|critical
      reasons: human-readable findings
      path_violations: [(token, resolved)] outside the workspace
      inline_risks: risks found inside -c/-Command payloads
    """
    reasons, violations = [], []
    risk, pat = _classify_text(cmd)
    if pat:
        reasons.append(f"pattern: {pat}")

    # recursive inline-code inspection (depth 1 — payload scanned as text,
    # its own -c payloads are not followed further)
    inline_risks = []
    for payload in _inline_payloads(cmd):
        prisk, ppat = _classify_text(payload)
        if _RISK_ORDER[prisk] > _RISK_ORDER[risk]:
            risk = prisk
        if ppat:
            reasons.append(f"inline payload: {ppat}")
        inline_risks.append(prisk)
        for tok, resolved, inside in scan_paths(payload, root):
            if not inside:
                violations.append((tok, resolved))
                reasons.append(f"inline path outside workspace: {tok}")

    for tok, resolved, inside in scan_paths(cmd, root):
        if not inside:
            violations.append((tok, resolved))
            reasons.append(f"path outside workspace: {tok}")

    # navigation commands targeting outside dirs
    if re.search(r"\b(cd|chdir|set-location|sl|pushd)\b", cmd, re.IGNORECASE):
        for tok, resolved, inside in scan_paths(cmd, root):
            if not inside:
                if _RISK_ORDER[risk] < _RISK_ORDER["high"]:
                    risk = "high"
                reasons.append(f"navigation outside workspace: {tok}")
                break

    # unique violations, cap noise
    seen, uniq = set(), []
    for tok, res in violations:
        if res not in seen:
            seen.add(res)
            uniq.append((tok, res))
    return {
        "risk": risk,
        "reasons": reasons[:8],
        "path_violations": uniq[:8],
        "inline_risks": inline_risks,
    }


def decide(cmd, root, mode, auto_approve="low"):
    """Return (allowed_without_approval, needs_approval, evaluation).

    mode: 'restricted' | 'trusted' — trusted only changes the default
    auto_approve ceiling chosen by the caller; classification and logging
    are identical in both modes.
    auto_approve: highest risk level that runs without asking
      ('none' < 'low' < 'medium' < 'high' < 'critical')
    In restricted mode any path outside the workspace always needs
    approval, regardless of risk class.
    """
    ev = evaluate(cmd, root)
    risk_level = _RISK_ORDER[ev["risk"]]
    auto = _RISK_ORDER.get(auto_approve, 0)
    needs = risk_level > auto
    if mode == "restricted" and ev["path_violations"]:
        needs = True
    return not needs, needs, ev
