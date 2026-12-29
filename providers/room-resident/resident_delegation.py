"""Optional outcome-oriented delegation. Local note identities never leave the host.

The decision model chooses structured actions; it cannot synthesize a plan in
free text. This envelope communicates one independently observable milestone
of a continuing undertaking, optional neutral procedural advice and an app
identity only when the language model knows it. None is an execution receipt.
"""
from copy import deepcopy

FIELDS=("objective","targetPackage","proceduralGuidance","knowledgeRefs","milestoneId")
VIEW_FIELDS=FIELDS+("unresolvedKnowledgeRefs","planVersion","unresolvedMilestoneId")

def schema_fields():
    return {
        "objective":{"type":"string","description":"Optional meaningful next observable outcome within the larger goal (not a list of gestures). Use when the whole activity is too broad, a prerequisite is missing, or work yielded. Empty clears. Change state to active explicitly when starting or resuming it."},
        "milestoneId":{"type":"string","description":"Optional exact milestone ID in this linked resident intention. Local only. Explicit selection can supply its authored objective and, if no existing linked goal, its intention description as the larger goal. It is not observed progress. Empty clears the link."},
        "targetPackage":{"type":"string","description":"Optional exact Android package identity only when known from measured appIdentities, apps/catalog or reliable recall. It is a desired destination, not proof of current foreground or installation. Empty clears."},
        "proceduralGuidance":{"type":"string","description":"Optional concise remote-safe practical knowledge in your own words, from actual learned skills or general know-how. Describe a useful approach or affordance, not private notes, conversation, credentials, stale coordinates or claims of success. Empty clears."},
        "knowledgeRefs":{"type":"array","items":{"type":"integer","minimum":1},"description":"Optional local Obsidian note IDs underlying proceduralGuidance. Refer only to actual notes recalled/read. IDs and note contents remain local; only your remote-safe guidance reaches SenseNova. Empty clears."},
    }

def update(g,edit,world):
    for k in ("objective","targetPackage","proceduralGuidance"):
        if isinstance(edit.get(k),str):
            value=edit[k].strip()
            if value:g[k]=value
            else:g.pop(k,None)
    if isinstance(edit.get("knowledgeRefs"),list):
        valid=[];unresolved=[]
        for n in dict.fromkeys(v for v in edit["knowledgeRefs"] if type(v) is int and 0<v<2**63):
            row=world.db.execute("SELECT id FROM vault_notes WHERE id=? AND archived=0",(n,)).fetchone()
            (valid if row else unresolved).append(n)
        for key,value in (("knowledgeRefs",valid),("unresolvedKnowledgeRefs",unresolved)):
            if value:g[key]=value
            else:g.pop(key,None)

def remote(goal):
    fields={k:goal[k] for k in ("objective","targetPackage","proceduralGuidance") if goal.get(k)}
    if fields:
        fields["instructionMeaning"]=("The larger goal and optional objective describe future outcomes. "
            "Quinn's procedural guidance and desired app identity are advice, not observed screen contents or proof of success. "
            "Choose a feasible next step, including navigation or another prerequisite if useful; choose no input when none applies. "
            "An observed intermediate outcome is not achievement of the larger goal.")
    return fields

def focus(goal,episode=None):
    objective=(episode or {}).get("objective")
    return ("Current objective: "+objective+". Larger desired outcome: "+goal) if objective else goal

def completion(episode=None):
    return ("Current intermediate objective visibly achieved; larger goal not established; report without input."
            if (episode or {}).get("objective") else
            "Visible evidence establishes the entire goal is completed; no physical input.")

def skill_query(query,goal):
    # The current choice of topic remains independent; an objective supplies
    # an additional local skill-search cue, not a new attention mechanism.
    objective=(goal or {}).get("objective")
    if objective and (goal or {}).get("state") in ("active","yielded"):
        return " ".join(x for x in (query,objective,(goal or {}).get("goal","")) if x)
    return query

def receipt_decisions(payload,response):
    # Store model selections as model reports. No images, raw instructions,
    # selected text/labels, private notes or goal forecasts are copied here.
    rows=[]
    for key,question in payload.get("questions",{}).items():
        answer=(response.get("answers") or {}).get(key)
        if not isinstance(answer,dict):continue
        row={"question":key,"type":question.get("type")}
        criteria=question.get("criteria")
        if isinstance(criteria,dict):
            row["candidateCount"]=len(criteria)
            choice=answer.get("choice")
            if isinstance(choice,str) and choice in criteria:row["choiceId"]=choice
        conf=answer.get("confidence")
        if type(conf) in (int,float) and 0<=conf<=1:row["confidence"]=conf
        rows.append(row)
    return rows
