"""Dynamic resident action ownership. Native owner and SenseNova APIs are unchanged.

Availability is the provider's active serving contract, not the current goal,
selection result, occupied body, or availability of a particular observation.
"""
from copy import deepcopy
import resident_sleep

# These declare knowledge, preferences, digital configuration, correspondence,
# or media production rather than directing a sensorimotor interaction.
NON_MOTOR = {"think", "wait", "context_lookup", "review_experience", "review_progress", "delegate",
             "memory", "text", "read", "room_message", "room_read", "decision_assist",
             "photo", "video", "media_status", "prefer_fit", "style_room"}

def sensorimotor(action):
    import sensenova_manual
    return action in ("phone", "phone_result") or (
        action not in NON_MOTOR and sensenova_manual.is_room_action(action))

def route(service, now=None):
    import resident_nova
    if service is None:
        return {"mode":"direct", "providerAvailable":False}
    world = getattr(service, "world", None)
    if world is not None and resident_sleep.asleep(world,now):
        return {"mode":"sleep", "providerAvailable":False, "reason":"Sleep schedule; physical actions suspended"}
    data = getattr(service, "data", None)
    provider = resident_nova.ready_provider(data,now=now) if data is not None else None
    return {"mode":"sensenova" if provider is not None else "direct",
            "providerAvailable":provider is not None,
            "reason":"An existing SenseNova provider is ready" if provider is not None else "No existing SenseNova provider is ready"}

def offered(available, routing):
    mode=(routing or {}).get("mode","direct")
    result={k:deepcopy(v) for k,v in available.items()
            if mode=="direct" or not sensorimotor(k)}
    if mode=="sensenova":
        result["delegate"]=[]
    return result

def describe_delegated(routing, available):
    result=deepcopy(routing)
    if result.get("mode")=="sensenova":
        result["delegatedAffordances"]={
            "roomActions":[k for k in available if sensorimotor(k) and k not in ("phone","phone_result")],
            "androidActions":deepcopy(available.get("phone",[])),
            "meaning":"Observed native affordances; SenseNova independently rechecks current scene before execution. Not direct Quinn actions."
        }
    return result

def guidance(routing):
    return _routing_guidance(routing) + (
        " Unresolved support means unknown geometry, not that an object is hovering. "
        "Check contact receipts. Original support is historical.")


def observation_guidance(routing):
    """Short live capability declaration; the editable guide stays intact."""
    if (routing or {}).get('mode') != 'sensenova':
        return guidance(routing)
    return (
        "SenseNova is the sole physical/body and Android interaction interface; Room speech and local recall are direct. "
        "Use operation.action=delegate with operation.delegation for an independent outcome, or optional novaGoal with a different operation. "
        "A goal receipt is not execution. Give the larger goal and, if helpful, an observable intermediate objective. "
        "targetPackage is an exact measured app identity and destination, not current foreground; open can launch it directly. "
        "SenseNova cannot read private Room chat or thoughts; proceduralGuidance shares relevant practical knowledge, knowledgeRefs remain local. No private notes or credentials. "
        "state=active starts/resumes; paused/ended stop; change=revise keeps the undertaking, replace starts another. "
        "workingPlan shows your stored plan; use intention.id or a new intention description and optional intention.plan to retain a larger outcome, meaningful milestones, prerequisites, assumptions and questions. "
        "Choose a milestoneId and delegate a meaningful intermediate objective if useful, not individual taps. A yield without action invites checking an unmet prerequisite or changing approach. No automatic advance or mandatory plan. "
        "Yielded is not progress. Omit novaGoal while useful work continues; revise or leave it when you choose. "
        "Actual receipts establish effects, not predictions. Unresolved support means unknown geometry, not that an object is hovering. "
        "Room reply and historical lookup do not initiate physical work."
    )


def _routing_guidance(routing):
    mode=(routing or {}).get("mode","direct")
    if mode=="sensenova":
        return ("Current sensorimotor routing: SenseNova is the sole physical/body and Android interaction interface. "
                "The latest novaGoal is shared across thoughts. Conversation and recall are direct operations. "
                "A question about an earlier event needs historical evidence. Looking now cannot recover a past result. "
                "Choose operation delegate with a delegation object when issuing or changing independent physical work is your action. That explicit operation defaults to state=active unless you choose otherwise; the receipt is a goal edit, not physical completion. Optional top-level novaGoal can accompany another operation if you choose both. "
                "Use delegation.goal (or optional novaGoal.goal) for the remote-safe larger outcome including "
                "unmet prerequisites. SenseNova cannot read Room chat, your reply, or your private reasoning. "
                "Describe the desired result in plain language, including any locations, order or limits that matter. "
                "For a broad activity or yielded worker, you may retain novaGoal.goal and use objective for one meaningful observable prerequisite/outcome, not a list of gestures. Start the next objective with state=active when you deliberately want it to proceed. "
                "If known, targetPackage names an exact Android app from measured android.appIdentities, apps/catalog or reliable recall; it is a destination, not current screen evidence. PackageManager names identify apps; branding visible in a different app may be content or an ad. Direct open does not require the launcher icon. "
                "Share concise remote-safe proceduralGuidance from practical knowledge or recalled learnedSkills; knowledgeRefs are actual local note IDs, not exported. Let SenseNova choose means; an intermediate result does not complete the larger goal. "
                "A report or promise in Room chat does not send an instruction to SenseNova. If continuing is what you choose and current evidence shows the wrong context or yielded without the desired result, you can delegate a relevant intermediate outcome with observed prerequisites instead of repeating a report. "
                "No lookup is needed to delegate. SenseNova observes the scene and chooses methods independently. "
                "Omit novaGoal while it progresses. You can think about something else, learn or communicate meanwhile. "
                "Guidance alone supplies new context without replacing the goal. For a changed objective use change=revise "
                "to preserve its history or replace to switch activities. You can pause, resume or end work. "
                "Yielded means stopped choosing. Resuming authorizes further physical action. A request for information "
                "can be answered with room_message without resuming anything. A delivered Room reply is not an activity result; follow-up speech stays available. Omit unchanged fields and review settings. "
                "Distinguish a known obstacle from an action that may already have succeeded. "
                "Pending work may still finish. A repeated method without useful change invites a different hypothesis, "
                "new information or a change of focus. Never resend solely because evidence is missing. "
                "Use the available direct reasoning, correspondence, knowledge and media operations normally.")
    if mode=="direct":
        return ("SenseNova unavailable. Direct actions depend on current conditions. "
                "Earlier work may be unfinished.")
    return ""

def validate(action, observed, current, *, appearance_changed=False):
    """Reject stale unoffered proposals only; never discard independent cognition."""
    if not sensorimotor(action):
        return
    was=(observed or {}).get("mode","direct")
    mode=(current or {}).get("mode","direct")
    if was!="direct" or mode!="direct":
        raise ValueError("Direct physical/Android action was not available at observation or dispatch; use the current sensorimotor route.")
    # Instant owner appearance changes do not cancel thought or goals. A body
    # proposal that depends on the old geometry must instead be re-observed.
    if appearance_changed and action!="phone":
        raise ValueError("Appearance changed after the physical observation; the old body proposal was not executed.")

def style_changed(service, decision):
    """Owner wardrobe work changes observation revision, not unrelated thoughts."""
    if decision.get("action") in ("assist_outfit","assist_items","fit_scale","fit_default","fit_anchor","change"):
        service.owner_appearance_revision = getattr(service,"owner_appearance_revision",0)+1
    else:
        service.epoch += 1


def appearance_revision(service):
    return [getattr(service,"owner_appearance_revision",0),
            getattr(service.world,"s",{}).get("ownerGarmentRevision")]

def validate_android_observation(before, after, decision):
    """Qwen raw coordinate proposals retain their observed screen provenance.

    Owner direct input and the native SenseNova selection/receipt path use their
    existing atomic validation, independent of the linguistic model's latency.
    """
    import phone_control as android
    if decision.get("target") not in ("tap","hold","swipe"):
        return
    a=android.recovery_binding(before,decision);b=android.recovery_binding(after,decision)
    if not a or not b or any(a[k]!=b[k] for k in ("package","surface","device")):
        raise ValueError("The observed Android screen is no longer available for this coordinate proposal.")
    if a["view"]!=b["view"] and not (a["layout"] and a["layout"]==b["layout"] and a["labels"]==b["labels"]):
        raise ValueError("Android controls changed since observation; the stale coordinate proposal was not executed.")
