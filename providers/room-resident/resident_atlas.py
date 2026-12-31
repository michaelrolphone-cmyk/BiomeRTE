"""An optional, snapshot-bound memory view for a single Nova motor decision.

The pinned structured decision API binds assets per question. Only the chart
question references its image. Each question still has its own inference cost.
The motor answers go through the normal validator. Memory choices are local
event references and confer no authority to execute anything.
"""
import hashlib
import io
import math
import uuid

import grasp
import sensenova_manual as manual
import sensenova_provider as sp


def _evidence(records):
    """Project only a physical measurement and fixed Room vocabulary."""
    if not isinstance(records, (list, tuple)):
        return
    for row in reversed(records):
        if not isinstance(row, dict) or row.get("kind") != "action result":
            continue
        action = row.get("action")
        effect = row.get("physicalEffect")
        if not manual.is_room_action(action) or not isinstance(effect, dict):
            continue
        status = effect.get("status")
        if status not in ("changed", "unchanged", "unknown"):
            continue
        target = row.get("target")
        if target == "phone" or action in ("pick_up", "put_down"):
            continue
        parts = [action]
        if isinstance(target, str) and target in grasp.OBJECTS:
            parts.append(target)
            support = effect
            for key in ("changes", "objects", "after", target, "on"):
                support = support.get(key) if isinstance(support, dict) else None
            if isinstance(support, str) and support != "phone" and (
                    support == "floor" or support in grasp.OBJECTS):
                parts.append("observed on " + support)
        parts.append("endpoint " + status)
        return ", ".join(parts)


def _points(view):
    seen = set()
    for region in view.get("regions") or ():
        if not isinstance(region, dict):
            continue
        event = region.get("eventId")
        xy = region.get("xy")
        if type(event) is not int or event <= 0 or event in seen:
            continue
        if not isinstance(xy, (list, tuple)) or len(xy) != 2 or not all(
                type(n) in (int, float) and 0 <= n <= 1 for n in xy):
            continue
        evidence = _evidence(region.get("records") or [])
        if evidence:
            seen.add(event)
            yield (event, tuple(xy), evidence)


def _chart(points):
    from PIL import Image, ImageDraw, ImageFont

    # Keep exact dots fixed. Move labels only when their callouts overlap.
    side = max(336, 40 * math.ceil(math.sqrt(3 * len(points))))
    image = Image.new("RGB", (side, side), "#f7fafc")
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.load_default(size=17)
    except TypeError:  # Older Pillow on some Mac installations.
        font = ImageFont.load_default()
    for i in range(1, 4):
        p = side * i // 4
        draw.line((p, 0, p, side), fill="#dde6ec")
        draw.line((0, p, side, p), fill="#dde6ec")
    slots = {(x, y) for x in range(20, side, 40) for y in range(20, side, 40)}
    labels = []
    dots = [tuple(round(10 + (side - 20) * v) for v in xy) for _, xy, _ in points]
    # A callout must never mask a nearby dot or be mistaken for its location.
    clear = {s for s in slots if all(abs(s[0]-x)>21 or abs(s[1]-y)>17 for x, y in dots)}
    for i, (x, y) in enumerate(dots, 1):
        u, v = min(clear or slots, key=lambda p: ((p[0]-x)**2 + (p[1]-y)**2, p))
        slots.remove((u, v))
        clear.discard((u, v))
        draw.line((x, y, u, v), fill="#52748a", width=2)
        labels.append((i, u, v))
    for i, u, v in labels:
        draw.rounded_rectangle((u-17, v-13, u+17, v+13), radius=6, fill="#174d64")
        draw.text((u, v), str(i), fill="white", font=font, anchor="mm")
    for x, y in dots:
        draw.ellipse((x-3, y-3, x+3, y+3), fill="#ffac4a", outline="#713900")
    data = io.BytesIO()
    image.save(data, format="PNG")
    return data.getvalue()


class _Atlas:
    def __init__(self, provider, view, goal):
        self.provider = provider
        self.selection = None
        self.revision = view.get("revision")
        self.status = "unused"
        self.goal = goal
        # Freeze source bindings before inference. The live page may shift
        # while this response is in flight. Never resolve against a later view.
        self.points = tuple(_points(view))

    def predict(self, payload):
        questions = payload.get("questions") or {}
        if self.status != "unused" or not questions or any(
                q.get("type") != "choice" for q in questions.values()):
            return self.provider.predict(payload)
        if not self.points:
            self.status = "no-physical-evidence"
        elif len(self.points) + 1 > sp.MAX_OPTIONS:
            self.status = "chart-exceeds-protocol"
        elif (getattr(self.provider, "supports_attention_atlas", True) is False or
              not isinstance(payload.get("assets"), dict) or
              any(k in payload for k in ("images", "image", "videos"))):
            self.status = "unsupported"
        if self.status != "unused":
            return self.provider.predict(payload)

        try:
            image = _chart(self.points)
        except (ImportError, OSError, ValueError):
            self.status = "chart-unavailable"
            return self.provider.predict(payload)
        image_id = "atlas_" + hashlib.sha256(image).hexdigest()[:24]
        key = "focus_" + uuid.uuid4().hex
        options = {"keep": "Keep attention as it is."}
        lookup = {}
        for i, (event, xy, evidence) in enumerate(self.points, 1):
            label = "point_" + str(i)
            lookup[label] = event
            options[label] = f"Marker {i} at ({xy[0]:.3f}, {xy[1]:.3f}), {evidence}"
        goal = f"Current physical goal: {self.goal}. " if self.goal else ""
        choice = {
            "type": "choice",
            "instructions": (
                goal + "This second image is an associative map of earlier physical observations: "
                + image_id + ". Nearby dots can suggest related experiences. Coordinates start at "
                "the upper left. Which memory would you like to revisit, if any? "
                "This selection changes attention only."
            ),
            "criteria": options,
        }
        request = dict(payload, questions={**questions, key: choice},
                       assets={**(payload.get("assets") or {}), image_id: sp._image(image)})
        self.status = "sent"
        # Never replay a transport failure. A missing or malformed optional
        # answer leaves valid motor answers intact.
        result = self.provider.predict(request)
        answers = dict(result["answers"])
        answer = answers.pop(key, None)
        label = answer.get("choice") if isinstance(answer, dict) else None
        if isinstance(label, str) and label in lookup:
            self.selection = lookup[label]
            self.status = "selected"
        elif label == "keep":
            self.status = "kept"
        else:
            self.status = "unavailable"
        return dict(result, answers=answers)


def focused_evidence(view):
    """Return only the physical description of the previously chosen region."""
    anchor = (view.get("focus") or {}).get("eventId")
    if anchor is not None:
        return next((label for event, _, label in _points(view) if event == anchor), None)


def wrap(provider, view, goal=None):
    """Create a new proxy per step. Only pass the already shared physical goal."""
    return _Atlas(provider, view or {}, goal)
