"""Durable exact accepted intermediate room material, independent of action success."""
import hashlib,json,math
import articulation
from copy import deepcopy
import room_fabric,textiles

def receive(world,packet):
    """Called under the World lock and SQLite transaction; both owners or neither."""
    s=world.s;a=s.get('activity') or {}
    if not isinstance(packet,dict) or set(packet)-{'revision','physicalEpoch','actionId','quilt','workshop','wardrobeRecovery'}:return False
    owner=dict(revision=s.get('roomRevision'),physicalEpoch=s.get('physicalEpoch'),actionId=a.get('id',''))
    if any(packet.get(k)!=v for k,v in owner.items()):return False
    q=packet.get('quilt');shop=packet.get('workshop');recovery=packet.get('wardrobeRecovery')
    if recovery is not None:
        # This is explicit material reconstruction, never an accepted
        # trajectory interval or mutation of the saved room checkpoint.
        if q is not None or shop is not None or not isinstance(recovery,dict) or set(recovery)!={'frameElapsed','frameClock','pose','patternVersion','material'}:return False
        boundary=a.get('physicalFrame') or {};material=recovery.get('material')
        if (not boundary or recovery.get('frameElapsed')!=boundary.get('elapsed') or recovery.get('frameClock')!=boundary.get('clock') or
            not s.get('outfitPatternVersion') or recovery.get('patternVersion')!=s.get('outfitPatternVersion') or
            not isinstance(material,dict) or set(material)!={'checked','unresolvedJ','reconstructionIntervalS'} or
            material['checked'] is not True or material['unresolvedJ']!=0 or
            type(material['reconstructionIntervalS']) not in (int,float) or not math.isfinite(material['reconstructionIntervalS']) or material['reconstructionIntervalS']<=0):return False
        try:
            target=articulation._body_pose(boundary.get('pose'));actual=articulation._body_pose(recovery.get('pose'))
            error=articulation._body_error(target,actual)
            if error is None or error['maxJointErrorDegrees']>1e-5 or error['pelvisErrorM']>1e-8:return False
        except (TypeError,ValueError,OverflowError):return False
        mark={**owner,'mode':'reconstructed-no-wardrobe-checkpoint','frameElapsed':boundary['elapsed'],'frameClock':boundary['clock'],
            'patternVersion':recovery['patternVersion'],'reconstructionIntervalS':material['reconstructionIntervalS'],
            'bodyError':error,'advancesResidentTime':False}
        s['_wardrobeRecovery']=mark
        return True
    if q is None and shop is None:return False
    if q is not None and (not isinstance(q,dict) or q.get('revision')!=owner['revision'] or q.get('physicalEpoch')!=owner['physicalEpoch'] or q.get('operationId')!=owner['actionId']):return False
    if shop is not None and (not isinstance(shop,dict) or shop.get('revision')!=owner['revision'] or shop.get('physicalEpoch')!=owner['physicalEpoch'] or not isinstance(shop.get('state'),dict)):return False
    try:digest=hashlib.sha256(json.dumps(packet,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
    except (TypeError,ValueError,OverflowError):return False
    mark=s.get('_materialCheckpoint') or {}
    # An HTTP acknowledgement can be lost after the actual durable write.
    # Exact same packet/owner and retained sequence is idempotent.
    if mark.get('digest')==digest and all(mark.get(k)==v for k,v in owner.items()) and (q is None or (s.get('quiltSurface') or {}).get('seq')==q.get('seq')) and (shop is None or (s.get('textiles') or {}).get('seq')==shop.get('state',{}).get('seq')):return True
    fields=('quiltSurface','textiles','activity','fabricHold','_materialCheckpoint')
    saved={k:deepcopy(s[k]) for k in fields if k in s}
    def restore():
        for k in fields:
            if k in saved:s[k]=saved[k]
            else:s.pop(k,None)
    try:
        if q is not None and not room_fabric.receive(world,q,checkpoint_only=True):restore();return False
        if shop is not None and not textiles.receive(world,shop,checkpoint_only=True):restore();return False
        nextmark={**owner,'digest':digest}
        if all(mark.get(k)==v for k,v in owner.items()):
            for k in ('quiltSeq','shopSeq'):
                if k in mark:nextmark[k]=mark[k]
        if q is not None:nextmark['quiltSeq']=q['seq']
        if shop is not None:nextmark['shopSeq']=shop['state']['seq']
        s['_materialCheckpoint']=nextmark
        return True
    except (KeyError,TypeError,ValueError,AttributeError,OverflowError):restore();return False
