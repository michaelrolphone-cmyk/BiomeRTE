"""Android foreground perception and bounded UI actions on a single selected device."""
import hashlib
import json
import re
import shlex
import struct
import subprocess
from urllib.parse import urlencode, urlsplit
from xml.etree import ElementTree as ET
try:
    from .text_input import clean_text, editor_metadata, validate_bound_edit
    from . import interaction_proof as interaction
except ImportError:
    from text_input import clean_text, editor_metadata, validate_bound_edit
    import interaction_proof as interaction

APP = "org.biomerte.room"
PLAY = "com.android.vending"
TIKTOK = ("com.zhiliaoapp.musically", "com.ss.android.ugc.trill")
PACKAGE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+")
KEYS = {"back": "BACK", "home": "HOME", "enter": "ENTER", "recent": "APP_SWITCH", "delete": "DEL"}
SECRET_FIELD = re.compile(r"\bpassword\b|\bpasscode\b|one.time.(?:code|pin|password)|"
                          r"(?:verification|security|authenticator).?code|"
                          r"\b(?:pin|otp|cvv|cvc|2fa)\b|credit.card|card.number|recovery.phrase", re.I)
AUTH_PROMPT = re.compile(r"email or phone|choose an account|"
                         r"verify (?:it.s|that it.s) you|verify your identity|"
                         r"enter (?:your |the )?(?:password|passcode|verification code|security code|one.time code|pin|otp)",re.I)
AUTH_ACTIVITY = re.compile(r"ChooseAccount|AccountPicker|AddAccount|SignInActivity|"
                           r"CredentialManager|ConfirmDeviceCredential|GrantCredentials|"
                           r"(?:^|[.$/])Login(?:Activity)?(?:$|[.$/])",re.I)
SECRET_VALUE = re.compile(r"\b(?:verification|security|authentication|authenticator|login|sign.in|one.time|recovery)\s+(?:code|pin|password|phrase)\s*(?:is|:|=)\s*\S{4,}|"
                           r"\b(?:your\s+)?(?:otp|pin|passcode|password)\s*(?:is|:|=)\s*\S{4,}|"
                           r"\b\d{4,12}\s+(?:is\s+)?(?:your|the)\s+[^\n]{0,30}(?:verification|security|authentication|login|sign.in|one.time)\s+code\b",re.I)
ACCOUNT_IDENTITY = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
STATUS = re.compile(r"clock|status_bar|battery|mobile_signal|wifi_signal|system_icons|"
                    r"statusIcons|network_speed|notification_icon|signal_cluster", re.I)


class Declined(ValueError):
    """Fixed user-readable errors. Never include private command data."""

class Uncertain(Declined):
    """A dispatched operation may have taken effect; do not claim failure."""


def packages(adb):
    raw = adb("shell", "cmd", "package", "query-activities", "--components",
              "--user", "current", "-a", "android.intent.action.MAIN",
              "-c", "android.intent.category.LAUNCHER")
    names = {line.split("/", 1)[0].strip() for line in raw.decode(errors="replace").splitlines()
             if "/" in line}
    return sorted((name for name in names if len(name)<=180 and PACKAGE.fullmatch(name)),
                  key=lambda name: (name not in (APP, PLAY), name))[:200]


def focus(adb):
    windows = adb("shell", "dumpsys", "window", "displays").decode(errors="replace")
    for key in ("mCurrentFocus", "mFocusedApp"):
        line=re.search(r"\b"+key+r"=([^\n]*)",windows)
        if not line:continue
        match=re.search(r"\bu\d+\s+([\w.]+/[\w.$]+)",line[1])
        if not match or not PACKAGE.fullmatch(match[1].partition("/")[0]):
            # The actual focus can be a system window with no Activity
            # component. Do not call the underlying resumed app foreground.
            return ""
        package, _, activity = match[1].partition("/")
        if activity.startswith(package + "."):
            return package + "/" + activity[len(package):]
        return match[1]
    return ""


def authentication(component):
    _, _, activity=component.partition("/")
    return bool(AUTH_ACTIVITY.search(activity))


def hierarchy_root(xml):
    """Parse the validated native hierarchy; never publish its raw contents."""
    if not xml or len(xml) > 4_000_000 or b"<!DOCTYPE" in xml:
        raise Declined("Android UI hierarchy unavailable")
    # Android writes a status line after the hierarchy and may prepend
    # its XML declaration. Parse only the hierarchy, keeping it off disk.
    start, end = xml.find(b"<hierarchy"), xml.rfind(b"</hierarchy>")
    if start < 0 or end <= start:
        raise Declined("Android UI hierarchy unavailable")
    return ET.fromstring(xml[start:end+len(b"</hierarchy>")])


def credential_input_type(value):
    """Android InputType class/variation, independent of typed characters."""
    try: mode=int(value)
    except (TypeError,ValueError):return False
    cls,variation=mode&15,mode&240
    return (cls==1 and variation in (128,144,224)) or (cls==2 and variation==16)


def credential_field(a, ident, description, raw):
    if credential_input_type(a.get("input-type")):return True
    # Credential label evidence must describe the field, not contain a
    # word anywhere in its text, resource name, or duplicated draft.
    showing=a.get("showing-hint",a.get("showing-hint-text",""))
    def credential_label(label):
        return bool(SECRET_FIELD.fullmatch(label.strip()) or AUTH_PROMPT.fullmatch(label.strip()))
    hints=(ident.replace("_"," "),a.get("hint",""),a.get("hint-text",""),
           description if description!=raw or showing=="true" else "")
    if any(credential_label(label) for label in hints):return True
    if showing=="true":return credential_label(raw)
    # Legacy hierarchies omit the hint bit. Only an exact field label (not
    # words in a sentence) is plausible placeholder evidence.
    return showing!="false" and credential_label(raw)


def hierarchy(xml, width, height, *, root=None):
    """Only labels and visible hit points leave the bridge, never the raw hierarchy."""
    root=hierarchy_root(xml) if root is None else root
    rows = {}
    auth_prompt=editable_visible=account_choice=account_identity=False
    for node in root.iter("node"):
        a = node.attrib
        ident = a.get("resource-id", "").split("/")[-1]
        if a.get("package") == APP:
            continue
        if a.get("package") == "com.android.systemui" and STATUS.search(ident):
            continue
        raw = a.get("text", "")
        description = a.get("content-desc", "").strip()
        hint = a.get("hint", "").strip() or a.get("hint-text", "").strip()
        text = raw.strip() or description or hint
        origin = "text" if raw.strip() else "description" if description else "hint" if hint else "resource" if ident else "generic"
        detail = ' '.join([ident.replace('_', ' '), description, a.get("hint", ""),
                           a.get("hint-text", ""), raw])
        edit = a.get("editable") == "true" or a.get("class", "").endswith("EditText")
        # Actual password fields remain private even in hidden controls. An
        # ordinary label such as "Pin" or an app named "Password manager"
        # does not alone make the unrelated focused display private.
        visible=a.get("visible-to-user")!="false"
        if a.get("password")=="true" or visible and (
                authentication(a.get("package","")+"/"+a.get("class",""))
                or edit and credential_field(a,ident,description,raw) or SECRET_VALUE.search(detail)):
            return [],True
        if visible:
            auth_prompt|=bool(AUTH_PROMPT.fullmatch((hint or description or raw).strip())) and (not edit or a.get("showing-hint",a.get("showing-hint-text",""))!="false")
            editable_visible|=edit
            account_choice|="choose an account" in detail.lower()
            account_identity|=bool(ACCOUNT_IDENTITY.search(detail))
        if a.get("enabled") == "false" or not visible:continue
        clickable = a.get("clickable") == "true"
        focused = a.get("focused") == "true"
        # TikTok sometimes renders just a counter on the actual action button.
        # Keep its accessible name so a count cannot masquerade as a control.
        if (a.get("package") in TIKTOK and clickable and not edit and description
                and re.fullmatch(r"[\d,. ]+[KMB]?", raw.strip(), re.I)):
            text = description
            origin = "description"
        label = text or ("Text field" if edit else ident or ("Button" if clickable else ""))
        bounds = re.fullmatch(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]", a.get("bounds", ""))
        if not label or not bounds:
            continue
        l, t, r, b = map(int, bounds.groups())
        l, t, r, b = max(0, l), max(0, t), min(width, r), min(height, b)
        if r <= l or b <= t:
            continue
        x, y = round(500 * (l+r) / width), round(500 * (t+b) / height)
        label = raw if edit and raw else label
        row = dict(label=label, x=x, y=y, editable=edit, focused=focused)
        if a.get("package") in TIKTOK and not edit:
            # Keep only the native label's kind, not the raw XML or hidden
            # identifiers. An unlabeled media control can otherwise become
            # a fictitious human message like its obfuscated resource name.
            row["labelOrigin"]=origin
            role=a.get("class","").split(".")[-1]
            if role:row["nativeRole"]=role
        # Keep the actual clipped rectangle for safe app-neutral editor
        # hit-testing. Coordinates share the existing normalized display space.
        # TikTok exposes many chat bubbles as passive text nodes. Keep their
        # measured rectangles too, without promoting them to tap targets.
        if edit or clickable or (a.get("package") in TIKTOK and text) or re.search(r"\b(?:send|submit|publish|post|confirm)\b", label, re.I):
            row["bounds"] = [round(1000*l/width), round(1000*t/height),
                             round(1000*r/width), round(1000*b/height)]
        if clickable:
            row["clickable"] = True
        if a.get("selected") == "true":
            row["selected"] = True
        if a.get("checkable") == "true" and a.get("checked") in ("true", "false"):
            row["checked"] = a["checked"] == "true"
        if edit:
            # Preserve even an identical hint. Equality of the visual label
            # and hint cannot distinguish a placeholder from real typed text.
            for value in (hint, description if description != label else ""):
                value = value or ""
                if value:
                    row["hint"] = value
                    break
            if focused and a.get("multiline") in ("true", "false"):
                try:
                    row.update(editor_metadata(dict(editorId=a.get("editor-id"), inputType=int(a["input-type"]),
                                                    multiline=a["multiline"]=="true",
                                                    maxTextLength=int(a.get("max-text-length", "-1")))))
                except (ValueError, KeyError):
                    pass  # No delegated edit without complete native metadata.
            shown = a.get("showing-hint", a.get("showing-hint-text", ""))
            if shown in ("true", "false"):
                row["showingHint"] = shown == "true"
            if shown == "true":
                row["editorState"], row["textUnits"] = "empty", 0
            elif shown == "false" or ("text" in a and not raw) or (hint and raw and raw != hint):
                # This length is raw editable text, not the truncated label.
                row["textUnits"] = len(raw.encode("utf-16-le")) // 2
                row["editorState"] = "text" if row["textUnits"] else "empty"
            else:
                # Older/fallback/custom hierarchies may omit the native bit.
                # Do not infer emptiness or selection length from display text.
                row["editorState"] = "unknown"
        # Duplicate layout nodes sometimes precede the real field or button.
        rank = (0 if edit and focused else 1 if edit else 2 if text and clickable
                else 3 if text else 4 if clickable else 5)
        key = (x, y, label)
        if key not in rows or rank < rows[key][0]:
            rows[key] = (rank, row)
    if auth_prompt and editable_visible or account_choice and account_identity:return [],True
    ordered = sorted(rows.values(), key=lambda p:(p[0], p[1]["y"], p[1]["x"], p[1]["label"]))
    return [row for _,row in ordered], False


def supports_replace(adb):
    # The enrolled native capture transport performs ACTION_SET_TEXT on the
    # actual focused editor, including on physical Android. The old SDK-35
    # assumption described key events, not this available transport.
    phone = getattr(adb, "__self__", None)
    return ((getattr(phone, "mode", None), getattr(phone, "physical", None))
            in (("play", False), ("physical", True))
            and callable(getattr(getattr(phone, "capture_stream", None), "edit_text", None)))


def window_evidence(root,component):
    if root is None:return None
    kind=root.get("focus-kind")
    if kind is None:
        if "/@window-" in component:raise Declined("Focused overlay identity unavailable")
        return None
    package=component.partition("/")[0]
    resumed=root.get("resumed-component","")
    resumed_package=resumed.partition("/")[0]
    window=root.get("focused-window","")
    window_type=root.get("window-type","unknown")
    rotation=root.get("rotation")
    protection=root.get("protected","")
    def valid_package(p):return p=="android" or bool(PACKAGE.fullmatch(p))
    if (kind not in ("accessibility-window","resumed-activity") or
            not valid_package(package) or root.get("focused-package")!=package or
            resumed and (not valid_package(resumed_package) or not re.fullmatch(r"[\w.]+/[\w.$]+",resumed)) or
            not re.fullmatch(r"-?\d+",window) or
            window_type!="unknown" and not re.fullmatch(r"\d+",window_type) or
            rotation is not None and rotation not in ("0","1","2","3") or
            protection not in ("","authentication","private-visible-window","unverified-visible-window","credential-field","credential-content","unverified-focused-window")):
        raise Declined("Focused window identity unavailable")
    ident=int(window)
    if kind=="accessibility-window":
        if (ident<0 or package==resumed_package and window_type not in ("2","3")
                or component!=package+"/@window-"+window):
            raise Declined("Focused overlay identity changed")
    elif not resumed or component!=resumed or package!=resumed_package:
        raise Declined("Resumed activity identity changed")
    result=dict(kind=kind,package=package,resumedPackage=resumed_package,windowId=ident,
                windowType=None if window_type=="unknown" else int(window_type),protection=protection)
    if rotation is not None:result["rotation"]=int(rotation)
    return result


def room_text_fingerprints(root,width,height):
    """Exact visible non-editable Room text from already paired accessibility.
    Only fingerprints and measured regions leave this method; they are not controls.
    """
    rows=[];seen=set()
    for node in root.iter("node"):
        a=node.attrib
        if (a.get("package")!=APP or a.get("visible-to-user")!="true" or a.get("password")=="true"
                or a.get("editable")=="true" or a.get("class","").endswith("EditText")):continue
        text=" ".join(a.get("text","").split())
        bounds=re.fullmatch(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]",a.get("bounds",""))
        if not text or not bounds:continue
        l,t,r,b=map(int,bounds.groups())
        l,t,r,b=max(0,l),max(0,t),min(width,r),min(height,b)
        if r<=l or b<=t:continue
        region=[round(1000*l/width),round(1000*t/height),round(1000*r/width),round(1000*b/height)]
        digest=hashlib.sha256(text.encode("utf-8")).hexdigest()
        key=(digest,*region)
        if key not in seen:
            seen.add(key);rows.append(dict(sha256=digest,bounds=region))
    return rows


def observation(adb, component, png, *, capture=None):
    package = component.partition("/")[0]
    metadata={}
    timing=getattr(capture,"timing",None)
    if timing is not None:metadata["captureTiming"]=timing
    if getattr(capture,"state",None):
        metadata.update(captureState=capture.state,captureReason=capture.reason)
    if authentication(component) or not package:
        return dict(package=package, nodes=[], sensitive=True,
                    blocked="authentication" if package else "unavailable",
                    view=hashlib.sha256(component.encode()).hexdigest(),**metadata)
    width, height = capture[1:3] if capture else struct.unpack(">II", png[16:24])
    if not (0 < width <= 16384 and 0 < height <= 16384):
        raise Declined("Invalid display size")
    nodes, sensitive, blocked, focus_window = [], False, "", None
    room_text=[];scroll_regions=[];hierarchy_complete=False
    if package != APP or (capture and b'password="true"' in capture[3]) or capture:
        try:
            xml = capture[3] if capture else adb("exec-out", "uiautomator", "dump", "--compressed", "/dev/tty", timeout=8)
            root=hierarchy_root(xml)
            if capture:focus_window=window_evidence(root,component)
            if package != APP or b'password="true"' in xml:
                nodes,sensitive=hierarchy(xml,width,height,root=root)
                hierarchy_complete=bool(capture and not sensitive)
            protection=(focus_window or {}).get("protection")
            if protection:
                sensitive=True;nodes=[]
                blocked={"authentication":"authentication","unverified-visible-window":"unavailable","unverified-focused-window":"unavailable"}.get(protection,"private")
            elif sensitive:blocked="private"
            elif package==APP and capture and (focus_window or {}).get("package")==APP:
                room_text=room_text_fingerprints(root,width,height)
            elif capture and package!=APP and (focus_window or {}).get("package")==package and not sensitive and not blocked:
                try: from . import scroll_regions as scroll
                except ImportError: import scroll_regions as scroll
                scroll_regions=scroll.from_hierarchy(root,width,height,package)
        except (ValueError, ET.ParseError, RuntimeError, OSError, subprocess.TimeoutExpired):
            # Do not disclose a raw screen whose privacy/focus cannot be verified.
            sensitive=True;blocked="unavailable";nodes=[]
    surface_fields=[component,width,height]
    if focus_window:
        surface_fields.extend([focus_window["windowId"],focus_window["windowType"],focus_window["kind"]])
        if "rotation" in focus_window:surface_fields.append(focus_window["rotation"])
    surface=hashlib.sha256(json.dumps(surface_fields).encode()).hexdigest()
    stamp=json.dumps([surface,nodes,sensitive,blocked]+([room_text] if room_text and not sensitive and not blocked else [])
                     +([scroll_regions] if scroll_regions and not sensitive and not blocked else []),separators=(",",":"))
    result=dict(package=package,width=width,height=height,nodes=nodes,sensitive=sensitive,
                canReplace=not sensitive and package != APP and supports_replace(adb),
                surface=surface,blocked=blocked,view=hashlib.sha256(stamp.encode()).hexdigest(),**metadata)
    if focus_window:
        result["focusWindow"]=focus_window
        result["nativeComponent"]=component
    if room_text and not sensitive and not blocked:
        result["roomVisibleTextFingerprints"]=room_text
    if hierarchy_complete and not sensitive and not blocked:result["hierarchyComplete"]=True
    if scroll_regions and not sensitive and not blocked:
        result["scrollRegions"]=scroll_regions
    return result


def public_url(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 2048 or not re.fullmatch(r"[!-~]+", value):
        raise Declined("A public HTTPS address is required")
    try:
        u = urlsplit(value)
        host = u.hostname or ""
        if (u.scheme == "https" and not u.username and "@" not in u.netloc and "\\" not in value
                and u.port in (None, 443) and not host.endswith((".local", ".internal", ".localhost", ".arpa", ".lan", ".home"))
                and re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,63}", host)):
            return value
    except ValueError:
        pass
    raise Declined("A public HTTPS address is required")


def position(args, suffix, state):
    point = []
    for axis, dimension in (("x", "width"), ("y", "height")):
        n = args.get(axis + suffix)
        if type(n) is not int or not 0 <= n <= 1000:
            raise Declined("Invalid Android touch location")
        point.append(str(round(n * (state[dimension] - 1) / 1000)))
    return point


def validate(cmd, state):
    if cmd.get("action") != "phone" or not isinstance(cmd.get("input", {}), dict):
        raise Declined("Invalid phone request")
    if "editorBinding" in cmd.get("input",{}):
        try:validate_bound_edit(state,cmd.get("target"),cmd["input"])
        except ValueError as error:raise Declined(str(error)) from error
    elif cmd.get("view") != state["view"]:
        proof=cmd.get("interactionProof") or {}
        # Only this explicit native modal Back proof may use the freshly
        # revalidated actual modal instead of an old full-screen view.
        if not (cmd.get("target")=="back" and proof.get("version")==8 and proof.get("target")=="back"):
            raise Declined("Screen changed, inspect it again")
    if state["sensitive"] and cmd.get("target") not in ("back", "home"):
        raise Declined("Private or unavailable screen, owner input needed")


def verify_window(adb,state,component,*,command=None,evidence=None):
    """Recheck a real accessibility window and exact public/private view.
    The caller must separately enforce owner/model input permissions."""
    stream=getattr(getattr(adb,"__self__",None),"capture_stream",None)
    if not stream or not state.get("focusWindow"):raise Declined("Focused Android window unavailable")
    try:capture=stream.verify_frame(__import__("time").monotonic())
    except (EOFError,OSError,RuntimeError,ValueError) as exc:raise Declined("Focused Android window unavailable") from exc
    if capture[0]!=component or not capture[4]:raise Declined("Android focused window changed")
    fresh=observation(adb,component,None,capture=capture)
    proof=(command or {}).get("interactionProof")
    if proof is not None:
        # Same native focus and dimensions, with the actual *new* paired image.
        # This does not apply to owner or protected-screen gestures.
        fresh.update(device=state.get("device"),physical=state.get("physical"))
        check=interaction.verify(proof,fresh,capture[4],command.get("target"),command.get("input"))
        if evidence is not None:evidence.update(check)
        if check["status"]!="verified":raise Declined(check["reason"])
    elif "editorBinding" in (command or {}).get("input",{}):
        fresh.update(device=state.get("device"),physical=state.get("physical"))
        try:validate_bound_edit(fresh,command["target"],command["input"])
        except ValueError as error:raise Declined(str(error)) from error
    else:
        for field in ("surface","view","focusWindow","sensitive","blocked"):
            if fresh.get(field)!=state.get(field):raise Declined("Android focused window changed")
    return component


def same_foreground(adb, state, *, command=None):
    if state.get("focusWindow"):
        if state.get("sensitive"):raise Declined("Private Android window")
        return verify_window(adb,state,state["nativeComponent"],command=command)
    component = focus(adb)
    if (component.partition("/")[0] != state["package"] or authentication(component)
            or hashlib.sha256(json.dumps([component, state["width"], state["height"]]).encode()).hexdigest()
            != state["surface"]):
        raise Declined("Android foreground changed")
    return component


def select_field(adb, state, field):
    """Select existing text without deleting it. Verify before inserting anything."""
    if (state.get("device") != "play" or state.get("physical") or not state.get("canReplace")
            or state.get("package") == APP):
        raise Declined("Replacement unavailable on this phone")
    if field.get("editorState") == "unknown":
        raise Declined("Editor text or hint is unverified")
    if field.get("showingHint") is True or field.get("editorState") == "empty":
        raise Declined("Use type for an empty field")
    size = field.get("textUnits", len(field["label"].encode("utf-16-le")) // 2)
    if not size:
        raise Declined("Use type for an empty field")
    component = same_foreground(adb, state)
    if adb("shell", "input", "keycombination", "KEYCODE_CTRL_LEFT", "KEYCODE_A").strip():
        raise Declined("Android did not accept select all")
    # A successful key event does not establish that the app honored Ctrl+A.
    # Recheck privacy and the focused field, then extract just the two numeric
    # selection offsets on-device. Never transfer a raw input-method dump.
    stream=getattr(getattr(adb,"__self__",None),"capture_stream",None)
    xml = stream.selection(component) if stream else adb("exec-out", "uiautomator", "dump", "--compressed", "/dev/tty", timeout=8)
    nodes, private = hierarchy(xml, state["width"], state["height"])
    if private or [n for n in nodes if n["editable"] and n["focused"]] != [field]:
        raise Declined("The selected field changed")
    offsets = adb("shell", "sh", stdin=(
        b"dumpsys input_method | sed -nE "
        b"'s/^[[:space:]]*mCursorSelStart=([0-9]+) mCursorSelEnd=([0-9]+).*/\\1 \\2/p'\n"))
    if (not re.fullmatch(rb"[0-9]+ [0-9]+", offsets.strip())
            or sorted(map(int, offsets.split())) != [0, size] or focus(adb) != component):
        raise Declined("Could not verify full field selection")


def compose_intent(adb, state, args):
    """Open one Room album item in TikTok's visible editor on the paired Play AVD."""
    name, media = args.get("package"), args.get("media")
    if (state.get("device") != "play" or state.get("physical") is not False
            or state.get("canCompose") is not True or name not in TIKTOK or name not in state["apps"]):
        raise Declined("TikTok sharing requires the paired Play phone")
    if (set(args) != {"package", "media"} or not isinstance(media, str)
            or not re.fullmatch(r"[a-f0-9]{32}\.(jpg|mp4)", media)):
        raise Declined("Choose one finished Room photo or video")
    if adb("shell", "am", "get-current-user").strip() != b"0":
        raise Declined("Room album is unavailable on this Android profile")
    collection, mime = ("images", "image/jpeg") if media.endswith(".jpg") else ("video", "video/mp4")
    # Match phone_album's published row on primary storage. Never take a URI,
    # path, collection, attachment type or Android component from a message.
    base = f"content://media/external_primary/{collection}/media"
    where = (f"_display_name='{media}' AND relative_path='DCIM/Room/' AND mime_type='{mime}' "
             "AND _size>0 AND is_pending=0 AND is_trashed=0")
    query = shlex.join(["content", "query", "--user", "0", "--uri", base,
                        "--projection", "_id", "--where", where])
    result = adb("shell", "sh", stdin=(query+"\n").encode(), timeout=6)
    row = re.fullmatch(rb"Row:\s*0\s+_id=([1-9][0-9]{0,18})", result.strip())
    if not row:
        raise Declined("Could not verify a unique file in the Room album")
    uri = base + "/" + row[1].decode("ascii")
    same_foreground(adb, state)
    # The data URI scopes the temporary read grant even when Android's shell
    # does not migrate EXTRA_STREAM to ClipData. Only TikTok can receive it.
    return ["am", "start", "-W", "--user", "0", "-a", "android.intent.action.SEND",
            "-p", name, "-t", mime, "-d", uri, "--eu", "android.intent.extra.STREAM", uri,
            "--grant-read-uri-permission"]


def perform(adb, cmd, state):
    """Dispatch fixed verbs. Reject stale views and any unknown verb before input."""
    validate(cmd, state)
    target, args = cmd.get("target"), cmd.get("input", {})
    expected = None
    if target in KEYS:
        argv = ["input", "keyevent", "KEYCODE_" + KEYS[target]]
    elif target in ("tap", "swipe", "hold"):
        start = position(args, "", state)
        if target == "tap":
            argv = ["input", "tap", *start]
        else:
            end = position(args, "2", state) if target == "swipe" else start
            argv = ["input", "swipe", *start, *end, "400" if target == "swipe" else "850"]
    elif target in ("type", "replace"):
        try:
            text = clean_text(args.get("text"))
        except ValueError as error:
            raise Declined(str(error)) from error
        fields = [row for row in state["nodes"] if row["editable"] and row["focused"]]
        if len(fields) != 1:
            raise Declined("Tap an editable field first")
        bound = "editorBinding" in args
        if bound:
            try:
                validate_bound_edit(state, target, args)
            except ValueError as error:
                raise Declined(str(error)) from error
        elif target == "replace" and set(args) != {"text"}:
            raise Declined("Supply only the replacement text")
        # Play's existing automation session can atomically set the literal
        # focused editor instead of injecting dozens of lossy IME key events.
        stream=getattr(getattr(adb,"__self__",None),"capture_stream",None)
        if ((state.get("device"),state.get("physical")) in (("play",False),("physical",True))
                and state["package"]!=APP and getattr(getattr(adb,"__self__",None),"mode",None)==state.get("device")
                and getattr(getattr(adb,"__self__",None),"physical",None)==state.get("physical")):
            if stream is None:
                raise Declined("Exact editor entry awaits a fresh Android capture")
            component=same_foreground(adb,state,command=cmd if bound else None)
            if target=="replace" and (not state.get("canReplace") or fields[0].get("editorState")!="text"):
                raise Declined("Replacement needs a verified nonempty editor")
            if bound:
                return stream.edit_text(component,fields[0],text,target=="replace",operation_id=args["editorBinding"]["operationId"])
            else:
                stream.edit_text(component,fields[0],text,target=="replace")
            return None
        if bound:
            raise Declined("Bound editor requires enrolled native capture")
        # The legacy ADB key-event transport cannot deliver arbitrary literal
        # Unicode or %s. Do not silently alter text or partially select a field.
        if not re.fullmatch(r"[ -~]+", text) or "%s" in text:
            raise Declined("Literal Unicode editor transport is unavailable on this device")
        if target == "replace":
            select_field(adb, state, fields[0])
        argv = ["input", "text", text]
    elif target == "compose":
        argv = compose_intent(adb, state, args)
        expected = args["package"]
    elif target == "open":
        name = args.get("package")
        if not isinstance(name, str) or not PACKAGE.fullmatch(name) or name not in state["apps"]:
            raise Declined("App is not in the launcher")
        # Launcher activities often lack CATEGORY_DEFAULT. Resolve the actual
        # component, including any launch alias, instead of relying on -p.
        intent = ["-a", "android.intent.action.MAIN", "-c", "android.intent.category.LAUNCHER"]
        result = adb("shell", "cmd", "package", "resolve-activity", "--brief",
                     "--user", "current", *intent, name)
        choices = [line.strip() for line in result.decode(errors="replace").splitlines()
                   if re.fullmatch(re.escape(name)+r"/[.\w$]+",line.strip())]
        if len(choices) != 1:
            raise Declined("No unique Android launcher activity")
        argv = ["am", "start", "-W", *intent, "-n", choices[0]]
        expected = name
    elif target in ("browse", "store"):
        argv = ["am", "start", "-W", "-a", "android.intent.action.VIEW"]
        if target == "store":
            name = args.get("package")
            if PLAY not in state["apps"]:
                raise Declined("Google Play is not installed")
            if set(args) == {"text"}:
                try:
                    query = clean_text(args["text"])
                except ValueError as error:
                    raise Declined(str(error)) from error
                url = "https://play.google.com/store/search?" + urlencode({"q":query, "c":"apps"})
            elif set(args) == {"package"} and isinstance(name, str) and PACKAGE.fullmatch(name):
                url = "market://details?id=" + name
            else:
                raise Declined("Supply the Play package or a search query")
            argv += ["-d", url, "-p", PLAY]
            expected = PLAY
        else:
            url=public_url(args.get("url"))
            argv += ["-c", "android.intent.category.BROWSABLE", "-d", url]
            if "package" in args:
                name=args["package"]
                if not isinstance(name,str) or not PACKAGE.fullmatch(name) or name not in state["apps"]:
                    raise Declined("Link handler is not installed")
                # Resolve the actual public VIEW activity inside that package.
                # Do not modify global link defaults or launch an arbitrary
                # component. The native chooser must not become the target.
                intent=["-a","android.intent.action.VIEW","-c","android.intent.category.BROWSABLE","-d",url,"-p",name]
                # Quote through the existing shell transport so the URL is
                # not put in process arguments or interpreted as shell text.
                query=["cmd","package","resolve-activity","--brief","--user","current",*intent]
                result=adb("shell","sh",stdin=(shlex.join(query)+"\n").encode(),timeout=8)
                choices=[line.strip() for line in result.decode(errors="replace").splitlines()
                         if re.fullmatch(re.escape(name)+r"/[.\w$]+",line.strip())]
                if len(choices)!=1:raise Declined("No unique installed Android link handler")
                argv += ["-p",name]
                expected=name
            # The built-in WebView shell can ignore a second VIEW intent.
            # Use a full browser on the guest when installed. Leave USB defaults alone.
            elif not state.get("physical") and "org.mozilla.fennec_fdroid" in state["apps"]:
                argv += ["-p", "org.mozilla.fennec_fdroid"]
                expected = "org.mozilla.fennec_fdroid"
    else:
        raise Declined("Unsupported phone request")
    # ADB shell joins arguments, even with shell=False. Quote once for Android's shell
    # and keep text and URLs out of the sidecar's process arguments.
    result = adb("shell", "sh", stdin=(shlex.join(argv)+"\n").encode(), timeout=16)
    if b"Error:" in result or b"Error type" in result or b"Status: timeout" in result:
        raise Declined("Android could not perform that action")
    if target == "compose" and not re.search(rb"(?m)^Status:\s*ok\s*$", result):
        raise Declined("Could not confirm the TikTok editor launch")
    if target == "browse" and not expected:
        # ActivityManager reports the app that actually handled the HTTPS intent.
        activity = re.search(rb"(?m)^Activity:\s*([\w.]+)/", result)
        if activity:
            expected = activity[1].decode("ascii")
    return expected
