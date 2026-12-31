"""Durable goal-episode projection for decision providers.

Receipts remain the canonical history. The model receives a compact, relevance
ordered selection plus whole-episode aggregates, not duplicated frames or a
new action policy. No app-specific workflow, reward, or stop rule.
"""
from collections import Counter,defaultdict
import hashlib,json

# A presentation/latency target, not a limit on durable actions or model context.
# The native worker can grow its context; preserve essential facts if this
# planning target is smaller than the mandatory current/last-step projection.
DEFAULT_HISTORY_BYTES=6144

def encoded(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False)

def history_target(provider):
    # The native provider may have an explicitly configured max context.
    # A byte target is a conservative text-sizing estimate, not a token count.
    state=getattr(provider,"state",None)
    info=state() if callable(state) else {}
    ctx=info.get("contextTokens") if isinstance(info,dict) else None
    return min(DEFAULT_HISTORY_BYTES,max(1024,ctx*2)) if type(ctx) is int and ctx>0 else DEFAULT_HISTORY_BYTES

def ancestry(read,previous):
    """Follow exact receipt links, never merge unrelated roots by goal text."""
    rows=[];seen=set();integrity="complete"
    while previous:
        if previous in seen:
            integrity="cycle-in-receipts";break
        seen.add(previous);row=read(previous)
        if not row:
            integrity="missing-receipt";break
        if row.get("id")!=previous:
            integrity="identity-mismatch";break
        rows.append(row);previous=row.get("continueFrom")
    return list(reversed(rows)),integrity

def _state_key(meta):
    if not isinstance(meta,dict) or meta.get("protected") or meta.get("matched") is False or not meta.get("view") or not meta.get("package"):return None
    return tuple(meta.get(k) for k in ("device","package","view"))

def _confidence(row):
    evidence=[]
    for d in row.get("decisions",[]):
        if d.get("kind")=="choice":
            advice=d.get("advice") or {};chosen=advice.get("selected") or {}
            if not chosen:continue
            for f in advice.get("finalists",[]):
                candidate=f.get("candidate") or {}
                if candidate.get("id")!=chosen.get("id"):continue
                c={"kind":"choice"}
                if candidate.get("description"):c["choice"]=candidate["description"]
                if "confidence" in f:c["confidence"]=round(f["confidence"],5)
                probability=(f.get("probabilities") or {}).get(chosen.get("id"))
                if probability is not None:c["selectedProbability"]=round(probability,5)
                evidence.append(c);break
        elif d.get("kind")=="bbox":
            for b in d.get("boxes",[]):
                c={"kind":"bbox","box":{k:round(v,4) for k,v in (b.get("box") or {}).items() if isinstance(v,(int,float))}}
                if "confidence" in b:c["confidence"]=round(b["confidence"],5)
                evidence.append(c)
    return evidence

def action(row):
    a=row.get("selected") or {}
    if not a:return None
    if a.get("domain")=="room":return {"domain":"room",**(a.get("operation") or {})}
    result={k:a[k] for k in ("target","input","visual") if k in a}
    control=a.get("control") or {}
    if control.get("label"):result["control"]=control["label"]
    return result

def _owner_intervention(row):
    outcome=row.get("outcome") or {}
    if row.get("manualIntervened") or outcome.get("manualIntervened"):return True
    return (row.get("actualResult") or row.get("meaning")) in (
        "Owner took manual control before replay; input not executed",
        "Owner took manual control before Android input",
        "Owner resumed resident before manual Android input",
    )

def _difference(a,b):
    if not _state_key(a) or not _state_key(b):return {"interactionChanged":None,"pixelsChanged":None}
    x=a.get("screenSHA256");y=b.get("screenSHA256")
    return {"interactionChanged":_state_key(a)!=_state_key(b),"pixelsChanged":x!=y if x and y else None}

def project(rows,latest,goal,integrity="complete",target_bytes=DEFAULT_HISTORY_BYTES):
    """Canonical equality is evaluated on full IDs; short aliases are only
    model-facing references. No camera/hash change is treated as goal success."""
    states={};frames={};visits=Counter();edges=Counter()
    last_view=None;records=[];status_counts=Counter();executed=0;physical=0;owner_interventions=0;unknown_gaps=0
    def point(meta):
        if not isinstance(meta,dict) or not meta:return None
        key=_state_key(meta);view=None;frame=None
        if key:
            if key not in states:states[key]="v"+str(len(states)+1)
            view=states[key]
        raw=meta.get("screenSHA256")
        if raw and key:
            if raw not in frames:frames[raw]="f"+str(len(frames)+1)
            frame=frames[raw]
        result={"view":view,"frame":frame}
        if meta.get("screenSize"):result["size"]=meta["screenSize"]
        if meta.get("protected"):result["protected"]=True
        if meta.get("blocked"):result["blocked"]=meta["blocked"]
        if meta.get("correlatedReceipt"):result["correlation"]="native receipt"
        elif meta.get("recoveredAfterReceipt"):result["correlation"]="recovered after native receipt"
        return result
    def visit(p,step,phase):
        nonlocal last_view
        view=p.get("view") if p else None
        if view and view!=last_view:
            visits[view]+=1
            last_view=view
        # Unavailable/protected gaps do not prove movement to another view.
    for idx,row in enumerate(rows):
        step=idx+1;before=row.get("before");admitted=row.get("admitted");after=row.get("after")
        later=(rows[idx+1].get("before") if idx+1<len(rows) else latest)
        b,a,c=point(before),point(admitted),point(after)
        for phase,p in (("observed",b),("admitted",a),("after",c)):
            if p is not None:visit(p,step,phase)
        # Do not visit later twice: next row's before / final current observation
        # will become a separate timeline observation, not an attributed effect.
        l=point(later)
        gap=_difference(after,later)
        pre=_difference(before,admitted)
        if gap.get("interactionChanged") or gap.get("pixelsChanged"):unknown_gaps+=1
        owner=_owner_intervention(row)
        if owner:owner_interventions+=1
        status=row.get("status","unknown");status_counts[status]+=1
        out=row.get("outcome") or {}
        # Older manual receipts used issued as executed, even for failed
        # handoffs. A changed recovery screen is still an observation, but
        # must not become a learned transition for an unconfirmed input.
        native=row.get("executed")
        if row.get("domain")!="room":
            if out.get("notExecuted") or out.get("inputStarted") is False:
                native=False
            elif native is not False and (out.get("uncertain") or out.get("ok") is not True):
                native=None
        linked=(native is True and admitted and status in ("operation-complete","input-accepted") and not owner
                and not (after or {}).get("recoveredAfterReceipt")
                and ("correlatedReceipt" not in (after or {})
                     or (row.get("operationId") and after["correlatedReceipt"]==row["operationId"])))
        effect=_difference(admitted,after) if linked else _difference(None,None)
        if native is True:
            if row.get("domain")=="room":physical+=1
            else:executed+=1
        rec={"step":step,"receipt":row.get("id"),"action":action(row),"status":status,
             "executed":native,"observed":b,"admitted":a,"after":c,"nextObservation":l,
             "beforeInputChange":pre,"observedEffect":effect,"betweenReceiptAndNextObservation":gap,
             "nextObservationAttribution":"unattributed",
             "nativeOutcome":{k:out[k] for k in ("ok","inputStarted","uncertain","notExecuted","fabricContact","physical") if k in out},
             "goalOutcome":"model-reported; unverified" if status=="goal-reported-complete" else "unverified"}
        if row.get("actualResult") and (native is True or out.get("ok") is not True):
            rec["nativeResult"]=row["actualResult"]
        if row.get("domain")=="room":
            rec["physicalChanges"]=row.get("changes",{})
            rec["phoneAccessAfter"]=(row.get("after") or {}).get("phoneAccess")
        if row.get("meaning") and status!="operation-complete":rec["meaning"]=row["meaning"]
        if owner:rec["ownerInterventionRecorded"]=True
        if row.get("command")!=goal:rec["earlierGoal"]=row.get("command")
        confidence=_confidence(row)
        if confidence:rec["decisionEvidence"]=confidence
        records.append(rec)
        av=(a or {}).get("view");cv=(c or {}).get("view")
        if linked and av and cv:
            edges[(av,cv,(row.get("selected") or {}).get("target"),((row.get("selected") or {}).get("control") or {}).get("label"))]+=1
    current=point(latest);visit(current,len(rows)+1,"latest")
    current_view=(current or {}).get("view")
    summary={"rootReceipt":rows[0].get("id") if rows else None,"lineageIntegrity":integrity,
             "priorSteps":len(rows),"executedInputs":executed,"executedPhysicalOperations":physical,"statusCounts":dict(status_counts),
             "knownOwnerInterventions":owner_interventions,"unattributedLaterChanges":unknown_gaps,
             "goalOutcome":"Unverified; native input and screen change alone do not establish goal completion.",
             "currentViewVisits":visits.get(current_view,0),
             "laterObservationMeaning":"Later observation is not attributed to the preceding input; delayed effect, owner input or other change is possible.",
             "transitionMeaning":"Interaction observed after native input; not proof of goal success."}
    projection={"schema":1,"goal":goal,"latest":current,"summary":summary,
                "steps":[],"observedTransitions":[],"omittedSteps":len(rows),"omittedTransitions":len(edges)}
    # Relevance: current-view edges/rows first, then repeated route or no-effect
    # evidence, then recency. This is an evidence selection, not a prohibition.
    related_views={current_view}
    if records:
        for k in ("observed","admitted","after","nextObservation"):related_views.add((records[-1].get(k) or {}).get("view"))
    related_views.discard(None)
    def relevance(rec):
        views=[(rec.get(k) or {}).get("view") for k in ("observed","admitted","after","nextObservation")]
        same=current_view is not None and current_view in views
        related=any(v in related_views for v in views)
        unchanged=rec["observedEffect"].get("interactionChanged") is False
        failed=rec["status"] not in ("operation-complete","input-accepted") or rec.get("executed") is not True
        return (same,related,unchanged or failed,rec["step"])
    ranked=sorted(records,key=relevance,reverse=True)
    if records:
        recent=list(reversed(records[-2:]));ranked=recent+[x for x in ranked if x not in recent]
    used=[]
    def size(p):return len(encoded(p).encode())
    # Most recent action and actual latest observation are indispensable.
    if ranked:used.append(ranked.pop(0))
    projection["steps"]=used.copy();projection["omittedSteps"]=len(rows)-len(used)
    edge_order=sorted(edges,key=lambda x:(current_view in x[:2],edges[x]),reverse=True)
    # Prior exact related action gets space before optional aggregate edges.
    if ranked:
        related=ranked.pop(0);used.append(related);projection["steps"]=sorted(used,key=lambda x:x["step"]);projection["omittedSteps"]=len(rows)-len(used)
        if size(projection)>target_bytes:
            used.pop();ranked.insert(0,related);projection["steps"]=used.copy();projection["omittedSteps"]=len(rows)-len(used)
    for edge in edge_order:
        av,cv,verb,label=edge
        item={"from":av,"to":cv,"action":verb,"executedCount":edges[edge]}
        if label:item["control"]=label
        projection["observedTransitions"].append(item);projection["omittedTransitions"]=len(edges)-len(projection["observedTransitions"])
        if size(projection)>target_bytes:
            projection["observedTransitions"].pop();projection["omittedTransitions"]=len(edges)-len(projection["observedTransitions"])
    for rec in ranked:
        used.append(rec);projection["steps"]=sorted(used,key=lambda x:x["step"]);projection["omittedSteps"]=len(rows)-len(used)
        if size(projection)>target_bytes:
            used.pop();projection["steps"]=sorted(used,key=lambda x:x["step"]);projection["omittedSteps"]=len(rows)-len(used)
    # Include explicit visit counts for states appearing in retained evidence.
    visible={current_view}
    for rec in projection["steps"]:
        for phase in ("observed","admitted","after","nextObservation"):
            visible.add((rec.get(phase) or {}).get("view"))
    for edge in projection["observedTransitions"]:visible.update((edge["from"],edge["to"]))
    projection["viewVisits"]={v:visits[v] for v in sorted(v for v in visible if v)}
    projection["viewIdentity"]={alias:{"device":key[0],"package":key[1]} for key,alias in states.items() if alias in visible}
    projection["summary"]["omittedDurablyRetained"]=projection["omittedSteps"]
    return projection


def resident_attempt(episode):
    """Compare only the latest phone method in this delegation revision.

    The resident supplies operation-joined feedback, unlike manual episodes.
    An ordinal locates a report, not an instruction to replay its coordinates.
    Never infer a hit, target identity or goal progress from a repeated gesture.
    """
    revision = episode.get("revision")
    if revision is None:
        return None
    row = next((r for r in reversed(episode.get("steps", ()))
                if r.get("goalRevision") == revision and r.get("action") == "phone"), None)
    if not row or not row.get("target") or not row.get("ordinal"):
        return None
    result = dict(report=row["ordinal"], method=row["target"])
    if row.get("scrollRegion"):
        result["scrollRegion"] = row["scrollRegion"]
    device = row.get("device") or {}
    if row.get("executed") is False:
        if row.get("observationSource") == "model selection report":
            return None
        result["delivery"] = "not executed"
    elif row.get("executed") is not True:
        result["delivery"] = "failure reported, execution uncertain" if row.get("status") == "operation-failed" else "unconfirmed"
    else:
        result["delivery"] = "input accepted" if row.get("confidence") == "input accepted" else "executed"
        before, after = device.get("before") or {}, device.get("after") or {}
        # The device records comparable captures and later changes separately.
        # A current screen alone cannot supply the missing half of a pair.
        if before.get("package") and after.get("package") and device.get("observedAt") is not None:
            result["observedPackages"] = [before["package"], after["package"]]
            if device.get("changed"):
                result["changed"] = device["changed"]
            elif before.get("controlsAvailable") is False or after.get("controlsAvailable") is False:
                result["controlComparison"] = "unavailable"
            elif device.get("status") == "input accepted; effect pending" and before["package"] == after["package"]:
                result["change"] = "none yet measured"
    return result


def compact_rejections(steps):
    """Fold consecutive equivalent native refusals in the wire copy only.

    Preserve the last report and every earlier ordinal. Matching redacted
    parameters describe the method, never identity of screens or controls.
    """
    compact = []
    prior = None
    for row in steps:
        key = None
        if (row.get("action") == "phone" and row.get("executed") is False
                and row.get("observationSource") in ("native operation admission", "current native availability")
                and row.get("goalRevision") is not None and type(row.get("ordinal")) is int):
            key = {k: v for k, v in row.items() if k not in ("ordinal", "at")}
        if key is not None and key == prior and row["ordinal"] == compact[-1]["ordinal"] + 1:
            old = compact.pop()
            row = dict(row, earlierMatchingRefusals=[*old.get("earlierMatchingRefusals", ()), old["ordinal"]])
        compact.append(row)
        prior = key
    return compact
