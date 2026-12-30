"""Owner-only physical video presentation. Never a paired device observation."""
from __future__ import annotations
import math,re

FRAME_SECONDS=5.0  # existing paired observation freshness contract
# The owner specifically needs a current display rather than a frozen image
# older than a second. This selects a real independent source; it does not
# extend any stale frame's lifetime or alter action admission.
OWNER_FRAME_TARGET_SECONDS=1.0

def real_number(value):
    return type(value) in (float,int) and math.isfinite(value)

def explicitly_protected(ui):
    return ui.get("captureState")=="locked" or bool(
        ui.get("sensitive") and ui.get("blocked")!="unavailable")

class OwnerAndroidDisplay:
    """All methods are called under the service's existing world lock."""
    def __init__(self):
        self.session=None;self.mode=None;self.bridge=None
        self.requested=0.;self.sequence=0;self.latest=None
        self.native_protected=False;self.protection_reason=""
        self.owner_block=None;self.owner_block_at=0.

    def attach(self,session,mode):
        self.session=session;self.mode=mode;self.bridge=None;self.sequence=0
        self.latest=None;self.native_protected=False;self.protection_reason=""
        self.owner_block=None;self.owner_block_at=0.

    def detach(self,session):
        if self.session==session:self.attach(None,None)

    def request(self,now):self.requested=now
    def active(self,session,now):
        return bool(session and session==self.session and self.mode=="physical" and
                    self.requested and now-self.requested<FRAME_SECONDS)

    def paired(self,state,jpeg,received):
        if self.mode!="physical":return
        instance=state.get("bridgeInstance")
        if instance and self.bridge and instance!=self.bridge:
            self.latest=None;self.sequence=0
        if instance:self.bridge=instance
        if explicitly_protected(state):
            self.native_protected=True
            self.protection_reason=state.get("blocked") or "private"
            self.latest=None
        elif jpeg and state.get("sensitive") is False and not state.get("blocked"):
            # Only new native public pixels retire a confirmed protection
            # boundary. Unavailable accessibility or a video frame cannot.
            self.native_protected=False;self.protection_reason=""
            if state.get("capturedAt",received)>=self.owner_block_at:
                self.owner_block=None

    def needed(self,meta,frame,now,busy):
        if self.mode!="physical" or self.native_protected or meta.get("sensitive"):return False
        stamp=meta.get("capturedAt")
        return bool(not frame or busy or not real_number(stamp) or
                    now-stamp>=OWNER_FRAME_TARGET_SECONDS)

    def accept(self,state,jpeg,received,session,paired_bridge=None):
        if not isinstance(state,dict) or not self.active(session,received) or state.get("sessionId")!=session:
            return False
        if state.get("device")!="physical" or state.get("unpaired") is not True:
            raise ValueError("Independent physical owner display required")
        instance=state.get("bridgeInstance")
        if not isinstance(instance,str) or not re.fullmatch("[a-f0-9]{32}",instance):
            raise ValueError("Invalid physical display bridge")
        if (paired_bridge and instance!=paired_bridge) or (self.bridge and instance!=self.bridge):
            return False
        sequence=state.get("sequence")
        if type(sequence) is not int or sequence<=self.sequence:return False
        captured=state.get("capturedAt")
        if not real_number(captured) or captured<=0 or captured>received+.1 or received-captured>=FRAME_SECONDS:
            return False
        blocked=state.get("protection") or ""
        if blocked:
            if blocked not in ("locked","authentication","unavailable") or jpeg:
                raise ValueError("Invalid protected owner display status")
            self.bridge=instance;self.sequence=sequence;self.latest=None
            self.owner_block=blocked;self.owner_block_at=captured
            return True
        if self.native_protected:return False
        if not jpeg or len(jpeg)>4_500_000 or not jpeg.startswith(b"\xff\xd8") or not jpeg.endswith(b"\xff\xd9"):
            raise ValueError("Actual owner JPEG required")
        source=state.get("source");width=state.get("width");height=state.get("height")
        if source not in ("physical-scrcpy","physical-screencap") or type(width) is not int or type(height) is not int:
            raise ValueError("Invalid independent display source")
        from sensenova_media import dimensions
        if dimensions(jpeg)!=(width,height):raise ValueError("Independent display geometry mismatch")
        source_received=state.get("sourceReceivedAt")
        if not real_number(source_received) or source_received<captured-.1 or source_received>received+.1:
            raise ValueError("Invalid physical video receipt time")
        if source=="physical-scrcpy":
            if any(type(state.get(k)) is not int or state[k]<0 for k in ("sourceSession","sourcePTS","sourceSequence")):
                raise ValueError("Native MediaCodec source identity required")
        foreground=state.get("foregroundHint")
        if not (isinstance(foreground,str) and re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+",foreground)):foreground=None
        record=dict(source=source,capturedAt=captured,sourceReceivedAt=source_received,
                    receivedAt=received,width=width,height=height,frameSequence=sequence,
                    clock=state.get("clock") or "native source",foregroundHint=foreground)
        for k in ("sourceSession","sourcePTS","sourceSequence","foregroundObservedAt"):
            if state.get(k) is not None:record[k]=state[k]
        self.bridge=instance;self.sequence=sequence
        self.owner_block=None
        self.latest=(record,jpeg)
        return True

    def choose(self,meta,frame,now,busy):
        # Explicitly confirmed protected/locked frames always win over an
        # unpaired owner source, including a retained earlier public screen.
        stamp=meta.get("capturedAt") or 0
        if self.native_protected:
            return dict(meta,view=None,capturedAt=None,validFor=0,waiting=True,stale=True,
                        sensitive=True,blocked=self.protection_reason or "private"),None
        if self.owner_block in ("locked","authentication") and self.owner_block_at>=stamp:
            return dict(meta,view=None,capturedAt=None,validFor=0,waiting=True,stale=True,
                        sensitive=True,blocked=self.owner_block,captureState="locked" if self.owner_block=="locked" else "protected"),None
        def paired():
            if frame and now-stamp>=OWNER_FRAME_TARGET_SECONDS:
                return dict(meta,view=None,waiting=True,stale=True,validFor=0),None
            if frame:return dict(meta,validFor=min(meta["validFor"],max(0,stamp+OWNER_FRAME_TARGET_SECONDS-now))),frame
            return meta,frame
        if not self.needed(meta,frame,now,busy):return paired()
        if not self.latest:return paired()
        record,jpeg=self.latest
        if now-record["capturedAt"]>=OWNER_FRAME_TARGET_SECONDS or (frame and record["capturedAt"]<stamp):
            return paired()
        # Actual current video pixels only. No view ID, target bounds, paired
        # device state, model observation, or action/receipt attribution.
        out=dict(android=True,at=now,view=None,unpaired=True,waiting=False,stale=False,
                 sensitive=False,blocked="unpaired",captureState="unpaired",busy=True,
                 validFor=max(0,record["capturedAt"]+OWNER_FRAME_TARGET_SECONDS-now),**record)
        return out,jpeg
