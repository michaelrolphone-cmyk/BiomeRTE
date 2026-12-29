"""Causal Android observations: receipts describe input, not external success."""
import hashlib,json
from resident_experience import control_snapshot

def _digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()

def screen_facts(ui):
    if not ui:return None
    # A blocked/private/empty accessibility sample cannot settle a visible effect.
    if ui.get('sensitive') or ui.get('blocked') or ui.get('stale') or not ui.get('package') or not ui.get('nodes'):
        return None
    nodes=ui['nodes']
    shape=[{k:n[k] for k in ('x','y','bounds','editable','focused','clickable','checked','selected','editorState','textUnits','showingHint') if k in n} for n in nodes]
    return dict(package=ui['package'],controls=len(nodes),editors=sum(bool(n.get('editable')) for n in nodes),
                focusedEditors=sum(bool(n.get('editable') and n.get('focused')) for n in nodes),
                **{k:ui[k] for k in ('focusWindow','width','height','capturedAt','frameSequence','bridgeInstance') if k in ui},
                inventory=_digest(sorted(ui.get('apps',[]))),layout=_digest(shape),
                labels=_digest([n.get('label','') for n in nodes]),semantic=control_snapshot(ui))

def visible_summary(facts):
    return {k:facts[k] for k in ('package','controls','editors','focusedEditors','focusWindow',
                                 'width','height','capturedAt','frameSequence','bridgeInstance') if k in facts} if facts else None

def _native_touch(action,data):
    """Only report coordinates supplied by the bridge, never reconstruct a hit."""
    size=data.get('displaySize')
    points=data.get('touchPixels')
    if (action.get('target') not in ('tap','hold','swipe') or data.get('inputStarted') is False
            or not isinstance(size,list) or len(size)!=2 or any(type(n) is not int or not 0<n<=16384 for n in size)
            or not isinstance(points,list) or len(points)!=(2 if action['target']=='swipe' else 1)
            or any(not isinstance(p,list) or len(p)!=2 or any(type(n) is not int or not 0<=n<d for n,d in zip(p,size)) for p in points)):
        return {}
    return dict(touchPixels=points,displaySize=size)

def post_receipt_frame(meta,before,operation,receipt_at):
    """Native bridge correlation and increasing sequence outrank wall estimates.
    Only same-instance paired frames carry proof; legacy senders use time.
    """
    seq,prior=meta.get("frameSequence"),before.get("frameSequence")
    instance=meta.get("bridgeInstance")
    if (operation and meta.get("afterReceipt")==operation and instance and instance==before.get("bridgeInstance")
            and type(seq) is int and type(prior) is int):
        return seq>prior
    return (meta.get("capturedAt") or meta.get("observedAt") or 0)>=receipt_at


class Evidence:
    """Ephemeral receipt lineage. Durable outcomes use the existing World ledger."""
    def __init__(self):
        self.current=None
        self.before=None
        self.dispatched=None

    def start(self,action,ui,now):
        old=self.current
        event=None
        if old and old['status']=='input accepted; effect pending':
            old['status']='effect not established before subsequent input'
            event=self.event(old,now,'unknown')
        self.dispatched=dict(operation=action['id'],target=action['target'],dispatchedAt=now,
                             before=visible_summary(screen_facts(ui)),interactionValidation=action.get("interactionValidation"))
        self.before=screen_facts(ui)
        return event

    def receipt(self,action,data,now):
        before=self.dispatched if self.dispatched and self.dispatched['operation']==action['id'] else {}
        if not before:self.before=None
        status=('input accepted; effect pending' if data['ok'] else
                'input outcome unknown' if data.get('uncertain') else
                'not executed' if data.get('inputStarted') is False else 'input reported failure')
        self.current=dict(operation=action['id'],target=action['target'],receiptAt=now,status=status,
                          before=before.get('before'),observation='No correlated post-receipt observation yet',
                          **_native_touch(action,data),
                          interactionValidation={"dispatch":before.get("interactionValidation"),"native":data.get("interactionValidation")} if action.get("interactionProof") else None)
        self.dispatched=None

    def event(self,record,now,confidence):
        return dict(kind='device observation',operation=record['operation'],action='phone',target=record['target'],
                    observation=record['status']+'; '+record.get('observation',''),
                    confidence=confidence,at=now,before=record.get('before'),after=record.get('after'),
                    screenChanges=record.get('screenChanges',{}),receiptAt=record.get('receiptAt'),
                    status=record.get('status'),observedAt=record.get('observedAt'),changed=record.get('changed',[]),
                    **{k:record[k] for k in ('displaySize','touchPixels') if k in record},
                    interactionValidation=record.get('interactionValidation'))

    def observe(self,raw,ui,now):
        r=self.current
        if not r or r['status']!='input accepted; effect pending' or self.dispatched:return None
        # The bridge tags observations collected after acknowledgement. A packet
        # without this lineage, or from a different operation, is not evidence.
        if raw.get('afterReceipt')!=r['operation']:return None
        if not post_receipt_frame(dict(ui,afterReceipt=raw.get('afterReceipt'),observedAt=now),r.get('before') or {},r['operation'],r['receiptAt']):
            r['observation']='Capture predates receipt; waiting for a newer observation'
            return None
        facts=screen_facts(ui)
        if not facts:
            r['observation']='Correlated capture unavailable or private; effect remains unknown'
            return None
        r.update(observedAt=ui.get('capturedAt',now),after=visible_summary(facts))
        if self.before is None:
            r['observation']='Post-receipt view available; comparable pre-input observation unavailable'
            return None
        changed=[k for k in ('package','inventory','layout','labels','focusWindow','width','height') if facts.get(k)!=self.before.get(k)]
        if not changed:
            r['observation']='Correlated observation still matches the pre-input controls; no visible effect established'
            return None
        # A later difference is real, but it may be independent of the input.
        old=self.before.get('semantic') or {};new=facts.get('semantic') or {}
        old_controls={json.dumps(x,sort_keys=True,ensure_ascii=False):x for x in old.get('controls',[])}
        new_controls={json.dumps(x,sort_keys=True,ensure_ascii=False):x for x in new.get('controls',[])}
        r['screenChanges']={'beforePackage':old.get('package'),'afterPackage':new.get('package'),
                            'removed':[v for k,v in old_controls.items() if k not in new_controls],
                            'added':[v for k,v in new_controls.items() if k not in old_controls]}
        r.update(status='post-input change observed',changed=changed,
                 observation='Observed differences: '+', '.join(changed)+'. Intended outcome not established by this alone.')
        return self.event(r,now,'observed change')

    def unresolved_recovery(self,action,ui,now,reason):
        # A lost bridge receipt must not masquerade as a failed gesture or
        # a positive delivery receipt. Keep the recovered screen observation.
        before=self.dispatched if self.dispatched and self.dispatched['operation']==action['id'] else {}
        self.current=dict(operation=action['id'],target=action['target'],
                          status='input outcome unknown',before=before.get('before'),
                          after=visible_summary(screen_facts(ui)),observedAt=now,observation=reason)
        self.dispatched=None

    def detach(self,now):
        if self.dispatched:
            self.current=dict(self.dispatched,status='input outcome unknown',observation='Connection closed before receipt')
            self.dispatched=None
            return self.event(self.current,now,'unknown')
        r=self.current
        if r and r['status']=='input accepted; effect pending':
            r.update(status='effect unknown after disconnect',observation='Input receipt retained; no correlated effect established')
            return self.event(r,now,'unknown')
        return None

    def context(self,activity):
        active=None
        if activity and activity.get('action')=='phone':
            active=dict(operation=activity['id'],target=activity['target'],
                        status=('waiting for Android recovery; original operation retained' if activity.get('recoveryPending') else
                                'dispatched; receipt pending' if activity.get('issued') else 'selected; not yet dispatched'))
        if not (active or self.current):return None
        compact={k:v for k,v in self.current.items() if k not in ('screenChanges','interactionValidation')} if self.current else None
        if compact is not None and self.current.get('interactionValidation'):
            from android.interaction_proof import summary
            compact['interactionValidation']=summary(self.current['interactionValidation'])
        return dict(activeInput=active,lastReceipt=compact,
                    meaning='Input receipt and visible outcome are separate. Pending or unchanged evidence is not an instruction, success, or failure. Any later observed difference may be independent of the input.')

def historical_event(row):
    if row.get('kind')=='action attempt' and row.get('action')=='phone' and not row.get('operation'):
        return dict(row,confidence='not executed',kind='action not executed')
    from resident_experience import physical_effect
    effect=physical_effect(row)
    return dict(row,physicalEffect=effect) if effect else row
