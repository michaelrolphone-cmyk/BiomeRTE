"""Owner questions use one account's saved observations, with no Android access."""
import heapq
import re

import tiktok_study_notes as notes


GUIDE = notes.RULES + """
Answer the owner's question about the selected account in the owner's language,
using only the supplied saved content notes. Do not perform actions or use other
accounts' information. Describe useful subjects, actions, interests, objects,
mood, atmosphere and tone naturally. Likes and reposts may concern another
creator's work; Following describes accounts this person follows. Do not
recite app interface, audio availability, frame metadata or routine disclaimer
prose. Mention an incomplete or private section only if relevant to the question.
Give a concise direct answer and the existing original note IDs supporting it
in sources. If unsupported, outside this account, or requesting private
speculation, return empty answer and sources. Use no other fields."""


# Bound each SQLite read and the number of candidates passed to the tokenizer.
# All retained items are eligible, including those outside a recent-note window.
PAGE = 128
CANDIDATES = 24
SECTION_TERMS = {
    "posts": {"post", "posts", "posted", "style", "expression", "create", "created"},
    "likes": {"like", "likes", "liked", "interest", "interests"},
    "reposts": {"repost", "reposts", "reposted", "share", "shared"},
    "following": {"follow", "follows", "following", "followed", "creators"},
}
FACTS = """SELECT i.note,i.section,i.item,n.body
           FROM tiktok_study_items i
           JOIN vault_notes n ON n.id=i.note
           JOIN vault_provenance p ON p.note_id=n.id
           WHERE i.handle=? AND p.writer=? AND n.archived=0 AND n.kind='fact'"""


def _tokens(text):
    return set(re.findall(r"\w+", text.casefold()))


def _excerpt(row):
    # Older notes may carry an opaque media reference; current content
    # notes use the existing SQL identity instead.
    return re.sub(r"\n\nItem reference [^\n]+\n\n", "\n\n", row[3], count=1)


def _select(world, handle, question, check):
    with world.lock:
        db = world.db
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='tiktok_study_items'").fetchone():
            return {}, []
        through = db.execute("SELECT max(id) FROM vault_notes").fetchone()[0] or 0
        statuses = dict(db.execute("SELECT section,status FROM tiktok_study_scans WHERE handle=?", (handle,)))
        # Favor the original observations cited by a previous synthesis. Do
        # not use the generated overview as independent or current evidence.
        anchors = {r[0] for r in db.execute("""
            SELECT l.dst FROM tiktok_study_profiles a
            JOIN vault_notes n ON n.id=a.overview
            JOIN vault_provenance p ON p.note_id=n.id
            JOIN vault_links l ON l.src=n.id
            WHERE a.handle=? AND n.archived=0 AND p.writer=?""", (handle, notes.WRITER))}
    terms = _tokens(question) - _tokens(handle)
    coverage = {k: dict(status=statuses.get(k, "unscanned"), retained=0) for k in notes.SECTIONS}

    def scored(section):
        after = ""
        preferred = bool(terms & SECTION_TERMS[section])
        while True:
            check()
            with world.lock:
                page = db.execute(FACTS + """ AND i.section=? AND i.item>? AND i.note<=?
                        ORDER BY i.item LIMIT ?""", (handle, notes.WRITER, section, after, through, PAGE)).fetchall()
            coverage[section]["retained"] += len(page)
            for row in page:
                overlap = len(terms & _tokens(_excerpt(row)))
                yield (overlap, preferred, row[0] in anchors, row[0]), row
            if len(page) < PAGE:
                return
            after = page[-1][2]

    # Reserve a representative from each available stream before filling
    # remaining context by relevance. IDs break ties in favor of recent notes.
    first, rest = [], []
    for section in notes.SECTIONS:
        best = heapq.nlargest(CANDIDATES, scored(section))
        first.extend(best[:1])
        rest.extend(best[1:])
    ranked = sorted(first, reverse=True) + sorted(rest, reverse=True)
    return coverage, [row for _, row in ranked[:CANDIDATES]]


def _verify(world, handle, rows):
    # An owner edit, archive or reset supersedes all uses of that evidence,
    # even if it changed while Qwen was considering another cited note.
    markers = ",".join("?" for _ in rows)
    with world.lock:
        current = world.db.execute(FACTS + f" AND i.note IN ({markers})",
                                   (handle, notes.WRITER, *rows)).fetchall()
    if {r[0]: tuple(r) for r in current} != {k: tuple(v) for k, v in rows.items()}:
        raise ValueError("The saved evidence changed. Ask again to use current notes.")


def answer(service, handle, question, check):
    """Return one answer with the exact notebook excerpts Qwen could cite."""
    if not isinstance(question, str) or not question.strip():
        raise ValueError("Enter a question about this profile.")
    check()
    coverage, selected = _select(service.world, handle, question, check)
    if not selected:
        raise ValueError("No saved observations for this account yet.")
    import brain
    config = brain.read_config(service.data)
    while True:
        check()
        rows = {r[0]: r for r in selected}
        excerpts = {i: dict(id=i, section=row[1], text=_excerpt(row)) for i, row in rows.items()}
        data = dict(handle=handle, question=question.strip(), coverage=coverage, notes=list(excerpts.values()))
        schema = notes._object(dict(answer=dict(type="string"), sources=dict(
            type="array", maxItems=4, items=dict(type="integer", enum=list(rows)))))
        _verify(service.world, handle, rows)
        try:
            result = notes._ask(service, check, config, GUIDE, data, schema, lane="tiktok-question")
            break
        except notes._TooLarge:
            if len(selected) == 1:
                raise ValueError("Question and evidence exceed the model context. Try a shorter question.") from None
            selected = selected[:len(selected)//2]
    check()
    if not isinstance(result, dict) or set(result) != {"answer", "sources"}:
        raise ValueError("Unexpected profile answer format.")
    claim = notes._citation(dict(text=result["answer"], sources=result["sources"]), rows)
    _verify(service.world, handle, rows)
    return dict(answer=claim["text"] or "The saved observations for this account do not establish that.",
                sources=[excerpts[i] for i in claim["sources"]])
