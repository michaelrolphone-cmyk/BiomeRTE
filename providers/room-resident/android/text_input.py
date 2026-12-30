"""Literal editor text, without application-imposed content limits."""
def sanitize_text(value):
    if not isinstance(value, str):
        raise ValueError("Provide text for the editor")
    return "".join(c for c in value if (ord(c) >= 32 or c in "\t\n\r")
                   and not 0x7f <= ord(c) <= 0x9f
                   and not 0xd800 <= ord(c) <= 0xdfff
                   and ord(c) not in (0xfffe, 0xffff))

def clean_text(value):
    value = sanitize_text(value)
    if not value:
        raise ValueError("Provide text for the editor")
    return value


def editor_metadata(node):
    """Accept only complete metadata from the enrolled native accessibility capture."""
    import re
    token = node.get("editorId")
    mode, multiline = node.get("inputType"), node.get("multiline")
    limit = node.get("maxTextLength", -1)
    if not (isinstance(token, str) and re.fullmatch(r"[0-9a-f]{32}(?:[0-9a-f]{32})?", token)
            and type(mode) is int and 0 <= mode <= 0x7fffffff and type(multiline) is bool
            and type(limit) is int and -1 <= limit <= 0x7fffffff):
        return {}
    result = dict(editorId=token, inputType=mode, multiline=multiline)
    if limit >= 0:
        result["maxTextLength"] = limit
    return result


def observed_editor(ui):
    """A single native editor. A label or position alone cannot identify a field."""
    if (not ui or (ui.get("device"),ui.get("physical")) not in (("play",False),("physical",True)) or ui.get("sensitive")
            or ui.get("blocked") or ui.get("stale") or ui.get("captureState", "current") != "current"
            or not ui.get("package") or not ui.get("view") or not ui.get("surface")):
        return None
    window = ui.get("focusWindow") or {}
    if (window.get("package") != ui["package"] or window.get("protection")
            or type(window.get("windowId")) is not int or window["windowId"] < 0):
        return None
    fields = [n for n in ui.get("nodes", []) if n.get("editable") and n.get("focused")]
    if len(fields) != 1:
        return None
    node = fields[0]
    meta = editor_metadata(node)
    if not meta or type(node.get("showingHint")) is not bool:
        return None
    if node.get("editorState") == "empty" and node.get("textUnits") == 0:
        existing = ""
    elif (node.get("editorState") == "text" and not node["showingHint"] and ui.get("canReplace")
          and node.get("label") and len(node["label"].encode("utf-16-le")) == 2 * node.get("textUnits", -1)):
        existing = node["label"]
    else:
        return None
    return dict(package=ui["package"], window=dict(window), surface=ui["surface"], view=ui["view"],
                id=meta.pop("editorId"), inputMode=meta.pop("inputType"), existingText=existing,
                requirements=dict(meta, hint=node.get("hint", "")))


def editor_identity(field):
    """Stable identity/value of the actual native editor, not all screen pixels."""
    if not field:return None
    window=field["window"]
    return dict(package=field["package"],surface=field["surface"],id=field["id"],
                window={k:window.get(k) for k in ("package","windowId","windowType","kind","rotation")},
                existingText=field["existingText"],inputMode=field["inputMode"],requirements=field["requirements"])


def same_editor(original,current):
    return bool(original and current and editor_identity(original)==editor_identity(current))


def bound_edit(field, final_text, operation_id):
    """Set the final value once. Only an observed empty field uses append-style type."""
    import hashlib
    import json
    if not field or not isinstance(operation_id, str) or not operation_id:
        raise ValueError("Missing Android editor or language operation")
    if clean_text(final_text) != final_text:
        raise ValueError("The authored value contains unsupported control characters")
    requirements = field["requirements"]
    if not requirements["multiline"] and ("\n" in final_text or "\r" in final_text):
        raise ValueError("Android editor is single-line")
    limit = requirements.get("maxTextLength")
    if limit is not None and len(final_text.encode("utf-16-le")) > 2 * limit:
        raise ValueError("Text exceeds the observed Android editor limit")
    if final_text == field["existingText"]:
        raise ValueError("Android editor already contains the requested value")
    # The digest covers the original value, focused window, constraints and observed context,
    # without copying the original draft into another receipt.
    binding = dict(operationId=operation_id, editorId=field["id"],
                   digest=hashlib.sha256(json.dumps([operation_id, editor_identity(field), final_text], sort_keys=True).encode()).hexdigest())
    return dict(action="phone", target="replace" if field["existingText"] else "type",
                view=field["view"], input=dict(text=final_text, editorBinding=binding))


def validate_bound_edit(ui, target, data):
    binding = data.get("editorBinding")
    if not isinstance(binding, dict):
        raise ValueError("Invalid editor binding")
    expected = bound_edit(observed_editor(ui), data.get("text"), binding.get("operationId"))
    if target != expected["target"] or data != expected["input"]:
        # Existing durable actions from earlier releases retain strict exact-view
        # digest semantics; no widening of an old operation on a new screen.
        import hashlib,json
        current=observed_editor(ui)
        legacy=dict(expected["input"])
        legacy["editorBinding"]=dict(expected["input"]["editorBinding"],digest=hashlib.sha256(
            json.dumps([binding.get("operationId"),current,data.get("text")],sort_keys=True).encode()).hexdigest())
        if target != expected["target"] or data != legacy:
            raise ValueError("Android editor, draft or context changed before text entry")
        return legacy
    return expected["input"]
