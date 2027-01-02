"""Compose a TikTok reply with Quinn. The Android worker owns all delivery."""
from urllib.error import HTTPError
from uuid import uuid4

import tiktok_study_notes as notes
from tiktok_dm_memory import MAX_REPLIES


def _prompts(context, persona, remaining):
    """Try the entire memory first. Shrink only after a real model limit.

    All new messages remain exact user turns. If needed, shorten the biggest
    history source at line or message boundaries, preserving the newest turns.
    No stored observations are changed when fitting the model window.
    """
    guide = f"""Continue your TikTok direct conversation in your own voice. Compose only the
reply text for this conversation. The Android worker handles navigation and sending.
The first user turn contains saved background for this thread. Profile observations are tentative.
Each subsequent user turn is a new message from your conversation partner. Respond to them together.
SharedMedia describes the actual video/post observed from an incoming message.
Use that knowledge to respond naturally to what was sent, not to a native
card placeholder. Do not confuse the video's creator or speech with the sender.
Return a JSON object with a replies array of 1 to {remaining} messages in sending order.
Each string is the actual message to send. Use as many as the conversation calls for within this range."""
    inputs = [{"role": "user", "content": row["text"]} for row in context["new"]]
    sources = {
        "memory": (context.get("memory") or "").splitlines(keepends=True),
        "profile": (context.get("profile") or "").splitlines(keepends=True),
        "earlierMedia": context.get("earlierSharedMedia",[]),
        "earlierMessages": [
            {"from": context["account"] if row["direction"] == "out" else context["handle"],
             "text": row["text"]}
            for row in context["thread"]
        ],
    }
    partial = False
    while True:
        background = dict(yourAccount=context["account"], conversationWith=context["handle"],
                          conversationNote=context.get("note"), profileNote=context.get("profileNote"),
                          partialContext=partial, earlierMessages=sources["earlierMessages"],
                          earlierSharedMedia=sources["earlierMedia"],sharedMedia=context.get("sharedMedia",[]),
                          memory="".join(sources["memory"]), profile="".join(sources["profile"]))
        yield [{"role": "system", "content": persona + "\n\n" + guide},
               {"role": "user", "content": notes._json(background)}, *inputs]
        if not any(sources.values()):
            return
        key = max((key for key in sources if sources[key]), key=lambda k: len(notes._json(sources[k])))
        rows = sources[key]
        half = len(rows) // 2
        sources[key] = rows[len(rows)-half:] if key in ("earlierMessages","earlierMedia") else rows[:half]
        partial = True


def _parse(response, remaining):
    replies = response.get("replies") if isinstance(response, dict) else None
    if not isinstance(replies, list) or not replies or any(
            not isinstance(message, str) or not message.strip() for message in replies):
        raise ValueError("Qwen returned no usable direct messages")
    return replies[:remaining]


def _generate(service, context, check, model, headers, persona, lane, remaining):
    import brain
    import model_log
    import quinn_config
    import thought_budget

    schema = notes._object(dict(replies=dict(type="array", minItems=1, maxItems=remaining,
                                             items=dict(type="string"))))
    response_format = dict(type="json_schema", json_schema=dict(name="tiktok_dm", schema=schema))
    wanted = lane["reasoningTokens"] if lane else 0
    configured = lane.get("outputTokens") if lane else None
    ticket = "tiktok-dm-" + uuid4().hex
    for messages in _prompts(context, persona, remaining):
        check()
        body = dict(model=model, stream=False, messages=messages, response_format=response_format,
                    thinking_budget_tokens=wanted)
        if lane:
            body = quinn_config.lane_wire(body, lane)
            body = brain.qwen_general_reasoning(body, lane["promptRef"])
        capacity, prompt = thought_budget.measure(body)
        check()
        limit = min(capacity, lane["contextTokens"]) if lane else capacity
        budget = limit - prompt
        if configured is not None:
            budget = min(budget, configured)
        if budget <= wanted:
            continue
        body["max_tokens"] = budget
        with service.thought_budget.reserve("tiktok-dm", capacity, prompt, wanted,
                                            protect_reasoning=True, lane_context=limit,
                                            answer_reserve=budget-wanted, strict=True, field_operation=ticket):
            check()
            # Field authorship enables Quinn's native, independently enforced
            # reasoning budget. Keep private DMs out of the raw model log.
            token = model_log.context.set((None, "field_author"))
            try:
                return _parse(brain._complete(body, headers), remaining)
            except HTTPError as exc:
                if not getattr(exc, "context_overflow", False):
                    raise
            except brain.TruncatedResponse:
                if configured is not None and budget >= configured:
                    raise
            finally:
                model_log.context.reset(token)
    raise notes._TooLarge("Incoming TikTok messages exceed the configured Qwen context")


def replies(service, context, check):
    """Return an ordered batch of plain messages. Never accept a model-selected target."""
    if not context or not context["new"] or context["remaining"] <= 0:
        return []
    check()
    import brain
    import quinn_config
    import resident_interface

    config = brain.read_config(service.data)
    settings = quinn_config.Store(service.data).read()["config"]
    lanes = [row for row in settings["lanes"] if row["enabled"]]
    lane = next((p for p in lanes if p["role"] == "critical"), None)
    template = resident_interface.read_system_prompt(service.data, brain.default_resident_prompt(config))
    custom = resident_interface.read_personality_instructions(service.data)
    persona = resident_interface.render_system_prompt(template, "critical", False, custom)
    if context.get("package"):
        app = resident_interface.read_owner_app_instructions(service.data).get(context["package"])
        if app:
            persona += "\n" + app

    def priority():
        try:
            check()
        except Exception:
            return False
        return True

    with notes._interruptible(service, check):
        slot, headers = brain.model_access(dict(config, shared_resident_inference=True,
                                                inference_priority=priority,
                                                admission_progress=lambda event: check()))
        with slot as model:
            check()
            return _generate(service, context, check, model, headers, persona, lane,
                             min(MAX_REPLIES, context["remaining"]))
