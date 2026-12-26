"""Skill discovery and automatic injection.

Scans configured directories for SKILL.md files (same layout Devin uses:
<skill-dir>/<name>/SKILL.md with YAML-ish frontmatter). Before each user
request, skills whose name/description keywords match the request are
auto-injected into the system context; the full catalog of names +
descriptions is always available, and `view_skill` loads a body on demand.
"""

import os
import re

_FRONT_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)
_FIELD_RE = re.compile(r"^(\w[\w-]*)\s*:\s*(.*)$")


def _parse_frontmatter(text):
    m = _FRONT_RE.match(text)
    meta, body = {}, text
    if m:
        lines = m.group(1).splitlines()
        i = 0
        while i < len(lines):
            fm = _FIELD_RE.match(lines[i].strip())
            if fm:
                key, val = fm.group(1).lower(), fm.group(2).strip()
                # YAML folded (>) / literal (|) scalars: value continues on
                # following indented lines
                if val in (">", "|", ">-", "|-") or val.endswith((">", "|")):
                    cont = []
                    j = i + 1
                    while j < len(lines) and (
                        lines[j].startswith((" ", "\t")) or not lines[j].strip()
                    ):
                        cont.append(lines[j].strip())
                        j += 1
                    val = " ".join(cont) if cont else ""
                    i = j
                else:
                    i += 1
                meta[key] = val.strip('"').strip("'")
            else:
                i += 1
        body = text[m.end() :]
    return meta, body.strip()


class Skill:
    def __init__(self, name, path, description="", keywords=None):
        self.name = name
        self.path = path
        self.description = description
        self.keywords = keywords or []
        self._body = None

    @property
    def body(self):
        if self._body is None:
            try:
                with open(self.path, encoding="utf-8", errors="replace") as f:
                    self._body = _parse_frontmatter(f.read())[1]
            except OSError:
                self._body = ""
        return self._body

    def haystack(self):
        return " ".join([self.name, self.description] + self.keywords).lower()


_STOP = {
    "the",
    "and",
    "for",
    "with",
    "this",
    "that",
    "from",
    "into",
    "are",
    "was",
    "were",
    "you",
    "your",
    "can",
    "how",
    "what",
    "when",
    "where",
    "which",
    "about",
    "over",
    "under",
    "between",
    "use",
    "used",
    "using",
    "any",
    "all",
    "not",
    "but",
    "our",
    "their",
    "they",
    "them",
    "his",
    "her",
    "its",
    "out",
    "who",
    "why",
    "will",
    "would",
    "should",
    "could",
    "may",
    "might",
    "must",
    "shall",
    "after",
    "before",
    "during",
    "each",
    "other",
    "some",
    "such",
    "no",
    "nor",
    "too",
    "very",
    "just",
    "also",
    "than",
    "then",
    "these",
    "those",
    "has",
    "have",
    "had",
    "does",
    "did",
    "done",
    "make",
    "made",
    "get",
    "got",
    "let",
    "put",
    "say",
    "see",
    "way",
    "one",
    "two",
    "per",
    "via",
    "etc",
    "new",
    "code",
    "file",
    "files",
    "project",
    "work",
    "task",
    "user",
    "agent",
    "feature",
    "features",
    "format",
    "formatting",
    "spec",
    "specs",
    "specification",
    "specifications",
}

# name-parts too generic to earn the distinctive-name bonus
_DISTINCTIVE_SKIP = {
    "help", "gain", "cli", "media", "registry", "task", "lite",
    # generic English/dev words that appear as name parts but carry no
    # routing signal (egm-review-loop must not fire on "this loop")
    "loop", "review", "report", "resolve", "draft", "drift", "reach",
    "brag", "bootstrap", "orchestrator", "engineer", "engineering",
    "model", "agent", "project", "quality", "gates", "slop", "audit",
    "consistency", "version", "update", "check", "test", "tests",
}


def _tok_match(a, b):
    """Prefix-tolerant token match for light stemming.

    Short tokens (len<4) must match exactly — 'fix' must not hit
    'fixtures'/'fixing'."""
    if a == b:
        return True
    if min(len(a), len(b)) < 4:
        return False
    return a.startswith(b) or b.startswith(a)


_SLASH_STOP = {
    "docs",
    "src",
    "lib",
    "app",
    "apps",
    "test",
    "tests",
    "dev",
    "api",
    "bin",
    "etc",
    "var",
    "tmp",
    "usr",
    "home",
    "www",
    "com",
    "org",
    "net",
    "http",
    "https",
    "cli",
    "env",
    "config",
    "scripts",
    "build",
    "dist",
    "node_modules",
    "v1",
    "v2",
    "py",
    "js",
    "ts",
    "md",
    "json",
    "yaml",
}


def _phrase_in(phrase, req_low):
    """Word-boundary substring match — 'cli' must not hit 'clip'."""
    return (
        re.search(r"(?<![\w/])" + re.escape(phrase) + r"(?![\w])", req_low) is not None
    )


def discover(skill_dirs, aliases=None):
    """Return {name: Skill} for every SKILL.md found under skill_dirs.

    aliases: {skill_name: [extra keywords/phrases]} — hand-tuned paraphrase
    triggers for skills whose docs don't quote the phrasing users actually
    type (e.g. 'promotional clip' for brag).
    """
    aliases = aliases or {}
    skills = {}
    for d in skill_dirs:
        if not d or not os.path.isdir(d):
            continue
        for entry in sorted(os.listdir(d)):
            skill_md = os.path.join(d, entry, "SKILL.md")
            if not os.path.isfile(skill_md):
                # also allow <dir>/<name>.md style? keep strict SKILL.md layout
                continue
            try:
                with open(skill_md, encoding="utf-8", errors="replace") as f:
                    head = f.read(8192)
            except OSError:
                continue
            meta, body_head = _parse_frontmatter(head)
            name = meta.get("name") or entry
            desc = meta.get("description", "")
            # triggers can live in frontmatter desc OR the body's usage lines
            trigger_src = desc + "\n" + body_head[:4000]
            kws = [k.strip() for k in meta.get("keywords", "").split(",") if k.strip()]
            # trigger phrases: quoted strings, backtick commands, /commands
            for q in re.findall(
                r'"([^"]{3,60})"|`([^`]{2,60})`|\'([^\']{3,60})\'', trigger_src
            ):
                phrase = next(p for p in q if p)
                if phrase and not phrase.startswith("http"):
                    kws.append(phrase)
            for m in re.findall(r"/([a-z][a-z0-9-]{2,})", trigger_src):
                if m not in _SLASH_STOP:
                    kws.append("/" + m)
            # fallback keywords: split name on -/_
            kws += [p for p in re.split(r"[-_\s]+", name) if len(p) > 2]
            # user-tuned aliases
            kws += aliases.get(name, [])
            # distinctive terms (len>=6, non-stopword) as weak keywords
            for w in set(re.findall(r"[A-Za-z][a-z]{5,}", trigger_src)):
                wl = w.lower()
                if wl not in _STOP:
                    kws.append(wl)
            sk = Skill(name, skill_md, desc, list(dict.fromkeys(kws)))
            # aliases are hand-picked triggers — weighted stronger than
            # mined keywords since they encode real user phrasing
            sk._alias_kw = {a.lower().strip() for a in aliases.get(name, [])}
            sk._ngrams = _ngrams(name + " " + desc + " " + " ".join(kws))
            skills[name] = sk
    _apply_idf_weights(skills)
    return skills


def _stem(k):
    return re.sub(r"(ing|ed|es|s|ly|tion|ion|ment)$", "", k)[:6]


def _is_word_kw(k):
    return not (" " in k or k.startswith("/") or "_" in k or "-" in k)


def _apply_idf_weights(skills):
    """Weight each skill's word-keywords by inverse document frequency:
    a keyword shared by many skills is weak evidence, a unique one is
    strong. df==1 -> 3, df<=3 -> 2, else 1."""
    df = {}
    for s in skills.values():
        stems = {
            _stem(kw.lower().strip())
            for kw in s.keywords
            if kw.strip()
            and _is_word_kw(kw.lower().strip())
            and kw.lower().strip() not in _STOP
        }
        for st in stems:
            df[st] = df.get(st, 0) + 1
    for s in skills.values():
        w = {}
        for kw in s.keywords:
            k = kw.lower().strip()
            if not k or not _is_word_kw(k) or k in _STOP:
                continue
            st = _stem(k)
            d = df.get(st, 1)
            w[st] = 3 if d == 1 else (2 if d <= 3 else 1)
        s._kw_w = w


def _tokens(text):
    return set(re.findall(r"[a-z0-9_]+", text.lower()))


def _ngrams(text, n=3):
    t = " " + re.sub(r"\s+", " ", text.lower()) + " "
    return {t[i : i + n] for i in range(len(t) - n + 1)}


def _cosine(a, b):
    if not a or not b:
        return 0.0
    inter = len(a & b)
    return inter / (len(a) ** 0.5 * len(b) ** 0.5)


def match(skills, request, threshold, max_auto):
    """Score skills against a user request; return best matches.

    Scoring: +3 per trigger phrase/keyword found verbatim in the request,
    +2 per distinctive (non-stopword, len>=5) token overlap, +1 otherwise.
    """
    req_low = " " + request.lower() + " "
    toks = _tokens(request)
    req_ngrams = _ngrams(request)
    scored = []
    for s in skills.values():
        score = 0
        stems = set()  # one vote per word-stem: draft/drafts/drafting = 1
        for kw in s.keywords:
            k = kw.lower().strip()
            if not k:
                continue
            kbase = k[:-1] if k.endswith("s") and len(k) > 3 else k
            if k in _STOP or kbase in _STOP:
                continue
            if " " in k or k.startswith("/") or "_" in k or "-" in k:
                # phrase/command trigger: word-boundary match (no 'cli'->'clip').
                # Slash keywords keep their '/', so '/write' only fires on a
                # literal '/write' — not on the generic word 'write'.
                if _phrase_in(k, req_low):
                    score += 5
            elif any(_tok_match(t, k) for t in toks):
                # exact alias hits are hand-picked triggers — score them
                # directly, bypassing stem dedupe (name parts like 'drift'
                # would otherwise claim the stem first)
                if k in toks and k in getattr(s, "_alias_kw", ()):
                    score += 3
                    continue
                stem = _stem(k)
                if stem not in stems:
                    stems.add(stem)
                    w = getattr(s, "_kw_w", {}).get(stem, 1)
                    # prefix-only matches (with->without, fail->failure,
                    # pass->passes) are weak evidence — halve the weight
                    # so filler words cannot accumulate into a match
                    if k not in toks and kbase not in toks:
                        w //= 2
                    if w:
                        score += w
        # name hit bonus (exact or space-separated variant)
        for variant in (
            s.name.lower(),
            s.name.lower().replace("-", " "),
            s.name.lower().replace("-", "_"),
        ):
            if len(variant) > 3 and variant in req_low:
                score += 4
                break
        # distinctive name-part bonus: 'draft'->egm-draft, 'debt'->ponytail-debt
        for part in re.split(r"[-_\s]+", s.name.lower()):
            if (
                len(part) >= 4
                and part not in _DISTINCTIVE_SKIP
                and part not in ("egm", "ponytail")
                and any(_tok_match(t, part) for t in toks)
            ):
                score += 4
                break
        # char n-gram similarity vs skill match text (paraphrase signal)
        sim = _cosine(req_ngrams, getattr(s, "_ngrams", set()))
        if sim > 0.18:
            score += sim * 4
        if score >= threshold:
            scored.append((score, s))
    scored.sort(key=lambda x: -x[0])
    # margin rule: a second skill must be at least half as relevant as the
    # best match — prevents filler injections when one skill clearly wins
    top = scored[0][0] if scored else 0
    results = [s for sc, s in scored if sc >= top * 0.5][:max_auto]

    # explicit user intent wins: "/skill-name" or "use the X skill"
    explicit = None
    m = re.search(r"(?<![\w/])/([a-z][a-z0-9-]{2,})", request)
    if m and m.group(1) in skills:
        explicit = m.group(1)
    else:
        m2 = re.search(
            r"(?:use|load|invoke|run|apply|follow)\s+(?:the\s+)?"
            r"([a-z][a-z0-9-]{2,})\s+skill",
            request,
            re.IGNORECASE,
        )
        if m2 and m2.group(1).lower() in skills:
            explicit = m2.group(1).lower()
    if explicit:
        s = skills[explicit]
        results = [s] + [r for r in results if r.name != explicit]
        results = results[:max_auto]
    return results


def catalog(skills):
    """Compact one-line-per-skill catalog for the system prompt."""
    lines = []
    for name in sorted(skills):
        s = skills[name]
        desc = s.description.split("\n")[0][:160]
        lines.append(f"- {name}: {desc}" if desc else f"- {name}")
    return "\n".join(lines) if lines else "(none discovered)"
