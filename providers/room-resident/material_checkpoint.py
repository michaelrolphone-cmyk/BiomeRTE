"""Durable exact accepted intermediate room material, independent of action success."""
import hashlib,json,math
import articulation
from copy import deepcopy
import room_fabric,textiles

def boundary(s):
    """Authoritative joint identity; caller holds the same commit lock."""
    wardrobe=s.get('_wardrobeCheckpoint') or {}
    mark=s.get('_materialCheckpoint') or {}
    return dict(revision=s.get('roomRevision'),physicalEpoch=s.get('physicalEpoch'),
                actionId=(s.get('activity') or {}).get('id',''),
                wardrobeSha=wardrobe.get('sha256'),frameClock=wardrobe.get('frameClock'),
                frameElapsed=wardrobe.get('frameElapsed'),
                materialDigest=mark.get('digest'),quiltSeq=(s.get('quiltSurface') or {}).get('seq'),
                shopSeq=(s.get('textiles') or {}).get('seq'))


def receive(world,packet,*,portrait_digest=None,prepared_wardrobe=None,verified_restore=None):
    """Called under the World lock and SQLite transaction; both owners or neither."""
    s=world.s;a=s.get('activity') or {}
    if not isinstance(packet,dict) or set(packet)-{'revision','physicalEpoch','actionId','quilt','workshop','wardrobeRecovery','wardrobeState','semanticBoundary'}:return False
    owner=dict(revision=s.get('roomRevision'),physicalEpoch=s.get('physicalEpoch'),actionId=a.get('id',''))
    if any(packet.get(k)!=v for k,v in owner.items()):return False
    q=packet.get('quilt');shop=packet.get('workshop');recovery=packet.get('wardrobeRecovery');wardrobe=packet.get('wardrobeState')
    semantic=packet.get('semanticBoundary',False)
    if type(semantic) is not bool or semantic and (wardrobe is None or recovery is not None or q is None and shop is None):return False
    if wardrobe is not None and recovery is None and q is None and shop is None:
        import wardrobe_checkpoint
        return wardrobe_checkpoint.store(world,wardrobe,portrait_digest,**({} if prepared_wardrobe is None else {"prepared":prepared_wardrobe}))
    if recovery is not None:
        # This is explicit material reconstruction, never an accepted
        # trajectory interval or mutation of the saved room checkpoint.
        if q is not None or shop is not None or not isinstance(recovery,dict) or set(recovery)-{'frameElapsed','frameClock','pose','patternVersion','material','checkpointDigest'}:return False
        restored=recovery.get('checkpointDigest');boundary=a.get('physicalFrame') or {};material=recovery.get('material')
        if restored:
            import wardrobe_checkpoint
            saved=wardrobe_checkpoint.read(world,portrait_digest) if verified_restore is None else verified_restore[1] if wardrobe_checkpoint.current_marker(world,portrait_digest)==verified_restore[0] else None
            if not saved or saved['sha256']!=restored or wardrobe is not None:return False
            if not a.get('physicalOrigin'):boundary=dict(elapsed=saved['frameElapsed'],clock=saved['frameClock'],pose=saved['pose'])
        if (not boundary or recovery.get('frameElapsed')!=boundary.get('elapsed') or recovery.get('frameClock')!=boundary.get('clock') or
            not s.get('outfitPatternVersion') or recovery.get('patternVersion')!=s.get('outfitPatternVersion') or
            not isinstance(material,dict) or set(material)!={'checked','unresolvedJ','reconstructionIntervalS'} or
            material['checked'] is not True or material['unresolvedJ']!=0 or
            type(material['reconstructionIntervalS']) not in (int,float) or not math.isfinite(material['reconstructionIntervalS']) or
            (material['reconstructionIntervalS']!=0 if restored else material['reconstructionIntervalS']<=0)):return False
        try:
            target=articulation._body_pose(boundary.get('pose'));actual=articulation._body_pose(recovery.get('pose'))
            error=articulation._body_error(target,actual)
            if error is None or error['maxJointErrorDegrees']>1e-5 or error['pelvisErrorM']>1e-8:return False
        except (TypeError,ValueError,OverflowError):return False
        mark={**owner,'mode':'restored-exact-wardrobe' if restored else 'reconstructed-no-wardrobe-checkpoint','frameElapsed':boundary['elapsed'],'frameClock':boundary['clock'],
            'patternVersion':recovery['patternVersion'],'reconstructionIntervalS':material['reconstructionIntervalS'],
            'bodyError':error,'advancesResidentTime':False,**({'checkpointDigest':restored} if restored else {})}
        if wardrobe is not None:
            import wardrobe_checkpoint
            if not wardrobe_checkpoint.store(world,wardrobe,portrait_digest,**({} if prepared_wardrobe is None else {"prepared":prepared_wardrobe})):return False
        s['_wardrobeRecovery']=mark
        return True
    if q is None and shop is None:return False
    if q is not None and (not isinstance(q,dict) or q.get('revision')!=owner['revision'] or q.get('physicalEpoch')!=owner['physicalEpoch'] or q.get('operationId')!=owner['actionId']):return False
    if shop is not None and (not isinstance(shop,dict) or shop.get('revision')!=owner['revision'] or shop.get('physicalEpoch')!=owner['physicalEpoch'] or not isinstance(shop.get('state'),dict)):return False
    try:
        # A full payload and authenticated reference to the exact same
        # accepted bytes have one identity; don't duplicate 65MB in the
        # material journal's canonical hashing operation.
        canonical=packet
        if wardrobe is not None:
            if not isinstance(wardrobe,dict):return False
            raw=wardrobe.get('blob')
            if raw is not None and (not isinstance(raw,str) or (prepared_wardrobe is None and hashlib.sha256(raw.encode()).hexdigest()!=wardrobe.get('sha256'))):return False
            canonical=dict(packet,wardrobeState={**{k:v for k,v in wardrobe.items() if k!='packed'},'blob':None})
        digest=hashlib.sha256(json.dumps(canonical,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
    except (TypeError,ValueError,OverflowError):return False
    mark=s.get('_materialCheckpoint') or {}
    # An HTTP acknowledgement can be lost after the actual durable write.
    # Exact same packet/owner and retained sequence is idempotent.
    if mark.get('digest')==digest and all(mark.get(k)==v for k,v in owner.items()) and (q is None or (s.get('quiltSurface') or {}).get('seq')==q.get('seq')) and (shop is None or (s.get('textiles') or {}).get('seq')==shop.get('state',{}).get('seq')) and (wardrobe is None or (s.get('_wardrobeCheckpoint') or {}).get('sha256')==wardrobe.get('sha256')):return True
    fields=('quiltSurface','textiles','activity','fabricHold','_materialCheckpoint','_wardrobeCheckpoint')
    saved={k:deepcopy(s[k]) for k in fields if k in s}
    def restore():
        for k in fields:
            if k in saved:s[k]=saved[k]
            else:s.pop(k,None)
    try:
        if q is not None and not room_fabric.receive(world,q,checkpoint_only=not semantic):restore();return False
        if shop is not None and not textiles.receive(world,shop,checkpoint_only=not semantic):restore();return False
        if wardrobe is not None:
            import wardrobe_checkpoint
            if not wardrobe_checkpoint.store(world,wardrobe,portrait_digest,**({} if prepared_wardrobe is None else {"prepared":prepared_wardrobe})):restore();return False
        nextmark={**owner,'digest':digest}
        if all(mark.get(k)==v for k,v in owner.items()):
            for k in ('quiltSeq','shopSeq'):
                if k in mark:nextmark[k]=mark[k]
        if q is not None:
            if semantic:nextmark.pop('quiltSeq',None)
            else:nextmark['quiltSeq']=q['seq']
        if shop is not None:
            if semantic:nextmark.pop('shopSeq',None)
            else:nextmark['shopSeq']=shop['state']['seq']
        s['_materialCheckpoint']=nextmark
        return True
    except (KeyError,TypeError,ValueError,AttributeError,OverflowError):restore();return False
