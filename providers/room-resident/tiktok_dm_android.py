"""TikTok direct messages through the Room's paired Android UI.

Inbox names locate rows. An opened thread has a separately verified peer.
Only the last Send tap consumes an operation in the conversation ledger.
A successful input receipt still requires observation of the outgoing bubble.
"""
from contextlib import contextmanager
import re
import time
import uuid

import phone_control as android
import resident_sleep
import tiktok_study_android as study
from android import interaction_proof, scroll_regions

Unavailable = study.StudyUnavailable
_TITLE = {"inbox", "direct messages", "messages"}
_OTHER = {"activities", "activity", "new followers", "system notifications",
          "message requests", "new activity", "friend suggestions", "suggested accounts",
          "friends", "following", "follow back", "follow", "search", "requests",
          "new messages", "new message", "create group chat", "suggested friends",
          "activity & new followers", "new followers has moved.", "contacts"}
_SUGGESTIONS = {"suggested accounts", "suggested friends", "people you may know"}
_BADGE = re.compile(r"\b(?:unread|new messages?|\d+\+? (?:new|unread) messages?)\b", re.I)
_SEND = {"send", "send message"}
_RECEIPT = re.compile(r"(?:seen|read|sent|delivered|sending(?:…|\.\.\.)?|failed to send|not sent|tap to retry)"
                      r"(?:\s+(?:at\s+)?(?:\d+:\d\d(?: ?[ap]m)?|\d+\s*(?:s|m|h|d|minutes?|hours?) ago))?", re.I)
_PRESENCE = re.compile(r"(?:online|active now|active \d+\s*\w+ ago|typing(?:…|\.\.\.)?)", re.I)
_META = re.compile(r"(?:seen|read|sent|delivered|sending…?|failed to send|not sent|"
                   r"tap to retry|double tap to like|reply|more options|typing…?|"
                   r"(?:today|yesterday|mon(?:day)?|tue(?:sday)?|wed(?:nesday)?|thu(?:rsday)?|"
                   r"fri(?:day)?|sat(?:urday)?|sun(?:day)?|[0-9./-]+)?[, ]*"
                   r"\d+:\d\d(?: ?[ap]m)?|today|yesterday|profile picture|avatar|button)", re.I)


def _tab(node):
    label = study._label(node)
    return node["y"] > 845 and re.match(r"^(?:inbox|messages)(?:$|[, (]+(?:\d|unread|new))", label)


def alert_identity(ui):
    """A notification only requests a fresh inbox scan. Never use it as a prompt."""
    if (not ui or ui.get("stale") or ui.get("blocked") or ui.get("sensitive")
            or ui.get("package") not in study.PACKAGES):
        return False
    for node in ui.get("nodes", ()):
        label = study._label(node)
        if _tab(node) and (_BADGE.search(label) or re.search(r"\b[1-9]\d*\b", label)):
            return label
        if _tab(node) and node.get("bounds"):
            for badge in ui["nodes"]:
                if _inside(node["bounds"], badge) and re.fullmatch(r"[1-9]\d*\+?", study._label(badge)):
                    return (label, study._label(badge))
        if node["y"] < 200 and re.match(r"(?:new (?:direct )?message from |\d+ new messages?\b)", label):
            return label
    return False


def has_alert(ui):
    return bool(alert_identity(ui))


def _inbox(ui):
    return not any(n.get("editable") and n.get("focused") for n in ui["nodes"]) and any(
        (n["y"] < 200 and study._label(n) in _TITLE) or (_tab(n) and study._selected(n))
        for n in ui["nodes"])


def _inside(box, node):
    l, t, r, b = box
    return l <= node["x"] <= r and t <= node["y"] <= b


def _region(ui):
    # A horizontal story/sticker carousel is not the conversation list.
    regions = [r for r in ui.get("scrollRegions", ())
               if not set(r["nativeActions"]) & {"left", "right"}
               and "pager" not in r["label"].lower()]
    if _inbox(ui):
        # USB TikTok reports both the entire tab host (forward/backward
        # switches tabs) and the list between the toolbar and tab bar.
        tabs = [n for n in ui["nodes"] if _tab(n)]
        inside = [r for r in regions if not any(_inside(r["bounds"], n) for n in tabs)]
        if inside:
            regions = inside
    return max(regions, key=lambda r: r["bounds"][3]-r["bounds"][1], default=None)


def _recommendations(ui):
    # The same recycler continues with suggested people below the last
    # conversation. Its native forward action then means more suggestions.
    return min((n["y"] for n in ui["nodes"] if not n.get("clickable")
                and study._label(n) in _SUGGESTIONS), default=None)


def _row_label(node):
    return re.sub(r"(?:,? (?:button|tab))+$", "", node["label"].strip(), flags=re.I)


def _inbox_rows(ui, verified_names=()):
    """Return the measured row controls alongside their visible metadata.

    Some Android versions combine the name, preview and badge in one accessible
    button. Others expose a row layout and several child text controls.
    """
    region = _region(ui)
    box = region["bounds"] if region else [0, 0, 1000, 1000]
    end = _recommendations(ui)
    # Keep category titles alongside their children until we know the row
    # name. Dropping "System notifications" early promotes its preview to a
    # fictitious conversation.
    controls = [n for n in ui["nodes"] if not n.get("editable") and _inside(box, n)
                and not _tab(n) and (end is None or n["y"] < end)]
    candidates = []
    for node in controls:
        if not node.get("clickable"):
            continue
        bounds = node.get("bounds")
        # A row spans the middle of its parent list. Never use the adjacent
        # camera, avatar, quick-like or Follow button as the row target.
        if bounds and not bounds[0] <= (box[0] + box[2]) // 2 <= bounds[2]:
            continue
        children = [n for n in controls if n is not node and bounds and _inside(bounds, n)
                    and not n.get("clickable") and n.get("bounds") and _row_label(n)]
        children.sort(key=lambda n: (n["y"], n["x"]))
        labels = [_row_label(n) for n in children]
        raw = _row_label(node)
        if (labels and labels[0].casefold() in _OTHER | _TITLE | _SUGGESTIONS
                or raw.casefold() in _OTHER | _TITLE | _SUGGESTIONS):
            continue
        if bounds and len(children) > 1:
            # Passive avatar descriptions and trailing badges are siblings
            # of the two left-aligned name/preview lines, not message text.
            left = children[0]["bounds"][0]
            column = [n for n in children if n["bounds"][0] == left]
            if len(column) >= 2:
                labels = [_row_label(n) for n in column]
        if not labels or (raw and ("," in raw or "\n" in raw) and not raw.startswith(labels[0])):
            labels = re.split(r"\n|,\s+", raw, maxsplit=1) + labels
        elif len(labels) == 1:
            labels = re.split(r"\n|,\s+", labels[0], maxsplit=1)
        labels = [v.strip() for v in labels if v.strip()]
        if not labels:
            continue
        name = re.sub(r"^(?:chat|conversation|direct messages?) with\s+", "", labels[0], flags=re.I)
        tagged = re.fullmatch(r"(.+?)\s+\(?(@[\w.]+)\)?", name)
        handle = (tagged[2] if tagged else name if re.fullmatch(study.HANDLE, name) else None)
        if tagged:
            name = tagged[1]
        if name.casefold() in _TITLE | _OTHER | _SUGGESTIONS | {"button"} or _META.fullmatch(name):
            continue
        # Require evidence this is a conversation, not a screen toolbar or
        # recommended account. A handle in a *preview* never identifies a peer.
        if not (handle or len(labels) > 1 or name != labels[0]):
            continue
        preview = " ".join(labels[1:])
        # A displayed native notification destination is not a DM
        # conversation. This is actual app semantics, not a display-name
        # blacklist: e.g. the paired UI's system-service row says this.
        if re.fullmatch(r"notifications will show up here[.!]?",preview.strip("\u200e\u200f "),re.I):
            continue
        # Positive thread evidence from the actual native row. A bare
        # name+two labels is insufficient; the real human empty thread
        # says "Say hi". Actual incoming/outgoing message rows may expose
        # a timestamp, unread badge or peer avatar alongside the preview.
        explicit=bool(handle or re.match(r"^(?:chat|conversation|direct messages?) with\s+",labels[0],re.I)
                      or re.search(r"\b(?:say hi|start a (?:chat|conversation)|send a message|no messages yet|you are now friends)\b",preview,re.I)
                      or re.match(r"^(?:you|sent)\s*:",preview,re.I))
        peer_row=bool(preview and (any(re.search(r"\b(?:profile picture|avatar|icon)\b",_row_label(n),re.I) and any(other["x"]>n["x"] for other in children) for n in children)
                    or any(_BADGE.search(_row_label(n)) or re.search(r"\b(?:today|yesterday|\d{1,2}:\d{2}|\d+\s*(?:m|h|d|minutes?|hours?|days?) ago)\b",_row_label(n),re.I) for n in children)))

        unread = bool(_BADGE.search(preview) or any(
            n.get("label", "").isdigit() and n["x"] > node["x"] for n in children))
        if not (explicit or peer_row or unread or name in verified_names):continue
        row = dict(name=name, handle=handle.lower() if handle else None,
                   preview=preview, unread=unread)
        candidates.append((node, row))
    return sorted(candidates, key=lambda item: item[0]["y"])


def _profile_handle(ui, own=False):
    """Read the profile's native username even when decorated by TikTok."""
    # The paired phone can append a single non-word glyph to the handle.
    # Preserve every username character, including a final zero. Ask the
    # profiler to check the stats, personal controls and uniqueness as usual.
    nodes = []
    for n in ui["nodes"]:
        if n["y"] < 360 and n.get("clickable"):
            match = re.fullmatch(r"[^\w@.]?(" + study.HANDLE + r")[^\w@.]?", study._label(n))
            if match:
                n = dict(n, label=match[1])
        nodes.append(n)
    return study._header(dict(ui, nodes=nodes), own)


def _composer(ui):
    return study._one(n for n in ui["nodes"] if n.get("editable"))


def _heading(ui, name, handle=None):
    """Only identify a peer in the thread toolbar, outside the timeline."""
    editor = _composer(ui)
    if not editor or ui["package"] not in study.PACKAGES:
        return None
    region = _region(ui)
    top = (region or {}).get("bounds", [0, 0])[1]
    title = [n for n in ui["nodes"] if n["y"] < (top or 200) and not n.get("editable")]
    # The inbox can add a direction mark absent from the thread toolbar.
    # Keep the stored route unchanged and verify the actual profile below.
    labels = {name.strip("\u200e\u200f").casefold(), handle}
    matching = [n for n in title if _row_label(n).strip("\u200e\u200f").casefold() in labels]
    if not matching:
        return None
    if any(re.fullmatch(r"\d+ (?:members|participants)", study._label(n)) for n in title):
        return None
    # TikTok can expose two passive copies of the name (avatar and
    # text) and an active-status line in one clickable toolbar. Require
    # the actual name inside a unique control between Back and Call/More.
    # Do not relax the phone's general control resolver for other screens.
    if not any(n.get("clickable") for n in matching):
        left = [n for n in title if n.get("clickable") and study._label(n) == "back"]
        right = [n for n in title if n.get("clickable")
                 and study._label(n) in {"voice call", "video call", "more", "more options"}]
        parents = [n for n in title if n.get("clickable") and n.get("bounds")
                   and any(_inside(n["bounds"], child) for child in matching)
                   and any(b["x"] < n["bounds"][0] and n["bounds"][1] <= b["y"] <= n["bounds"][3]
                           for b in left)
                   and any(b["x"] > n["bounds"][2] and n["bounds"][1] <= b["y"] <= n["bounds"][3]
                           for b in right)
                   and not any(_inside(n["bounds"], b) for b in left + right)]
        if len(parents) == 1:
            matching = parents
    # Without a measured timeline start, a handle in the first message can
    # fall in the same vertical band as the toolbar. Only trust the actual
    # name control there, otherwise follow it to the profile for identity.
    if not top:
        matching = [n for n in matching if ui["nodes"][android.canonical_control_index(
            ui, ui["nodes"].index(n))].get("clickable")]
        if not matching:
            return None
        title = [min(matching, key=lambda n: n["y"])]
        matching = title
    handles = {_row_label(n).lower() for n in title if re.fullmatch(study.HANDLE, _row_label(n))}
    if len(handles) > 1 or handle and handles and handle not in handles:
        return None
    node = next((n for n in matching if n.get("clickable")), matching[0])
    return node, next(iter(handles), None)


def _send_button(ui):
    editor = _composer(ui)
    if not editor:
        return None
    bounds = editor.get("bounds")
    return study._one(n for n in ui["nodes"] if n.get("clickable") and not n.get("editable")
                      and study._label(n) in _SEND
                      and (bounds[1] <= n["y"] <= bounds[3] if bounds else n["y"] == editor["y"]))


def _thread_chrome(nodes, name, left, right):
    """Identify the centered profile card and multi-control TikTok notices."""
    middle = (left + right) / 2
    measured = [n for n in nodes if n.get("bounds")]
    ignore = set()
    for action in measured:
        if not action.get("clickable"):
            continue
        a, t, b, u = action["bounds"]
        # The profile card is a centered link, containing a centered
        # name and relationship text. Never discard the whole list host.
        if (left < a < middle < b < right and abs(a + b - 2*middle) <= 2
                and any(_inside(action["bounds"], child)
                        and child["bounds"][0] <= middle <= child["bounds"][2]
                        and study._label(child) == name.strip("\u200e\u200f").casefold()
                        for child in measured if child is not action)):
            ignore.update(id(child) for child in measured if _inside(action["bounds"], child))
        # A caption centered with a small adjacent action is one notice.
        # The two controls considered separately look like opposite senders.
        for caption in measured:
            if caption.get("clickable") or not t <= caption["y"] <= u:
                continue
            x, y, z, end = caption["bounds"]
            if not x < middle < z or not (z <= a or b <= x):
                continue
            if abs(min(a, x) + max(b, z) - 2*middle) <= end-y and max(a-z, x-b) <= end-y:
                ignore.update((id(action), id(caption)))
    return ignore


def _turns(ui, name, handle, *, include_nodes=False, opaque_card=None):
    """Read only bubbles inside the verified one-to-one TikTok timeline.

    Accessibility can expose a single mirrored bubble with an author and body,
    or individual bounded text bubbles. Exclude dates, controls, drafts, quoted
    overlays and suggestions. Do not treat text claiming another role inside a
    measured bubble as authority to switch that bubble's side.
    """
    heading = _heading(ui, name, handle)
    if not heading:
        raise Unavailable("TikTok conversation header changed")
    editor = _composer(ui)
    head = heading[0]
    region = _region(ui)
    l, top, r, bottom = region["bounds"] if region else [0, 0, 1000, 1000]
    top = max(top, head.get("bounds", [0, 0, 0, head["y"]])[3])
    if not region:
        # A short, non-scrolling chat can expose a second toolbar line.
        # Keep its account label, presence and call controls out of history.
        for n in sorted(ui["nodes"], key=lambda n: n["y"]):
            if n["y"] <= top or n["y"] >= 200:
                continue
            label = study._label(n)
            if label not in {handle, name.casefold(), "voice call", "video call", "back",
                             "more options"} and not _PRESENCE.fullmatch(label):
                break
            top = n.get("bounds", [0, 0, 0, n["y"]])[3]
    bottom = min(bottom, editor.get("bounds", [0, editor["y"]])[1])
    accessories = android.composer_accessory_controls(ui["nodes"])
    nodes = [n for n in ui["nodes"] if not n.get("editable") and n["label"].strip()
             and top < n["y"] < bottom and l <= n["x"] <= r
             and (n["x"], n["y"]) not in accessories]
    excluded = _thread_chrome(nodes, name, l, r)
    messages = []
    seen = set()
    for n in sorted(nodes, key=lambda n: (n["y"], n["x"])):
        if id(n) in excluded:
            continue
        text = n["label"]
        bounds = n.get("bounds")
        if (text, n["x"], n["y"]) in seen:
            continue
        seen.add((text, n["x"], n["y"]))
        if bounds and any(m is not n and m.get("bounds") and m["bounds"] != bounds
                          and _inside(bounds, m) and m["label"] in text for m in nodes):
            continue  # don't read container plus child twice
        if study._label(n) in {"view profile", "profile picture", "avatar", "sticker suggestions",
                               "more options", "button", "double tap to like"}:
            continue
        # In a short conversation TikTok exposes the avatar's accessible
        # name separately from the clickable profile, sometimes offset to
        # the left. The inbox adds a bidi mark absent on these labels.
        # Only a timeline can establish an isolated peer label as a turn.
        if (study._label(n) in {name.strip("\u200e\u200f").casefold(), handle}
                and (not region or n.get("clickable"))):
            continue
        # In this app a single one-to-one bubble is inset from one edge of
        # the chat list. Centered system notices do not carry a sender.
        direction = None
        if bounds and abs(2*n["x"] - l - r) > 2:
            left, right = bounds[0] - l, r - bounds[2]
            if left < right:
                direction = "in"
            elif left > right:
                direction = "out"
        if not direction:
            match = re.fullmatch(r"(You|" + re.escape(name) + "|" + re.escape(handle)
                                 + r"):\s?(.+)", text, re.I | re.S)
            if not match:
                continue
            direction = "out" if match[1].lower() == "you" else "in"
            text = match[2]
        elif direction == "out" and not n.get("clickable") and _RECEIPT.fullmatch(text.strip()):
            # An app receipt on our side is not a second outgoing bubble.
            # The same words sent by the other person remain a real turn.
            continue
        message=dict(direction=direction,text=text,_node=n)
        origin=n.get("labelOrigin")
        # A resource ID, generic control label or editor hint is not a
        # person's message text. Preserve an actually measured video card,
        # but require positive native/visual card evidence before it enters
        # the durable conversation. A genuine short word typed by the peer
        # remains ordinary text, regardless of its spelling.
        if origin=="hint":
            continue
        if origin in ("resource","generic"):
            if not (_card_target(ui,message) or opaque_card and opaque_card(ui,message)):
                continue
            message["text"]="Shared video"
        if not include_nodes:message.pop("_node")
        messages.append(message)
    return messages


def _video_reference(label):
    """Native link/card action, not the occurrence of 'video' in chat text."""
    from urllib.parse import urlsplit
    text=label.strip()
    try:
        url=urlsplit(text)
        if (url.scheme in ("http","https") and url.hostname in
                ("www.tiktok.com","tiktok.com","m.tiktok.com","vm.tiktok.com","vt.tiktok.com")
                and ("/video/" in url.path or url.path.startswith("/t/") or url.hostname in ("vm.tiktok.com","vt.tiktok.com"))):
            return True
    except ValueError:pass
    return bool(re.fullmatch(r"(?:open|watch|play|view|shared|sent) (?:a |the |this )?(?:tiktok )?(?:video|post)(?:[,:].*)?",text,re.I))


def _card_target(ui,message):
    """Resolve native media action to the actual message's clickable surface."""
    node=message["_node"];bounds=node.get("bounds")
    if not bounds:return None
    candidates=[]
    for n in ui["nodes"]:
        box=n.get("bounds")
        if not box or n.get("editable") or not n.get("clickable"):continue
        if n!=node and not (box[0]<=bounds[0] and box[1]<=bounds[1] and box[2]>=bounds[2] and box[3]>=bounds[3]):continue
        children=[c for c in ui["nodes"] if c is not n and c.get("bounds") and _inside(bounds,c)]
        explicit=_video_reference(n["label"]) or any(_video_reference(c["label"]) for c in children)
        # A native video role is adequate evidence, unlike a plain message
        # which happens to contain the word "video".
        role=str(n.get("nativeRole",n.get("className",n.get("class","")))).casefold()
        explicit=explicit or role.endswith("videoview")
        if explicit:candidates.append(n)
    if not candidates:return None
    candidates.sort(key=lambda n:(n["bounds"][2]-n["bounds"][0])*(n["bounds"][3]-n["bounds"][1]))
    return candidates[0]


def _observed_turns(ui,name,peer,opaque_card=None):
    return _turns(ui,name,peer,include_nodes=True,opaque_card=opaque_card)

def _opaque_card_identity(entry):
    n=entry["_node"]
    return (entry["direction"],n.get("label"),n.get("labelOrigin"),
            n.get("nativeRole"),tuple(n.get("bounds") or ()))


def _without_nodes(rows):
    return [{k:v for k,v in row.items() if k!="_node"} for row in rows]

def _key(item):
    if "direction" in item:
        return item["direction"], item["text"]
    # An unread count, relative timestamp or a new preview can change
    # between two adjacent pages. Match the route separately from its text.
    return item.get("handle"), item["name"]


def _overlap(before, after):
    """Longest suffix/prefix match preserves adjacent identical messages."""
    a = [_key(x) for x in before[-len(after):]] if after else []
    b = [_key(x) for x in after[:len(a)]]
    for size in range(len(a), 0, -1):
        if a[-size:] == b[:size]:
            return size
    return 0


def _tail(expected, visible):
    return bool(visible and _overlap(expected, visible) == len(visible))


def thread_changed(device, watched):
    """A visible arrival triggers re-navigation and verification, never delivery."""
    ui = device.ui
    if not watched or not study._eligible(ui) or ui["package"] not in study.PACKAGES:
        return False
    session, name, peer, history = watched
    if session != device.session or not _heading(ui, name, peer):
        return False
    visible = _turns(ui, name, peer)
    return bool(visible and visible[-1]["direction"] == "in" and not _tail(history, visible))


class _NavigationChanged(Unavailable):
    """The paired frame changed before a navigation command was issued."""


def dispatch(world, now, frame):
    """World.handset owns the lock and transaction until command handoff."""
    ticket = getattr(world, "dm_input", None)
    if not ticket or ticket.get("issued") or "ok" in ticket:
        return None

    def decline(reason):
        ticket.update(ok=False, error=reason)

    dev = world.device
    owner_read = bool(getattr(world, "dm_owner_read", False))
    if (not getattr(world, "dm_active", False) or (world.s.get("paused") and not owner_read) or dev.manual
            or dev.session != ticket["session"] or bool(ticket.get("ownerRead")) != owner_read):
        return decline("Conversation no longer owns Android")
    if owner_read:
        if ticket.get("reserve") or ticket["target"] not in ("open", "tap", "swipe", "back"):
            return decline("Owner inbox checks only navigate")
    elif ticket["generation"] != world.sleep_generation or resident_sleep.asleep(world, now):
        return decline("Conversation no longer owns Android")
    if dev.await_next or study._busy(world) or not frame:
        return None
    ui = dev.current(now)
    if not study._eligible(ui):
        return None
    if ui["bridgeInstance"] != ticket["bridge"] or ui["package"] != ticket["package"]:
        return decline("Conversation Android surface changed")
    try:
        ticket["check"]()
        if ticket.get("verify") and not ticket["verify"](ui):
            return decline("Conversation or composer changed")
    except Exception:
        return decline("Conversation interrupted")
    target, data = ticket["target"], ticket["input"]
    if not android.rebind(ticket, ui, frame):
        if not ticket.get("reserve") and target in ("back", "tap", "swipe"):
            ticket["navigationChanged"] = True
        return decline("Measured Android control changed")
    if not android.resident_effect_safe(ui, target, data):
        return decline("Android control unavailable")
    reserve = ticket.get("reserve")
    hit = android.control(ui, target, data)
    if owner_read and target == "tap" and hit and hit.get("editable"):
        return decline("Inbox checks do not edit messages")
    if reserve:
        if (target != "tap" or not ticket.get("verify") or not hit or hit != _send_button(ui)
                or not reserve(ticket["id"])):
            return decline("Conversation send no longer authorized")
    elif target == "tap" and hit and not hit.get("editable"):
        label = study._label(hit)
        if label in _SEND:
            return decline("No reply authorized")
        if label in {"follow", "follow back", "unfollow", "like", "share", "post", "repost",
                     "invite", "send gift", "delete", "block", "report", "video call", "voice call"}:
            return decline("TikTok navigation control has another effect")
        # The profiler's visual tab fallback can see a label under another
        # control. A measured hit must still be a navigation tab.
        if (not ticket.get("verify") and not _tab(hit) and
                label not in _TITLE | {"profile", "me", "button", ""}):
            return decline("TikTok navigation target changed")
    ticket["issued"] = True
    return dev.dispatch(ticket)


def acknowledge(world, uid, ok, error=None, *, not_started=False):
    if not re.fullmatch(r"dm-[a-f0-9]{32}", uid):
        return False
    ticket = getattr(world, "dm_input", None)
    if not ok and not_started and (not ticket or ticket["id"] != uid or "ok" not in ticket):
        from tiktok_dm_memory import not_started as release_unissued
        release_unissued(world.db, uid)
    if ticket and ticket["id"] == uid and ticket.get("issued"):
        if "ok" not in ticket and ticket.get("reserve") and not not_started:
            ticket["forget_draft"]()
        if "ok" not in ticket and ok and ticket.get("edited"):
            ticket["edited"]()
        ticket.setdefault("ok", ok)
        if not ok:
            ticket.setdefault("error", "Android declined the conversation command")
    # Consume late receipts without exposing another task to them.
    return True


class Browser(study.Browser):
    """Share the profiler's session-paired reader, account and tab navigation."""
    def __init__(self, service, check):
        self._live = check
        self.owner_read = bool(getattr(service.world, "dm_owner_read", False))
        self._until = None
        self.name = self.peer = None
        self.must_show_handle = False
        if not hasattr(service, "dm_drafts"):
            service.dm_drafts = {}
        super().__init__(service, self._check)

    def _draft_key(self):
        return self.account, self.peer, self.session

    def _forget_draft(self):
        self.service.dm_drafts.pop(self._draft_key(),None)
        w=self.service.world
        if getattr(w,"db",None) is not None and self.account and self.peer:
            with w.lock:
                inside=w.db.in_transaction
                w.db.execute("DELETE FROM tiktok_dm_drafts WHERE account=? AND peer=?",(self.account,self.peer))
                if not inside:w.db.commit()

    def _remember_draft(self,key,value):
        self.service.dm_drafts[key]=value
        w=self.service.world
        if getattr(w,"db",None) is not None:
            with w.lock:
                inside=w.db.in_transaction
                w.db.execute("INSERT OR REPLACE INTO tiktok_dm_drafts VALUES(?,?,?)",(key[0],key[1],value))
                if not inside:w.db.commit()

    def _owns_draft(self,text):
        digest=self._draft_digest(text)
        if self.service.dm_drafts.get(self._draft_key())==digest:return True
        w=self.service.world
        if getattr(w,"db",None) is not None:
            with w.lock:
                row=w.db.execute("SELECT digest FROM tiktok_dm_drafts WHERE account=? AND peer=?",(self.account,self.peer)).fetchone()
            return bool(row and row[0]==digest)
        return False

    def _draft_digest(self, text):
        # Match only the exact value our own acknowledged edit left behind.
        # A manual takeover, even if it ends on the same screen, invalidates it.
        return study._hash(text, str(self.service.world.s.get("pauseTime")), self.bridge)

    def _check(self):
        self._live()
        if self._until is not None and time.monotonic() >= self._until:
            raise Unavailable("Android did not return the expected conversation frame")

    @contextmanager
    def _operation(self):
        # Use the handset's existing timeout for a stalled operation. There
        # is no global deadline, count of scrolls, or limit on transcript size.
        old = self._until
        if old is None:
            self._until = time.monotonic() + android.TIMEOUT
        try:
            yield
        finally:
            self._until = old

    def _read(self, **kwargs):
        with self._operation():
            return super()._read(**kwargs)

    def _wait(self, pair, predicate, **kwargs):
        # Conversation contents are arbitrary text, including strings that
        # match the profiler's public-profile notices or loading labels.
        with self._operation():
            while True:
                self.check()
                if pair[0]["package"] in study.PACKAGES and predicate(pair[0]):
                    return pair
                pair = self._read(newer=True)

    def _send(self, ui, target, *, search=False, visual_navigation=False, scroll=None,
              verify=None, reserve=None, edit=None, **data):
        self.check()
        if self.owner_read and (edit is not None or reserve or target == "edit"):
            raise Unavailable("Owner inbox checks only navigate")
        if target == "open":
            if data.get("package") not in study.PACKAGES:
                raise Unavailable("Unknown TikTok app")
        elif ui["package"] not in study.PACKAGES or target not in ("back", "tap", "swipe", "edit"):
            raise Unavailable("Outside TikTok messaging")
        uid = "dm-" + uuid.uuid4().hex
        if target == "edit":
            bound = android.bound_edit(android.observed_editor(ui), edit, uid)
            target, data = bound["target"], bound["input"]
        if verify and not verify(ui):
            raise Unavailable("Conversation changed before input")
        if not android.resident_effect_safe(ui, target, data):
            raise Unavailable("Android control unavailable")
        plan = android.plan(ui, dict(target=target, input=data, view=ui["view"]))
        # Keep Send bound to the full hierarchy through the native
        # verify_window recheck. A local gesture proof for the button alone
        # cannot detect a last-instant recipient, draft or timeline change.
        if not reserve and target in android.TOUCH and self.last_pair and self.last_pair[:2] == (ui["view"], ui.get("capturedAt")):
            hit = android.control(ui, target, data)
            proof = interaction_proof.create(ui, self.last_pair[2], target, data,
                                             control=hit, scroll=scroll)
            if proof:
                plan["interactionProof"] = proof
        if visual_navigation and "interactionProof" not in plan:
            raise Unavailable("No paired navigation target")
        w = self.service.world
        with w.lock:
            self.check()
            if (not w.dm_active or getattr(w, "dm_input", None) or study._busy(w)
                    or (w.s.get("paused") and not self.owner_read) or w.device.manual):
                raise Unavailable("Android is in use")
            ticket = dict(id=uid, action="phone", target=target, **plan, package=ui["package"],
                          session=self.session, bridge=self.bridge, generation=w.sleep_generation,
                          verify=verify, check=self.check, reserve=reserve, ownerRead=self.owner_read,
                          forget_draft=self._forget_draft)
            if edit is not None:
                key, value = self._draft_key(), self._draft_digest(edit)
                ticket["edited"] = lambda: self._remember_draft(key,value)
            w.dm_input = ticket
        try:
            with self._operation():
                while True:
                    self.check()
                    with w.lock:
                        if "ok" in ticket:
                            if not ticket["ok"]:
                                if ticket.get("navigationChanged") and not ticket.get("issued"):
                                    raise _NavigationChanged(ticket["error"])
                                raise Unavailable(ticket.get("error", "Android input declined"))
                            break
                        event = self.service.phone_ready
                    event.wait(.25)
            return self._read(newer=True, receipt=uid)
        finally:
            with w.lock:
                if getattr(w, "dm_input", None) is ticket:
                    del w.dm_input

    def _own_profile_identity(self, ui):
        return _profile_handle(ui, own=True) or super()._own_profile_identity(ui)

    def _navigate(self):
        # While leaving a chat, a presence change or an animating tab can
        # invalidate the measured target before dispatch. Replan from a
        # newer paired frame. Never replay an issued gesture, edit or Send.
        deadline = None
        while True:
            try:
                return self._navigate_once()
            except _NavigationChanged:
                if deadline is None:
                    deadline = time.monotonic() + android.TIMEOUT
                if time.monotonic() >= deadline:
                    raise
                self._read(newer=True)

    def _navigate_once(self):
        # Leave an opened thread (and any focused keyboard) before public
        # profile navigation. A message body is not an app error or a tab.
        ui = self._read()[0]
        visited = set()
        while (ui["package"] in study.PACKAGES and _composer(ui)
               and not _inbox(ui) and ui["view"] not in visited):
            visited.add(ui["view"])
            ui = self._send(ui, "back")[0]
        ui = self._self()
        nav = study._one(n for n in ui["nodes"] if _tab(n))
        pair = self._tap(ui, nav) if nav else self._navigation_tab(ui, ("inbox", "messages"), (0, 845, 1000, 1000))
        if not pair:
            raise Unavailable("TikTok Inbox tab not visible")
        ui = self._wait(pair, _inbox)[0]
        # Some layouts have a separate thread-list button on the Inbox tab.
        direct = study._one(n for n in ui["nodes"] if n.get("clickable") and n["y"] < 200
                            and study._label(n) in {"messages", "direct messages"})
        if direct and not _inbox_rows(ui):
            ui = self._wait(self._tap(ui, direct), _inbox)[0]
        return self._edge(ui, older=True, verify=_inbox)

    @staticmethod
    def _can_move(ui, older):
        region = _region(ui)
        if not region:
            if ui.get("hierarchyComplete") is not True:
                raise Unavailable("Paired Android list hierarchy incomplete")
            return False
        directions = set(region["nativeActions"])
        if directions & {"up", "down"}:
            return ("up" if older else "down") in directions
        if directions & {"forward", "backward"}:
            return ("backward" if older else "forward") in directions
        return region["scrollable"]

    def _pages(self, ui, older, verify):
        """Follow native scroll extent. Detect stalls, never loop on a page."""
        visited = set()
        while True:
            self.check()
            if not verify(ui):
                raise Unavailable("TikTok list changed")
            viewport = tuple((n["label"], n["x"], n["y"]) for n in ui["nodes"])
            if viewport in visited:
                # TikTok can leave both scroll actions advertised even at a
                # physical edge. A swipe with a new receipt and an unchanged
                # inbox must not discard the conversations already observed.
                # Keep the stronger thread-end check before sending a reply.
                if verify is not _inbox and (_region(ui) or {}).get("nativeActions") and self._can_move(ui, older):
                    raise Unavailable("TikTok list stopped before its native endpoint")
                return
            visited.add(viewport)
            yield ui
            if verify is _inbox and not older and _recommendations(ui) is not None:
                return
            if not self._can_move(ui, older):
                return
            region = _region(ui)
            finger = "down" if older else "up"
            data = scroll_regions.gesture(region, finger)
            if not data:
                raise Unavailable("No measured conversation scroll area")
            binding = dict(regionId=region["id"], regionDigest=scroll_regions.region_digest(region),
                           fingerDirection=finger)
            pair = self._send(ui, "swipe", verify=verify, scroll=binding, **data)
            ui = self._wait(pair, verify)[0]

    def _edge(self, ui, older, verify):
        for last in self._pages(ui, older, verify):
            ui = last
        return ui

    def inbox(self):
        """Read every page without opening or marking individual chats read."""
        ui = self._navigate()
        rows = []
        for page in self._pages(ui, False, _inbox):
            verified=getattr(self,"verified_peers",{}).get(self.account,set())
            incoming=[item for _,item in _inbox_rows(page,verified)]
            common = _overlap(rows, incoming)
            if rows and incoming and not common:
                raise Unavailable("TikTok inbox pages did not overlap")
            if common:
                rows[-common:] = incoming[:common]
            rows.extend(incoming[common:])
        if not rows and _recommendations(page) is None and not any(re.fullmatch(r"(?:no (?:direct )?messages(?: yet)?|no conversations(?: yet)?|"
                                            r"your inbox is empty|start a (?:new )?chat)", study._label(n))
                                for n in page["nodes"]):
            raise Unavailable("No TikTok conversation rows or empty inbox visible")
        return self.account, rows

    def _same(self, ui):
        heading = _heading(ui, self.name, self.peer)
        return bool(heading and (not self.must_show_handle or heading[1] == self.peer))

    def open_thread(self, row):
        self.peer = self.name = None
        ui = self._navigate()
        if row["account"] != self.account or row.get("ambiguous"):
            raise Unavailable("TikTok account or conversation changed")
        name, peer = row["name"], row.get("handle")

        def match(v):
            return study._one((node, item) for node, item in _inbox_rows(v,{name} if peer else ())
                              if (item["handle"] == peer if item["handle"] and peer
                                  else item["name"] == name))

        for page in self._pages(ui, False, _inbox):
            entry = match(page)
            if entry:
                break
        else:
            raise Unavailable("Selected conversation is not visible in this inbox")
        node, item = entry
        point = android.named_control_input(page, "tap", page["nodes"].index(node), {})
        pair = self._send(page, "tap", verify=lambda v: _inbox(v) and match(v) == entry, **point)
        self.name = item["name"]
        expected = peer or item["handle"]
        heading = lambda v: _heading(v, self.name, expected)
        ui = self._wait(pair, heading)[0]
        title, handle = heading(ui)
        self.must_show_handle = bool(handle)
        if not handle:
            # Display names can collide. Follow the thread's actual toolbar
            # link, verify its TikTok profile, and return to this same thread.
            point = android.named_control_input(ui, "tap", ui["nodes"].index(title), {})
            pair = self._send(ui, "tap", verify=heading, **point)
            profile = self._wait(pair, _profile_handle)[0]
            handle = _profile_handle(profile)
            ui = self._wait(self._send(profile, "back"), heading)[0]
        if not handle or handle == self.account or expected and handle != expected:
            raise Unavailable("Selected peer does not match the TikTok account")
        self.peer = handle
        if not self._same(ui):
            raise Unavailable("Conversation changed during account verification")
        return handle

    def _visible(self, ui):
        if not self._same(ui):
            raise Unavailable("TikTok conversation changed")
        return _turns(ui, self.name, self.peer, opaque_card=self._verified_opaque_card)

    def messages(self, previous=()):
        """Read chronologically. Revisit older pages only until the known tail."""
        latest = self._edge(self._read()[0], False, self._same)
        rows = []
        for page in self._pages(latest, True, self._same):
            older = self._visible(page)
            common = _overlap(older, rows)
            if rows and older and not common:
                raise Unavailable("TikTok message pages did not overlap")
            rows = older + rows[common:]
            if previous and _overlap(previous, rows):
                break
        if page is not latest:
            # Restore the composer and include any arrival during traversal.
            latest = self._edge(page, False, self._same)
            visible = self._visible(latest)
            common = _overlap(rows, visible)
            if rows and visible and not common:
                raise Unavailable("TikTok thread changed while reading history")
            rows.extend(visible[common:])
        return rows

    def _study_operation(self,operation):
        # The inherited full playback path reports through the DM worker,
        # never overwriting the independent profiler's progress.
        with self.service.world.lock:
            self.service.dm_status=dict(getattr(self.service,"dm_status",{}),phase=operation)

    def _try_native_saved_video(self,pair,key):
        # Play the message's actual video in its native viewer. A private
        # conversation link is not a request to save or share its media.
        return pair,None

    def _observed_playback_speed(self,pair):
        # Do not change a private thread's player settings. Reuse its actual
        # playhead measurement when it establishes a non-normal rate.
        current,measured=self._measure_playhead(pair,study._movie(pair[0])[0])
        speed=2 if measured and measured[2]=="seconds" and measured[0]<=2<=measured[1] and not measured[0]<=1<=measured[1] else 1
        return current,speed

    def _verified_opaque_card(self,ui,entry):
        # Establish a measured actionable card candidate before asking vision;
        # do not ask about passive unlabeled layout wrappers or treat their
        # resource names as text. The actual visual check precedes storage.
        n=entry["_node"]
        if not n.get("bounds"):return False
        try:target=ui["nodes"][android.canonical_control_index(ui,ui["nodes"].index(n))]
        except (ValueError,IndexError):return False
        if not target.get("clickable") or target.get("editable"):return False
        key=(ui.get("view"),ui.get("capturedAt"),_opaque_card_identity(entry))
        cached=getattr(self,"_opaque_card_observation",None)
        if cached is None or cached[0]!=key:
            cached=(key,self._visual_media_card(ui,entry)=="video")
            self._opaque_card_observation=cached
        return cached[1]

    def _visual_media_card(self,ui,entry):
        """Use one actual message image when native accessibility is ambiguous."""
        node=entry["_node"]
        if not node.get("bounds") or not self.last_pair or self.last_pair[:2]!=(ui.get("view"),ui.get("capturedAt")):
            return "unknown"
        import brain
        import tiktok_study_notes as notes
        # No model-provided coordinates: it only classifies the actual
        # observed message region. Native controls still own any tap.
        config=brain.read_config(self.service.data)
        guide=notes.RULES+"""
Look at the actual one-to-one chat screenshot and the measured rectangle.
Is this a genuine video/post share card or TikTok video link, a plain text
message, or ordinary app UI such as a suggestion, icon, or composer control?
A genuine shared video belongs to an actual sent message and has visual
thumbnail/play/post UI, not merely an accessibility resource name.
Return the observed kind as video, text, other or unknown. Do not guess."""
        schema=notes._object(dict(kind=dict(type="string",enum=["video","text","other","unknown"])))
        answer=notes._ask(self.service,self.check,config,guide,
            dict(message=entry["text"],bounds=node["bounds"],coordinates="normalized 0–1000"),schema,
            [study._url(self.last_pair[2])],lane="tiktok-dm-media",routine=True)
        return answer.get("kind","unknown") if isinstance(answer,dict) else "unknown"

    def shared_item(self,message,expected,key):
        """Locate an exact incoming bubble, evaluate only its own media card,
        then reuse the profiler's complete playback, audio and OCR collector.
        The phone returns to the verified conversation before reply authorship.
        """
        if self.owner_read:raise Unavailable("Owner inbox checks do not open shared media")
        if message["direction"]!="in" or message["index"]>=len(expected):
            raise Unavailable("Incoming message identity changed")
        latest=self._edge(self._read()[0],False,self._same)
        previous=None;start=None;page=latest
        target=None;player=None
        try:
            for page in self._pages(latest,True,self._same):
                observed=_observed_turns(page,self.name,self.peer,self._verified_opaque_card)
                rows=_without_nodes(observed)
                if previous is None:
                    if not _tail(expected,rows):raise Unavailable("New message arrived before shared-media observation")
                    start=len(expected)-len(rows)
                else:
                    common=_overlap(rows,previous)
                    if not common:raise Unavailable("Shared-media message pages did not overlap")
                    start-=len(rows)-common
                previous=rows;index=message["index"]-start
                if index<0:continue
                if index>=len(rows):raise Unavailable("Shared-media message moved")
                entry=observed[index]
                if entry["direction"]!="in" or entry["text"]!=message["text"]:
                    raise Unavailable("Shared-media message changed")
                target=_card_target(page,entry)
                visual=False
                if target is None:
                    # Existing Android text-only readings can omit the
                    # media role entirely. Inspect the actual screenshot,
                    # not a guessed interpretation of an opaque label.
                    source=entry["_node"].get("labelOrigin")
                    # Native visible text is actual message content. Native
                    # resource/description labels and legacy physical bridge
                    # readings are ambiguous and require the actual pixels.
                    node=entry["_node"];bounds=node.get("bounds",[])
                    media_role=any(str(n.get("nativeRole","")).casefold().endswith(("imageview","videoview"))
                                   and n.get("bounds") and len(bounds)==4 and _inside(bounds,n)
                                   for n in page["nodes"])
                    if source=="text" and not media_role or source is None and not page.get("physical"):
                        return None
                    kind=self._visual_media_card(page,entry)
                    visual=kind=="video"
                    if not visual:
                        if source in ("resource","generic") or kind=="unknown":
                            raise Unavailable("Incoming card content is not yet identified")
                        return None
                    try:
                        i=android.canonical_control_index(page,page["nodes"].index(entry["_node"]))
                        target=page["nodes"][i]
                    except ValueError:
                        raise Unavailable("Observed video has no measured native card action")
                    if not target.get("clickable") or target.get("editable"):
                        raise Unavailable("Observed video has no measured native card action")
                point=android.named_control_input(page,"tap",page["nodes"].index(target),{})
                original_rows=rows
                original_target=(target["label"],tuple(target["bounds"]))
                # Rebind only the exact already observed opaque-card nodes
                # during native dispatch validation; never run vision while
                # the handset's native input lock is held.
                proved={_opaque_card_identity(e) for e in observed
                        if e["_node"].get("labelOrigin") in ("resource","generic")}
                def same_card(v):
                    if not self._same(v):return False
                    current=_observed_turns(v,self.name,self.peer,
                        lambda _ui,e:_opaque_card_identity(e) in proved)
                    if _without_nodes(current)!=original_rows:return False
                    if visual:
                        try:n=v["nodes"][android.canonical_control_index(v,v["nodes"].index(current[index]["_node"]))]
                        except ValueError:return False
                    else:n=_card_target(v,current[index])
                    return bool(n and (n["label"],tuple(n["bounds"]))==original_target)
                pair=self._send(page,"tap",verify=same_card,**point)
                player=self._wait(pair,study._movie)
                video_identity=study._movie(player[0])[0]
                result,item=self._watch(player,key)
                if not study._movie(result) or study._movie(result)[0]!=video_identity:
                    raise Unavailable("Shared video identity changed")
                player=(result,None)
                return item
            raise Unavailable("Incoming message was not visible in its verified conversation")
        finally:
            self.check()
            ui=self._read()[0]
            if player is not None and study._movie(ui):
                # Back from the exact opened player; verify actual thread
                # before any subsequent editor interaction is possible.
                identity=study._movie(player[0])[0]
                if study._movie(ui)[0]==identity:
                    ui=self._wait(self._send(ui,"back",verify=lambda v:bool(study._movie(v) and study._movie(v)[0]==identity)),self._same)[0]
            if not self._same(ui):
                raise Unavailable("Could not return to the verified conversation")
            self._edge(ui,False,self._same)

    def send(self, text, expected, reserve):
        """Focus, bind, type, recheck then reserve the one-shot Send tap."""
        def fresh(v):
            # For directionless scroll containers _edge already measured
            # the endpoint by swiping until the same viewport was observed.
            if (not self._same(v) or
                    (_region(v) or {}).get("nativeActions") and self._can_move(v, False)):
                return False
            visible = self._visible(v)
            if _tail(expected, visible):
                return True
            if visible and _overlap(expected, visible):
                self.service.dm_due = 0
                raise Unavailable("New TikTok messages arrived during the reply")
            return False

        ui = self._read()[0]
        if not fresh(ui):
            raise Unavailable("New TikTok message or changed conversation")
        field = _composer(ui)
        if not field.get("focused"):
            point = android.named_control_input(ui, "tap", ui["nodes"].index(field), {})
            pair = self._send(ui, "tap", verify=fresh, **point)
            ui = self._wait(pair, lambda v: self._same(v) and android.observed_editor(v))[0]
        editor = android.observed_editor(ui)
        if not editor:
            raise Unavailable("Conversation has no bound editor")
        existing = editor["existingText"]
        if existing and not self._owns_draft(existing):
            self._forget_draft()
            raise Unavailable("Conversation has a draft or no bound editor")
        if not existing:
            self._forget_draft()
        pair = self._send(ui, "edit", edit=text, verify=fresh) if existing != text else (ui, None)

        def ready(v):
            current = android.observed_editor(v)
            return (current and current["id"] == editor["id"] and current["window"] == editor["window"]
                    and current["existingText"] == text and _send_button(v) and fresh(v))

        ui = self._wait(pair, ready)[0]
        button = _send_button(ui)
        point = android.named_control_input(ui, "tap", ui["nodes"].index(button), {})
        pair = self._send(ui, "tap", verify=ready, reserve=reserve, **point)

        def observed(v):
            if not self._same(v):
                raise Unavailable("TikTok conversation changed after Send")
            visible = self._visible(v)
            common = _overlap(expected, visible)
            if not common:
                return False
            return any(m["direction"] == "out" and m["text"] == text for m in visible[common:])

        self._wait(pair, observed)
        return self.messages(previous=expected)
