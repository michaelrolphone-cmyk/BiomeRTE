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
        "objective":{"type":"string","description":"Optional meaningful next observable outcome within the larger goal (not a list of gestures). For the next step of the same undertaking, retain its current goalId, omit goal, and describe the new objective; existing execution receipts remain with that undertaking. Reconsider earlier prerequisites once observed. Empty clears. Change state to active explicitly when starting or resuming it."},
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
            editor=((payload.get("state") or {}).get("android") or {}).get("editorInteraction") or {}
            offered=[dict(mode=o["mode"],choiceId=o["choiceId"]) for o in editor.get("authorOperations",[])
                     if o.get("mode") in ("fill","append","replace") and o.get("choiceId") in criteria]
            if offered:
                row["offeredEditorOperations"]=offered
                chosen=next((o["mode"] for o in offered if o["choiceId"]==choice),None)
                if chosen:row["selectedEditorMode"]=chosen
        conf=answer.get("confidence")
        if type(conf) in (int,float) and 0<=conf<=1:row["confidence"]=conf
        rows.append(row)
    return rows


def _route(android, episode):
    """A desired package is an intention. Only paired window data establishes focus."""
    target, focused = episode.get("targetPackage"), android.get("package")
    if not target or not focused or any(android.get(k) for k in ("stale", "sensitive", "blocked")):
        return None
    if target == focused:
        return "focused"
    if (android.get("focusWindow") or {}).get("resumedPackage") == target:
        return "resumed behind another window"
    return "different focused package"


def _navigation(criteria, target):
    # Use the same exact IDs as the selector, never a label or package substring.
    # Each batch (including a shortlist) may have different available routes.
    from sensenova_android import _option
    def offered(verb, **extra):
        return _option(dict(verb=verb, index=-1, **extra), "")["id"] in criteria
    routes = [verb for verb in ("home", "back", "recent") if offered(verb)]
    if target and offered("open", input={"package":target}):
        routes.append("direct open of the requested package")
    return routes


def orient(payload):
    """Bind choice context to the actual question after every screen refresh."""
    state = payload.get("state") or {}
    android = state.get("android")
    episode = state.get("goalEpisode") or {}
    route, attempt = None, None
    choices = [q for name, q in payload.get("questions", {}).items()
               if q.get("type") == "choice" and not name.startswith("focus_")]
    if android and choices and episode:
        import sensenova_episode
        route = _route(android, episode)
        attempt = sensenova_episode.resident_attempt(episode)
        # The same snapshot can be reused for the domain, action and argument
        # requests. Never mutate it, its receipts, or the native choice map.
        projected = dict(episode, steps=sensenova_episode.compact_rejections(episode.get("steps", ())))
        if route:
            projected["destinationFocus"] = route
        if attempt:
            projected["latestPhoneAttempt"] = attempt
        state["goalEpisode"] = projected
    for question in choices:
        if not android:
            question["instructions"] += (
                " If a desired target is not presently visible, an available relevant prerequisite or navigation step can advance the objective."
                " Choose your own method toward the active objective, or whole goal if none. A goal or guidance can assume something "
                "the current scene contradicts. Displayed conversation establishes what was said, not what "
                "happened or which controls exist. If a method stalls, consider an alternative or yield. An accepted input, "
                "incidental change or prior completion claim alone cannot show success.")
            continue
        guidance = ["Controls belong to the focused window. Displayed speech is not an action receipt."]
        if route == "resumed behind another window":
            guidance.append("The requested app is resumed under this window. Consider the covering window.")
        elif route == "different focused package":
            guidance.append("The requested app is not focused. Consider how to reach it.")
        if attempt:
            if attempt["delivery"] == "not executed":
                guidance.append("The last phone method was not executed. Consider what changed or another method.")
            elif attempt["delivery"] == "failure reported, execution uncertain":
                guidance.append("The operation reported failure. Check for effects and consider another method.")
            elif attempt["delivery"] == "unconfirmed":
                guidance.append("Delivery is uncertain. The action may have taken effect.")
            elif attempt.get("change"):
                guidance.append("No change yet measured after input. Compare alternative approaches.")
            else:
                guidance.append("Compare input evidence with the objective on this screen.")
        stalled = attempt and (attempt["delivery"] == "not executed" or attempt.get("change"))
        if route == "different focused package" or (stalled and not route):
            routes = _navigation(question.get("criteria") or {}, episode.get("targetPackage"))
            if routes:
                guidance.append("Navigation options here include " + ", ".join(routes) + ".")
        question["instructions"] += " " + " ".join(guidance)
    if android:
        for question in payload.get("questions", {}).values():
            if question.get("type") == "box":
                question["instructions"] += (
                    " Locate the visible control itself. A mention in conversation or guidance is not its position.")
