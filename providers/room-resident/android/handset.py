"""Android foreground perception and bounded UI actions on a single selected device."""
import hashlib
import json
import re
import shlex
import struct
import subprocess
from urllib.parse import urlencode, urlsplit
from xml.etree import ElementTree as ET

APP = "org.biomerte.room"
PLAY = "com.android.vending"
PACKAGE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+")
KEYS = {"back": "BACK", "home": "HOME", "enter": "ENTER", "recent": "APP_SWITCH", "delete": "DEL"}
SECRET = re.compile(r"\bpassword\b|\bpasscode\b|one.time.(?:code|pin|password)|"
                    r"(?:verification|security|authenticator).?code|"
                    r"\b(?:pin|otp|cvv|cvc|2fa)\b|credit.card|card.number|recovery.phrase", re.I)
AUTH = re.compile(r"accounts\.google\.com|email or phone|choose an account|"
                  r"sign in (?:to|with) google|verify (?:it.s|that it.s) you", re.I)
STATUS = re.compile(r"clock|status_bar|battery|mobile_signal|wifi_signal|system_icons|"
                    r"statusIcons|network_speed|notification_icon|signal_cluster", re.I)


class Declined(ValueError):
    """Fixed user-readable errors. Never include private command data."""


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
        match = re.search(r"\b" + key + r"=[^\n]*?\bu\d+\s+([\w.]+/[\w.$]+)", windows)
        if match and PACKAGE.fullmatch(match[1].partition("/")[0]):
            return match[1]
    return ""


def authentication(component):
    package, _, activity = component.partition("/")
    return (package in ("com.google.android.gsf.login", "com.google.android.setupwizard",
                        "com.google.android.gms", "com.android.managedprovisioning")
            or bool(re.search(r"ChooseAccount|AccountPicker|AddAccount|SignInActivity|"
                              r"CredentialManager|ConfirmDeviceCredential|GrantCredentials", activity, re.I)))


def hierarchy(xml, width, height):
    """Only labels and visible hit points leave the bridge, never the raw hierarchy."""
    if not xml or len(xml) > 4_000_000 or b"<!DOCTYPE" in xml:
        raise Declined("Android UI hierarchy unavailable")
    # Android writes a status line after the hierarchy and may prepend
    # its XML declaration. Parse only the hierarchy, keeping it off disk.
    start, end = xml.find(b"<hierarchy"), xml.rfind(b"</hierarchy>")
    if start < 0 or end <= start:
        raise Declined("Android UI hierarchy unavailable")
    root = ET.fromstring(xml[start:end+len(b"</hierarchy>")])
    rows, seen = [], set()
    for node in root.iter("node"):
        a = node.attrib
        ident = a.get("resource-id", "").split("/")[-1]
        if a.get("package") == APP:
            continue
        if a.get("package") == "com.android.systemui" and STATUS.search(ident):
            continue
        text = (a.get("text") or a.get("content-desc") or "").strip()
        label = text or ident
        detail = ' '.join([ident.replace('_', ' '), a.get("content-desc", ""), label])
        if (a.get("password") == "true" or SECRET.search(detail) or AUTH.search(detail)
                or authentication(a.get("package", ""))):
            return [], True
        if a.get("enabled") == "false" or a.get("visible-to-user") == "false":
            continue
        edit = a.get("editable") == "true" or a.get("class", "").endswith("EditText")
        if not label and (edit or a.get("clickable") == "true"):
            label = "Text field" if edit else "Button"
        bounds = re.fullmatch(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]", a.get("bounds", ""))
        if not label or not bounds:
            continue
        l, t, r, b = map(int, bounds.groups())
        l, t, r, b = max(0, l), max(0, t), min(width, r), min(height, b)
        if r <= l or b <= t:
            continue
        x, y = round(500 * (l+r) / width), round(500 * (t+b) / height)
        label = " ".join(label.split())[:100]
        if (x, y, label) not in seen:
            # Prefer actionable controls over internal layout identifiers.
            rank=0 if edit or a.get("clickable") == "true" else 1 if text else 2
            rows.append((rank,dict(label=label, x=x, y=y, editable=edit, focused=a.get("focused") == "true")))
            seen.add((x, y, label))
    rows.sort(key=lambda pair:(pair[0], pair[1]["y"], pair[1]["x"], pair[1]["label"]))
    return [row for _,row in rows[:48]], False


def observation(adb, component, png):
    package = component.partition("/")[0]
    if authentication(component) or not package:
        return dict(package=package, nodes=[], sensitive=True,
                    blocked="authentication" if package else "unavailable",
                    view=hashlib.sha256(component.encode()).hexdigest())
    width, height = struct.unpack(">II", png[16:24])
    if not (0 < width <= 16384 and 0 < height <= 16384):
        raise Declined("Invalid display size")
    nodes, sensitive, blocked = [], False, ""
    if package != APP:
        try:
            xml = adb("exec-out", "uiautomator", "dump", "--compressed", "/dev/tty", timeout=8)
            nodes, sensitive = hierarchy(xml, width, height)
            if sensitive:
                blocked = "private"
        except (ValueError, ET.ParseError, RuntimeError, OSError, subprocess.TimeoutExpired):
            # Do not disclose a raw screen if we couldn't check for password fields.
            sensitive = True
            blocked = "unavailable"
    surface = hashlib.sha256(json.dumps([component, width, height]).encode()).hexdigest()
    stamp = json.dumps([surface, nodes, sensitive, blocked], separators=(",", ":"))
    return dict(package=package, width=width, height=height, nodes=nodes, sensitive=sensitive,
                surface=surface, blocked=blocked,
                view=hashlib.sha256(stamp.encode()).hexdigest())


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
    if cmd.get("view") != state["view"]:
        raise Declined("Screen changed, inspect it again")
    if state["sensitive"] and cmd.get("target") not in ("back", "home"):
        raise Declined("Private or unavailable screen, owner input needed")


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
    elif target == "type":
        text = args.get("text")
        if not isinstance(text, str) or not re.fullmatch(r"[ -~]{1,256}", text) or "%s" in text:
            raise Declined("Keyboard requires 1-256 printable ASCII characters without %s")
        if not any(row["editable"] and row["focused"] for row in state["nodes"]):
            raise Declined("Tap an editable field first")
        argv = ["input", "text", text]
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
                query = args["text"]
                if not isinstance(query, str) or not query.isprintable() or not 1 <= len(query.strip()) <= 120:
                    raise Declined("Invalid Play search")
                url = "https://play.google.com/store/search?" + urlencode({"q":query.strip(), "c":"apps"})
            elif set(args) == {"package"} and isinstance(name, str) and PACKAGE.fullmatch(name):
                url = "market://details?id=" + name
            else:
                raise Declined("Supply the Play package or a search query")
            argv += ["-d", url, "-p", PLAY]
            expected = PLAY
        else:
            argv += ["-c", "android.intent.category.BROWSABLE", "-d", public_url(args.get("url"))]
            # The built-in WebView shell can ignore a second VIEW intent.
            # Use a full browser on the guest when installed. Leave USB defaults alone.
            if not state.get("physical") and "org.mozilla.fennec_fdroid" in state["apps"]:
                argv += ["-p", "org.mozilla.fennec_fdroid"]
                expected = "org.mozilla.fennec_fdroid"
    else:
        raise Declined("Unsupported phone request")
    # ADB shell joins arguments, even with shell=False. Quote once for Android's shell
    # and keep text and URLs out of the sidecar's process arguments.
    result = adb("shell", "sh", stdin=(shlex.join(argv)+"\n").encode(), timeout=16)
    if b"Error:" in result or b"Error type" in result or b"Status: timeout" in result:
        raise Declined("Android could not perform that action")
    if target == "browse" and not expected:
        # ActivityManager reports the app that actually handled the HTTPS intent.
        activity = re.search(rb"(?m)^Activity:\s*([\w.]+)/", result)
        if activity:
            expected = activity[1].decode("ascii")
    return expected
