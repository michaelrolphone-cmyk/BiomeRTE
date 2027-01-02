"""Replay paired displays and native receipts. No Android, model or network."""
import io
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
import unittest

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import phone_control as android
import tiktok_dm_android as dm
from android import handset


def node(label, x, y, width=150, height=50, **extra):
    return dict(label=label, x=x, y=y, clickable=True,
                bounds=[x-width//2, y-height//2, x+width//2, y+height//2], **extra)


def profile(handle, own=False):
    return [node(handle, 500, 120), node("Following", 220, 210), node("Followers", 500, 210),
            node("Likes", 780, 210), node("Edit profile" if own else "Friends", 500, 300)]


def incoming(text):
    return {"direction": "in", "text": text}


def outgoing(text):
    return {"direction": "out", "text": text}


class Bridge:
    """The production command adapter operates against these scripted views."""
    def __init__(self):
        self.world = SimpleNamespace(s=dict(paused=False), dm_active=True, sleep_generation=4,
                                     lock=threading.RLock())
        self.world.device = SimpleNamespace(current=lambda now: self.ui, manual=None, await_next=False,
                                            session="paired", lineage={}, dispatch=android.Handset.dispatch.__get__(self))
        self.phone_ready = self
        self.page = "profile"
        self.messages = [incoming("hi"), outgoing("hi there"), incoming("hey"), incoming("hey")]
        self.focus = False
        self.draft = ""
        self.peer = "@lee"
        self.show_handle = False
        self.receipt = None
        self.before_send = None
        self.seq = 0
        self.trace = []
        image = io.BytesIO()
        Image.new("RGB", (200, 400), "blue").save(image, "JPEG")
        self.jpeg = image.getvalue()
        self.paint()

    def display(self, now):
        return self.jpeg

    def paint(self):
        self.seq += 1
        regions = []
        if self.page == "profile":
            nodes = profile("@sophia", True) + [node("Inbox, 1 new message", 700, 950)]
        elif self.page in ("inbox", "later"):
            nodes = [node("Inbox", 500, 80), node("Profile", 900, 950)]
            start = 0 if self.page == "inbox" else 1
            for i, label in enumerate(["Sam (@sam), morning", "Lee, hey, unread", "@bob, check @alice"][start:start+2]):
                nodes.append(node(label, 500, 200 + 120*i, 960, 110))
            regions = [dict(id="a"*64, label="RecyclerView", bounds=[0, 120, 1000, 900],
                            nativeActions=["up" if start else "down"], scrollable=True)]
        elif self.page == "peer":
            nodes = profile(self.peer)
        else:
            older = self.page == "history"
            nodes = [node("Lee", 350, 72)]
            if self.show_handle:
                nodes.append(node(self.peer, 360, 124))
            for i, msg in enumerate(self.messages[:2] if older else self.messages[1:]):
                nodes.append(node(msg["text"], 250 if msg["direction"] == "in" else 750, 230 + 75*i, 400,labelOrigin="text"))
            nodes.append(node(self.draft or "Message", 400, 900, 760, 80, editable=True,
                              focused=self.focus, editorId="1"*32, multiline=True, inputType=1,
                              hint="Message", showingHint=not self.draft,
                              editorState="text" if self.draft else "empty",
                              textUnits=len(self.draft.encode("utf-16-le"))//2))
            if self.draft:
                nodes.append(node("Send", 920, 900))
            regions = [dict(id="b"*64, label="RecyclerView", bounds=[0, 160, 1000, 830],
                            nativeActions=["down" if older else "up"], scrollable=True)]
        self.screen_at = time.time()
        self.screen_view = dm.study._hash(self.page, str(nodes))
        pkg = dm.study.PACKAGES[0]
        self.ui = android.observation(dict(package=pkg, device="play", physical=False, view=self.screen_view,
                        focusWindow=dict(package=pkg, resumedPackage=pkg, kind="resumed-activity", windowId=7),
                        surface="a"*64, canReplace=True, frameSequence=self.seq,
                        bridgeInstance="native", capturedAt=self.screen_at, captureState="current",
                        nodes=nodes, hierarchyComplete=True, scrollRegions=regions))
        self.world.device.lineage["afterReceipt"] = self.receipt

    def wait(self, seconds):
        ticket = getattr(self.world, "dm_input", None)
        if not ticket:
            raise AssertionError("Expected a command before waiting on this view")
        if ticket["reserve"] and self.before_send:
            self.before_send()
        def poll():
            if hasattr(self.world, "handset"):
                return self.world.handset({}, time.time(), self.jpeg)["command"]
            return dm.dispatch(self.world, time.time(), self.jpeg)
        command = poll()
        if not command:
            assert "ok" in ticket
            return
        # A second poll cannot issue an operation twice, including before ACK.
        assert poll() is None
        uid, target, data = command["id"], command["target"], command["input"]
        self.trace.append((self.page, target, data.get("x"), uid))
        if target == "tap":
            x = data["x"]
            if self.page == "thread":
                if x == 400:
                    self.focus = True
                elif x == 350:
                    self.page = "peer"
                else:
                    assert x == 920 and self.draft
                    assert "interactionProof" not in command
                    self.messages.append(outgoing(self.draft))
                    self.draft = ""
            else:
                self.page = {("profile", 700): "inbox", ("later", 900): "profile",
                             ("inbox", 900): "profile", ("inbox", 500): "thread"}[self.page, x]
        elif target == "swipe":
            binding = command["interactionProof"]["scrollRegion"]
            assert binding["regionId"] == self.ui["scrollRegions"][0]["id"]
            # The native check must keep the gesture tied to this container
            # even if compression or the content underneath it changes.
            animated = io.BytesIO()
            Image.new("RGB", (200, 400), "red").save(animated, "JPEG")
            verify = dm.interaction_proof.verify
            assert verify(command["interactionProof"], self.ui, animated.getvalue(),
                          target, data)["status"] == "verified"
            assert verify(command["interactionProof"], dict(self.ui, scrollRegions=[]),
                          self.jpeg, target, data)["status"] == "rejected"
            self.page = {("inbox", False): "later", ("thread", True): "history",
                         ("history", False): "thread"}[self.page, data["y"] < data["y2"]]
        elif target == "back":
            self.page = {"peer": "thread", "thread": "inbox"}[self.page]
        elif target in ("type", "replace"):
            android.validate_bound_edit(self.ui, target, data)
            assert uid == data["editorBinding"]["operationId"]
            self.draft = data["text"]
        else:
            raise AssertionError(command)
        self.receipt = uid
        if hasattr(self.world, "ack"):
            self.world.ack(dict(id=uid, ok=True), time.time())
        else:
            assert dm.acknowledge(self.world, uid, True)
        self.paint()


class Messages(unittest.TestCase):
    def setUp(self):
        self.bridge = Bridge()
        self.browser = dm.Browser(self.bridge, lambda: None)
        self.reserved = []

    def reserve(self, uid):
        self.reserved.append(uid)
        return True

    def select(self):
        own, rows = self.browser.inbox()
        row = dict(rows[1], account=own, enabled=True)
        self.assertEqual(self.browser.open_thread(row), "@lee")
        return row

    def test_opaque_resource_id_is_not_a_native_text_message(self):
        package=dm.study.PACKAGES[0]
        xml=f'<hierarchy><node package="{package}" resource-id="{package}:id/vs0" class="android.widget.ImageView" clickable="true" bounds="[0,200][400,600]" /><node package="{package}" text="hey" class="android.widget.TextView" bounds="[0,700][150,750]" /></hierarchy>'
        rows,private=handset.hierarchy(xml.encode(),720,1600)
        self.assertFalse(private)
        by_label={n["label"]:n for n in rows}
        self.assertEqual(by_label["vs0"]["labelOrigin"],"resource")
        self.assertEqual(by_label["vs0"]["nativeRole"],"ImageView")
        self.assertEqual(by_label["hey"]["labelOrigin"],"text")

    def test_native_card_target_does_not_treat_ordinary_video_word_as_link(self):
        from unittest.mock import patch
        self.select()
        node_text=node("I like this video",250,455,400,labelOrigin="text")
        card=node("Watch video",250,570,400,labelOrigin="description")
        ui=dict(self.bridge.ui,nodes=self.bridge.ui["nodes"][:1]+[node_text,card,self.bridge.ui["nodes"][-1]])
        observed=dm._turns(ui,"Lee","@lee",include_nodes=True)
        self.assertEqual([x["text"] for x in observed],["I like this video","Watch video"])
        self.assertIsNone(dm._card_target(ui,observed[0]))
        self.assertEqual(dm._card_target(ui,observed[1]),card)

    def test_shared_video_navigation_binds_card_and_restores_same_thread(self):
        from unittest.mock import patch
        self.select()
        b=self.bridge
        b.messages.append(incoming("Watch video"));b.paint()
        original_wait=b.wait
        movie_nodes=[node("Like video",950,550),node("@creator",120,800),node("Read or add comments",950,650)]
        def paint_movie():
            b.seq+=1
            b.ui=android.observation(dict(package=dm.study.PACKAGES[0],device="play",physical=False,
                view=dm.study._hash("movie",str(b.seq)),surface="a"*64,canReplace=True,frameSequence=b.seq,
                bridgeInstance="native",capturedAt=time.time(),captureState="current",
                focusWindow=dict(package=dm.study.PACKAGES[0],resumedPackage=dm.study.PACKAGES[0],kind="resumed-activity",windowId=7),
                nodes=movie_nodes,hierarchyComplete=True))
            b.screen_at=b.ui["capturedAt"];b.screen_view=b.ui["view"]
            b.world.device.lineage["afterReceipt"]=b.receipt
        def wait(seconds):
            ticket=getattr(b.world,"dm_input",None)
            if not ticket:return original_wait(seconds)
            if b.page=="thread" and ticket["target"]=="tap" and ticket["input"].get("x")==250 or b.page=="movie" and ticket["target"]=="back":
                command=dm.dispatch(b.world,time.time(),b.jpeg)
                self.assertIsNotNone(command)
                b.trace.append((b.page,command["target"],command["input"].get("x"),command["id"]))
                b.receipt=command["id"];dm.acknowledge(b.world,b.receipt,True)
                if b.page=="thread":b.page="movie";paint_movie()
                else:b.page="thread";b.paint()
                return
            return original_wait(seconds)
        b.wait=wait
        expected=b.messages.copy()
        with patch.object(self.browser,"_watch",side_effect=lambda pair,key:(pair[0],{"key":key,"frames":["observed"]})) as watch:
            media=self.browser.shared_item(dict(direction="in",text="Watch video",index=len(expected)-1),expected,"clip")
        self.assertEqual(media["key"],"clip")
        self.assertEqual(b.page,"thread");watch.assert_called_once()
        self.assertEqual([x[1] for x in b.trace[-2:]],["tap","back"])
        self.assertFalse(self.reserved)

    def test_native_decorated_profile_handle_takes_precedence_over_ocr(self):
        from unittest.mock import patch
        ui = dict(self.bridge.ui, nodes=profile("@sophia0\u200b", True))
        with patch.object(dm.study.Browser, "_own_profile_identity", return_value="@sophiao") as ocr:
            self.assertEqual(self.browser._own_profile_identity(ui), "@sophia0")
            ocr.assert_not_called()
        self.assertIsNone(dm._profile_handle(ui))
        ui["nodes"].append(node("@else", 380, 132))
        self.assertIsNone(dm._profile_handle(ui, own=True))

    def test_usb_inbox_stops_before_suggestions_and_skips_service_rows(self):
        from unittest.mock import patch
        def passive(label, x, y, width=200):
            return dict(node(label, x, y, width, 18), clickable=False)
        nodes = [node("Inbox", 700, 921), passive("Inbox", 463, 68),
                 node("Button", 500, 198, 1000, 78), passive("Contacts", 350, 183),
                 passive("Find friends", 350, 207),
                 node("Button", 500, 305, 1000, 78), passive("Lee", 350, 293),
                 passive("Icon", 107, 305), passive("hello", 350, 318),
                 node("Button", 500, 389, 1000, 86), passive("New followers has moved.", 350, 373),
                 passive("Follower alert", 350, 397),
                 node("Button", 500, 472, 1000, 78), passive("Activity & new followers",350,461),
                 passive("Activity alert",350,484),
                 node("Button", 500, 709, 1000, 78), passive("System notifications", 350, 697),
                 passive("Official update", 350, 720), passive("3d", 805, 721, 40),
                 passive("Suggested accounts", 215, 780),
                 node("Button", 500, 839, 1000, 78), passive("Suggested user", 350, 828),
                 passive("Mutual friends", 350, 851), node("Follow back", 767, 838)]
        regions = [dict(bounds=[0,0,1000,948], nativeActions=["forward","backward"], label="View"),
                   dict(bounds=[0,92,1000,894], nativeActions=["forward"], label="RecyclerView")]
        ui = dict(self.bridge.ui, nodes=nodes, scrollRegions=regions)
        self.assertEqual(dm._region(ui), regions[1])
        self.assertFalse(self.browser._can_move(ui, True))
        with patch.object(self.browser, "_navigate", return_value=ui), \
             patch.object(self.browser, "_send", side_effect=AssertionError("scrolled into suggestions")):
            _, rows = self.browser.inbox()
        self.assertEqual(rows, [dict(name="Lee",handle=None,preview="hello",unread=False)])

    def test_sticky_scroll_actions_leave_the_measured_rows_selectable(self):
        from unittest.mock import patch
        b = self.bridge
        b.page = "inbox"
        b.paint()
        b.ui["scrollRegions"][0]["nativeActions"] = ["up", "down"]
        self.browser.account = "@sophia"
        with patch.object(self.browser, "_send", return_value=(b.ui, b.jpeg)) as swipe, \
             patch.object(self.browser, "_navigate", side_effect=lambda: self.browser._edge(b.ui,True,dm._inbox)):
            own, rows = self.browser.inbox()
        self.assertEqual(own, "@sophia")
        self.assertEqual([r["name"] for r in rows], ["Sam", "Lee"])
        self.assertEqual(swipe.call_count, 2)
        self.assertEqual(dm._overlap(rows, [dict(rows[-1],preview="changed")]), 1)

    def test_inbox_notification_and_paginated_rows_do_not_open_threads(self):
        self.assertTrue(dm.has_alert(self.bridge.ui))
        self.assertFalse(dm.has_alert(dict(self.bridge.ui, package="org.biomerte.room")))
        self.assertFalse(dm.has_alert(dict(self.bridge.ui, stale=True)))
        own, rows = self.browser.inbox()
        self.assertEqual(own, "@sophia")
        self.assertEqual([r["handle"] for r in rows], ["@sam", None, "@bob"])
        self.assertTrue(rows[1]["unread"])
        self.assertEqual(self.bridge.page, "later")

    def test_profile_resolution_history_incremental_and_reply(self):
        row = self.select()
        history = self.browser.messages()
        self.assertEqual(history, self.bridge.messages)
        self.assertEqual(self.bridge.page, "thread")
        self.assertEqual(self.browser.open_thread(dict(row, handle="@lee")), "@lee")
        start = len(self.bridge.trace)
        turns = self.browser.messages(previous=history)
        self.assertEqual(turns, history[1:])
        self.assertEqual(len(self.bridge.trace), start)
        reply = "hey 🍀\n" + "x" * 1000
        result = self.browser.send(reply, history, self.reserve)
        self.assertEqual(result, history[1:] + [outgoing(reply)])
        self.assertEqual(self.reserved, [self.bridge.trace[-1][-1]])
        self.assertTrue(dm.acknowledge(self.bridge.world, self.reserved[0], True))
        self.assertFalse(dm.acknowledge(self.bridge.world, "study-"+"a"*32, True))

    def test_toolbar_without_inbox_direction_mark_requires_same_peer(self):
        self.select()
        heading = dm._heading(self.bridge.ui, "\u200eLee")
        self.assertEqual(heading[0]["label"], "Lee")
        self.assertIsNone(dm._heading(self.bridge.ui, "\u200eSam"))

    def test_short_thread_uses_only_a_unique_measured_peer_toolbar(self):
        self.select()
        parent = node("panel", 485, 74, 620, 52)
        nodes = [node("Back", 49, 74, 80), node("Voice call", 835, 74, 75),
                 node("More", 932, 74, 76), parent,
                 dict(node("Lee", 333, 66), clickable=False),
                 dict(node("Active now", 491, 87), clickable=False),
                 node("Message", 355, 915, editable=True)]
        ui = dict(self.bridge.ui, nodes=nodes, scrollRegions=[])
        self.assertEqual(dm._heading(ui, "Lee"), (parent, None))
        self.assertIsNone(dm._heading(ui, "Sam"))
        nodes.append(node("Another", 410, 74, 450, 48))
        self.assertIsNone(dm._heading(ui, "Lee"))
        nodes.pop()
        parent["bounds"][2] = 898
        self.assertIsNone(dm._heading(ui, "Lee"))

    def test_usb_profile_card_and_centered_caption_action_are_not_dialogue(self):
        self.select()
        parent = node("panel", 485, 74, 582, 44)
        def passive(*args):
            return dict(node(*args), clickable=False)
        nodes = [node("Back", 49, 74, 80), node("Voice call", 835, 74, 58),
                 node("More", 932, 74, 58), parent,
                 passive("Lee", 333, 66, 254, 22), passive("Active now", 491, 87, 570, 16),
                 node("Message", 355, 915, 434, 48, editable=True),
                 node("card", 500, 210, 452, 210),
                 passive("Lee", 499, 276, 320, 28),
                 passive("You follow each other", 500, 304, 452, 20),
                 passive("A centered notice", 480, 759, 382, 26),
                 node("Info", 709, 759, 46, 20), node("Button", 500, 834, 214, 96)]
        ui = dict(self.bridge.ui, nodes=nodes, scrollRegions=[])
        self.assertEqual(dm._turns(ui, "\u200eLee", "@lee"), [])
        nodes.extend([passive("hey", 220, 455), passive("hello", 751, 587)])
        self.assertEqual(dm._turns(ui, "\u200eLee", "@lee"), [incoming("hey"), outgoing("hello")])

    def test_short_thread_detached_avatar_name_is_not_the_first_message(self):
        self.select()
        title = node("Lee", 333, 66)
        avatar = dict(node("Lee", 146, 153), clickable=False)
        ui = dict(self.bridge.ui, nodes=[title, avatar, node("Message", 355, 915, editable=True)],
                  scrollRegions=[])
        self.assertEqual(dm._turns(ui, "\u200eLee", "@lee"), [])
        ui["nodes"].append(dict(node("Lee sent a message", 260, 366), clickable=False))
        self.assertEqual(dm._turns(ui, "\u200eLee", "@lee"), [incoming("Lee sent a message")])

    def test_owner_refresh_from_open_thread_replans_after_unissued_back(self):
        from unittest.mock import patch
        self.select()
        b = self.bridge
        b.world.dm_owner_read = True
        browser = dm.Browser(b, lambda: None)
        before = len(b.trace)
        rebind = android.rebind
        refused = []
        def transition(ticket, ui, frame):
            if not refused:
                self.assertEqual(ticket["target"], "back")
                refused.append(ticket["id"])
                b.paint()
                return False
            return rebind(ticket, ui, frame)
        with patch.object(android, "rebind", side_effect=transition):
            account, rows = browser.inbox()
        self.assertEqual((account, len(rows)), ("@sophia", 3))
        issued = b.trace[before:]
        self.assertEqual([t for _, t, _, _ in issued].count("back"), 1)
        self.assertNotIn(refused[0], [uid for _, _, _, uid in issued])
        self.assertEqual(b.page, "later")

    def test_wrong_peer_profile(self):
        self.bridge.peer = "@double"
        with self.assertRaises(dm.Unavailable):
            self.browser.open_thread(dict(account="@sophia", handle="@lee", name="Lee"))
        self.assertFalse(self.reserved)

    def test_existing_draft_is_preserved(self):
        self.select()
        self.bridge.draft = "Owner's draft"
        self.bridge.paint()
        with self.assertRaisesRegex(dm.Unavailable, "draft"):
            self.browser.send("do not send", self.browser.messages(), self.reserve)
        self.assertEqual(self.bridge.draft, "Owner's draft")
        self.assertFalse(self.reserved)

    def test_interruption_before_send(self):
        for kind in ("new", "sleep", "disable", "wrong", "draft", "manual"):
            with self.subTest(kind=kind):
                self.setUp()
                b = self.bridge
                b.show_handle = True
                self.select()
                history = self.browser.messages()

                def change():
                    if kind == "new":
                        b.messages.append(incoming("one more"))
                    if kind == "sleep":
                        b.world.sleep_generation += 1
                    if kind == "disable":
                        b.world.dm_active = False
                    if kind == "wrong":
                        b.peer = "@double"
                    if kind == "draft":
                        b.draft = "some other text"
                    if kind == "manual":
                        b.world.device.manual = {"id": "owner"}
                    b.paint()

                b.before_send = change
                with self.assertRaises(dm.Unavailable):
                    self.browser.send("reply", history, self.reserve)
                self.assertFalse(self.reserved)
                self.assertNotEqual(b.messages[-1], outgoing("reply"))

    def test_reservation_declined(self):
        self.select()
        with self.assertRaisesRegex(dm.Unavailable, "authorized"):
            self.browser.send("reply", self.browser.messages(), lambda uid: False)
        self.assertNotEqual(self.bridge.messages[-1], outgoing("reply"))

    def test_interrupted_draft_can_be_updated_after_new_message(self):
        self.select()
        b = self.bridge
        old = self.browser.messages()

        def receive():
            b.messages.append(incoming("new question"))
            b.paint()
        b.before_send = receive
        with self.assertRaises(dm.Unavailable):
            self.browser.send("old answer", old, self.reserve)
        self.assertFalse(self.reserved)
        self.assertEqual(b.draft, "old answer")
        self.assertEqual(b.dm_due, 0)
        b.before_send = None
        replacement = dm.Browser(b, lambda: None)
        replacement.open_thread(dict(account="@sophia", handle="@lee", name="Lee"))
        self.assertEqual(replacement.messages(previous=old)[-1], incoming("new question"))
        replacement.send("new answer", b.messages.copy(), self.reserve)
        self.assertEqual(b.messages[-1], outgoing("new answer"))
        self.assertEqual(len(self.reserved), 1)
        self.assertFalse(b.dm_drafts)

    def test_interrupted_draft_is_not_reused_after_manual_takeover(self):
        self.select()
        old = self.browser.messages()
        with self.assertRaises(dm.Unavailable):
            self.browser.send("old answer", old, lambda uid: False)
        self.bridge.world.s["pauseTime"] = time.time()
        with self.assertRaisesRegex(dm.Unavailable, "draft"):
            self.browser.send("answer", old, self.reserve)
        self.assertFalse(self.reserved)

    def test_passive_native_bubbles_keep_their_original_bounds_and_text(self):
        self.select()
        xml = b'''<hierarchy>
            <node package="com.zhiliaoapp.musically" text="You: hello" bounds="[80,200][490,275]"/>
            <node package="com.zhiliaoapp.musically" text="Today" bounds="[430,300][570,350]"/>
            <node package="com.zhiliaoapp.musically" text="hey" bounds="[750,450][920,520]"/>
            <node package="com.zhiliaoapp.musically" resource-id="opaque-id" bounds="[750,615][920,675]"/>
            </hierarchy>'''
        nodes, sensitive = handset.hierarchy(xml, 1000, 1000)
        self.assertFalse(sensitive)
        self.assertTrue(all(not n.get("clickable") for n in nodes))
        ui = self.bridge.ui
        page = dict(ui, nodes=nodes + [n for n in ui["nodes"] if n["y"] < 160 or n.get("editable")])
        self.assertEqual(self.browser._visible(page), [incoming("You: hello"), outgoing("hey")])

    def test_receipts_centered_status_and_short_thread_header_are_not_bubbles(self):
        self.select()
        b = self.bridge
        nodes = [n for n in b.ui["nodes"] if n["y"] < 160 or n.get("editable")]
        nodes.extend([dict(node("@lee", 350, 114), clickable=False),
                      dict(node("Active now", 350, 151), clickable=False),
                      node("Yesterday", 500, 243),
                      node("hello", 790, 376),
                      dict(node("Seen at 9:10 PM", 829, 405), clickable=False),
                      dict(node("Seen", 200, 470), clickable=False),
                      node("Send", 920, 900)])
        ui = dict(b.ui, nodes=nodes, scrollRegions=[])
        self.assertEqual(self.browser._visible(ui), [outgoing("hello"), incoming("Seen")])

    def test_other_effects_are_never_navigation_controls(self):
        b = self.bridge
        for label in ("Follow", "Like", "Share", "Send", "Unfollow", "Post"):
            with self.subTest(label=label):
                b.ui["nodes"].append(node(label, 700, 725, editable=False, focused=False))
                ui, _ = self.browser._read()
                with self.assertRaises(dm.Unavailable):
                    self.browser._send(ui, "tap", x=700, y=725, verify=lambda v: True)
                b.paint()
        self.assertFalse(b.trace)

    def test_only_the_clickable_composer_button_can_send(self):
        self.select()
        page = self.bridge.ui
        modes = [node("Send", 250, 480), dict(node("Send", 921, 900), clickable=False)]
        self.assertIsNone(dm._send_button(dict(page, nodes=page["nodes"] + modes)))


    def test_owner_read_cannot_edit_or_reserve_even_on_waking(self):
        w = self.bridge.world
        w.dm_owner_read = True
        b = dm.Browser(self.bridge, lambda: None)
        ui, _ = b._read()
        with self.assertRaises(dm.Unavailable):
            b._send(ui, "edit", edit="never")
        for name, reserve in (("replace", None), ("type", None), ("tap", lambda *_: self.fail("reserved"))):
            w.dm_input = dict(session=w.device.session, target=name, reserve=reserve, ownerRead=True)
            self.assertIsNone(dm.dispatch(w, time.time(), self.bridge.jpeg))
            self.assertFalse(w.dm_input["ok"])
        self.assertFalse(self.bridge.trace)


if __name__ == "__main__":
    unittest.main()
