"""Generate the TPAT3 daily digest or weekly quiz.

Usage: python scripts/generate.py digest|quiz
Worker (Groq gpt-oss-120b, low reasoning, browser_search) drafts; the same model at high reasoning reviews
(quiz always, digest on Sundays).
Exits non-zero when validation fails so the workflow never sends a bad item.
"""
import datetime
import json
import pathlib
import random
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import zoneinfo

import groq

ROOT = pathlib.Path(__file__).resolve().parent.parent
MODEL = "openai/gpt-oss-120b"
WORKER = "low"  # reasoning_effort per role
PLANNER = "high"
TH_MONTHS = ["ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."]
_client = None


def client():
    global _client
    if _client is None:
        _client = groq.Groq(max_retries=5)
    return _client


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def today():
    return datetime.datetime.now(zoneinfo.ZoneInfo("Asia/Bangkok")).date()


def th_date(d):
    return f"{d.day} {TH_MONTHS[d.month - 1]} {d.year}"


def ask(effort, system, user, tag, search=False, max_tokens=16000):
    """One call; returns the text inside <tag>...</tag> (search narration and citation markers are discarded)."""
    kwargs = {"tools": [{"type": "browser_search"}], "tool_choice": "required"} if search else {}
    problem = ""
    print(f"[{tag}] prompt chars: {len(system) + len(user)}", flush=True)  # to size prompts against Groq's 8000 TPM cap
    for attempt in range(4):
        try:
            r = client().chat.completions.create(
                model=MODEL,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                reasoning_effort=effort,
                max_completion_tokens=max_tokens,
                **kwargs,
            )
        except groq.BadRequestError as e:  # gpt-oss sometimes emits a malformed browser_search call; a retry usually works
            if "output_parse_failed" not in str(e):
                raise
            problem = f"groq output_parse_failed: {str(e)[:200]}"
            continue
        if r.usage:
            print(f"[{tag}] tokens used: {r.usage.total_tokens}", flush=True)
        text = re.sub(r"【[^】]*】", "", r.choices[0].message.content or "")
        m = re.search(rf"<{tag}>(.*?)</{tag}>", text, re.S)
        if m:
            return m.group(1).strip()
        if tag in ("review", "quiz"):  # model sometimes drops the tags but still returns bare JSON
            m = re.search(r"\{.*\}" if tag == "review" else r"\[.*", text, re.S)
            if m:
                return m.group(0)
        problem = f"no <{tag}> block (finish_reason={r.choices[0].finish_reason}, {len(text)} chars): {text[:300]!r}"
    raise RuntimeError(f"model call failed after 4 attempts: {problem}")


def loads(s):
    return json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", s.strip()))


def url_dead(url):
    """True only when the page clearly does not exist (404/410/DNS failure); bot blocks (403/429/5xx) are tolerated."""
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        urllib.request.urlopen(req, timeout=15).close()
    except urllib.error.HTTPError as e:
        return e.code in (404, 410)
    except Exception:
        return True
    return False


def review(kind, content):
    out = ask(
        PLANNER,
        "You are a strict reviewer for a TPAT3 (Thai STEM aptitude exam) study product. Reply with JSON only inside <review> tags: "
        '{"approved": true|false, "issues": ["..."]}. Check accuracy, no invented facts, Thai readability, TPAT3 relevance. '
        + read("prompts/reviewer_checklist.md"),
        f"Kind: {kind}\n\n{content}",
        "review",
        max_tokens=12000,
    )
    return loads(out)


def topic_bank():
    return [l.strip() for l in read("config/topics.md").splitlines() if l.strip() and not l.startswith("#")]


def compact(md):
    """Keep headings, หลักการ/ผลกระทบ lines and keyword blocks only (Groq free tier caps requests at 8000 tokens/min)."""
    keep = ("## ", "- **หลักการ", "- **ผลกระทบ", "> **จุดสำคัญ")
    return "\n".join(l for l in md.splitlines() if l.startswith(keep))


# ---------- digest ----------
KEEP = "\nCopy every item that has no problem unchanged; search only for replacements of the problem items."
MONTHS = {m: i + 1 for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}
RECENT_DAYS = 30  # item 1 must be published within this many days
OLDER_DAYS = (31, 210)  # items 2-4: published this many days back (min, max)


def norm_url(u):
    p = urllib.parse.urlsplit(u.strip().rstrip(".,)"))
    return p.netloc.lower().removeprefix("www.") + p.path.rstrip("/").lower()


def themes():
    rows = [[c.strip() for c in l.split("|")] for l in read("config/pdf5_themes.md").splitlines() if l.strip() and not l.startswith("#")]
    return {r[0]: r for r in rows}


def pick_themes(used, n=4):
    """Least-recently-used PDF themes first (never-used first), random among ties."""
    last = {}
    for i, u in enumerate(used):
        if u.get("theme"):
            last[u["theme"]] = i
    ids = list(themes())
    random.shuffle(ids)
    return sorted(ids, key=lambda t: last.get(t, -1))[:n]


def source_date(item):
    """Publish date from the 'แหล่งข่าว: ... (D Mon YYYY)' line, else None."""
    tail = item.split("แหล่งข่าว")[-1]
    m = re.search(r"(\d{1,2})\s+([A-Za-z]{3})[a-z]*\.?,?\s+(20\d\d)", tail)
    if m and m.group(2).lower() in MONTHS:
        return datetime.date(int(m.group(3)), MONTHS[m.group(2).lower()], int(m.group(1)))
    m = re.search(r"(20\d\d)-(\d\d)-(\d\d)", tail)
    return datetime.date(*map(int, m.groups())) if m else None


def keywords(item):
    m = re.search(r"Keyword:\*\*\s*(.+)", item)
    return {k.strip().lower() for k in re.split(r"[•,]", m.group(1)) if k.strip()} if m else set()


def digest_issues(md, d, used):
    issues = []
    items = re.split(r"\n(?=## )", md)[1:]
    if len(items) != 4:
        issues.append(f"need exactly 4 news items, got {len(items)}")
    used_urls = {norm_url(u["url"]) for u in used if u["url"].startswith("http")}
    used_kw = [set(u.get("keywords", [])) for u in used]
    seen_urls = set()
    for n, it in enumerate(items, 1):
        title = it.splitlines()[0]
        if "ความรู้พื้นฐาน" in title:
            issues.append(f"item {n} is a foundational item; only news items are allowed")
        urls = re.findall(r"https?://[^\s,)]+", it)
        when = source_date(it)
        if not urls or when is None:
            issues.append(f"item {n} lacks source URL + dated source line 'แหล่งข่าว: NAME, URL (D Mon YYYY)': {title}")
            continue
        url = urls[-1]
        if norm_url(url) in used_urls or norm_url(url) in seen_urls:
            issues.append(f"item {n} URL was already sent, find a different story: {url}")
        elif url_dead(url):
            issues.append(f"item {n} source URL does not resolve (404/unreachable), replace with a real one: {url}")
        seen_urls.add(norm_url(url))
        kw = keywords(it)
        if any(len(kw & u) >= 2 for u in used_kw):
            issues.append(f"item {n} repeats an already-sent story (keywords {sorted(kw)}), pick a different story")
        age = (d - when).days
        if n == 1 and not 0 <= age <= RECENT_DAYS:
            issues.append(f"item 1 must be published within the last {RECENT_DAYS} days (got {when})")
        if n > 1 and not OLDER_DAYS[0] <= age <= OLDER_DAYS[1]:
            lo, hi = d - datetime.timedelta(OLDER_DAYS[1]), d - datetime.timedelta(OLDER_DAYS[0])
            issues.append(f"item {n} must be published between {lo} and {hi} (got {when})")
    if "จุดสำคัญที่ควรจำ" not in md:
        issues.append("missing keyword block")
    return issues


def make_digest():
    d = today()
    used = json.loads(read("state/used_items.json")) if (ROOT / "state/used_items.json").exists() else []
    used_urls = [u["url"] for u in used if u["url"].startswith("http")]
    recent_topics = [u["topic"] for u in used][-20:]
    slots = pick_themes(used)
    th = themes()
    plan = "\n".join(
        f"Item {i}: theme '{th[t][1]}' (search hint: {th[t][2]}) - "
        + (f"story published in the last {RECENT_DAYS} days ({d - datetime.timedelta(RECENT_DAYS)} to {d})" if i == 1 else
           f"story published between {d - datetime.timedelta(OLDER_DAYS[1])} and {d - datetime.timedelta(OLDER_DAYS[0])}")
        for i, t in enumerate(slots, 1)
    )
    example = "\n".join(re.split(r"\n(?=## )", read("digests/2026-11-19.md"))[:2])
    system = (
        "You are the Worker producing a Thai daily STEM news digest for TPAT3 students. Never invent news; "
        "every item needs a real URL and publish date you saw via search. Write entirely in Thai "
        "(English only in parentheses or proper nouns). Output only the digest markdown inside <digest> tags."
    )
    user = f"""Today is {d.isoformat()} (Thailand). Title line: '# สรุปข่าว TPAT3 ประจำวัน · {th_date(d)}'.
Exactly 4 NEWS items (no foundational/background item), in this order, one per theme:
{plan}
Within each theme choose the story most likely to appear as a TPAT3 exam news question: concrete numbers, a clear science/engineering principle, a Thai angle if one exists.
Each item: '## N. title `2026`', 2-4 bullets with **bold** numbers, a '- **หลักการ:**' line, a '- **ผลกระทบ/ประโยชน์:**' line,
a '> **จุดสำคัญที่ควรจำ / Keyword:** a • b • c' block, and 'แหล่งข่าว: NAME, URL (D Mon YYYY)' with the real publish date in English month format.
Do NOT reuse these URLs: {used_urls[-15:]}.
Do NOT cover these already-sent subjects again (even from a different URL): {recent_topics}.

--- sources.md ---
{read('config/sources.md')}
--- style.md ---
{read('config/style.md').split('## Sample materials')[0].strip()}
--- format example (title and first item only) ---
{example}"""
    md = ask(WORKER, system, user, "digest", search=True)
    base = user.split("\n--- ")[0]  # revisions drop the reference files: Groq rejects requests over 8000 tokens (413)
    for _ in range(2):
        issues = digest_issues(md, d, used)
        if not issues:
            break
        md = ask(WORKER, system, base + f"\n\nYour previous draft:\n{md}\n\nFix these problems:\n{issues}{KEEP}", "digest", search=True)
    issues = digest_issues(md, d, used)
    if issues:
        sys.exit(f"digest validation failed: {issues}")
    if d.weekday() == 6:
        rv = review("digest", md)
        if not rv["approved"]:
            md = ask(WORKER, system, base + f"\n\nDraft:\n{md}\n\nReviewer issues to fix:\n{str(rv['issues'])[:1500]}{KEEP}", "digest", search=True)
            issues = digest_issues(md, d, used)
            if issues:
                sys.exit(f"revised digest validation failed: {issues}")
    out = ROOT / "digests" / f"{d.isoformat()}.md"
    out.write_text(md + "\n", encoding="utf-8")
    entries = []
    for it, theme in zip(re.split(r"\n(?=## )", md)[1:], slots):
        entries.append({"url": re.findall(r"https?://[^\s,)]+", it)[-1], "topic": it.splitlines()[0].lstrip("# ").strip(),
                        "theme": theme, "keywords": sorted(keywords(it)), "date": source_date(it).isoformat(), "digest": d.isoformat()})
    (ROOT / "state/used_items.json").write_text(json.dumps(used + entries, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print("wrote", out)


# ---------- quiz ----------
def parse_quiz(text):
    """Lenient JSON-array reader: keeps every complete object, tolerating fences, trailing commas,
    a missing closing bracket, or a truncated/garbled tail."""
    text = re.sub(r"```(?:json)?", "", text)
    i = text.find("[")
    if i < 0:
        raise ValueError("no JSON array in reply")
    dec, out, i = json.JSONDecoder(), [], i + 1
    while True:
        while i < len(text) and text[i] in " \t\r\n,":
            i += 1
        if i >= len(text) or text[i] != "{":
            break
        try:
            obj, i = dec.raw_decode(text, i)
        except json.JSONDecodeError:
            break
        out.append(obj)
    if not out:
        raise ValueError("no complete JSON object in reply")
    return out


def draft_quiz(system, user):
    note = ""
    for _ in range(3):
        try:
            qs = parse_quiz(ask(WORKER, system, user + note, "quiz"))
            if len(qs) >= 8:
                return balance(qs)
            raise ValueError(f"only {len(qs)} complete questions parsed")
        except (ValueError, RuntimeError) as e:
            err = e
            note = (
                f"\n\nYour previous reply was rejected ({str(e)[:200]}). Return ONLY a valid JSON array of 10 complete objects. "
                'Escape any double quote inside a string as \\" or use Thai quotes “ ”; no trailing commas; keep explanations short.'
            )
    raise err


def balance(qs):
    """LLMs put the correct option first almost every time, so spread the correct positions in code."""
    if not isinstance(qs, list):
        return qs
    valid = [q for q in qs if isinstance(q, dict) and isinstance(q.get("o"), list) and len(q["o"]) == 5
             and isinstance(q.get("a"), int) and 0 <= q["a"] < 5]
    targets = (list(range(5)) * (len(valid) // 5 + 1))[: len(valid)]
    random.shuffle(targets)
    for q, t in zip(valid, targets):
        right = q["o"][q["a"]]
        rest = [o for i, o in enumerate(q["o"]) if i != q["a"]]
        q["o"] = rest[:t] + [right] + rest[t:]
        q["a"] = t
    return qs


def quiz_issues(qs):
    issues = []
    if not isinstance(qs, list) or not 8 <= len(qs) <= 12:
        return [f"need 8-12 questions, got {len(qs) if isinstance(qs, list) else 'non-list'}"]
    for i, q in enumerate(qs, 1):
        if not all(k in q for k in ("tag", "q", "o", "a", "e")):
            issues.append(f"Q{i}: missing keys")
            continue
        if len(q["o"]) != 5:
            issues.append(f"Q{i}: needs exactly 5 options")
        if q["a"] not in range(5):
            issues.append(f"Q{i}: answer index out of range")
    pos = [q["a"] for q in qs if isinstance(q.get("a"), int)]
    if any(pos.count(p) > len(qs) // 5 + 1 for p in range(5)):
        issues.append(f"correct answers not spread across A-E: {pos}")
    return issues


def slim(qs):
    """Questions without explanations, for revision prompts (the model rewrites them)."""
    return [{k: v for k, v in q.items() if k != "e"} for q in qs]


def make_quiz():
    d = today()
    digests = sorted((ROOT / "digests").glob("*.md"))[-3:]
    material = "\n\n".join(compact(p.read_text(encoding="utf-8")) for p in digests)[-2500:]  # newest kept; the whole request must stay under 8000 TPM
    found = "\n".join(random.sample(topic_bank(), 4))
    system = (
        "You are the Worker writing a Thai TPAT3 weekly quiz. Output ONLY one strictly valid JSON array inside <quiz></quiz> tags: "
        "no markdown fences, no comments, no trailing commas, no line breaks inside strings, and any double quote inside a string must be escaped with a backslash "
        "(prefer Thai quotes “ ” instead). Start with [ and end with ]. "
        "All text Thai (English only in parentheses/proper nouns). Never invent facts."
    )
    user = f"""Write 10 multiple-choice questions, exactly 5 options each, as objects
{{"tag": "...", "q": "...", "o": ["..x5"], "a": correct index 0-4, "e": "short Thai explanation incl. why the main distractors are wrong"}}.
About 6 from the digests below (use their หลักการ/ผลกระทบ lines and numbers; include 1 numeracy question), about 4 foundational
(topics.md; established science only). Test understanding (why/how/cause-effect), not recall.
Rules learned in review: all 5 options similar length and structure (the correct one must NOT be the longest); distractors are plausible
misconceptions, not absurd; no options that are also true; put the CORRECT option FIRST in o and set a to 0 (the program shuffles positions afterwards, so options and the explanation must never refer to letters or other options such as 'ทั้งข้อ ก และ ข' / 'ถูกทุกข้อ'); tag like 'ข่าว: ...' or 'ความรู้พื้นฐาน: ...'.

--- digests ---
{material}
--- foundational topics to use (one question each) ---
{found}"""
    qs = draft_quiz(system, user)
    base = user.split("\n--- ")[0]  # no digests: the previous JSON already carries the facts and must fit under 8000 TPM
    for _ in range(2):
        issues = quiz_issues(qs)
        if not issues:
            break
        qs = draft_quiz(system, base + f"\n\nPrevious JSON:\n{json.dumps(slim(qs), ensure_ascii=False)}\n\nFix:\n{issues}")
    issues = quiz_issues(qs)
    if issues:
        sys.exit(f"quiz validation failed: {issues}")
    rv = review("quiz (check every answer key is correct and unique)", json.dumps(qs, ensure_ascii=False) + "\n\nSource digests:\n" + material)
    if not rv["approved"]:
        qs = draft_quiz(system, base + f"\n\nPrevious JSON:\n{json.dumps(slim(qs), ensure_ascii=False)}\n\nReviewer issues to fix:\n{str(rv['issues'])[:1500]}")
        issues = quiz_issues(qs)
        if issues:
            sys.exit(f"revised quiz validation failed: {issues}")
    html = read("scripts/quiz_template.html")
    payload = json.dumps(qs, ensure_ascii=False, indent=0).replace("</", "<\\/")
    html = html.replace("{{DATE_TH}}", th_date(d)).replace("{{QUESTIONS_JSON}}", payload)
    out = ROOT / "quizzes" / f"{d.isoformat()}.html"
    out.write_text(html, encoding="utf-8")
    print("wrote", out)


if __name__ == "__main__":
    {"digest": make_digest, "quiz": make_quiz}[sys.argv[1]]()
