"""Owner questions use one account's saved observations, with no Android access."""
import re

import tiktok_study_notes as notes


GUIDE = notes.RULES + """
Answer the owner's question about the selected account using the relevant saved observations. Continue the selected conversation: resolve follow-up references using its prior exchanges. Earlier answers are conversation context, not additional source observations. Include useful concrete details, and link the original notes that support the answer. Distinguish content by Posts, Likes, Reposts and Following. """
FACTS = """SELECT i.note,i.section,i.item,n.body
           FROM tiktok_study_items i
           JOIN vault_notes n ON n.id=i.note
           JOIN vault_provenance p ON p.note_id=n.id
           WHERE i.handle=? AND p.writer=? AND n.archived=0 AND n.kind='fact'"""


def _excerpt(row):
    # Older notes may carry an opaque media reference; current content
    # notes use the existing SQL identity instead.
    return re.sub(r"\n\nItem reference [^\n]+\n\n", "\n\n", row[3], count=1)


def _select(world,handle,question,check):
    check()
    with world.lock:
        db=world.db
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='tiktok_study_items'").fetchone():
            return {},[]
        statuses=dict(db.execute("SELECT section,status FROM tiktok_study_scans WHERE handle=?",(handle,)))
        rows=db.execute(FACTS+" ORDER BY i.note",(handle,notes.WRITER)).fetchall()
    coverage={k:dict(status=statuses.get(k,"unscanned"),retained=sum(r[1]==k for r in rows)) for k in notes.SECTIONS}
    return coverage,rows


def answer(service, handle, question, check, history=()):
    """Return one answer with the exact notebook excerpts Qwen could cite."""
    if not isinstance(question, str) or not question.strip():
        raise ValueError("Enter a question about this profile.")
    check()
    coverage, selected = _select(service.world, handle, question, check)
    if not selected:
        raise ValueError("No saved observations for this account yet.")
    import brain
    config = brain.read_config(service.data)
    excerpts={r[0]:dict(id=r[0],section=r[1],text=_excerpt(r)) for r in selected}
    def ask(data,allowed):
        schema=notes._object(dict(answer=dict(type="string"),sources=dict(type="array",items=dict(type="integer",enum=list(allowed)))))
        response=notes._ask(service,check,config,GUIDE,data,schema,lane="tiktok-question")
        return notes._citation(dict(text=response["answer"],sources=response["sources"]),allowed)
    def visit(rows):
        data=dict(handle=handle,question=question.strip(),coverage=coverage,notes=rows)
        if history:data["conversation"]=history
        allowed={i for r in rows for i in ([r["id"]] if "id" in r else r["sources"])}
        try:return ask(data,allowed)
        except (notes._TooLarge,brain.TruncatedResponse):
            if len(rows)<2:raise
            mid=len(rows)//2
            left,right=visit(rows[:mid]),visit(rows[mid:])
            # If the combined answers cannot fit, preserve both actual answers
            # rather than discard a subset of the owner's evidence.
            combined=[dict(answer=x["text"],sources=x["sources"]) for x in (left,right)]
            try:return ask(dict(handle=handle,question=question.strip(),coverage=coverage,partialAnswers=combined,**({"conversation":history} if history else {})),allowed)
            except (notes._TooLarge,brain.TruncatedResponse):
                return dict(text="\n\n".join(x["text"] for x in (left,right) if x["text"]),sources=list(dict.fromkeys(left["sources"]+right["sources"])))
    claim=visit(list(excerpts.values()))
    check()
    return dict(answer=claim["text"],sources=[excerpts[i] for i in claim["sources"]])
