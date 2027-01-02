"""TikTok study via Room's paired Android display and command channel.

No owner input queue, HTTP requests or model-selected gestures. Public profile links use Android's ordinary VIEW intent.
The only text input is an owner-selected handle in a verified search field.
Only a newly accepted explicit owner nomination may issue a one-shot follow.
Every input is one-shot.  The next observation must postdate its native receipt.
Missing evidence interrupts a scan instead of silently advancing its checkpoint.
"""
import base64
import hashlib
import io
import json
import re
import subprocess
import time
import uuid

from PIL import Image

PACKAGES = ('com.zhiliaoapp.musically', 'com.ss.android.ugc.trill')
HANDLE = r'@[\w.]+'
TABS = dict(posts=('posts', 'videos', 'public posts'), likes=('liked videos', 'liked', 'likes', 'liked posts'),
            reposts=('reposts', 'reposted', 'reposted videos'))
ROWS = ('friends', 'following')
END = re.compile(r"(?:no more (?:users|results|posts|videos|accounts|reposts)|"
                 r"you(?:'ve| have) reached the end|end of (?:the )?list|that(?:'s| is) all)")
EMPTY = dict(posts=r"no (?:videos|posts)(?: yet)?|(?:\S+ )?hasn't posted(?: any videos)? yet",
             likes=r"no liked (?:videos|posts)(?: yet)?|(?:\S+ )?hasn't liked any videos yet",
             reposts=r"no reposts(?: yet)?|(?:\S+ )?hasn't reposted(?: any videos)? yet",
             following=r"no following|(?:\S+ )?(?:isn't following anyone|follows no one)(?: yet)?",
             friends=r"no friends(?: yet)?|you aren't following anyone(?: yet)?")
HIDDEN = re.compile(r"(?:this account is private|private account|(?:.*\b)?(?:following list|"
                    r"liked (?:videos|posts)|reposts|videos) (?:is|are) private(?:\b.*)?|"
                    r"only .+ can (?:see|view) .*(?:following|liked|reposts).*|"
                    r"(?:this )?user has hidden .+)")
BLOCKED = re.compile(r"(?:try again|network error|couldn't load.*|something went wrong.*|"
                     r"verify to continue|log in to continue|captcha|account not found|"
                     r"(?:this )?video (?:is )?unavailable|discard(?: changes| draft)?)")
LOADING = {'loading', 'loading...', 'loading…', 'please wait'}


class StudyUnavailable(RuntimeError):
    """A coverage gap. Retain existing observations and retry from the UI."""


class NavigationReobserve(StudyUnavailable):
    """Measured read-only target has not dispatched; observe it again."""
    before_dispatch=True
    navigation_reobserve=True


class ThumbnailRouteReobserve(StudyUnavailable):
    """A delivered read-only tile tap remained on the actual profile grid."""
    route_reobserve=True


class Hidden(StudyUnavailable):
    """An explicit privacy notice, distinct from an empty or missing tab."""


class Unavailable(StudyUnavailable):
    """Positively observed unavailable section, not a private/empty claim."""


def _eligible(ui):
    return (ui and (ui.get('device'),ui.get('physical')) in (('play',False),('physical',True))
            and ui.get('captureState') == 'current' and not ui.get('stale')
            and not ui.get('blocked') and not ui.get('sensitive') and ui.get('package')
            and ui.get('package') == (ui.get('focusWindow') or {}).get('package')
            and ui.get('frameSequence') and ui.get('bridgeInstance'))


def _busy(world):
    # An interrupted daytime operation can remain awaiting its own ACK
    # until wake. Keep it intact and respect actual in-flight bridge work.
    pending = world.s.get('residentPendingAndroid') or {}
    return bool(world.device.lineage.get('activeOperation') or
                pending and not (pending.get('sleepInterrupted') and pending.get('issued')))


def dispatch(world, now, frame):
    """Called only by World.handset under its lock during scheduled sleep."""
    import resident_sleep
    ticket = world.study_input
    if ticket.get('issued') or 'ok' in ticket:
        return
    dev = world.device
    ui = dev.current(now)
    def decline(reason):
        evidence=ticket.get('interactionValidation') or {}
        detail=evidence.get('reason')
        if detail and 'target changed; reobserve' in reason:
            proof=ticket.get('interactionProof') or {}
            purpose=ticket.get('studyNavigationPurpose')
            diag=(reason,detail,proof.get('version'),bool(proof.get('boundTarget')),bool(proof.get('semanticAnchor')),bool(proof.get('semanticTarget')),purpose)
            if getattr(world,'study_last_proof_error',None)!=diag:
                world.study_last_proof_error=diag
                print('Room study native target rejection: '+json.dumps(dict(reason=detail,proofVersion=proof.get('version'),boundNativeTarget=bool(proof.get('boundTarget')),semanticAnchor=bool(proof.get('semanticAnchor')),semanticTarget=bool(proof.get('semanticTarget')),purpose=purpose)),flush=True)
            reason+=': '+detail
        ticket.update(ok=False,error=reason)
    if not resident_sleep.asleep(world,now) or world.s.get('paused') or world.sleep_generation!=ticket['generation'] or world.s.get('pauseTime')!=ticket['pausedAt']:
        return decline('Study input no longer owns this sleep session')
    if ticket['session']!=dev.session:
        return decline('Paired Android session changed')
    # A transient missing JPEG, unmatched hierarchy, or previous receipt
    # is not a native decline. Wait for the next actual paired observation.
    if _busy(world) or dev.manual or dev.await_next:
        ticket['waitingReason']='Android input channel remained busy'
        return
    if not frame or not _eligible(ui):
        ticket['waitingReason']='No current authenticated paired Android frame'
        return
    if ticket['bridge']!=ui['bridgeInstance']:
        return decline('Paired Android bridge changed')
    import phone_control as android
    nomination=ticket.get('ownerFollow')
    # Follow always retains the exact original view, and its independent
    # one-shot owner grant and target readback below. Ordinary navigation may
    # use the existing paired local interaction/editor proof, not raw coords.
    if ticket['target'] in ('type','replace'):
        if (not _search_field(ui,writing=True) or not ticket['input'].get('editorBinding')
                or not android.rebind(ticket,ui,frame)):
            return decline('Verified TikTok search editor changed')
    elif ticket['view']!=ui['view'] and ticket['target'] not in ('back','open','browse'):
        if not ticket.get('interactionProof') or not android.rebind(ticket,ui,frame):
            return decline('Observed Android navigation target changed; reobserve')
    elif ticket.get('interactionProof') and not android.rebind(ticket,ui,frame):
        return decline('Measured Android navigation target changed; reobserve')
    navigation=ticket.get('readOnlyNavigation')
    if navigation and ticket['input']!=_readonly_profile_point(ui,frame,navigation):
        return decline('Measured read-only profile navigation changed; reobserve')
    nomination=ticket.get('ownerFollow')
    if nomination:
        from tiktok_study import follow_request
        import phone_control as android
        handle,added,account=nomination['handle'],nomination['added'],nomination['account']
        relation,node=_relationship(ui,handle)
        auth=follow_request(world.db,handle,added)
        if (ticket['target']!='tap' or not auth or auth[0] is not None or auth[2]
                or not re.fullmatch(HANDLE,account) or account==handle
                or relation!='not-following' or not node
                or ticket['input']!=_relationship_point(ui,node,visual=nomination.get('visual') if ticket.get('interactionProof') else None)
                or not android.resident_effect_safe(ui,'tap',ticket['input'])):
            ticket['ok']=False
            return
        # World.handset owns this DB transaction; custody precedes actual
        # command handoff. Lost acknowledgement cannot replay the attempt.
        changed=world.db.execute("""UPDATE tiktok_study_follow_requests SET operation=?,status='issued',account=?,used=1
                                     WHERE handle=? AND added=? AND operation IS NULL AND used=0""",
                                 (ticket['id'],account,handle,added)).rowcount
        if changed!=1:
            ticket['ok']=False
            return
    ticket['issued'] = True
    return dev.dispatch(ticket)


def acknowledge(world, uid, ok, error=None, *, not_started=False):
    """Consume late or repeated study receipts without touching any daytime input."""
    if not re.fullmatch(r'study-[a-f0-9]{32}', uid):
        return False
    ticket = getattr(world, 'study_input', None)
    if ticket and ticket['id'] == uid and ticket.get('issued'):
        first='ok' not in ticket
        ticket.setdefault('ok', ok)
        if first and not ok:
            if error:ticket['error']=str(error)[:180]
            ticket['notStarted']=not_started is True
        if first and ticket.get('ownerFollow'):
            world.db.execute("""UPDATE tiktok_study_follow_requests SET status=?
                                WHERE operation=? AND status='issued'""",
                             ('awaiting-readback' if ok else 'uncertain',uid))
    return True


def _profile_url(handle):
    from urllib.parse import quote
    return 'https://www.tiktok.com/'+quote(handle,safe='@')


def _is_profile_url(url):
    from urllib.parse import urlsplit,unquote
    if not isinstance(url,str):return False
    p=urlsplit(url)
    return p.scheme=='https' and p.hostname=='www.tiktok.com' and bool(re.fullmatch(HANDLE,unquote(p.path).removeprefix('/')))


def _label(n):
    value = ' '.join(n['label'].lower().replace('’', "'").split()).strip('\u200e\u200f')
    return re.sub(r'(?:,? (?:button|tab|(?:not )?selected|\d+ of \d+))+$', '', value)


def _selected(n):
    return n.get('selected') or n.get('checked') or re.search(r'(?<!not )\bselected\b', n['label'].lower())


def _stat(n):
    label = re.sub(r'^(?:[\d.,]+[kmb]?\s+)|(?:\s+[\d.,]+[kmb]?)


def _one(rows):
    rows = list(rows)
    return rows[0] if len(rows) == 1 else None


def _hash(*parts):
    return hashlib.sha256('\0'.join(parts).encode()).hexdigest()


def _url(frame):
    return 'data:image/jpeg;base64,' + base64.b64encode(frame).decode('ascii')


def _header(ui, own=False):
    nodes = [n for n in ui['nodes'] if n['y'] < 550]
    names = {_stat(n) for n in nodes}
    # Current profile variants expose an edit icon and explicit personal
    # profile-management controls instead of the old "Edit profile" button.
    own_controls={name.lstrip('+ ').strip() for name in names}
    personal=bool(own_controls & {'edit profile','edit bio','add bio','add college','edit college'})
    if not {'followers', 'following', 'likes'} <= names or personal != own:
        return None
    identities=set()
    for n in nodes:
        if n['y']>=360:continue
        label=_label(n)
        match=re.fullmatch('('+HANDLE+r')(?:[, ]+\d+)?',label)
        if match:identities.add(match[1])
    return _one(identities)


def _following(ui):
    # The statistic shares a row with Followers. The relationship toggle does not.
    followers = _one(n for n in ui['nodes'] if _stat(n) == 'followers' and n['y'] < 550)
    return followers and _one(n for n in ui['nodes'] if _stat(n) == 'following'
                              and abs(n['y'] - followers['y']) < 36 and n['x'] < followers['x'])


def _relationship(ui, handle):
    """One measured relationship on the exact opened profile, never a list badge."""
    if not _eligible(ui) or ui['package'] not in PACKAGES or _header(ui)!=handle:
        return None,None
    stats=_following(ui)
    if not stats:
        return None,None
    candidates=[n for n in ui['nodes'] if n is not stats and not n.get('editable')
                and stats['y']+36 < n['y'] < 550
                and _label(n) in ('follow','follow back','following','friends','requested')]
    # Resolve duplicate visible labels only through the existing exact
    # native actionable-parent proof. A different relationship or overlapping
    # effect remains ambiguous and cannot use the one-shot owner grant.
    import phone_control as android
    canonical=[]
    for n in candidates:
        i=android.canonical_control_index(ui,ui['nodes'].index(n))
        target=ui['nodes'][i]
        if _label(target)==_label(n) and target not in canonical:canonical.append(target)
        elif _label(target)!=_label(n) and n not in canonical:canonical.append(n)
    node=_one(canonical)
    if not node:return None,None
    label=_label(node)
    if label in ('follow','follow back'):return 'not-following',node
    if label=='requested':return 'requested',node
    if label=='friends' or any(_label(n)=='follows you' and n['y']<550 for n in ui['nodes']):
        return 'mutual',node
    return 'following',node


def _tab(ui, section):
    if section in ROWS:
        choices=[n for n in ui['nodes'] if _stat(n)==section]
        return _one(n for n in choices if _selected(n)) or _one(choices)
    stats = _following(ui)
    return _one(n for n in ui['nodes'] if _label(n) in TABS[section]
                and (not stats or n['y'] > stats['y'] + 36)
                and (_label(n) != 'likes' or 'tab' in n['label'].lower()))


def _active(ui, section):
    tab = _tab(ui, section)
    if not tab or _header(ui, True):
        return False
    if section in ROWS and (_header(ui) or any(_label(n) == 'home' and n['y'] > 800 for n in ui['nodes'])):
        return False
    # Selection can be a node flag or an accessible state in the name.
    return bool(_selected(tab))


def _relationship_point(ui,node,*,visual=None):
    import phone_control as android
    if not node or node not in ui['nodes'] or _label(node) not in ('follow','follow back'):return None
    if visual is not None:
        # A genuinely unique actual OCR label on the authenticated target
        # profile. It need not coincide with a non-clickable native child's
        # center; the exact OCR rectangle and raw local pixel proof own it.
        box=visual.get('box') if isinstance(visual,dict) else None
        stats=_following(ui)
        if not stats or not isinstance(box,dict) or not all(isinstance(box.get(k),(int,float)) and 0<=box[k]<=1 for k in ('x1','y1','x2','y2')):return None
        data=dict(x=round(500*(box['x1']+box['x2'])),y=round(500*(box['y1']+box['y2'])))
        if not (box['x1']<box['x2'] and box['y1']<box['y2'] and stats['y']<data['y']<550):return None
        # Existing native semantic evidence may be incomplete. A proven
        # conflicting labeled effect, however, is not the visible Follow.
        hit=android.control(ui,'tap',data)
        if hit and _label(hit) in ('unfollow','following','friends','requested','message','send','share','like','post','repost','remove'):return None
        return data if android.resident_effect_safe(ui,'tap',data) else None
    i=ui['nodes'].index(node)
    canonical=android.canonical_control_index(ui,i)
    target=ui['nodes'][canonical]
    if target.get('clickable'):
        try:return android.named_control_input(ui,'tap',canonical,{})
        except ValueError:return None
    return None


def _search_button(ui):
    return _one(n for n in ui['nodes'] if not n.get('editable')
                and _label(n) in ('search', 'search tiktok'))


def _search_field(ui, *, writing=False):
    """Require a search-specific header, not a generic editor on a feed."""
    editors=[n for n in ui['nodes'] if n.get('editable')]
    explicit=[n for n in editors if re.match(r'^search\b',n.get('hint','').strip().lower() or (_label(n) if n.get('showingHint') else ''))]
    field=_one(explicit) or _one(n for n in editors if n.get('focused')) or _one(editors)
    if not field:return None
    hint = field.get('hint', '').strip().lower()
    if re.match(r'^search\b', hint or (_label(field) if field.get('showingHint') else '')):
        return field
    # Some builds stop exposing the hint once the query is filled. A
    # unique top single-line editor plus an explicit Search action and
    # native search-result context (or its exact @handle) still identifies
    # search. For writing, require actual native editor metadata as well.
    names={_label(n) for n in ui['nodes']}
    results=bool(names & {'top','search results'}) and bool(names & {'users','accounts'})
    empty_search=field.get('editorState')=='empty' and _label(field) in ('search','search tiktok')
    known=bool(field.get('editorId')) and field.get('editorState') in ('empty','text')
    if not hint and _search_button(ui) and (re.fullmatch(HANDLE,_label(field)) or results or empty_search) and (not writing or known):
        return field


def _guard(ui, *, search=False, private_profile=None):
    names = {_label(n) for n in ui['nodes']}
    if any(HIDDEN.fullmatch(v) for v in names) and not (private_profile and _header(ui)==private_profile):
        raise Hidden('TikTok reports a private profile or list')
    # A deleted/unavailable account can be displayed as an ordinary row
    # inside a still-scrollable Following list. Its title is not an app-wide
    # attention state. Keep actual whole-screen errors and other blocks.
    if 'account not found' in names and _active(ui,'following'):
        region=_study_list_region(ui)
        bounds=region.get('bounds')
        unavailable=[n for n in ui['nodes'] if _label(n)=='account not found']
        if bounds and region.get('nativeActions') and unavailable and all(
                n.get('bounds') and bounds[0]<=n['x']<=bounds[2] and bounds[1]<n['y']<bounds[3]
                for n in unavailable):
            names.discard('account not found')
    blocked=next((v for v in sorted(names) if BLOCKED.fullmatch(v)),None)
    if blocked:
        raise StudyUnavailable('TikTok reports an attention/unavailable state: '+blocked[:120])
def _contact_rows(ui):
    """Bind actual relationship evidence to one unambiguous profile row."""
    friends_tab = _active(ui, 'friends')
    header = _tab(ui, 'friends' if friends_tab else 'following')
    if not header or not _active(ui, 'friends' if friends_tab else 'following'):
        raise StudyUnavailable('Unverified account list')
    rows = [n for n in ui['nodes'] if n['y'] > header['y'] + 20]
    states = ('friends', 'following', 'follow back', 'follow', 'requested', 'message', 'remove')
    badges = [n for n in rows if n['x'] >= 670 and _label(n) in states]
    links = [n for n in rows if n['x'] < 670 and re.fullmatch(HANDLE, _label(n))]
    # On builds that omit @, require a username next to a status, and
    # verify the actual @handle on the opened profile before trusting it.
    for badge in badges:
        if any(abs(n['y'] - badge['y']) < 40 for n in links):
            continue
        names = [n for n in rows if 120 < n['x'] < 670 and abs(n['y'] - badge['y']) < 40
                 and re.fullmatch(HANDLE, '@' + _label(n)) and _label(n) not in states]
        if names:
            links.append(max(names, key=lambda n:n['y']))
    result = []
    # A selected Friends tab can contain suggestions, and Follows you alone
    # establishes only the inbound direction. Associate each relationship
    # badge with exactly one candidate row; never borrow a neighbor's state.
    indicators=badges+[b for b in rows if _label(b)=='follows you']
    for n in sorted(links, key=lambda row:row['y']):
        local={_label(b) for b in indicators
               if _one(row for row in links if abs(row['y']-b['y'])<40) is n}
        negative=local & {'follow','follow back','requested'}
        confirmed=not negative and ('friends' in local or {'following','follows you'}<=local)
        state=('mutual' if confirmed else 'unverified' if negative and local & {'friends','following'}
               else 'not-confirmed' if local & {'follow','follow back','requested','following','follows you'} else 'unverified')
        handle = '@' + _label(n).lstrip('@')
        result.append(((_hash(handle), n, handle),state))
    return result


def _contacts(ui, mutual):
    """Read profile links. Never let a tab or a follower alone prove friendship."""
    return [row for row,state in _contact_rows(ui) if not mutual or state=='mutual']


def _cover_descriptor(image,box):
    x1,y1,x2,y2=[round(v*d/1000) for v,d in zip(box,image.size*2)]
    w,h=x2-x1,y2-y1
    return image.crop((x1+w//6,y1+h//4,x2-w//6,y2-h//4)).convert('RGB').resize((8,8),Image.Resampling.BOX).tobytes()


def _cover_distance(a,b):
    return sum(abs(x-y) for x,y in zip(a,b))/len(a) if a and len(a)==len(b) else float('inf')


class _CoverIdentities:
    """Operational tile identity; no frame, text, or semantic memory storage.

    Native post IDs remain exact. For covers, measured repeat variation and
    unique reciprocal nearest correspondence avoid exact JPEG hash drift.
    Ambiguous covers remain independent new candidates, never silently skipped.
    """
    def __init__(self,records=()):
        self.records={key:bytes(cover) for key,cover,variation in records if cover}
        self.variation=max((float(v) for _,cover,v in records if cover),default=0.)
        self.last=None
        self.prior_resolved=None
        self.motion=None
        self.reported=False
    def measured_motion(self,before,after,receipt):
        # A native accepted gesture, same focused window, and the actual
        # observed before/after views permit a geometric correspondence
        # test. No assumed screenshot similarity from an unrelated visit.
        if receipt and (before.get('focusWindow') or {}).get('windowId')==(after.get('focusWindow') or {}).get('windowId'):
            self.motion=(before.get('view'),after.get('view'),receipt)
    def resolve(self,ui,rows,covers):
        observed=[(i,k,covers[id(n)]) for i,(k,n,_) in enumerate(rows) if k and id(n) in covers]
        shape=(ui.get('view'),tuple((n.get('bounds'),n.get('label')) for _,n,_ in rows))
        if self.last and self.last[0]==shape:
            prior=self.last[1]
            if len(prior)==len(observed):
                for i,(_,_,value) in enumerate(observed):
                    d=_cover_distance(prior[i],value)
                    alternatives=[_cover_distance(a,value) for j,a in enumerate(prior) if j!=i]+[_cover_distance(prior[i],a) for j,(_,_,a) in enumerate(observed) if j!=i]
                    # Actual same viewport and reciprocal distinct measured
                    # features establish noise; no fixed similarity threshold.
                    if d<float('inf') and (not alternatives or d<min(alternatives)):
                        self.variation=max(self.variation,d)
        self.last=(shape,[a for _,_,a in observed])
        previous=dict(self.records);mapped={}
        motion,self.motion=self.motion,None
        if motion and self.prior_resolved and self.prior_resolved[0]==motion[0] and ui.get('view')==motion[1]:
            prior=self.prior_resolved[1]
            # Match actual reciprocal-nearest cover content then corroborate
            # the same physical displacement of multiple separate cells.
            # Matching only after a proven native gesture prevents a
            # screenshot alias being treated as a new item after the header
            # scrolls. Distances are measured from these actual identities.
            pairs=[]
            for i,legacy,value in observed:
                distances=sorted((_cover_distance(value,pcover),j) for j,(_,pcover,_,_) in enumerate(prior))
                if not distances or len(distances)>1 and distances[0][0]>=distances[1][0]:continue
                distance,j=distances[0]
                key,pcover,pbounds,plabel=prior[j]
                label=re.sub(r'\b[\d.,]+[kmb]?(?:\s+(?:views?|likes?|plays?|days? ago))?\b|\bpinned\b','',_label(rows[i][1])).strip(' ,.')
                if label!=plabel:continue
                if not key or any(other_i!=i and _cover_distance(other,pcover)<=distance for other_i,_,other in observed):continue
                bounds=rows[i][1].get('bounds')
                if not bounds or not pbounds:continue
                dx0,dy0,dx1,dy1=[a-b for a,b in zip(bounds,pbounds)]
                pairs.append((i,key,distance,(min(dx0,dx1),max(dx0,dx1),min(dy0,dy1),max(dy0,dy1))))
            groups=[]
            for _,_,_,a in pairs:
                for _,_,_,b in pairs:
                    x0=max(a[0],b[0]);x1=min(a[1],b[1]);y0=max(a[2],b[2]);y1=min(a[3],b[3])
                    if x0>x1 or y0>y1 or x0<=0<=x1 and y0<=0<=y1:continue
                    group=tuple((i,k,d) for i,k,d,c in pairs if c[0]<=x0<=c[1] and c[2]<=y0<=c[3])
                    if len(group)>1 and group not in groups:groups.append(group)
            groups.sort(key=len,reverse=True)
            if groups and (len(groups)==1 or len(groups[0])>len(groups[1])):
                for i,key,distance in groups[0]:
                    mapped[i]=key;self.variation=max(self.variation,distance)
        for i,legacy,value in observed:
            if i in mapped:continue
            if legacy in previous:mapped[i]=legacy;continue
            distances=sorted((_cover_distance(value,a),key) for key,a in previous.items())
            if not distances:continue
            d,key=distances[0]
            if d>self.variation or len(distances)>1 and distances[1][0]<=d:continue
            # Don't borrow another visible tile's identity even if two
            # authored covers happen to be nearly identical.
            if any(j!=i and _cover_distance(other,previous[key])<=d for j,_,other in observed):continue
            mapped[i]=key
        if previous and not self.reported and observed:
            # One operational geometry diagnostic, no pixels or text.
            self.reported=True
            print('Room study cover geometry: '+json.dumps(dict(variation=self.variation,rows=[dict(bounds=rows[i][1].get('bounds'),known=legacy in previous or i in mapped,nearest=min((_cover_distance(value,a) for a in previous.values()),default=None)) for i,legacy,value in observed])),flush=True)
        for i,legacy,value in observed:
            key=mapped.get(i,legacy)
            if key not in self.records:self.records[key]=value
        self.prior_resolved=(ui.get('view'),[(mapped.get(i,k),value,rows[i][1].get('bounds'),re.sub(r'\b[\d.,]+[kmb]?(?:\s+(?:views?|likes?|plays?|days? ago))?\b|\bpinned\b','',_label(rows[i][1])).strip(' ,.')) for i,k,value in observed])
        return [(mapped.get(i,k),n,f) for i,(k,n,f) in enumerate(rows)]
    def record(self,key):
        value=self.records.get(key)
        return (value,self.variation) if value else None


class _ThumbnailSlots:
    """Durable ordered grid identity, separate from semantic video memories.

    A cover is an anchor for a row, not a post ID. Identical covers in
    different observed slots remain different posts. A fresh viewport can
    extend the crawl only through an observed common contiguous row.
    """
    def __init__(self,data,scope,variation=0.):
        import pathlib
        self.scope=list(scope)
        self.path=pathlib.Path(data)/'tiktok-study-thumbnail-slots'/(_hash(*map(str,scope))+'.json')
        self.rows=[];self.sources={};self.variation=float(variation);self.last=None
        self.bound=False;self.current=[];self.last_ui=None;self.layout=None;self.gap=False;self.seeking=False
        if self.path.exists():
            prior=json.loads(self.path.read_text())
            if prior['scope']!=self.scope:raise ValueError('Thumbnail crawl scope mismatch')
            self.rows=prior['rows'];self.sources=prior['sources'];self.layout=prior.get('layout')
            self.variation=max(self.variation,prior['variation'])
    @staticmethod
    def _groups(rows,covers):
        groups=[]
        for i,(key,n,_) in enumerate(rows):
            if not key or id(n) not in covers:continue
            l,t,r,b=n['bounds']
            group=next((g for g in groups if min(b,g[1])>max(t,g[0])),None)
            if group is None:group=[t,b,[]];groups.append(group)
            group[0]=max(group[0],t);group[1]=min(group[1],b)
            group[2].append((i,key,n,bytes(covers[id(n)]).hex()))
        return [sorted(g[2],key=lambda e:e[2]['bounds'][0]) for g in sorted(groups,key=lambda g:g[0])]
    @staticmethod
    def _distance(old,new):
        if len(old)!=len(new):return float('inf')
        return sum(_cover_distance(bytes.fromhex(a),bytes.fromhex(b[3])) for a,b in zip(old,new))/len(old)
    def _write(self,ui=None):
        import os,tempfile
        self.path.parent.mkdir(parents=True,exist_ok=True)
        payload=dict(scope=self.scope,rows=self.rows,sources=self.sources,variation=self.variation,layout=self.layout,
                     viewport=dict(offsets=self.current,frameSequence=ui.get('frameSequence'),
                         window=(ui.get('focusWindow') or {}).get('windowId'),
                         region=_study_list_region(ui).get('id')) if ui else None)
        fd,name=tempfile.mkstemp(dir=self.path.parent)
        try:
            with os.fdopen(fd,'w') as out:
                json.dump(payload,out,allow_nan=False,separators=(',',':'));out.flush();os.fsync(out.fileno())
            os.replace(name,self.path)
        finally:
            if os.path.exists(name):os.unlink(name)
    def _complete_groups(self,groups,frame,terminal):
        # Column count and full-cell dimensions come from genuinely measured
        # grid rows, not an app-specific number. A clipped/auxiliary widget
        # must not become a new ordinal row.
        prior_width=max((len(r['keys']) for r in self.rows),default=0)
        width=max(prior_width,max((len(g) for g in groups),default=0))
        if not width:return []
        full=[g for g in groups if len(g)==width]
        if full and self.layout is None:
            boxes=[[e[2]['bounds'] for e in g] for g in full]
            self.layout=dict(columns=[[min(b[j][0] for b in boxes),max(b[j][2] for b in boxes)] for j in range(width)],
                             height=[min(b[3]-b[1] for row in boxes for b in row),max(b[3]-b[1] for row in boxes for b in row)])
        if self.layout is None:return []
        columns=self.layout['columns'];heights=self.layout['height']
        # Native coordinates are normalized; an actual pixel of measurement
        # rounding follows the paired image dimensions.
        if frame:
            with Image.open(io.BytesIO(frame)) as im:
                correction_x=1000/im.width;correction_y=1000/im.height
        else:correction_x=correction_y=0
        def column(entry):
            l,t,r,b=entry[2]['bounds'];h=b-t
            if h<heights[0]-correction_y or h>heights[1]+correction_y:return None
            choices=[j for j,(x,z) in enumerate(columns) if l>=x-correction_x and r<=z+correction_x and l<=x+correction_x and r>=z-correction_x]
            return _one(choices)
        result=[]
        for i,g in enumerate(groups):
            col=[column(e) for e in g]
            if col==list(range(len(columns))):result.append(g);continue
            if not (terminal and i==len(groups)-1 and frame and col==list(range(len(g))) and len(g)<len(columns)):continue
            # A genuine final incomplete row has actual blank grid cells,
            # not missing accessibility controls over visible thumbnails.
            top=max(e[2]['bounds'][1] for e in g);bottom=min(e[2]['bounds'][3] for e in g)
            with Image.open(io.BytesIO(frame)) as im:
                blanks=[]
                for left,right in columns[len(g):]:
                    x1,y1,x2,y2=[round(v*d/1000) for v,d in zip((left,top,right,bottom),im.size*2)]
                    cell=im.crop((x1,y1,x2,y2)).convert('RGB')
                    extrema=cell.getextrema();blanks.append(all(a==b for a,b in extrema))
            if blanks and all(blanks):result.append(g)
        return result
    def visual_rows(self,ui,frame,rows,covers,known):
        """Measure already anchored missing rows from actual paired pixels.

        Native accessibility can omit a full visible row. Only a complete
        measured layout and the unique ordered, previously observed row
        anchor may supply these read-only tile bounds.
        """
        if not frame or not self.layout:return rows
        region=_study_list_region(ui)
        if not region or 'grid' not in str(region.get('label','')).casefold():return rows
        columns=self.layout['columns'];height=min(self.layout['height']);top,bottom=region['bounds'][1],region['bounds'][3]
        missing=[r for r in self.rows if len(r['keys'])==len(columns) and any(k not in known for k in r['keys'])]
        if not missing:return rows
        native=self._complete_groups(self._groups(rows,covers),frame,False)
        missing=[r for r in missing if not any(len(r['covers'])==len(g) and all(_cover_distance(bytes.fromhex(a),bytes.fromhex(b[3]))<=self.variation for a,b in zip(r['covers'],g)) for g in native)]
        if not missing:return rows
        with Image.open(io.BytesIO(frame)) as image:
            matches={i:[] for i in range(len(missing))}
            # Search the measured tile height within the actual native grid,
            # not a fixed screen location. The whole row must match.
            for y in range(top,bottom-height+1):
                boxes=[[l,y,r,y+height] for l,r in columns]
                actual=[_cover_descriptor(image,b) for b in boxes]
                for i,row in enumerate(missing):
                    ds=[_cover_distance(a,bytes.fromhex(b)) for a,b in zip(actual,row['covers'])]
                    if all(d<=self.variation for d in ds):matches[i].append((sum(ds)/len(ds),y,boxes,actual))
            selected=[]
            for i,found in matches.items():
                if not found:continue
                found.sort(key=lambda x:x[:2]);best=found[0]
                # Nearby vertical samples are the same actual row. Another
                # independently visible matching row would be ambiguous.
                if any(abs(other[1]-best[1])>=height and other[0]<=best[0] for other in found[1:]):continue
                if any(abs(other[1]-best[1])<height for other in selected):continue
                selected.append(best)
            for _,y,boxes,actual in selected:
                # Replace incomplete accessibility fragments only within
                # this independently measured full row.
                rows=[(k,n,f) for k,n,f in rows if not (y<=n.get('y',-1)<y+height)]
                binding=dict(boxes=boxes,covers=[a.hex() for a in actual],variation=self.variation)
                for col,(box,cover) in enumerate(zip(boxes,actual)):
                    x1,y1,x2,y2=box
                    node=dict(bounds=box,x=(x1+x2)//2,y=(y1+y2)//2,editable=False,clickable=False,
                              _visualGridRow=binding,_visualColumn=col)
                    covers[id(node)]=cover
                    rows.append((_hash('visual-thumbnail',cover.hex()),node,None))
        return sorted(rows,key=lambda x:(x[1]['y'],x[1]['x']))
    def seek_direction(self,known):
        if not self.current:return None
        missing=next((pos for pos,row in enumerate(self.rows) if any(k not in known for k in row['keys'])),None)
        if missing is None or missing in self.current:return None
        if missing<min(self.current):return 'backward'
        if missing>max(self.current):return 'forward'
        return None
    def resolve(self,ui,rows,covers,*,top=False,extend=True,receipt=None,frame=None,terminal=False):
        groups=self._complete_groups(self._groups(rows,covers),frame,terminal)
        if not groups:return [(None,n,f) for _,n,f in rows]
        # A missing native row may still occupy real visible grid space.
        # Never treat two separated measured rows as adjacent merely because
        # the accessibility hierarchy omitted the tiles between them.
        runs=[]
        height=min(self.layout['height'])
        for group in groups:
            if not runs:runs.append([group]);continue
            prev=runs[-1][-1]
            gap=min(e[2]['bounds'][1] for e in group)-max(e[2]['bounds'][3] for e in prev)
            if gap>=height:runs.append([group])
            else:runs[-1].append(group)
        self.gap=len(runs)>1
        if top:groups=runs[0]
        elif len(runs)>1:
            # Only a run sharing an actual durable row can extend coverage.
            # Prefer the strongest contiguous match, never splice two runs.
            matches=[]
            for run in runs:
                for start in range(len(self.rows)):
                    common=min(len(run),len(self.rows)-start)
                    if not common:continue
                    ds=[self._distance(self.rows[start+j]['covers'],run[j]) for j in range(common)]
                    if all(d<=self.variation for d in ds):matches.append((common,sum(ds)/common,run))
            if not matches:return [(None,n,f) for _,n,f in rows]
            matches.sort(key=lambda x:(-x[0],x[1]))
            if len(matches)>1 and matches[0][:2]==matches[1][:2] and matches[0][2] is not matches[1][2]:return [(None,n,f) for _,n,f in rows]
            groups=matches[0][2]
        shape=tuple(tuple(tuple(e[2]['bounds']) for e in g) for g in groups)
        same=self.last and self.last[0]==shape and self.last[1]==(receipt,(ui.get('focusWindow') or {}).get('windowId'))
        if same and len(self.last[2])==len(groups):
            self.variation=max(self.variation,max(self._distance(a,b) for a,b in zip(self.last[2],groups)))
        self.last=(shape,(receipt,(ui.get('focusWindow') or {}).get('windowId')),[[e[3] for e in g] for g in groups])
        if not self.rows:
            if not top:return [(None,n,f) for _,n,f in rows]
            offset=0
        else:
            candidates=[]
            # Match ordered complete row sequences; local thumbnail ties
            # cannot create extra independent posts.
            for start in range(len(self.rows)):
                common=min(len(groups),len(self.rows)-start)
                if not common:continue
                ds=[self._distance(self.rows[start+j]['covers'],groups[j]) for j in range(common)]
                if all(d<=self.variation for d in ds):
                    candidates.append((common,sum(ds)/common,start))
            if top:candidates=[x for x in candidates if x[2]==0]
            candidates.sort(key=lambda x:(-x[0],x[1]))
            if not candidates or len(candidates)>1 and candidates[0][:2]==candidates[1][:2]:
                return [(None,n,f) for _,n,f in rows]
            offset=candidates[0][2]
            if offset+len(groups)>len(self.rows):
                if not extend or not self.bound and not top:return [(None,n,f) for _,n,f in rows]
                if self.current and not set(self.current).intersection(range(offset,min(offset+len(groups),len(self.rows)))):
                    return [(None,n,f) for _,n,f in rows]
        if top or self.rows:self.bound=True
        mapped={}
        for j,g in enumerate(groups):
            pos=offset+j
            if pos==len(self.rows):
                if not extend:break
                self.rows.append(dict(covers=[e[3] for e in g],
                    keys=[_hash('thumbnail-slot-v1',*map(str,self.scope),str(pos),str(col)) for col in range(len(g))]))
            if pos>=len(self.rows) or len(g)!=len(self.rows[pos]['keys']):continue
            for e,key in zip(g,self.rows[pos]['keys']):mapped[e[0]]=key
        self.current=list(range(offset,offset+len(groups)))
        self.last_ui=ui;self._write(ui)
        return [(mapped.get(i),n,f) for i,(_,n,f) in enumerate(rows)]
    def keys(self):
        return {key for row in self.rows for key in row['keys']}
    def can_resume(self,known):
        return bool(self.current and all(key in known for row in self.rows[:self.current[0]] for key in row['keys']))
    def record(self,key):
        for row in self.rows:
            if key in row['keys']:return bytes.fromhex(row['covers'][row['keys'].index(key)]),self.variation
        return None
    def source(self,key,ui,identity,text,ocr,labels):
        native=sorted(set(m.group(1) for n in ui['nodes'] for m in re.finditer(r'(?:/video/|(?:video|post) id[: ]+)(\d{5,})\b',str(n.get('label','')),re.I)))
        # Raw measured author/caption/credit values, independent of Qwen.
        previous=self.sources.get(key)
        if previous and (previous['author']!=identity[0] or previous['nativePostIds'] and native and set(previous['nativePostIds']).isdisjoint(native)):
            raise ThumbnailRouteReobserve('Opened player differs from the durable ordered thumbnail slot')
        self.sources[key]=dict(nativePostIds=native,author=identity[0],sound=list(identity[1]),
                               text=text,metadataOCR=ocr,mediaLabels=labels)
        self._write(self.last_ui)

def _tiles(ui, frame, section, *, verified_top=None, covers=None):
    """Native post ID when exposed, otherwise the visible cover and stable label.

    Mask view totals and relative dates. Never use a screen position, rank or
    today's view count as identity. A wholly unlabelled, blank cell is pending.
    """
    if verified_top is None and not _active(ui, section):
        raise StudyUnavailable('Unverified profile tab')
    from PIL import ImageStat
    top = _tab(ui, section)['y'] if verified_top is None else verified_top
    region=_study_list_region(ui)
    region_bounds=region.get('bounds') if region else None
    cells = []
    with Image.open(io.BytesIO(frame)) as image:
        for n in ui['nodes']:
            box = n.get('bounds')
            if not box or not n.get('clickable') or n['y'] <= top or n.get('editable'):
                continue
            left, y, right, bottom = box
            if not (right>left and bottom>y and y>=top):continue
            if region_bounds and (box==list(region_bounds) or not (region_bounds[0]<=n['x']<=region_bounds[2] and region_bounds[1]<=n['y']<=region_bounds[3])):continue
            label = _label(n)
            if label in ('drafts','shop','follow','message','subscribe','add friends','create','unfollow','friends','following','repost','share','report','remove','favorite','like','comment'):
                continue
            native = re.search(r'(?:/video/|(?:video|post) id[: ]+)(\d{5,})\b', label)
            if native:
                key = _hash('video', native[1])
            else:
                x1, y1, x2, y2 = [round(v * d/1000) for v,d in zip(box, image.size * 2)]
                w, h = x2-x1, y2-y1
                patch = image.crop((x1+w//6, y1+h//4, x2-w//6, y2-h//4)).convert('RGB').resize((8,8))
                if not label and not any(ImageStat.Stat(patch).stddev):
                    cells.append((None,n,None))
                    continue
                stable = re.sub(r'\b[\d.,]+[kmb]?(?:\s+(?:views?|likes?|plays?|days? ago))?\b|'
                                r'\bpinned\b', '', label).strip(' ,.')
                cover = bytes(v//24 for v in patch.tobytes())
                key = _hash('cover', stable, cover.hex())
            if covers is not None:covers[id(n)]=_cover_descriptor(image,box)
            cells.append((key, n, None))
    return sorted(cells, key=lambda row:(row[1]['y'], row[1]['x']))


def _clipped_tiles(rows,region):
    bounds=region.get('bounds') if region else None
    if not bounds:return {}
    visible=[]
    for _,n,_ in rows:
        box=n.get('bounds')
        if not box:continue
        top=max(bounds[1],box[1]);bottom=min(bounds[3],box[3])
        if bottom>top:visible.append((n,top,bottom))
    full=max((b-t for _,t,b in visible),default=0)
    clipped={}
    for n,t,b in visible:
        if b-t>=full:continue
        if t==bounds[1]:clipped[id(n)]='top'
        elif b==bounds[3]:clipped[id(n)]='bottom'
    return clipped


def _study_list_region(ui):
    """Use actual vertical content, not an overlapping tab pager."""
    candidates=[]
    for region in ui.get('scrollRegions', ()):
        bounds=region.get('bounds')
        if not isinstance(bounds,(list,tuple)) or len(bounds)!=4:continue
        l,t,r,b=bounds
        if r<=l or b<=t:continue
        actions=set(region.get('nativeActions', ()))
        if actions.intersection(('left','right')):continue
        label=str(region.get('label','')).lower().replace(' ','')
        # GridView and its enclosing ViewPager can have identical bounds.
        # A short profile grid can fit entirely in the selected ViewPager
        # while its separate Story Highlights rail exposes a smaller
        # RecyclerView. Prefer the actual profile content pane when there
        # is no nested vertical grid/list; do not confuse the highlight
        # rail with the content below its tab strip.
        if 'pager' in label:
            nodes=ui.get('nodes') or []
            # Header text can scroll out of the actual viewport while a
            # short Posts grid remains visible in the same content pane.
            # Positive native tile geometry (separate clickable siblings,
            # aligned in a row inside the pane) identifies this content
            # without treating a plain horizontal pager as a vertical list.
            cells=[n['bounds'] for n in nodes if n.get('clickable') and not n.get('editable')
                   and n.get('bounds') and len(n['bounds'])==4 and
                   l<=n['bounds'][0]<n['bounds'][2]<=r and t<=n['bounds'][1]<n['bounds'][3]<=b
                   and tuple(n['bounds'])!=(l,t,r,b)]
            grid_row=any(a[1]==z[1] and a[3]==z[3] and (a[2]<=z[0] or z[2]<=a[0])
                         for i,a in enumerate(cells) for z in cells[i+1:])
            if nodes and (_header(ui) or grid_row):
                candidates.append((1,-(r-l)*(b-t),t,region))
            continue
        is_list=any(k in label for k in ('grid','list','recycler','scroll'))
        # A nested actual content grid remains authoritative. Other lists
        # within a profile pager retain preference over the enclosing pane.
        priority=2 if 'grid' in label else (1 if is_list else 0)
        candidates.append((priority,-(r-l)*(b-t),t,region))
    pagers=[x for x in candidates if 'pager' in str(x[3].get('label','')).lower()]
    if pagers:
        def in_pager(x):
            a,b,c,e=x[3]['bounds']
            return any(p[3]['bounds'][0]<=a and p[3]['bounds'][1]<=b and c<=p[3]['bounds'][2] and e<=p[3]['bounds'][3] for p in pagers)
        candidates=[x for x in candidates if in_pager(x)] or candidates
    return max(candidates,key=lambda x:x[:3],default=(False,0,0,{}))[3]


def _measured_study_scroll(ui,region,point):
    from android import scroll_regions
    x,y,x2,y2=(point[k] for k in ('x','y','x2','y2'))
    finger=('up' if x==x2 and y2<y else 'down' if x==x2 and y2>y else 'left' if y==y2 and x2<x else 'right' if y==y2 and x2>x else None)
    if not region or not finger:return None
    binding=dict(regionId=region['id'],regionDigest=scroll_regions.region_digest(region),fingerDirection=finger,gesture=point)
    return binding if scroll_regions.resolve(ui,binding) else None


def _observed_following_tab(ui,frame,subject,rows):
    """Exact visible subject, actual tab text and measured selected underline."""
    if not frame or not subject:return None
    region=_study_list_region(ui)
    if not region or 'recycler' not in str(region.get('label','')).casefold():return None
    panes=[r for r in ui.get('scrollRegions',()) if 'pager' in str(r.get('label','')).casefold()
           and r.get('bounds') and r['bounds'][0]<=region['bounds'][0] and
           r['bounds'][1]<=region['bounds'][1] and region['bounds'][2]<=r['bounds'][2]]
    if not panes:return None
    pane=min(panes,key=lambda r:region['bounds'][1]-r['bounds'][1])
    tabs=[n for n in rows if n.get('bounds') and n['bounds'][3]<=pane['bounds'][1]
          and _stat(n) in ('following','followers','suggested')]
    following=_one(n for n in tabs if _stat(n)=='following')
    followers=_one(n for n in tabs if _stat(n)=='followers')
    if not following or not followers:return None
    if not any(_label(n) in (subject,subject.lstrip('@')) and n.get('bounds') and n['bounds'][3]<following['bounds'][1] for n in rows):return None
    # Measure the actual band between the labels and the content pane.
    # A full-width divider is not a selected underline; an isolated line
    # spans the real Following label while leaving the adjacent tab clear.
    import numpy as np
    with Image.open(io.BytesIO(frame)) as image:
        w,h=image.size
        top=round(max(n['bounds'][3] for n in tabs)*h/1000)
        bottom=round(pane['bounds'][1]*h/1000)
        if bottom<=top:return None
        ar=np.asarray(image.convert('L'))[top:bottom]
    x0,x1=(round(following['bounds'][i]*w/1000) for i in (0,2))
    others=[round(n['x']*w/1000) for n in tabs if n is not following]
    lo,hi=int(ar.min()),int(ar.max())
    if hi<=lo or x1<=x0:return None
    dark=ar<(lo+hi)/2
    if not any(row[x0:x1].all() and all(not row[min(w-1,x)] for x in others) for row in dark):return None
    return following


def _following_row_pitch(rows):
    """Measure actual native list card spacing, not the username glyph height."""
    from statistics import median
    centers=sorted({node['y'] for _,node,_ in rows if isinstance(node.get('y'),(int,float))})
    spacing=[b-a for a,b in zip(centers,centers[1:]) if b>a]
    return median(spacing) if spacing else None


def _following_row_progress(before,after,*,reverse=False):
    """Actual shared row displacement, independent of minor OCR-box jitter.

    No common row is a coverage gap handled by the existing anchor recovery,
    rather than evidence of a motionless viewport.
    """
    from statistics import median
    old={key:node for key,node,_ in before if key}
    new={key:node for key,node,_ in after if key}
    shared=set(old)&set(new)
    if not shared:return bool(old or new)
    pitches=[p for p in (_following_row_pitch(before),_following_row_pitch(after)) if p]
    if not pitches:
        return [(k,n['y']) for k,n,_ in before]!=[(k,n['y']) for k,n,_ in after]
    # A full row displacement, allowing for the actual measured text box
    # extent, is useful progress. Tiny OCR center differences are not.
    extent=[n['bounds'][3]-n['bounds'][1] for n in (*old.values(),*new.values()) if n.get('bounds')]
    pitch=min(pitches)
    text_extent=median(extent) if extent else 0
    movement=median((new[k]['y']-old[k]['y'] if reverse else old[k]['y']-new[k]['y']) for k in shared)
    return movement>=max(0,pitch-text_extent) and movement>0


def _study_scroll_step(region,top,rows,limit=None,*,row_pitch=None,forward=False,thumbnail_floor=None):
    """Keep measured complete interior items available to overlap."""
    import math
    l,t,r,b=region.get('bounds',(0,top,1000,920))
    t=max(t,top)
    span=b-t
    if span<=0:raise StudyUnavailable('Scroll area unavailable')
    complete=[]
    for key,node,_ in rows:
        box=node.get('bounds')
        if key and box and t<box[1]<box[3]<b:
            complete.append(box[3]-box[1])
    reserve=max(max(complete,default=0),math.ceil(row_pitch) if row_pitch else 0)
    maximum=max(1,span-reserve)
    step=maximum if limit is None else min(maximum,limit)
    if row_pitch and forward:
        # A recovered overlap must not shrink the next forward gesture to a
        # sub-row tap. The floor is the measured current row spacing.
        step=max(step,min(maximum,math.ceil(row_pitch)))
    if thumbnail_floor:
        # An overlap correction must remain a genuine gesture, not
        # degenerate into a tap inside a clickable thumbnail.
        step=max(step,min(span,math.ceil(thumbnail_floor)))
    return (l+r)//2,(t+b)//2,step


def _observed_selected_grid(ui, frame):
    """Positive structural measurement of the selected grid, with no fixed
    image sizes, contrast, glyph aspect ratios, or saved screen coordinates."""
    region=_study_list_region(ui)
    surface=str(region.get('label','')).lower() if region else ''
    if not region or not ('grid' in surface or 'pager' in surface) or not frame:return None
    import numpy as np
    with Image.open(io.BytesIO(frame)) as image:
        w,h=image.size
        x0,y0,x1,_=[round(v*dim/1000) for v,dim in zip(region['bounds'],(w,h,w,h))]
        if y0<=0 or x1<=x0:return None
        ar=np.array(image.convert('L'))[:y0,x0:x1]
    hist=np.bincount(ar.ravel(),minlength=256);prob=hist/hist.sum()
    weight=np.cumsum(prob);mu=np.cumsum(prob*np.arange(256));total=mu[-1]
    contrast=np.divide((total*weight-mu)**2,weight*(1-weight),out=np.zeros_like(weight),where=(weight>0)&(weight<1))
    threshold=int(contrast.argmax());bg=int(hist.argmax())
    mask=ar<=threshold if bg>threshold else ar>threshold
    # Connected components from actual image rows, without an external
    # shape model or prior geometry. Full original pixels remain the input.
    parent=[];bounds=[]
    def root(i):
        while parent[i]!=i:
            parent[i]=parent[parent[i]];i=parent[i]
        return i
    previous=[]
    for y,row in enumerate(mask):
        edges=np.flatnonzero(np.diff(np.r_[False,row,False].astype(np.int8)))
        current=[]
        for a,b in zip(edges[::2],edges[1::2]):
            i=len(parent);parent.append(i);bounds.append((int(a),y,int(b),y+1));current.append((a,b,i))
            for c,e,j in previous:
                if c<b and a<e:parent[root(j)]=root(i)
        previous=current
    groups={}
    for i,(a,b,c,e) in enumerate(bounds):
        j=root(i);old=groups.get(j)
        groups[j]=(min(a,old[0]),min(b,old[1]),max(c,old[2]),max(e,old[3])) if old else (a,b,c,e)
    boxes=list(groups.values())
    # A selected-tab underline is the bottommost horizontal component
    # adjacent to the grid, not a divider spanning the entire native pane.
    lines=[b for b in boxes if b[2]-b[0]>b[3]-b[1] and b[2]-b[0]<x1-x0]
    if not lines:return None
    # The bottommost dark fragment can be the first thumbnail boundary.
    # Select the first measured underline with a positive grid structure,
    # preferring the actual two nearest aligned glyph rows over page text.
    for underline in sorted(lines,key=lambda b:(b[3],b[2]-b[0]),reverse=True):
        candidates=[b for b in boxes if underline[0]<=b[0]<b[2]<=underline[2] and b[3]<=underline[1]]
        matches={}
        for a in candidates:
            for b in candidates:
                if a[3]>b[1] or max(a[0],b[0])>=min(a[2],b[2]):continue
                matches.setdefault((a[1],a[3],b[1],b[3]),set()).add((max(a[0],b[0]),min(a[2],b[2])))
        layouts=[(k,cols) for k,cols in matches.items() if len(cols)>1]
        if not layouts:continue
        rows,cols=max(layouts,key=lambda r:(r[0][3],r[0][1],len(r[1])))
        left,right=min(a for a,b in cols)+x0,max(b for a,b in cols)+x0
        top,bottom=rows[0],rows[3]
        break
    else:return None
    return dict(state='selected',box=dict(x1=left/w,y1=top/h,x2=right/w,y2=bottom/h),
                top=round(1000*y0/h),region=region.get('id'),surface=ui.get('surface'))


def _profile_two_tab_strip(ui,frame):
    """Measure the real complete Posts/Reposts strip, including opposed arrows.

    A positively selected Posts grid binds the actual glyph row. Components
    are grouped by measured glyph height rather than saved tab positions.
    Two opposed, equally sized arrow components identify Reposts; a third
    tab or ambiguous icon is not evidence that Likes is absent.
    """
    measured=_observed_selected_grid(ui,frame)
    if not measured:return None
    import numpy as np
    from collections import deque
    with Image.open(io.BytesIO(frame)) as image:
        w,h=image.size;box=measured['box']
        top,bottom=round(box['y1']*h),round(box['y2']*h)
        ar=np.array(image.convert('L'))[top:bottom,:]
    if not ar.size:return None
    hist=np.bincount(ar.ravel(),minlength=256);prob=hist/hist.sum()
    weight=np.cumsum(prob);mu=np.cumsum(prob*np.arange(256));contrast=np.divide((mu[-1]*weight-mu)**2,weight*(1-weight),out=np.zeros_like(weight),where=(weight>0)&(weight<1))
    threshold=int(contrast.argmax())
    if hist.argmax()<=threshold:return None
    mask=ar<=threshold
    seen=set();components=[]
    for y,x in zip(*np.nonzero(mask)):
        if (y,x) in seen:continue
        queue=deque([(int(y),int(x))]);seen.add((y,x));points=[]
        while queue:
            yy,xx=queue.popleft();points.append((yy,xx))
            for dy,dx in ((0,1),(0,-1),(1,0),(-1,0)):
                cy,cx=yy+dy,xx+dx
                if 0<=cy<mask.shape[0] and 0<=cx<mask.shape[1] and mask[cy,cx] and (cy,cx) not in seen:
                    seen.add((cy,cx));queue.append((cy,cx))
        bounds=(min(p[1] for p in points),min(p[0] for p in points),max(p[1] for p in points)+1,max(p[0] for p in points)+1)
        components.append((bounds,points))
    groups=[]
    for component in sorted(components,key=lambda r:r[0][0]):
        bounds=component[0]
        if groups and bounds[0]-max(c[0][2] for c in groups[-1])<=bottom-top:
            groups[-1].append(component)
        else:groups.append([component])
    if len(groups)!=2:return None
    posts=[g for g in groups if min(c[0][0] for c in g)<=box['x1']*w and max(c[0][2] for c in g)>=box['x2']*w]
    if len(posts)!=1:return None
    other=next(g for g in groups if g is not posts[0])
    if len(other)!=2:return None
    (a,ap),(b,bp)=other
    aw,ah=a[2]-a[0],a[3]-a[1];bw,bh=b[2]-b[0],b[3]-b[1]
    if not (ah>aw and bh>bw and abs(aw-bw)<=1 and abs(ah-bh)<=1 and max(a[1],b[1])<min(a[3],b[3])):return None
    def bitmap(bounds,points):
        z=np.zeros((bounds[3]-bounds[1],bounds[2]-bounds[0]),dtype=np.uint8)
        for y,x in points:z[y-bounds[1],x-bounds[0]]=255
        return np.array(Image.fromarray(z).resize((max(aw,bw),max(ah,bh)),Image.Resampling.NEAREST))>0
    aa,bb=bitmap(a,ap),bitmap(b,bp)
    if np.count_nonzero(aa!=np.rot90(bb,2))>=np.count_nonzero(aa!=bb):return None
    repost=dict(x1=min(a[0],b[0])/w,y1=(top+min(a[1],b[1]))/h,x2=max(a[2],b[2])/w,y2=(top+max(a[3],b[3]))/h)
    return dict(posts=box,reposts=repost,gridTop=measured['top'],region=measured['region'],
                surface=measured['surface'],threshold=threshold)


def _visual_reposts_top(ui,frame,handle,evidence):
    """Retain only a positively observed selected arrow tab on the same native surface."""
    if not evidence or evidence.get('handle')!=handle or _header(ui) not in (None,handle) or not _eligible(ui) or not frame:return None
    region=_study_list_region(ui)
    if not region or 'grid' not in str(region.get('label','')).lower():return None
    if evidence.get('selected') and region.get('id')==evidence.get('region') and ui.get('surface')==evidence.get('surface'):
        if _header(ui) is None:return region['bounds'][1]
    if _header(ui)!=handle:return None
    # A selected Posts glyph visibly contradicts selected Reposts.
    if _observed_selected_grid(ui,frame):return None
    import numpy as np
    box=evidence['reposts'];shift=(region['bounds'][1]-evidence['gridTop'])/1000
    with Image.open(io.BytesIO(frame)) as image:
        w,h=image.size;ar=np.array(image.convert('L'))
        top=round((box['y2']+shift)*h);bottom=round(region['bounds'][1]*h/1000)
        left,right=round(box['x1']*w),round(box['x2']*w);center=(left+right)/2
    if not 0<=top<bottom<=h:return None
    # Actual underline sits below the measured arrow glyph, spans its width,
    # and is not the full-width page divider.
    for row in ar[top:bottom]:
        edges=np.flatnonzero(np.diff(np.r_[False,row<=evidence['threshold'],False].astype(np.int8)))
        if any(a<center<b and right-left<=b-a<w for a,b in zip(edges[::2],edges[1::2])):
            return region['bounds'][1]
    return None


def _visual_posts_top(ui,frame,handle,evidence):
    if not isinstance(evidence,dict) or evidence.get('handle')!=handle or _header(ui) not in (None,handle):
        return None
    if ui.get('package') not in PACKAGES or not _eligible(ui) or not frame:return None
    if evidence.get('mode')=='observed-grid-structure':
        measured=_observed_selected_grid(ui,frame)
        if measured:return measured['top']
        region=_study_list_region(ui)
        # Same native grid and foreground window retain observed tab
        # selection during scrolling; no guessed selected tab after a
        # different native surface or region.
        if region and region.get('id')==evidence.get('region') and ui.get('surface')==evidence.get('surface'):
            return region['bounds'][1]
        return None
    from android import interaction_proof
    coord=evidence.get('point');proof=evidence.get('proof')
    if not isinstance(coord,dict) or interaction_proof.verify(proof,ui,frame,'tap',coord).get('status')!='verified':return None
    return coord['y']


def _readonly_profile_point(ui,frame,binding):
    if not isinstance(binding,dict) or not frame:return None
    section=binding.get('section');handle=binding.get('handle')
    if section not in TABS or not re.fullmatch(HANDLE,handle or ''):return None
    if binding.get('kind')=='visual-grid-tile':
        if section not in ('likes','reposts') or not _eligible(ui) or _header(ui) not in (None,handle):return None
        top=_visual_reposts_top(ui,frame,handle,binding.get('visualReposts')) if section=='reposts' else None
        if top is None and not _active(ui,section):return None
        region=_study_list_region(ui);row=binding.get('row') or {};boxes=row.get('boxes');refs=row.get('covers')
        col=binding.get('column')
        if not region or 'grid' not in str(region.get('label','')).casefold() or not isinstance(boxes,list) or not isinstance(refs,list) or len(boxes)!=len(refs) or type(col) is not int or not 0<=col<len(boxes):return None
        l,t,r,b=region['bounds']
        if any(not (len(box)==4 and l<=box[0]<box[2]<=r and t<=box[1]<box[3]<=b) for box in boxes):return None
        with Image.open(io.BytesIO(frame)) as image:
            for box,ref in zip(boxes,refs):
                if _cover_distance(_cover_descriptor(image,box),bytes.fromhex(ref))>row.get('variation',0.):return None
        box=boxes[col];node=dict(x=(box[0]+box[2])//2,y=(box[1]+box[3])//2)
        data=dict(x=node['x'],y=node['y'])
        import phone_control as android
        hit=android.control(ui,'tap',data)
        if hit and _label(hit) in ('follow','follow back','unfollow','like','share','send','post','repost','message','remove','requested','friends','following'):return None
        return data if android.resident_effect_safe(ui,'tap',data) else None
    if binding.get('kind')=='visual-tab':
        if section not in ('posts','reposts') or _header(ui)!=handle or not _eligible(ui):return None
        evidence=binding.get('visualPosts') if section=='posts' else binding.get('visualReposts')
        if not isinstance(evidence,dict) or evidence.get('handle')!=handle:return None
        from android import interaction_proof
        data=evidence.get('point');proof=evidence.get('proof')
        if not isinstance(data,dict) or interaction_proof.verify(proof,ui,frame,'tap',data).get('status')!='verified':return None
        stats=_following(ui);region=_study_list_region(ui)
        if not stats or not region or not stats['y']<data['y']<=region['bounds'][1]:return None
        import phone_control as android
        hit=android.control(ui,'tap',data)
        if hit and _label(hit) in ('follow','follow back','unfollow','like','share','send','post','repost','message','remove','requested','friends','following'):return None
        return data if android.resident_effect_safe(ui,'tap',data) else None
    if binding.get('kind')=='tab':
        if _header(ui)!=handle:return None
        node=_tab(ui,section)
    elif binding.get('kind')=='tile':
        if _header(ui) not in (None,handle):return None
        top=(_visual_posts_top(ui,frame,handle,binding.get('visualPosts')) if section=='posts' else
             _visual_reposts_top(ui,frame,handle,binding.get('visualReposts')) if section=='reposts' else None)
        if top is None and not _active(ui,section):return None
        covers={}
        rows=_tiles(ui,frame,section,verified_top=top,covers=covers)
        node=_one(n for key,n,_ in rows if key==binding.get('key'))
        if node is None and binding.get('cover'):
            # A measured unchanged native point + actual cover identity can
            # rebind across observed JPEG variation; never guess another tile.
            try:reference=bytes.fromhex(binding['cover'])
            except (TypeError,ValueError):return None
            node=_one(n for _,n,_ in rows if n.get('bounds')==binding.get('bounds')
                      and {'x':n['x'],'y':n['y']}==binding.get('point')
                      and id(n) in covers and _cover_distance(covers[id(n)],reference)<=binding.get('variation',0.))
    else:return None
    if not node or node.get('editable'):return None
    data=dict(x=node['x'],y=node['y'])
    import phone_control as android
    hit=android.control(ui,'tap',data)
    # Do not allow a measured read-only destination to overlap an actual
    # distinct external-effect control. No accessibility hit is mandatory.
    if hit and hit!=node and _label(hit) in ('follow','follow back','unfollow','like','share','send',
                    'post','repost','message','remove','requested','friends','following'):return None
    return data if android.resident_effect_safe(ui,'tap',data) else None


def _visual_seek_clock(ui,frame):
    """Measured visible playback fraction from an actual native SeekBar.

    A progress label is not guaranteed on every player. Never tap or scrub
    to reveal it; require a real native horizontal region and a visible,
    coherent two-plateau track in the paired frame.
    """
    if not frame:return None
    region=_one(r for r in ui.get('scrollRegions',())
                if str(r.get('label','')).casefold()=='seekbar'
                and set(r.get('nativeActions',())).intersection(('forward','backward')))
    if not region:return None
    bounds=region.get('bounds')
    if not isinstance(bounds,(list,tuple)) or len(bounds)!=4:return None
    with Image.open(io.BytesIO(frame)) as original:
        im=original.convert('L');w,h=im.size
        x0,y0,x1,y1=[round(v*d/1000) for v,d in zip(bounds,(w,h,w,h))]
        if not (0<=x0<x1<=w and 0<=y0<y1<=h and x1-x0>y1-y0):return None
        n=x1-x0;middle=(y0+y1)//2;half=max(2,(y1-y0)//6);pix=im.load()
        rows=[]
        margin=max(2,n//100)
        if n<=2*margin:return None
        for y in range(max(y0,middle-half),min(y1,middle+half+1)):
            sums=[0];squares=[0]
            for x in range(x0,x1):
                v=pix[x,y];sums.append(sums[-1]+v);squares.append(squares[-1]+v*v)
            def variance(a,b):
                return max(0.,squares[b]-squares[a]-(sums[b]-sums[a])**2/(b-a))
            split=min(range(margin,n-margin+1),key=lambda j:variance(0,j)+variance(j,n))
            left=sums[split]/split;right=(sums[n]-sums[split])/(n-split)
            contrast=abs(left-right);error=(variance(0,split)+variance(split,n))/n
            # Track separation must dominate actual residual pixel noise.
            # Adjacent native-track rows independently corroborate the
            # same boundary, rather than accepting a video-edge artifact.
            if contrast>=16 and error*16<=contrast*contrast:
                rows.append((y,split,error))
        tolerance=max(1,round(n*.003))
        pairs=[(a[2]+b[2],(a[1]+b[1])/2) for a in rows for b in rows
               if b[0]==a[0]+1 and abs(a[1]-b[1])<=tolerance]
        if not pairs:return None
        _,split=min(pairs)
        return round(1000*split/n),1000


def _clock(ui):
    for n in ui['nodes']:
        match = re.fullmatch(r'(?:playback |video )?(?:progress[,:]? )?(\d+):([0-5]\d)\s*(?:/|of)\s*(\d+):([0-5]\d)', _label(n))
        if match:
            m, s, end_m, end_s = map(int, match.groups())
            if 0 <= m*60+s <= end_m*60+end_s and end_m*60+end_s:
                return m*60+s, end_m*60+end_s
        percent = re.fullmatch(r'(?:(?:playback|video) )?(?:progress|seek bar)[,:]? (\d{1,3})%', _label(n))
        if percent and int(percent[1]) <= 100:
            return int(percent[1]), 100


def _player_media_labels(ui):
    # Actual content-related media labels only, not generic navigation.
    labels=[]
    for n in ui['nodes']:
        label=_label(n)
        media=(label.startswith(('sound','original sound','music','audio')) or
               n.get('clickable') and re.match(r'^(?:sound|effect)(?:\s*[:·-]\s*|\s+)',label) or
               re.match(r'^(?:sound|effect)\s*[:·-]\s*\S',label))
        if media and label not in ('sound','effect','sound button','effect button','sound tab','effect tab'):
            labels.append(n['label'])
    return labels


def _player_content_text(ui,creator):
    """Native accessibility roles are context, not authored video text.
    All labels and full original pixels remain available to the model."""
    text=[];controls=[]
    for node in ui['nodes']:
        label=node.get('label')
        if not label:continue
        target=controls if node.get('editable') or node.get('clickable') else text
        if label not in target:target.append(label)
    return dict(visibleText=text,interfaceControls=controls)


def _movie(ui):
    # An opened media player needs its own identity, not the grid title.
    nodes = ui['nodes']
    rail = nodes
    if not any(re.match(r'^(?:un)?like video\b|^like$|^video liked$|^read or add comments\b|^comments?$', _label(n)) for n in rail):
        return
    creator = _one(_label(n) for n in rail if _label(n).endswith(' profile'))
    if not creator:
        creator = _one(_label(n) for n in nodes if re.fullmatch(HANDLE, _label(n)))
    if not creator:return
    sound = [_label(n) for n in rail if _label(n).startswith('sound')]
    return (creator, tuple(sound)), _player_content_text(ui,creator)


def _sample(frame):
    with Image.open(io.BytesIO(frame)) as image:
        w, h = image.size
        return image.crop((w//8, h//5, 3*w//4, 3*h//4)).convert('L').resize((12,12)).tobytes()


def _distance(a, b):
    return sum(abs(x-y) for x,y in zip(a,b)) / len(a)


def _recurrent_visual_cycle(history):
    from bisect import bisect_left
    from statistics import median
    if len(history)<3:return None
    times=[t for t,_ in history];samples=[v for _,v in history]
    adjacent=[_distance(a,b) for a,b in zip(samples,samples[1:])]
    noise=median(adjacent) if adjacent else 0
    now=times[-1];current=samples[-1]
    for j in range(len(history)-2,0,-1):
        if _distance(samples[j],current)>noise:continue
        period=now-times[j];start=times[j]-period
        if start<times[0]:continue
        first=bisect_left(times,start,0,j)
        matched=[];last=j-1
        for k in range(first,j):
            if any(_distance(samples[k],v)<=noise for v in matched):continue
            m=bisect_left(times,times[k]+period,j,len(times))
            options=[i for i in (m-1,m) if j<=i<len(times) and i>last and _distance(samples[k],samples[i])<=noise]
            if options:
                last=min(options,key=lambda i:abs(times[i]-(times[k]+period)))
                matched.append(samples[k])
        # A recurring sequence needs more than one distinct observed state.
        if len(matched)>1:return period
    return None


# Reuse the same full-image Vision request for both batch and streaming OCR.
_VISION_RECOGNIZE_SWIFT=r'''
import Foundation
import Vision
func recognize(_ path:String) -> [[String:Any]]? {
 return autoreleasepool {
  let req=VNRecognizeTextRequest()
  do {
   try VNImageRequestHandler(url:URL(fileURLWithPath:path)).perform([req])
   return (req.results ?? []).compactMap { row in
    guard let t=row.topCandidates(1).first?.string else{return nil}
    let b=row.boundingBox
    return ["text":t,"x":Double(b.midX)*1000,"y":Double(1-b.midY)*1000]
   }
  } catch { return nil }
 }
}
'''


class _PlaybackOCR:
    """One process, transient image inputs, exact-frame observations during playback."""
    _script=_VISION_RECOGNIZE_SWIFT+r'''
// Vision manages its own parallelism. Keep one external request in
// flight: concurrent request submission can deadlock its capacity queue.
while let input=readLine() {
 let fields=input.split(separator:"\t",maxSplits:1,omittingEmptySubsequences:false)
 guard fields.count==2,let index=Int(fields[0]) else {continue}
 let path=String(fields[1])
 let rows=recognize(path)
 try? FileManager.default.removeItem(atPath:path)
 let packet:[String:Any]=["index":index,"rows":rows as Any? ?? NSNull()]
 if var data=try? JSONSerialization.data(withJSONObject:packet) {
  data.append(10)
  FileHandle.standardOutput.write(data)
 }
}
'''
    def __init__(self):
        import sys,tempfile,subprocess,queue,threading
        self._frames={};self._results={};self._pending=queue.Queue()
        self._stop=threading.Event();self._sealed=False;self._proc=None
        self._directory=None;self._writer=None;self._reader=None
        if sys.platform!='darwin':return
        try:
            self._directory=tempfile.TemporaryDirectory(prefix='room-playback-ocr-')
            self._proc=subprocess.Popen(['/usr/bin/swift','-e',self._script],stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,bufsize=1)
        except OSError:
            if self._directory:self._directory.cleanup()
            self._directory=None;return
        self._writer=threading.Thread(target=self._write,name="TikTok playback OCR input",daemon=True)
        self._reader=threading.Thread(target=self._read,name="TikTok playback OCR results",daemon=True)
        self._writer.start();self._reader.start()

    def submit(self,frame):
        # No disk write or model wait on the handset's observation loop.
        if self._proc is None or self._sealed or self._proc.poll() is not None:return
        if frame in self._frames:return
        index=len(self._frames);self._frames[frame]=index
        self._pending.put_nowait((index,frame))

    def _write(self):
        from pathlib import Path
        try:
            while not self._stop.is_set():
                item=self._pending.get()
                if item is None:break
                index,frame=item
                path=Path(self._directory.name)/f'{index}.jpg'
                path.write_bytes(frame)
                self._proc.stdin.write(f'{index}\t{path}\n');self._proc.stdin.flush()
        except (OSError,ValueError):pass
        finally:
            try:self._proc.stdin.close()
            except (OSError,ValueError):pass

    def _read(self):
        import json
        try:
            for line in self._proc.stdout:
                try:
                    packet=json.loads(line);index=packet['index'];rows=packet['rows']
                    if type(index) is int and isinstance(rows,list):self._results[index]=rows
                except (KeyError,ValueError,TypeError):continue
        except (OSError,ValueError):pass

    def finish(self,frames,check):
        if self._proc is None:return {}
        # Close input only after all observed frames were queued. Any
        # unfinished, failed or missing image is retried by the exact batch
        # path, not treated as evidence that it contained no text.
        if not self._sealed:self._sealed=True;self._pending.put_nowait(None)
        while self._proc.poll() is None:
            check()
            self._reader.join(timeout=.2)
        self._writer.join();self._reader.join()
        return {frame:self._results[self._frames[frame]] for _,frame in frames
                if frame in self._frames and self._frames[frame] in self._results}

    def close(self):
        self._stop.set()
        if not self._sealed:self._sealed=True;self._pending.put_nowait(None)
        if self._proc:
            if self._proc.poll() is None:
                self._proc.terminate()
                try:self._proc.wait(timeout=2)
                except __import__('subprocess').TimeoutExpired:self._proc.kill();self._proc.wait()
            if self._writer:self._writer.join()
            if self._reader:self._reader.join()
            try:self._proc.stdout.close()
            except (OSError,ValueError):pass
        if self._directory:self._directory.cleanup()
        self._frames.clear();self._results.clear()


def _keyframe_text_observations(frames,controls_by_time,check,raw_by_frame=None,*,preserve_spelling=False):
    import tempfile,subprocess,json,sys
    from pathlib import Path
    if sys.platform!='darwin':return [[] if preserve_spelling else set() for _ in frames]
    swift=_VISION_RECOGNIZE_SWIFT+r'''
import Dispatch
let paths=Array(CommandLine.arguments.dropFirst(2))
let workers=min(paths.count,max(1,Int(CommandLine.arguments[1]) ?? ProcessInfo.processInfo.activeProcessorCount))
var result=[[[String:Any]]](repeating: [],count:paths.count)
var failed=[Int]()
let lock=NSLock()
// Every worker has its own Vision request and image handler, and writes
// into the original index under a lock. Utility QoS leaves interactive
// work to the host's scheduler rather than enforcing a frame limit.
if workers>0 {
 DispatchQueue.global(qos:.utility).sync {
  DispatchQueue.concurrentPerform(iterations:workers) { worker in
   for i in stride(from:worker,to:paths.count,by:workers) {
    let rows=recognize(paths[i])
    lock.lock()
    if let rows=rows {result[i]=rows} else {failed.append(i)}
    lock.unlock()
   }
  }
 }
}
// If any simultaneous Vision request failed, try that exact image in
// isolation before returning the same empty observation as the old path.
for i in failed {result[i]=recognize(paths[i]) ?? []}
print(String(data:try JSONSerialization.data(withJSONObject:result),encoding:.utf8)!)
'''
    raw_by_frame=raw_by_frame or {}
    try:
        with tempfile.TemporaryDirectory() as directory:
            paths=[]
            by_frame={}
            original_indices=[]
            # Reuse OCR only for identical JPEG bytes (dict equality checks
            # the full source). Never infer text continuity from motion or
            # a changed thumbnail. Native controls are matched separately
            # for each original timestamp after expanding these results.
            for _,frame in frames:
                check()
                if frame in raw_by_frame:
                    original_indices.append(None);continue
                index=by_frame.get(frame)
                if index is None:
                    index=len(paths);by_frame[frame]=index
                    p=Path(directory)/f'{index}.jpg';p.write_bytes(frame);paths.append(str(p))
                original_indices.append(index)
            import os
            workers=min(len(paths),os.cpu_count() or 1)
            def recognize(worker_count):
                work=subprocess.Popen(['/usr/bin/swift','-e',swift,str(worker_count),*paths],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
                try:
                    while True:
                        check()
                        try:out,err=work.communicate(timeout=.5);break
                        except subprocess.TimeoutExpired:continue
                finally:
                    if work.poll() is None:work.terminate();work.communicate()
                return None if work.returncode else json.loads(out)
            decoded=recognize(workers) if paths else []
            if (decoded is None or len(decoded)!=len(paths)) and workers>1:
                check();decoded=recognize(1)
            if decoded is None or len(decoded)!=len(paths):decoded=[[] for _ in paths]
            decoded=[raw_by_frame[frame] if index is None else decoded[index] for (_,frame),index in zip(frames,original_indices)]
    except (OSError,ValueError):decoded=[raw_by_frame.get(frame,[]) for _,frame in frames]
    if len(decoded)!=len(frames):return [[] if preserve_spelling else set() for _ in frames]
    result=[]
    for (stamp,_),rows in zip(frames,decoded):
        controls=controls_by_time.get(stamp,())
        text=set();actual=[]
        if preserve_spelling:rows=sorted(rows,key=lambda row:(row.get('y',0),row.get('x',0)))
        for row in rows:
            original=' '.join(str(row['text']).split())
            label=original.casefold()
            if not label:continue
            tokens=set(re.findall(r'\w+',label))
            native=False
            for control in controls:
                bounds=control.get('bounds')
                if not bounds or not (bounds[0]<=row['x']<=bounds[2] and bounds[1]<=row['y']<=bounds[3]):continue
                own=' '.join(str(control.get('label','')).casefold().split())
                if label==own or tokens and tokens<=set(re.findall(r'\w+',own)):
                    native=True;break
            if not native and label not in text:
                text.add(label);actual.append(original)
        result.append(actual if preserve_spelling else text)
    return result



def _ocr_line_tokens(value):
    import unicodedata
    return tuple(re.findall(r'\w+',unicodedata.normalize('NFKC',value).casefold()))


def _same_ocr_line(a,b):
    # For selection, repeated/cropped lines and single-character recognition
    # variants aren't a new visual event. The full text evidence keeps
    # distinct actual readings even when a visual frame is not selected.
    if not a or not b:return False
    if a==b:return True
    short,long=sorted((a,b),key=len)
    if any(long[j:j+len(short)]==short for j in range(len(long)-len(short)+1)):return True
    x,y=' '.join(a),' '.join(b)
    if abs(len(x)-len(y))>1:return False
    if len(x)==len(y):return sum(p!=q for p,q in zip(x,y))<=1
    x,y=sorted((x,y),key=len)
    return any(y[:j]+y[j+1:]==x for j in range(len(y)))


def _whole_clip_text(frames,text_by_time,found):
    """Distinct actual text evidence across the clip, independent of image count."""
    import unicodedata
    def original(value):return ' '.join(value.split()) if isinstance(value,str) else ''
    def normalized(value):return unicodedata.normalize('NFKC',original(value)).casefold()
    records={};per_frame=[]
    for i,((stamp,_),image_text) in enumerate(zip(frames,found)):
        source=text_by_time.get(stamp) or {}
        if isinstance(source,dict):
            controls={normalized(x) for x in source.get('interfaceControls',[])}
            native=[x for x in source.get('visibleText',[]) if normalized(x) not in controls]
        else:native=[source] if isinstance(source,str) else []
        native_keys={normalized(x) for x in native if normalized(x)}
        seen=set()
        # Vision readings are in measured reading order; supplement with
        # actual native visible text unavailable to OCR. Known native action
        # labels are already excluded, not invented/filtered by topic.
        for value in [*image_text,*native]:
            key=normalized(value)
            if not key or key in seen:continue
            seen.add(key)
            row=records.setdefault(key,dict(text=original(value),frames=set(),native=False,alternate=[]))
            row['frames'].add(i)
            row['native'] |= key in native_keys
        per_frame.append(seen)
    folded=set()
    # Only associate an isolated, similar OCR reading with a single exact
    # line observed on BOTH adjacent frames. Never delete the alternative
    # text, and never fold an actual native reading or repeated new line.
    # Ambiguous or fleeting unrelated text remains its own evidence.
    for key,row in records.items():
        if row['native'] or len(row['frames'])!=1:continue
        i=next(iter(row['frames']))
        if i==0 or i+1==len(per_frame):continue
        tokens=_ocr_line_tokens(key)
        matches=[k for k in per_frame[i-1]&per_frame[i+1] if k!=key and
                 _same_ocr_line(tokens,_ocr_line_tokens(k))]
        if len(matches)==1:
            records[matches[0]]['alternate'].append(row['text'])
            folded.add(key)
    return [dict(text=row['text'],alternateReadings=row['alternate']) if row['alternate'] else row['text']
            for key,row in records.items() if key not in folded]


class _Playback:
    """Use a clock or a moving sequence returning to its opening frames."""
    def __init__(self, start):
        self.start = self.last = start
        self.frames = []
        self.samples_by_time={}
        self.clock = None
        self.clock_progress=False
        self.using_visual_clock=False
        self.visual_history=[]

    def _complete_cycle(self, evidence):
        # A playback observed from a nonzero phase is still complete after
        # a genuine wrap and return to that phase. Put the actual beginning
        # before the captured tail, without inventing or resampling frames.
        if self.wrap_index is not None:
            self.wrap_at=self.frames[self.wrap_index][0]
            self.frames=self.frames[self.wrap_index:]+self.frames[:self.wrap_index]
        return evidence

    def feed(self, stamp, frame, clock):
        if stamp <= self.last and self.frames:
            return
        self.last = stamp
        self.frames.append((stamp,frame))
        if clock:
            previous=self.clock
            if not previous or previous[1]!=clock[1]:
                self.first_clock=clock[0]
                self.start=stamp
                self.frames=[(stamp,frame)]
                self.wrap_index=None
                self.pending_wrap=None
                self.wrap_at=None
                self.clock_progress=False
                self.phase_epoch=0
                self.phase_anchors={clock[0]:(0,0)}
                self.phase_end_candidate=None
                self.clock=clock
                print("Room study playback phase start: phase=%s scale=%s"%(clock[0],clock[1]),flush=True)
            elif previous[0]!=clock[0]:
                phase,total=clock
                prior=previous[0]
                forward=(phase-prior)%total if total else 0
                backward=(prior-phase)%total if total else 0
                confirmed_wrap=False
                low_index=None
                low=None
                if self.pending_wrap is not None:
                    candidate,index=self.pending_wrap
                    advance=(phase-candidate)%total if total else 0
                    reverse=(candidate-phase)%total if total else 0
                    # Do not move the accepted high cursor on a single
                    # low estimate or a backwards/outlier sample. A later
                    # distinct forward observation on the measured low
                    # side of the same cyclic scale corroborates the wrap.
                    if phase>candidate and advance<reverse and phase<prior and forward<backward:
                        low,index=self.pending_wrap
                        low_index=index
                        self.wrap_index=index
                        self.phase_epoch+=1
                        self.phase_end_candidate=None
                        self.pending_wrap=None
                        confirmed_wrap=True
                        print("Room study playback observed wrap: epoch=%s high=%s low=%s next=%s"%(self.phase_epoch,prior,low,phase),flush=True)
                    elif phase<candidate and phase<prior and forward<backward:
                        self.pending_wrap=(phase,len(self.frames)-1)
                    elif phase!=candidate:
                        self.pending_wrap=None
                accepted=confirmed_wrap or phase>prior and forward<backward
                if accepted:
                    self.clock_progress=True
                    index=len(self.frames)-1
                    # Any previously measured phase is a valid cycle
                    # anchor. It need not be the first phase or one
                    # particular low sample near an occluded endpoint.
                    # Match a previous epoch's actual phase across the
                    # corroborated current forward arc.
                    lower=low if confirmed_wrap else prior
                    if self.phase_end_candidate is not None:
                        old_index,end_index,wrap_index,edge,epoch=self.phase_end_candidate
                        if epoch==self.phase_epoch and phase>edge:
                            return self._complete_phase_interval(old_index,end_index,wrap_index)
                    if self.phase_epoch:
                        candidates=[(q,i) for q,(epoch,i) in self.phase_anchors.items()
                                    if epoch==self.phase_epoch-1 and lower<=q<=phase and i<self.wrap_index]
                        if candidates:
                            q,old_index=max(candidates)
                            if confirmed_wrap:
                                end_index=low_index if q==low else index
                                return self._complete_phase_interval(old_index,end_index,self.wrap_index)
                            self.phase_end_candidate=(old_index,index,self.wrap_index,phase,self.phase_epoch)
                    if confirmed_wrap:
                        # Keep the actual first low observation and only
                        # the current/previous cycle's discrete phases.
                        self.phase_anchors={q:r for q,r in self.phase_anchors.items() if r[0]>=self.phase_epoch-1}
                        self.phase_anchors[low]=(self.phase_epoch,low_index)
                    self.phase_anchors[phase]=(self.phase_epoch,index)
                    self.clock=clock
                    if self.phase_epoch==0 and self.first_clock==0 and phase==total:
                        return 'playback clock end'
                elif (phase<prior and (forward<backward or prior==total and phase==0)
                      and self.clock_progress and self.pending_wrap is None):
                    self.pending_wrap=(phase,len(self.frames)-1)
                # Backwards/ambiguous raw samples are not an accepted
                # cursor. Preserve the last real forward measurement so
                # a transient track artefact cannot spoil wrap detection.
        if not self.clock_progress:
            sample=_sample(frame)
            self.sample=sample
            if not self.visual_history or self.visual_history[-1][1]!=sample:
                self.visual_history.append((stamp,sample))
                period=_recurrent_visual_cycle(self.visual_history)
                if period is not None:
                    self.visual_period=period
                    return 'visual loop (estimated; repeated ordered visual states)'

    def _complete_phase_interval(self,start_index,end_index,wrap_index):
        """Trim one measured recurrence, with actual observed cyclic order."""
        self.start=self.frames[start_index][0]
        self.last=self.frames[end_index][0]
        self.frames=self.frames[start_index:end_index+1]
        self.wrap_index=wrap_index-start_index
        print("Room study playback phase closure: seconds=%.3f frames=%d"%(self.last-self.start,len(self.frames)),flush=True)
        return self._complete_cycle('playback clock full cycle')

    def midpoint(self,text_by_time,media_by_time,controls_by_time=None,check=None,raw_by_frame=None):
        """One unmodified observed in-video frame nearest the temporal midpoint.

        All captured text is retained independently of this visual choice.
        A wrapped capture is ordered by actual playback phase, not wall-clock
        capture order. No scene histograms or synthetic image are needed.
        """
        if not self.frames:return []
        check=check or (lambda:None)
        found=_keyframe_text_observations(self.frames,controls_by_time or {},check,raw_by_frame,preserve_spelling=True)
        self.whole_clip_text=_whole_clip_text(self.frames,text_by_time,found)
        wrap=getattr(self,'wrap_at',None)
        elapsed=self.last-self.start
        ordered_times=[stamp+(elapsed if wrap is not None and stamp<wrap else 0)
                       for stamp,_ in self.frames]
        # An observed repeated visual cycle provides a real period even
        # without a seek clock. Select within that last complete cycle.
        period=getattr(self,'visual_period',None)
        start=ordered_times[-1]-period if period is not None else ordered_times[0]
        target=(start+ordered_times[-1])/2
        chosen=min(range(len(self.frames)),key=lambda i:abs(ordered_times[i]-target))
        stamp,frame=self.frames[chosen]
        self.selected_ocr={stamp:list(found[chosen])}
        return [(stamp,frame)]

    # Compatibility for callers/tests of the existing private adapter API.
    keyframes=midpoint


def _comment_region_nodes(ui, region):
    b=region.get('bounds')
    if not b:return []
    l,t,r,z=b
    return [n for n in ui['nodes'] if n.get('label') and not n.get('editable')
            and n.get('bounds') and l<=n['x']<=r and t<=n['y']<=z]


def _comment_viewport(ui, region):
    # Player animation and capture sequence are not comment-list movement.
    return tuple(sorted((_label(n),tuple(n['bounds'])) for n in _comment_region_nodes(ui,region)))


def _comment_message_actions(rows):
    """Distinct actual Reply action lines, not OCR counts or generic buttons."""
    spans=[]
    for text,b in sorted(rows,key=lambda row:row[1][1]):
        if not (re.fullmatch(r'reply(?: to .+)?',text) or
                re.fullmatch(r'(?:\d{1,2}[-/]\d{1,2}(?:[-/]\d{2,4})?|\d+(?:s|m|h|d|w|y)(?: ago)?) reply',text)):continue
        if spans and b[1]<spans[-1][1]:
            spans[-1]=(min(spans[-1][0],b[1]),max(spans[-1][1],b[3]))
        else:spans.append((b[1],b[3]))
    return len(spans)


def _comment_first_observed(ui,region):
    """Actual first-comment marker and its fully present heading/body."""
    rows=_comment_region_nodes(ui,region);t=region['bounds'][1]
    for marker in rows:
        if _label(marker)!='first comment':continue
        preceding=[n for n in rows if t<n['bounds'][1] and n['bounds'][3]<=marker['bounds'][1]
                   and not re.fullmatch(r'reply|like|share|close|dismiss|[\d,.-]+',_label(n))]
        if len({(_label(n),tuple(n['bounds'])) for n in preceding})>1:return True
    return False


def _comment_advertised_count(ui):
    counts=set()
    for n in ui['nodes']:
        import unicodedata
        label=''.join(c for c in _label(n) if unicodedata.category(c)!='Cf')
        m=re.fullmatch(r'([\d,]+) comments?',label)
        if m:counts.add(int(m.group(1).replace(',','')))
    return next(iter(counts)) if len(counts)==1 else None


def _comment_anchored_total(layouts):
    """Count distinct measured message rows across coherent adjacent views.

    A Reply action may move farther than its body when a clipped row expands.
    Use its actual preceding message-text anchor, not only translated action
    coordinates; identical text on separate rows is not globally deduplicated.
    """
    import tiktok_study_notes as notes
    if not layouts or not all(layouts):return None
    stitched=notes._comment_stitch(layouts)
    if not stitched:return None
    _,placed=stitched
    def controls(text):
        return bool(re.fullmatch(r'reply(?: to .+)?',text) or re.fullmatch(r'(?:\d{1,2}[-/]\d{1,2}(?:[-/]\d{2,4})?|\d+(?:s|m|h|d|w|y)(?: ago)?) reply',text))
    parent=[];prior=[]
    def root(i):
        while parent[i]!=i:
            parent[i]=parent[parent[i]];i=parent[i]
        return i
    for rows in placed:
        action_groups=[]
        for t,b in sorted(rows,key=lambda v:v[1][1]):
            if not controls(t):continue
            if action_groups and b[1]<action_groups[-1][3]:
                a=action_groups[-1];action_groups[-1]=(min(a[0],b[0]),min(a[1],b[1]),max(a[2],b[2]),max(a[3],b[3]))
            else:action_groups.append(b)
        current=[];last=None
        for a in action_groups:
            candidates=[(t,b) for t,b in rows if b[3]<=a[1] and (last is None or b[1]>=last[3])
                        and not notes._comment_structure_label(t) and not re.fullmatch(r"[\d.,]+ comments?\s*=?",t) and b[0]<=a[2]]
            last=a
            if not candidates:continue
            y=max(b[3] for _,b in candidates)
            nearest=[(t,b) for t,b in candidates if b[3]==y]
            if len(nearest)!=1:continue
            text,b=nearest[0]
            ident=len(parent);parent.append(ident)
            current.append((ident,text,b))
        # Only shared uniquely observed anchors in adjacent views may
        # identify a repeated message. No cross-thread global text dedup.
        for ident,text,b in current:
            if sum(t==text for _,t,_ in current)!=1:continue
            matching=[(j,bb) for j,t,bb in prior if t==text and max(b[0],bb[0])<min(b[2],bb[2]) and
                      max(b[1],bb[1])<min(b[3],bb[3])]
            if len(matching)==1:parent[root(ident)]=root(matching[0][0])
        prior=current
    return len({root(i) for i in range(len(parent))})


def _comment_message_view_runs(layouts):
    """Only contiguous actual views with a measured comment action.

    A drawer may initially show loading/chrome rather than any messages.
    Such a view cannot contribute message geometry, nor invalidate later
    independently complete coverage. Preserve all original pages for
    creator analysis; this helper only establishes the exact count.
    """
    runs=[];current=[]
    for layout in layouts:
        if _comment_message_actions(layout):
            current.append(layout)
        elif current:
            runs.append(current);current=[]
    if current:runs.append(current)
    return runs


def _comment_exact_layout_total(layouts,count):
    import tiktok_study_notes as notes
    for run in _comment_message_view_runs(layouts):
        # Require a coherent measured stitch or exact single viewport,
        # never count distinct text globally or infer omitted comments.
        if any(_comment_message_actions(view)==count for view in run):return True
        stitched=notes._comment_stitch(run)
        if stitched and (_comment_message_actions(stitched[0])==count
                         or _comment_anchored_total(run)==count):return True
    return False


def _comment_exact_coverage(ui,region,frames):
    """An exact displayed total can disambiguate a stale native scroll action."""
    count=_comment_advertised_count(ui)
    if count is None:return False
    current=[(_label(n),n['bounds']) for n in _comment_region_nodes(ui,region)]
    if _comment_message_actions(current)==count:return True
    # For longer drawers use the same independently measured overlapping
    # message geometry as creator-thread verification. No guessed page count.
    import tiktok_study_notes as notes
    layouts=[notes._comment_layout(page.get('nodes') or []) for page in frames]
    return _comment_exact_layout_total(layouts,count)


def _comment_scroll_points(ui,region,*,reverse=False,limit=None):
    """Try actual interior message rows; edge dividers/composers are not touch origins."""
    l,t,r,b=region['bounds'];span=b-t
    measured=[n for n in _comment_region_nodes(ui,region)
              if t<n['bounds'][1]<n['bounds'][3]<b
              and not re.fullmatch(r'reply(?: to .+)?|like|share|close|dismiss|[\d,.]+',_label(n))]
    ys=sorted(set(n['y'] for n in measured if t<n['y']<b))
    # Start/end inside actual list content, not its one-pixel boundary.
    # Use the complete visible message extent and the geometry's middle
    # interval as independent candidate routes.
    if len(ys)>1:edges=[(ys[0],ys[-1])]
    else:edges=[]
    edges.append((t+span//4,b-span//4))
    cols=[(l+r)//2]
    if measured:
        from statistics import median
        cols.append(round(median(n['x'] for n in measured)))
    seen=set()
    for lo,hi in edges:
        if limit is not None and hi-lo>limit:
            mid=(lo+hi)//2;lo=mid-limit//2;hi=lo+limit
        if not t<lo<hi<b:continue
        y,y2=(lo,hi) if reverse else (hi,lo)
        # Actual unoccupied horizontal gaps at the touch origin can
        # avoid a nested media card/control which consumes a drag.
        intervals=sorted((max(l,n["bounds"][0]),min(r,n["bounds"][2]))
                         for n in _comment_region_nodes(ui,region)
                         if n["bounds"][1]<=y<=n["bounds"][3] and (n["bounds"][0]>l or n["bounds"][2]<r))
        gaps=[];edge=l
        for left,right in intervals:
            if left>edge:gaps.append((edge,left))
            edge=max(edge,right)
        if edge<r:gaps.append((edge,r))
        routes=cols+[(a+b)//2 for a,b in sorted(gaps,key=lambda v:v[1]-v[0],reverse=True) if b>a]
        for x in routes:
            if not l<x<r:continue
            key=(x,y,y2)
            if key in seen:continue
            seen.add(key)
            yield dict(x=x,y=y,x2=x,y2=y2)


class Browser:
    def __init__(self, service, check):
        self.service, self.check = service, check
        self.bridge = self.session = self.account = None
        self.sequence = 0
        self.last_pair = None
        self.link_attempts=set()
        self.verified_links=set()
        self.visual_posts=None
        self.visual_reposts=None

    def _read(self, *, newer=False, receipt=None, timeout=None):
        """Read controls and JPEG together, never from the separate owner preview."""
        service = self.service
        world = service.world
        while True:
            self.check()
            with world.lock:
                dev, now = world.device, time.time()
                if (world.s.get('paused') and not getattr(self, 'owner_read', False)) or dev.manual or dev.await_next:
                    raise StudyUnavailable('Android in owner use')
                ui = dev.current(now)
                if self.bridge and (self.session != dev.session or
                                    ui and self.bridge != ui.get('bridgeInstance')):
                    raise StudyUnavailable('Android session changed')
                if ui and (ui.get('blocked') in ('private','authentication') or (ui.get('device'),ui.get('physical')) not in (('play',False),('physical',True))):
                    raise StudyUnavailable('Android display protected or outside the paired device')
                if (_eligible(ui) and (not newer or ui['frameSequence'] > self.sequence)
                        and (not receipt or dev.lineage.get('afterReceipt') == receipt)
                        and service.screen_view == ui['view'] and service.screen_at == ui.get('capturedAt')):
                    frame = service.display(now)
                    if frame and frame.startswith(b'\xff\xd8'):
                        self.sequence = ui['frameSequence']
                        self.bridge, self.session = ui['bridgeInstance'], dev.session
                        self.last_pair=(ui.get('view'),ui.get('capturedAt'),frame)
                        return ui, frame
                ready = service.phone_ready
            self.check()
            ready.wait(.25)

    def _wait(self, pair, predicate, *, timeout=None, search=False, private_profile=None, error='Expected TikTok screen was not verified'):
        while True:
            self.check()
            ui, _ = pair
            if ui['package'] in PACKAGES:
                _guard(ui, search=search, private_profile=private_profile)
                if not any(_label(n) in LOADING for n in ui['nodes']) and predicate(ui):
                    return pair
            pair=self._read(newer=True)

    def _send(self, ui, target, *, search=False, owner_follow=None, visual_navigation=False, readonly_navigation=None, semantic_navigation=None, measured_scroll=None, media_hold=False, visual_boxes=(), **data):
        import phone_control as android
        self.check()
        if target == 'open':
            if data.get('package') not in PACKAGES:
                raise StudyUnavailable('Not TikTok')
        elif target=='browse':
            # Exact public owner-nominated profile URL, through the existing
            # Android VIEW route. Never fetch or scrape the page from host.
            if (ui['package'] not in PACKAGES or data.get('package')!=ui['package']
                    or not _is_profile_url(data.get('url',''))):
                raise StudyUnavailable('Not an exact public TikTok profile link and installed handler')
            _guard(ui,search=True)
        elif ui['package'] not in PACKAGES or target not in ('back','tap','hold','swipe','query'):
            raise StudyUnavailable('Outside TikTok navigation')
        elif target != 'back':
            _guard(ui, search=search, private_profile=owner_follow['handle'] if owner_follow else None)
        uid = 'study-' + uuid.uuid4().hex
        try:
            if target == 'query':
                field = _search_field(ui, writing=True)
                editor = android.observed_editor(ui)
                if not search or not field or not editor or not re.fullmatch(HANDLE, data['text']):
                    raise StudyUnavailable('Could not bind the TikTok search editor')
                edit = android.bound_edit(editor, data['text'], uid)
                target, data = edit['target'], edit['input']
            plan = android.plan(ui, dict(view=ui['view'], target=target, input=data))
        except ValueError as exc:
            raise StudyUnavailable('Android control unavailable') from exc
        if owner_follow:
            relation,node=_relationship(ui,owner_follow['handle'])
            if (target!='tap' or self.account!=owner_follow['account'] or self.account==owner_follow['handle']
                    or relation!='not-following' or not node
                    or data!=_relationship_point(ui,node,visual=owner_follow.get('visual'))):
                raise StudyUnavailable('Exact nominated relationship control not verified')
            # Only this durable Add covers the exact follow target. Native
            # full-view recheck remains in force; no other effect is approved.
        if not android.resident_effect_safe(ui, target, data):
            raise StudyUnavailable('Android control unavailable')
        w = self.service.world
        # Admission contention is not a failed section or a dispatched input.
        # Wait for the actual prior operation to release custody, then reopen
        # navigation from a fresh measured observation rather than stale plan.
        waited_for_input=False
        while True:
            self.check()
            with w.lock:
                if w.s.get('paused'):
                    raise StudyUnavailable('Android in owner use')
                if not (getattr(w,'study_input',None) or _busy(w) or w.device.manual or w.device.await_next):
                    break
                waited_for_input=True
                ready=self.service.phone_ready
            self.check()
            ready.wait(.25)
        if waited_for_input:
            if owner_follow:
                raise StudyUnavailable('Android input was pending; reobserve nominated relationship')
            raise NavigationReobserve('Android input channel released; reobserve')
        with w.lock:
            self.check()
            if w.s.get('paused'):
                raise StudyUnavailable('Android in owner use')
            if getattr(w,'study_input',None) or _busy(w) or w.device.manual or w.device.await_next:
                if owner_follow:
                    raise StudyUnavailable('Android input already pending')
                raise NavigationReobserve('Android input already pending; reobserve')
            ticket = dict(id=uid, action='phone', target=target, **plan, generation=w.sleep_generation,
                          session=self.session, bridge=self.bridge,
                          pausedAt=w.s.get('pauseTime'))
            if owner_follow:
                from tiktok_study import follow_request
                auth=follow_request(w.db,owner_follow['handle'],owner_follow['added'])
                if not auth or auth[0] is not None or auth[2]:
                    raise StudyUnavailable('Explicit nomination no longer authorizes a new follow')
                ticket['ownerFollow']=dict(owner_follow)
            if readonly_navigation:
                if not self.last_pair or self.last_pair[:2]!=(ui.get('view'),ui.get('capturedAt')) or data!=_readonly_profile_point(ui,self.last_pair[2],readonly_navigation):
                    raise NavigationReobserve('Exact read-only profile navigation proof unavailable')
                ticket['readOnlyNavigation']=dict(readonly_navigation)
            if target in android.TOUCH or target=='back' and visual_boxes:
                # Obtain the original authenticated paired JPEG, if still
                # exactly the observation whose measured target we selected.
                # No arbitrary rebind if the source is already unavailable.
                if self.last_pair and self.last_pair[:2]==(ui.get('view'),ui.get('capturedAt')):
                    from android import interaction_proof
                    frame=self.last_pair[2]
                    visual=owner_follow.get('visual') if owner_follow else None
                    control=None if visual or readonly_navigation else android.control(ui,target,data)
                    proof=interaction_proof.create(ui,frame,target,data,
                         boxes=[visual['box']] if visual else visual_boxes,control=control,
                         semantic=semantic_navigation,scroll=measured_scroll,media=media_hold)
                    if proof:ticket['interactionProof']=proof
            if semantic_navigation is not None:ticket['studyNavigationPurpose']='public-comment-control'
            elif readonly_navigation:ticket['studyNavigationPurpose']='profile-navigation'
            elif measured_scroll:ticket['studyNavigationPurpose']='measured-study-scroll'
            else:ticket['studyNavigationPurpose']=target
            if (visual_navigation or readonly_navigation or measured_scroll or owner_follow and owner_follow.get('visual')) and not ticket.get('interactionProof'):
                if owner_follow:raise StudyUnavailable('Measured visible navigation proof unavailable')
                print('Room study local navigation proof unavailable: '+json.dumps(dict(target=target,paired=bool(self.last_pair and self.last_pair[:2]==(ui.get('view'),ui.get('capturedAt'))),readonly=bool(readonly_navigation),semantic=semantic_navigation is not None,scroll=bool(measured_scroll),media=bool(media_hold),boxes=len(visual_boxes))),flush=True)
                raise NavigationReobserve('Measured visible navigation proof unavailable')
            w.study_input = ticket
        try:
            while True:
                self.check()
                with w.lock:
                    if 'ok' in ticket:
                        if not ticket['ok']:
                            reason=ticket.get('error') or 'Android declined study navigation'
                            # World admission is not native dispatch. The
                            # actual physical receipt explicitly attests
                            # inputStarted=False, with uncertainty excluded.
                            before_dispatch=(not ticket.get('issued') or ticket.get('notStarted') is True)
                            stale_navigation=(reason in ('Android input already pending','Android focused surface or coordinate mapping changed','Screen changed, inspect it again','Android focused window changed','Android focused modal mapping changed','Observed native modal no longer available','Android modal controls changed','Android observed modal label changed',
                                'Android gesture coordinates changed','Android measured scroll region or direction changed',
                                'Current authenticated Android target image unavailable','Android measured media surface or local actionable controls changed',
                                'Android gesture target or overlapping actionable controls changed',
                                'Android measured scroll overlapping actionable controls changed',
                                'Android gesture target or overlapping controls changed','Android measured native semantic target changed',
                                'Android measured gesture target changed','Android native target semantic child changed',
                                'Android gesture target pixels changed; reobserve')
                                or any(reason==prefix or reason.startswith(prefix+':') for prefix in (
                                    'Observed Android navigation target changed; reobserve',
                                    'Measured Android navigation target changed; reobserve',
                                    'Measured read-only profile navigation changed; reobserve',
                                    'Verified TikTok search editor changed')))
                            if stale_navigation:
                                if before_dispatch and not owner_follow:
                                    raise NavigationReobserve('Measured Android navigation target changed; reobserve: '+reason)
                                exc=StudyUnavailable('Measured Android navigation target changed; reobserve: '+reason)
                                exc.before_dispatch=before_dispatch
                                exc.navigation_reobserve=not owner_follow
                                raise exc
                            exc=StudyUnavailable(reason)
                            exc.before_dispatch=before_dispatch
                            raise exc
                        break
                    ready = self.service.phone_ready
                self.check()
                ready.wait(.25)
            paired=self._read(newer=True, receipt=uid)
            self.last_navigation_receipt=uid
            return paired
        finally:
            with w.lock:
                if getattr(w,'study_input',None) is ticket:
                    del w.study_input

    def _tap(self, ui, n, *, search=False):
        import phone_control as android
        if (not n or n not in ui['nodes']
                or n.get('editable') and not (search and n == _search_field(ui))):
            raise StudyUnavailable('Navigation target missing')
        try:
            index=ui['nodes'].index(n)
            index=android.canonical_control_index(ui,index)
            n=ui['nodes'][index]
            data=android.named_control_input(ui,'tap',index,{})
        except ValueError:
            # Native clickable parent may differ from its label. A
            # present measured node's actual center gives the same paired
            # read-only navigation proof; follow remains separately bound.
            data=dict(x=n['x'],y=n['y'])
            actual=android.control(ui,'tap',data)
            if actual and actual!=n and _label(actual) in ('follow','follow back','unfollow','like','share','send','post','repost','message','remove'):
                raise StudyUnavailable('Measured target is a different external action')
            return self._send(ui,'tap',search=search,visual_navigation=True,**data)
        return self._send(ui,'tap',search=search,**data)

    def _visible_navigation(self, ui, labels, region, contains=None, return_box=False):
        # The exact paired JPEG used for this view. No screenshot substitution
        # and no coordinates retained from a previous observed application.
        if not self.last_pair or self.last_pair[:2]!=(ui.get('view'),ui.get('capturedAt')):return None
        import tempfile,subprocess,json
        from pathlib import Path
        # Platform OCR is local; only exact requested navigation labels and
        # measured bounds leave the OCR process. No inference or network.
        swift=r'''
import Foundation
import Vision
let url=URL(fileURLWithPath:CommandLine.arguments[1])
let wanted=Set(CommandLine.arguments.dropFirst(2).map{$0.lowercased()})
let req=VNRecognizeTextRequest()
try VNImageRequestHandler(url:url).perform([req])
var rows:[[Double]]=[]
for row in req.results ?? [] {
 guard let text=row.topCandidates(1).first?.string.trimmingCharacters(in:.whitespacesAndNewlines).lowercased(),wanted.contains(text) else {continue}
 let b=row.boundingBox
 rows.append([Double(b.minX)*1000,Double(1-b.maxY)*1000,Double(b.maxX)*1000,Double(1-b.minY)*1000])
}
let data=try JSONSerialization.data(withJSONObject:rows)
print(String(data:data,encoding:.utf8)!)
'''
        try:
            with tempfile.TemporaryDirectory() as directory:
                path=Path(directory)/'paired.jpg';path.write_bytes(self.last_pair[2])
                r=subprocess.run(['/usr/bin/swift','-e',swift,str(path),*labels],capture_output=True,text=True)
                if r.returncode:return None
                rows=json.loads(r.stdout)
        except (OSError,ValueError,subprocess.TimeoutExpired):return None
        x0,y0,x1,y1=region
        if contains is not None:
            x,y=contains
            boxes=[(a,b,c,e) for a,b,c,e in rows if a<=x<=c and b<=y<=e]
            return contains if len(boxes)==1 else None
        selected=[(a,b,c,e) for a,b,c,e in rows
                  if x0<=(a+c)*.5<=x1 and y0<=(b+e)*.5<=y1]
        if len(selected)!=1:return None
        a,b,c,e=selected[0]
        if return_box:return dict(box=dict(x1=a/1000,y1=b/1000,x2=c/1000,y2=e/1000))
        return (round((a+c)*.5),round((b+e)*.5))

    def _own_profile_identity(self,ui):
        native=_header(ui,True)
        if native:return native
        if not self.last_pair or self.last_pair[:2]!=(ui.get('view'),ui.get('capturedAt')):return None
        # Only try the measured self-edit controls, not arbitrary profile
        # metadata or another person's biography or content.
        import tempfile,subprocess,json
        from pathlib import Path
        swift=r'''
import Foundation
import Vision
let req=VNRecognizeTextRequest()
try VNImageRequestHandler(url:URL(fileURLWithPath:CommandLine.arguments[1])).perform([req])
var labels:[String]=[]
for row in req.results ?? [] where row.boundingBox.midY>0.64 {
 guard let v=row.topCandidates(1).first?.string.trimmingCharacters(in:.whitespacesAndNewlines).lowercased() else {continue}
 let t=v.trimmingCharacters(in:CharacterSet(charactersIn:"+ "))
 if t.hasPrefix("@") || ["following","followers","likes","edit profile","add bio","add college","edit bio","edit college"].contains(t) {labels.append(t)}
}
print(String(data:try JSONSerialization.data(withJSONObject:labels),encoding:.utf8)!)
'''
        try:
            with tempfile.TemporaryDirectory() as directory:
                path=Path(directory)/'paired.jpg';path.write_bytes(self.last_pair[2])
                r=subprocess.run(['/usr/bin/swift','-e',swift,str(path)],capture_output=True,text=True)
                if r.returncode:return None
                rows=set(json.loads(r.stdout))
        except (OSError,ValueError,subprocess.TimeoutExpired):return None
        if not {'followers','following','likes'}<=rows or not rows&{'edit profile','add bio','add college','edit bio','edit college'}:return None
        ids=set()
        for row in rows:
            match=re.fullmatch('('+HANDLE+r')(?:[, ]+\d+)?',row)
            if match:ids.add(match[1])
        return _one(ids)

    def _navigation_tab(self,ui,labels,region):
        import phone_control as android
        x0,y0,x1,y1=region
        candidates=[]
        for i,n in enumerate(ui['nodes']):
            if x0<=n['x']<=x1 and y0<=n['y']<=y1 and _label(n) in labels:
                i=android.canonical_control_index(ui,i)
                if ui['nodes'][i] not in candidates:candidates.append(ui['nodes'][i])
        node=_one(candidates)
        if node and android.control(ui,'tap',dict(x=node['x'],y=node['y']))==node:
            return self._tap(ui,node)
        point=self._visible_navigation(ui,labels,region)
        if not point:return None
        # Only a measured nav label on the exact camera pair, with native
        # local pixel/control proof and existing operation authorization.
        return self._send(ui,'tap',visual_navigation=True,x=point[0],y=point[1])

    def _self(self):
        pair = self._read()
        ui = pair[0]
        if ui['package'] not in PACKAGES:
            app = _one(p for p in ui.get('apps', ()) if p in PACKAGES)
            if not app:
                raise StudyUnavailable('Cannot identify one installed TikTok app')
            pair = self._wait(self._send(ui, 'open', package=app), lambda v:bool(v['nodes']))
        visited = set()
        while True:
            ui = pair[0]
            if ui['package'] not in PACKAGES or ui['view'] in visited:
                raise StudyUnavailable('Cannot reach own profile')
            visited.add(ui['view'])
            nav_signature=tuple(sorted((_label(n),n['x'],n['y'],bool(n.get('focused')))
                for n in ui['nodes'] if n.get('editable') or n['y']>845))
            state_key=('nav',ui.get('surface'),nav_signature)
            if state_key in visited:raise StudyUnavailable('Repeated unchanged native navigation surface')
            visited.add(state_key)
            try:
                _guard(ui, search=True)
            except Hidden:
                pair = self._send(ui, 'back')
                continue
            if any(n.get('editable') and n.get('focused') for n in ui['nodes']):
                # Here _guard verified the existing search editor. Leave
                # its keyboard/search surface via ordinary Back before
                # touching own-profile navigation. Do not write into it.
                pair=self._send(ui,'back')
                continue
            own = self._own_profile_identity(ui)
            if own:
                if self.account and self.account != own:
                    raise StudyUnavailable('TikTok account changed')
                self.account = own
                return ui
            profile = self._navigation_tab(ui,('profile','me'),(680,845,1000,1000))
            if profile:
                pair = self._wait(profile, self._own_profile_identity)
            else:
                # The native receipt already returns a newer paired frame.
                # Reinspect it in this loop rather than rejecting a normal
                # intermediate focused keyboard before a second Back.
                pair=self._send(ui,'back')

    def _following_tab_for(self,ui,subject):
        if _active(ui,'following'):return _tab(ui,'following')
        if not subject or not self.last_pair or self.last_pair[:2]!=(ui.get('view'),ui.get('capturedAt')):return None
        pair=(ui,self.last_pair[2])
        window=(ui.get('focusWindow') or {}).get('windowId')
        pane=next((r for r in ui.get('scrollRegions',()) if 'pager' in str(r.get('label','')).casefold() and r.get('bounds')),None)
        if not pane:return None
        with Image.open(io.BytesIO(pair[1])) as image:
            w,h=image.size
            header=image.crop((0,0,w,round(h*pane['bounds'][1]/1000))).tobytes()
        identity=(subject,window,pane['id'],hashlib.sha256(header).digest())
        cached=getattr(self,'_following_visual_selection',None)
        if cached and cached[0]==identity:return cached[1]
        actual=_observed_following_tab(ui,pair[1],subject,self._menu_ocr_rows(pair))
        self._following_visual_selection=(identity,actual)
        return actual

    def _list(self, ui, *, mutual=False,subject=None):
        if subject and self._following_tab_for(ui,subject):
            return ui,self.last_pair[2]
        pair = self._wait(self._tap(ui, _following(ui)),
                          lambda v:bool(self._following_tab_for(v,subject)) if subject else (_active(v,'following') or mutual and _active(v,'friends')))
        friends = _tab(pair[0], 'friends')
        if mutual and friends and not _active(pair[0], 'friends'):
            pair = self._wait(self._tap(pair[0], friends), lambda v:_active(v,'friends'))
        return pair

    def _section_top(self,ui,section,subject):
        if section in ('likes','reposts'):
            region=_study_list_region(ui)
            empty=any(re.fullmatch(EMPTY[section],_label(n)) for n in ui['nodes'])
            if not empty and (not region or 'grid' not in str(region.get('label','')).lower()):
                return None
        if _active(ui,section):return _tab(ui,section)['y']
        if section not in ('posts','reposts') or not self.last_pair or self.last_pair[:2]!=(ui.get('view'),ui.get('capturedAt')):return None
        return (_visual_posts_top(ui,self.last_pair[2],subject,self.visual_posts) if section=='posts' else
                _visual_reposts_top(ui,self.last_pair[2],subject,self.visual_reposts))

    def _observe_default_posts(self,pair,handle,*,allow_navigation=True):
        ui,frame=pair
        if _header(ui)!=handle:return None
        if _active(ui,'posts'):
            self.visual_posts=None
            return pair
        # A paired frame delivered immediately after a profile transition
        # can precede the fully rendered native selected-grid icon. Use
        # the actual current observation, not a long model call about that
        # now-displaced frame. The existing structural detector determines
        # whether selection is positively established.
        current=self._read()
        if _header(current[0])==handle:
            pair=current
            ui,frame=pair
        observed=_observed_selected_grid(ui,frame)
        if not observed:
            fresh=self._read(newer=True)
            if _header(fresh[0])==handle:
                pair=fresh
                ui,frame=pair
                observed=_observed_selected_grid(ui,frame)
            else:return None
        # A retained mid-scroll profile may hide the tab strip entirely.
        # Classifying that image cannot establish selection. Return the
        # actual vertical grid to its measured upper endpoint first, while
        # keeping the exact profile/window and native scroll proof.
        while not observed and allow_navigation and not _tab(ui,'posts'):
            region=_study_list_region(ui)
            if not (region and 'grid' in str(region.get('label','')).lower()
                    and set(region.get('nativeActions',())).intersection(('up','backward'))):
                break
            left,top,right,bottom=region['bounds']
            point=dict(x=(left+right)//2,y=top+1,x2=(left+right)//2,y2=bottom-1)
            scroll=_measured_study_scroll(ui,region,point)
            if not scroll:raise StudyUnavailable('Measured profile reverse scroll unavailable')
            before=(region['bounds'],tuple(region.get('nativeActions',())),
                    tuple((n.get('label'),n.get('bounds')) for n in ui['nodes']))
            window=(ui.get('focusWindow') or {}).get('windowId')
            pair=self._send(ui,'swipe',measured_scroll=scroll,**point)
            ui,frame=pair
            if (_header(ui)!=handle or (ui.get('focusWindow') or {}).get('windowId')!=window
                    or ui.get('package') not in PACKAGES):
                raise StudyUnavailable('Profile identity changed during measured reverse scroll')
            if _active(ui,'posts'):
                self.visual_posts=None
                return pair
            observed=_observed_selected_grid(ui,frame)
            region=_study_list_region(ui)
            if not observed and region and before==(region['bounds'],tuple(region.get('nativeActions',())),
                    tuple((n.get('label'),n.get('bounds')) for n in ui['nodes'])):
                raise StudyUnavailable('Native reverse movement did not expose the profile tab')
        if observed:
            self.visual_posts=dict(handle=handle,mode='observed-grid-structure',region=observed['region'],surface=observed['surface'])
            return pair
        if _active(ui,'posts'):
            self.visual_posts=None
            return pair
        native_tab=_tab(ui,'posts')
        if native_tab and allow_navigation:
            opened=self._tap_readonly_profile(pair,handle,'posts',native_tab)
            return self._observe_default_posts(opened,handle,allow_navigation=False)
        import brain
        import tiktok_study_notes as notes
        from android import interaction_proof
        box_schema=notes._object({k:dict(type='number',minimum=0,maximum=1) for k in ('x1','y1','x2','y2')})
        schema=notes._object(dict(state=dict(type='string',enum=['selected','unselected','unknown']),box=box_schema))
        class GridReady(Exception):pass
        recovered={}
        inspected=ui.get("frameSequence")
        def check_fresh_grid():
            nonlocal inspected
            self.check()
            service=self.service;world=service.world
            with world.lock:
                now=time.time();dev=world.device;current=dev.current(now)
                if (not _eligible(current) or current.get("frameSequence")==inspected
                        or _header(current)!=handle or current.get("bridgeInstance")!=self.bridge
                        or dev.session!=self.session or dev.manual or dev.await_next
                        or service.screen_view!=current.get("view") or service.screen_at!=current.get("capturedAt")):return
                fresh_frame=service.display(now)
                inspected=current.get("frameSequence")
            observed=_observed_selected_grid(current,fresh_frame)
            if observed:
                recovered.update(ui=current,frame=fresh_frame,observed=observed)
                raise GridReady()
        try:
            answer=notes._ask(self.service,check_fresh_grid,brain.read_config(self.service.data),
                'Locate the actual Posts grid tab on this TikTok profile. Return its actual visible normalized rectangle and selected state (selected, unselected, or unknown).',
                dict(field='visible Posts profile tab',exactProfile=handle),schema,[_url(frame)],lane='tiktok-study-navigation',routine=True)
        except GridReady:
            fresh_ui,fresh_frame=recovered["ui"],recovered["frame"]
            observed=recovered["observed"]
            self.sequence=fresh_ui["frameSequence"]
            self.last_pair=(fresh_ui["view"],fresh_ui["capturedAt"],fresh_frame)
            self.visual_posts=dict(handle=handle,mode="observed-grid-structure",region=observed["region"],surface=observed["surface"])
            return fresh_ui,fresh_frame
        if not isinstance(answer,dict) or answer.get('state') not in ('selected','unselected'):return None
        box=answer.get('box')
        if not isinstance(box,dict) or not all(isinstance(box.get(k),(int,float)) and 0<=box[k]<=1 for k in ('x1','y1','x2','y2')):return None
        point=dict(x=round(500*(box['x1']+box['x2'])),y=round(500*(box['y1']+box['y2'])))
        stats=_following(ui);region=_study_list_region(ui)
        if not (stats and box['x1']<box['x2'] and box['y1']<box['y2'] and stats['y']<point['y']):return None
        if region and point['y']>region['bounds'][1]:return None
        if answer['state']=='unselected' and (not allow_navigation or not region):return None
        if answer['state']=='selected' and not (_tiles(ui,frame,'posts',verified_top=point['y']) or
                any(re.fullmatch(EMPTY['posts'],_label(n)) for n in ui['nodes'])):return None
        proof=interaction_proof.create(ui,frame,'tap',point,boxes=[box])
        if not proof:return None
        evidence=dict(handle=handle,point=point,proof=proof,mode='visual-model')
        fresh=self._read()
        if _header(fresh[0])!=handle:return None
        if answer['state']=='selected' and _visual_posts_top(fresh[0],fresh[1],handle,evidence) is None:return None
        if answer['state']=='unselected' and interaction_proof.verify(proof,fresh[0],fresh[1],'tap',point).get('status')!='verified':return None
        if answer['state']=='selected':
            self.visual_posts=evidence
            return fresh
        # Same-profile tab navigation only, bound to the paired pixels and
        # measured tab strip. Selection itself needs independent readback.
        binding=dict(kind='visual-tab',handle=handle,section='posts',visualPosts=evidence)
        data=_readonly_profile_point(fresh[0],fresh[1],binding)
        if not data:return None
        opened=self._send(fresh[0],'tap',readonly_navigation=binding,**data)
        opened=self._wait(opened,lambda v:_header(v)==handle)
        return self._observe_default_posts(opened,handle,allow_navigation=False)

    def _observe_reposts(self,pair,handle):
        """Open the measured native Reposts arrow and verify its selected underline."""
        ui,frame=pair
        if _header(ui)!=handle:return None
        if _active(ui,'reposts'):return pair
        if _visual_reposts_top(ui,frame,handle,self.visual_reposts):return pair
        measured=_profile_two_tab_strip(ui,frame)
        if not measured:return None
        from android import interaction_proof
        box=measured['reposts'];point=dict(x=round(500*(box['x1']+box['x2'])),y=round(500*(box['y1']+box['y2'])))
        proof=interaction_proof.create(ui,frame,'tap',point,boxes=[box])
        if not proof:return None
        evidence=dict(measured,handle=handle,point=point,proof=proof)
        binding=dict(kind='visual-tab',handle=handle,section='reposts',visualReposts=evidence)
        data=_readonly_profile_point(ui,frame,binding)
        if not data:return None
        opened=self._send(ui,'tap',readonly_navigation=binding,**data)
        while True:
            self.check();ui,frame=opened
            if ui['package'] not in PACKAGES:raise StudyUnavailable('Android left TikTok while selecting Reposts')
            _guard(ui)
            if _header(ui) not in (None,handle):raise StudyUnavailable('Opened a different profile while selecting Reposts')
            if _active(ui,'reposts'):return opened
            if _visual_reposts_top(ui,frame,handle,evidence):
                region=_study_list_region(ui)
                self.visual_reposts=dict(evidence,selected=True,region=region['id'],surface=ui.get('surface'))
                return opened
            if any(re.fullmatch(EMPTY['reposts'],_label(n)) for n in ui['nodes']):
                # Explicit empty is distinct from an absent tab. Native
                # selected-tab evidence is still required by ordinary scan.
                return opened if _active(ui,'reposts') else None
            opened=self._read(newer=True)

    def _following_profile_rows(self,pair,subject):
        """Actual measured two-line following rows, not relationship controls.

        Only the owner's selected subject's Following section uses this
        fallback. Automatic friend/mutual discovery remains native-only.
        """
        ui,frame=pair
        if not self._following_tab_for(ui,subject):
            raise StudyUnavailable('Unverified account list')
        # A positively measured explicit Following tab can lack a native
        # selected flag. In that case native mutual/contact classification
        # is not applicable; the existing paired visual row path supplies
        # the actual profile labels and read-only targets below.
        native=_contacts(ui,False) if _active(ui,'following') else []
        region=_study_list_region(ui)
        if not region or not region.get('bounds'):return native
        left,top,right,bottom=region['bounds']
        rows=[n for n in self._menu_ocr_rows(pair) if n.get('bounds') and
              left<=n['x']<=right and top<n['y']<bottom]
        actions={'follow','follow back','following','friends','requested','message','remove'}
        buttons=sorted([n for n in rows if _label(n) in actions],key=lambda n:n['y'])
        result=list(native)
        for i,button in enumerate(buttons):
            lo=top if i==0 else (buttons[i-1]['y']+button['y'])/2
            hi=bottom if i==len(buttons)-1 else (button['y']+buttons[i+1]['y'])/2
            # The actual list title may report that this account no longer
            # exists; capture its measured username without opening it.
            unavailable=any(lo<n['y']<hi and _label(n)=='account not found'
                            and n['bounds'][2]<button['bounds'][0] for n in rows)
            # Existing positively identified native row owns this card,
            # except when actual visible row metadata reports unavailable.
            if not unavailable and any(lo<n['y']<hi for _,n,_ in native):continue
            candidates=sorted([n for n in rows if lo<n['y']<hi
                               and n['bounds'][2]<button['bounds'][0]
                               and _label(n) not in actions|{'follows you'}],key=lambda n:n['y'])
            # Actual row structure is a display title followed by its bare
            # username. Never treat a lone nickname as a verified handle.
            def same_column(a,b):
                return max(a['bounds'][0],b['bounds'][0])<min(a['bounds'][2],b['bounds'][2])
            possible=[n for n in candidates if re.fullmatch(HANDLE,'@'+_label(n).lstrip('@'))
                      and any(m['bounds'][3]<=n['bounds'][1] and same_column(m,n) for m in candidates)]
            if possible:
                # Text on an avatar is not the row's profile label. The
                # actual title/username column is the aligned text column
                # next to its measured relationship button.
                nearest=max(possible,key=lambda n:n['bounds'][0])
                possible=[n for n in possible if same_column(n,nearest)]
            if not possible:
                # An actually visible complete row without a readable
                # identity remains a coverage gap, never an empty endpoint.
                actions_here=set(region.get('nativeActions',()))
                clipped=(button['bounds'][1]<=top and actions_here.intersection(('up','backward')) or
                         button['bounds'][3]>=bottom and actions_here.intersection(('forward','down')))
                if not clipped:result.append((None,button,None))
                continue
            explicit=[n for n in possible if _label(n).startswith('@')]
            node=_one(explicit) if explicit else _one(possible)
            # Extra displayed relationship text below a username is not a
            # different profile target. Only distinct candidate username
            # lines are ambiguous, not other ordinary row metadata.
            if node is None:
                result.append((None,button,None));continue
            handle='@'+_label(node).lstrip('@')
            row=dict(node,_visualContact=True)
            if unavailable:
                row['_unavailableContact']=True
                result=[r for r in result if not lo<r[1]['y']<hi]
            result.append((_hash(handle),row,handle))
        return sorted(result,key=lambda r:r[1]['y'])

    def _tap_following_profile(self,pair,node,subject=None):
        if not node.get('_visualContact'):return self._tap(pair[0],node)
        import phone_control as android
        ui,frame=pair
        if not self._following_tab_for(ui,subject) or not self.last_pair or self.last_pair[:2]!=(ui.get('view'),ui.get('capturedAt')):
            raise NavigationReobserve('Measured following row requires current paired list')
        point=dict(x=round(node['x']),y=round(node['y']))
        hit=android.control(ui,'tap',point)
        if hit and (hit.get('editable') or _label(hit) in ('follow','follow back','following','unfollow','friends','requested','message','remove')):
            raise StudyUnavailable('Measured following row overlaps an external action')
        l,t,r,b=node['bounds']
        return self._send(ui,'tap',visual_navigation=True,visual_boxes=[dict(x1=l/1000,y1=t/1000,x2=r/1000,y2=b/1000)],**point)

    def _following_population(self,pair,subject,known):
        """Exact displayed integer population on the nominated selected list."""
        ui,frame=pair
        tab=self._following_tab_for(ui,subject)
        if not tab:return None
        region=_study_list_region(ui)
        if not region or 'recycler' not in str(region.get('label','')).casefold():return None
        rows=[*ui['nodes'],*self._menu_ocr_rows(pair)]
        identities={_label(n) for n in rows if n.get('y',1000)<tab['y']}
        if not {subject,subject.lstrip('@')}.intersection(identities):return None
        totals=set()
        for node in rows:
            text=_label(node)
            match=re.fullmatch(r'(?:following ([0-9]+(?:,[0-9]{3})*)|([0-9]+(?:,[0-9]{3})*) following)',text)
            if match and (node is tab or node.get('y',1000)<region['bounds'][1]):
                totals.add(int((match[1] or match[2]).replace(',','')))
        if len(totals)!=1:return None
        total=next(iter(totals))
        if total!=len(set(known)):return None
        return dict(subject=subject,displayedTotal=total,verifiedDistinct=len(set(known)),
                    keysDigest=_hash(*sorted(set(known))),frameSequence=ui['frameSequence'],
                    capturedAt=ui.get('capturedAt'),region=region['id'],
                    window=(ui.get('focusWindow') or {}).get('windowId'))

    def _following_population_receipt(self,before,before_rows,after,after_rows,subject,known):
        """Population exhausted by exact identities and corroborated motion, not a guessed endpoint."""
        from statistics import median
        first=self._following_population(before,subject,known)
        last=self._following_population(after,subject,known)
        if not first or not last or first['region']!=last['region'] or first['window']!=last['window']:return None
        old={k:n for k,n,_ in before_rows if k};new={k:n for k,n,_ in after_rows if k}
        shared=set(old)&set(new)
        old_order=[k for k,_,_ in before_rows if k];new_order=[k for k,_,_ in after_rows if k]
        if len(shared)<2 or not old_order or not new_order:return None
        if old_order[0]!=new_order[0] or old_order[-1]!=new_order[-1]:return None
        if [k for k in old_order if k in shared]!=[k for k in new_order if k in shared]:return None
        sizes=[n['bounds'][3]-n['bounds'][1] for n in (*old.values(),*new.values()) if n.get('bounds')]
        displacement=median(abs(old[k]['y']-new[k]['y']) for k in shared)
        if not sizes or displacement>median(sizes) or _following_row_progress(before_rows,after_rows):return None
        receipt=getattr(self,'last_navigation_receipt',None)
        if not receipt or last['frameSequence']<=first['frameSequence']:return None
        return dict(last,kind='following-measured-population',beforeFrameSequence=first['frameSequence'],
                    sharedAnchors=len(shared),measuredMedianRowDisplacement=displacement,
                    gestureReceipt=receipt,nativeForwardAdvertised=bool(set(_study_list_region(after[0]).get('nativeActions',())).intersection(('forward','down'))),
                    nativeEndpointClaimed=False)

    def _pages(self, pair, section, *, mutual=False, subject=None, known=()):
        """Re-anchor every item on the current viewport after back or analysis.

        Require overlap while advancing. A repeated page by itself is not proof
        of completion if the native scroll container still offers forward.
        """
        def active(v):
            if section in TABS and _header(v) not in (None, subject):
                raise StudyUnavailable('Returned to a different account')
            return self._section_top(v,section,subject) is not None if section in TABS else (bool(self._following_tab_for(v,subject)) if section=='following' and subject is not None and not mutual else (_active(v,section) or mutual and _active(v,'friends')))

        slots=getattr(self,'thumbnail_slots',None) if section in ('likes','reposts') else None
        slots_active=False
        slots_top=False
        slots_terminal=False
        def entries(snapshot):
            ui, frame = snapshot
            if section in ROWS:
                if section=='following' and subject is not None and not mutual:
                    return self._following_profile_rows(snapshot,subject)
                return _contacts(ui, False)
            covers={}
            rows=_tiles(ui,frame,section,verified_top=self._section_top(ui,section,subject),covers=covers)
            region=_study_list_region(ui);actions=set(region.get('nativeActions',())) if region else set()
            clipped=_clipped_tiles(rows,region)
            for ident,edge in clipped.items():
                if slots_active and slots or edge=='top' and actions.intersection(('up','backward')) or edge=='bottom' and actions.intersection(('forward','down')):
                    covers.pop(ident,None)
            if slots_active and slots:
                rows=slots.visual_rows(ui,frame,rows,covers,known)
                resolved=slots.resolve(ui,rows,covers,top=slots_top,receipt=getattr(self,'last_navigation_receipt',None),frame=frame,terminal=slots_terminal)
                if not any(k for k,_,_ in resolved) and slots.rows:
                    # A visible known row can restore actual navigation
                    # custody even when all native tile labels are omitted.
                    rows=slots.visual_rows(ui,frame,rows,covers,set())
                    resolved=slots.resolve(ui,rows,covers,top=slots_top,receipt=getattr(self,'last_navigation_receipt',None),frame=frame,terminal=slots_terminal)
                return resolved
            resolver=getattr(self,'cover_identities',None)
            return resolver.resolve(ui,rows,covers) if resolver else rows

        def wait_grid(snapshot):
            # A scroll receipt alone does not prove it retained a grid.
            # Return an actually opened player to the selected profile
            # without recording or analyzing an unrelated clip.
            if section not in ('likes','reposts'):return self._wait(snapshot,active)
            while True:
                self.check();ui,frame=snapshot
                if ui['package'] in PACKAGES:
                    _guard(ui)
                    if active(ui):return snapshot
                    player=bool(_movie(ui))
                    if not player:
                        labels={_label(n) for n in ui['nodes']}
                        player=(any(v.startswith('add comment') for v in labels) and
                                any(re.match(r'^(?:un)?like video\b|^read or add comments\b|^comments?$',v) for v in labels))
                    if player:return self._return_from_item(ui,section,subject)
                snapshot=self._read(newer=True)

        def advance(snapshot, rows, *, reverse=False, limit=None):
            ui=snapshot[0]
            top=self._section_top(ui,section,subject) if section in TABS else ((self._following_tab_for(ui,subject) if section=='following' and subject is not None and not mutual else _tab(ui,'friends' if mutual and _active(ui,'friends') else section)) or {}).get('y')
            if top is None:raise StudyUnavailable('Current selected profile tab evidence unavailable')
            pitch=_following_row_pitch(rows) if section=='following' and subject is not None and not mutual else None
            region=_study_list_region(ui);tile_floor=None
            if section in ('likes','reposts'):
                bounds=region.get('bounds')
                heights=[n['bounds'][3]-n['bounds'][1] for k,n,_ in rows if k and n.get('bounds') and bounds and bounds[1]<=n['bounds'][1]<n['bounds'][3]<=bounds[3]]
                if heights:tile_floor=max(heights)
            if slots and (slots.gap or slots.seeking) and slots.layout:
                # Shorten an overlapping gesture when actual native rows
                # omitted a complete physical row; retain the last anchor.
                measured_half=max(1,min(slots.layout['height'])//2)
                limit=measured_half if limit is None else min(limit,measured_half)
                tile_floor=None
            x,y,step=_study_scroll_step(region,top,rows,limit,row_pitch=pitch,forward=not reverse,thumbnail_floor=tile_floor)
            half=step//2
            start,end=(y-half,y+step-half) if reverse else (y+step-half,y-half)
            point=dict(x=x,y=start,x2=x,y2=end)
            moved=self._send(ui,'swipe',measured_scroll=_measured_study_scroll(ui,_study_list_region(ui),point),**point)
            receipt=getattr(self,'last_navigation_receipt',None)
            moved=wait_grid(moved)
            resolver=getattr(self,'cover_identities',None)
            if resolver and section in TABS and not slots:
                resolver.measured_motion(ui,moved[0],receipt)
            return moved,step

        def anchor(rows):
            return {k for k,_,_ in rows if k}

        def observed(snapshot):
            # A selected tab can appear before its native list and labels
            # settle, especially immediately after returning from a profile.
            # Every consumer of Following rows must use the same populated
            # paired observation, including reverse/forward scroll and endpoint.
            while True:
                rows=entries(snapshot)
                if section!='following' or subject is None or mutual or any(k for k,_,_ in rows):
                    return snapshot,rows
                if any(re.fullmatch(EMPTY[section],_label(n)) for n in snapshot[0]['nodes']):
                    return snapshot,rows
                self._study_operation('waiting for measured Following rows')
                snapshot=self._wait(self._read(newer=True),active)

        # A profile page can retain its previous scroll offset across
        # navigation, a restarted study, or a new section attempt. Begin
        # at the measured native upper endpoint, not whichever items are
        # currently displayed. Already indexed identities remain deduplicated.
        pair=self._wait(pair,active)
        measured_following=section=='following' and subject is not None and not mutual
        if measured_following:
            pair,rows=observed(pair)
            basis=self._following_population(pair,subject,known)
            region=_study_list_region(pair[0])
            if basis and set(region.get('nativeActions',())).intersection(('forward','down')):
                before=pair;before_rows=rows
                left,top,right,bottom=region['bounds'];point=dict(x=(left+right)//2,y=bottom-1,x2=(left+right)//2,y2=top+1)
                pair=wait_grid(self._send(pair[0],'swipe',measured_scroll=_measured_study_scroll(pair[0],region,point),**point))
                pair,rows=observed(pair)
                evidence=self._following_population_receipt(before,before_rows,pair,rows,subject,known)
                if evidence:
                    self.section_coverage_evidence=evidence
                    return
        # Resume a previously anchored complete prefix at the actual live
        # viewport; otherwise re-establish the genuine profile beginning.
        if slots and slots.rows:
            slots_active=True
            _,resume_rows=observed(pair)
            resume=any(k for k,_,_ in resume_rows)
            slots_active=resume
        else:resume=False
        while not resume:
            self.check()
            pair,rows=observed(pair)
            ui=pair[0]
            region=_study_list_region(ui)
            backward=bool(set(region.get('nativeActions',())).intersection(('up','backward')))
            first_visible=(section not in TABS or _header(ui)==subject and not any(edge=='top' for edge in _clipped_tiles(rows,region).values()))
            if not backward and first_visible:break
            before=[(k,n.get('bounds')) for k,n,_ in rows]
            pair,_=advance(pair,rows,reverse=True)
            pair,observed_rows=observed(pair)
            after=[(k,n.get('bounds')) for k,n,_ in observed_rows]
            if before==after and (set(_study_list_region(pair[0]).get('nativeActions',())).intersection(('up','backward')) or section in TABS and (_header(pair[0])!=subject or any(edge=='top' for edge in _clipped_tiles(entries(pair),_study_list_region(pair[0])).values()))):
                # Use the actual full measured reverse extent when the
                # smaller overlapping gesture did not move the viewport.
                region=_study_list_region(pair[0])
                left,top,right,bottom=region['bounds']
                point=dict(x=(left+right)//2,y=top+1,x2=(left+right)//2,y2=bottom-1)
                pair=wait_grid(self._send(pair[0],'swipe',measured_scroll=_measured_study_scroll(pair[0],region,point),**point))
                pair,observed_rows=observed(pair)
                after=[(k,n.get('bounds')) for k,n,_ in observed_rows]
                if before==after and (set(_study_list_region(pair[0]).get('nativeActions',())).intersection(('up','backward')) or section in TABS and (_header(pair[0])!=subject or any(edge=='top' for edge in _clipped_tiles(entries(pair),_study_list_region(pair[0])).values()))):
                    raise StudyUnavailable('Native reverse movement did not expose the actual profile beginning')
        # Observe the actual same measured grid twice before assigning
        # navigation aliases; this measures local JPEG/cover variation, not
        # a fixed image similarity threshold or guessed item rank.
        if slots:
            slots_active=True;slots_top=not resume
        if section in TABS and getattr(self,'cover_identities',None):
            entries(pair)
            fresh=self._read(newer=True)
            if active(fresh[0]):pair=fresh;entries(pair)
        slots_top=False
        seen, previous, stalled, partial = set(), None, 0, set()
        scroll_limit=None
        while True:
            self.check()
            pair = self._wait(pair, active)
            pair,rows=observed(pair)
            ui = pair[0]
            names = {_label(n) for n in ui['nodes']}
            actual = 'friends' if mutual and _active(ui,'friends') else section
            if any(re.fullmatch(EMPTY[actual], v) for v in names):
                return
            keys = [row[0] for row in rows if row[0]]
            direction=slots.seek_direction(set(known)|seen) if slots and keys else None
            if direction:
                # Seek the first genuinely unresolved anchored row in either
                # direction. Measured sub-row overlap avoids whole-grid
                # rewind and the observed large-swipe overshoot.
                slots.seeking=True
                try:pair,_=advance(pair,rows,reverse=direction=='backward',limit=max(1,min(slots.layout['height'])//2))
                finally:slots.seeking=False
                continue
            if not keys:
                if slots:raise ThumbnailRouteReobserve('Ordered thumbnail viewport needs measured overlap')
                raise StudyUnavailable('No identifiable list entries or explicit empty marker')
            if section=='following' and subject is not None and not mutual:
                self._study_operation('reading followed profile list')
            # A legacy bridge may have truncated actual measured controls.
            # The new complete native hierarchy is not bounded by model
            # projection size; duplicate/unidentified tiles still are gaps.
            if ui.get('hierarchyComplete') is False:
                partial.add('legacy native hierarchy truncated')
            if slots:
                if not keys:raise ThumbnailRouteReobserve('Ordered thumbnail viewport needs measured overlap')
            elif len(rows)!=len(set(keys)):partial.add('unidentified or duplicate visible items')
            viewport = [(k,n['y']) for k,n,_ in rows]
            if previous and not set(keys).intersection(k for k,_ in previous):
                partial.add('adjacent viewport has no shared item anchor')
            stalled = stalled + 1 if previous == viewport else 0
            previous = viewport
            current_rows = rows
            while True:
                viewport_region=_study_list_region(pair[0])
                actions=set(viewport_region.get('nativeActions',()))
                clipped=_clipped_tiles(current_rows,viewport_region)
                def complete_tile(node):
                    # Actual clipped top/bottom cells have different cover
                    # coordinates. Reconcile only a complete measured cell
                    # when the native list can expose it, not its crop.
                    edge=clipped.get(id(node)) if section in TABS else None
                    return not (edge=='top' and actions.intersection(('backward','up')) or edge=='bottom' and actions.intersection(('forward','down')))
                candidates=[k for k,n,_ in current_rows if k and k not in seen and k not in known and complete_tile(n)]
                if not candidates:break
                key=candidates[0]
                seen.add(key)
                if mutual and key not in {k for k,_,_ in _contacts(pair[0],True)}:
                    state=_one(state for row,state in _contact_rows(pair[0]) if row[0]==key)
                    if state=='unverified':partial.add('mutual relationship unverified')
                    continue
                current = _one(row for row in current_rows if row[0] == key)
                if not current or mutual and current not in _contacts(pair[0], True):
                    partial.add('visible item changed before opening')
                    continue
                yield pair, current
                pair = self._wait(self._read(), active)
                pair,current_rows = observed(pair)
            ui = pair[0]
            if not set(keys).intersection(row[0] for row in current_rows):
                partial.add('list position changed after returning')
            # Refresh endpoint evidence after returning from the last item.
            names={_label(n) for n in ui['nodes']}
            region=_study_list_region(ui)
            actions = set(region.get('nativeActions', ()))
            forward = bool(actions.intersection(('forward','down')))
            if any(END.fullmatch(v) for v in names) or not forward and actions.intersection(('up','backward')):
                if section in TABS:
                    # A transient post-scroll accessibility affordance once
                    # marked a populated Reposts grid complete although a
                    # subsequent measured forward gesture genuinely moved it.
                    # Reobserve the same selected native grid and its actual
                    # visible anchors before concluding it is at the end.
                    endpoint=pair
                    endpoint_rows=current_rows
                    fresh=self._wait(self._read(newer=True),active)
                    fresh,fresh_rows=observed(fresh)
                    fresh_ui=fresh[0];fresh_region=_study_list_region(fresh_ui)
                    fresh_actions=set(fresh_region.get('nativeActions',()))
                    fresh_names={_label(n) for n in fresh_ui['nodes']}
                    explicit=any(END.fullmatch(v) for v in fresh_names)
                    confirmed=bool(explicit or not fresh_actions.intersection(('forward','down')) and fresh_actions.intersection(('up','backward')))
                    same_grid=(region.get('id')==fresh_region.get('id') and
                               (ui.get('focusWindow') or {}).get('windowId')==(fresh_ui.get('focusWindow') or {}).get('windowId') and
                               'grid' in str(fresh_region.get('label','')).casefold())
                    same_anchors=anchor(endpoint_rows)==anchor(fresh_rows)
                    if not (confirmed and same_grid and same_anchors and anchor(fresh_rows)<=set(known)|seen):
                        pair=fresh
                        previous=[(k,n['y']) for k,n,_ in endpoint_rows]
                        continue
                    if slots:
                        slots_terminal=True
                        pair,fresh_rows=observed(fresh)
                        if anchor(fresh_rows)-set(known)-seen:continue
                    self.section_coverage_evidence=dict(kind='observed-native-grid-endpoint',subject=subject,section=section,
                        region=fresh_region['id'],window=(fresh_ui.get('focusWindow') or {}).get('windowId'),
                        firstFrame=endpoint[0]['frameSequence'],frameSequence=fresh_ui['frameSequence'],
                        firstNativeActions=sorted(actions),nativeActions=sorted(fresh_actions),
                        explicitEnd=explicit,visibleKeysDigest=_hash(*sorted(anchor(fresh_rows))),
                        verifiedDistinct=len(set(known)|seen))
                if slots and not slots.keys()<=set(known)|seen:partial.add('unobserved ordered thumbnail slots')
                if partial:
                    raise StudyUnavailable('Incomplete list evidence: '+'; '.join(sorted(partial)))
                return
            # Advance from the actual post-return viewport.
            previous=[(k,n['y']) for k,n,_ in current_rows]
            prior=anchor(current_rows)
            pair,step=advance(pair,current_rows,limit=scroll_limit)
            pair,after=observed(pair)
            measured_following=section=='following' and subject is not None and not mutual
            no_progress=(not _following_row_progress(current_rows,after) if measured_following else
                         previous==[(k,n['y']) for k,n,_ in after])
            if no_progress:
                # Re-observe the actual available scroll extent; a larger
                # native swipe is a different operation, never a fake end.
                region=_study_list_region(pair[0]);bounds=region.get('bounds')
                if bounds and forward and (not measured_following or
                        set(region.get('nativeActions',())).intersection(('forward','down'))):
                    left,top,right,bottom=bounds
                    if bottom>top:
                        x=(left+right)//2
                        point=dict(x=x,y=bottom-1,x2=x,y2=top+1)
                        before_full=pair;before_full_rows=after
                        dispatch_began=time.monotonic()
                        pair=self._send(pair[0],'swipe',measured_scroll=_measured_study_scroll(pair[0],region,point),**point)
                        pair=wait_grid(pair)
                        pair,after=observed(pair)
                        if section in TABS:
                            # Some real native grids retain a forward action
                            # at the lower endpoint. A delivered swipe alone
                            # proves nothing. Corroborate the stationary full
                            # forward gesture by moving backward, returning
                            # to the same measured endpoint, and confirming
                            # actual forward motion is exhausted again.
                            def grid_identity(snapshot):
                                v=snapshot[0];r=_study_list_region(v)
                                # A short native content pager changes bounds
                                # as the profile header itself scrolls. Its
                                # measured selected grid and actual same
                                # window remain valid; row anchors below
                                # still prove real reverse/return movement.
                                identity=r.get('id')
                                if 'pager' in str(r.get('label','')).lower() and (_active(v,section) or section=='posts' and _visual_posts_top(v,snapshot[1],subject,self.visual_posts) is not None):
                                    identity=('selected-profile-pane',section)
                                return ((v.get('focusWindow') or {}).get('windowId'),identity)
                            def viewport_signature(rows):
                                return [(k,tuple(n.get('bounds') or ())) for k,n,_ in rows if k]
                            def settle(snapshot,items,dispatch_duration):
                                # A postreceipt frame can precede actual
                                # kinetic motion (observed on this grid).
                                # Observe real paired row movement until the
                                # view remains stationary for the measured
                                # gesture roundtrip, not an invented delay.
                                identity=grid_identity(snapshot)
                                signature=viewport_signature(items)
                                since=snapshot[0]['capturedAt']
                                while True:
                                    self.check()
                                    fresh=wait_grid(self._read(newer=True))
                                    fresh,rows=observed(fresh)
                                    current=viewport_signature(rows)
                                    if grid_identity(fresh)!=identity:return fresh,rows
                                    if current!=signature:
                                        signature=current;since=fresh[0]['capturedAt']
                                    snapshot,items=fresh,rows
                                    if fresh[0]['capturedAt']-since>=dispatch_duration:return snapshot,items
                            def extent(snapshot, reverse=False):
                                v=snapshot[0];r=_study_list_region(v);l,t,rgt,b=r['bounds'];x=(l+rgt)//2
                                point=dict(x=x,y=t+1 if reverse else b-1,x2=x,y2=b-1 if reverse else t+1)
                                began=time.monotonic()
                                moved=wait_grid(self._send(v,'swipe',measured_scroll=_measured_study_scroll(v,r,point),**point))
                                receipt=getattr(self,'last_navigation_receipt',None)
                                moved,items=observed(moved)
                                moved,items=settle(moved,items,time.monotonic()-began)
                                return moved,items,receipt
                            first_id=grid_identity(before_full)
                            first_signature=viewport_signature(before_full_rows)
                            first_receipt=getattr(self,'last_navigation_receipt',None)
                            pair,after=settle(pair,after,time.monotonic()-dispatch_began)
                            same_stationary=(first_signature and first_signature==viewport_signature(after)
                                and first_id==grid_identity(pair))
                            if same_stationary:
                                stationary=pair;stationary_rows=after
                                reverse,reverse_rows,reverse_receipt=extent(stationary,reverse=True)
                                if grid_identity(reverse)!=first_id or viewport_signature(reverse_rows)==first_signature:
                                    raise StudyUnavailable('Measured grid did not move in either direction; endpoint unverified')
                                returned,returned_rows,return_receipt=extent(reverse)
                                if (grid_identity(returned)==first_id and anchor(returned_rows).intersection(anchor(stationary_rows))
                                        and anchor(returned_rows)<=set(known)|seen):
                                    final,final_rows,final_receipt=extent(returned)
                                    if (grid_identity(final)==first_id and viewport_signature(final_rows)==viewport_signature(returned_rows)
                                            and anchor(final_rows)<=set(known)|seen):
                                        if slots:
                                            slots_terminal=True
                                            pair,verified_rows=observed(final)
                                            if anchor(verified_rows)-set(known)-seen:continue
                                        if slots and not slots.keys()<=set(known)|seen:partial.add('unobserved ordered thumbnail slots')
                                        if partial:
                                            raise StudyUnavailable('Incomplete list evidence: '+'; '.join(sorted(partial)))
                                        self.section_coverage_evidence=dict(kind='observed-grid-motion-endpoint',subject=subject,section=section,
                                            region=_study_list_region(final[0]).get('id'),firstRegion=_study_list_region(before_full[0]).get('id'),window=first_id[0],
                                            firstFrame=before_full[0]['frameSequence'],stationaryFrame=stationary[0]['frameSequence'],
                                            reverseFrame=reverse[0]['frameSequence'],returnFrame=returned[0]['frameSequence'],
                                            frameSequence=final[0]['frameSequence'],
                                            firstForwardReceipt=first_receipt,reverseReceipt=reverse_receipt,
                                            returnReceipt=return_receipt,finalForwardReceipt=final_receipt,
                                            nativeActions=sorted(_study_list_region(final[0]).get('nativeActions',())),
                                            visibleKeysDigest=_hash(*sorted(anchor(final_rows))),verifiedDistinct=len(set(known)|seen),
                                            nativeEndpointClaimed=False)
                                        return
                                    pair,after=final,final_rows
                                else:
                                    pair,after=returned,returned_rows
                        if measured_following:
                            evidence=self._following_population_receipt(before_full,before_full_rows,pair,after,subject,known)
                            if evidence:
                                self.section_coverage_evidence=evidence
                                return
                            # Reverse overlap recovery must use the actual
                            # larger dispatched extent, not the stalled
                            # smaller command's displacement.
                            step=abs(point['y']-point['y2'])

            if prior.intersection(anchor(after)):
                continue
            # A lost anchor is not proof of a skipped item or completion.
            # Recover on the same measured list before advancing, using
            # smaller reverse swipes bounded by the failed displacement.
            remaining=step
            correction=max(1,step//2)
            while remaining>0 and not prior.intersection(anchor(after)):
                reverse_actions=set(_study_list_region(pair[0]).get('nativeActions',()))
                if not reverse_actions.intersection(('up','backward')):break
                before_reverse=[(k,n['y']) for k,n,_ in after]
                pair,actual_step=advance(pair,after,reverse=True,limit=min(remaining,correction))
                pair,after=observed(pair)
                remaining-=actual_step
                if before_reverse==[(k,n['y']) for k,n,_ in after]:break
            if prior.intersection(anchor(after)):
                # Retain recovered evidence and reduce the next advance.
                scroll_limit=max(1,step//2)
                stalled=0
            else:
                partial.add('adjacent viewport has no shared item anchor')
                scroll_limit=max(1,step//2)

    def _mutuals(self):
        pair = self._list(self._self(), mutual=True)
        for page, (_, n, handle) in self._pages(pair, 'following', mutual=True):
            yield page[0], n, handle

    def friends(self):
        for ui, node, handle in self._mutuals():
            if not _label(node).startswith('@'):
                opened = self._wait(self._tap(ui,node), lambda v:_header(v) == handle)
                status,_=_relationship(opened[0],handle)
                self._send(opened[0],'back')
                if status in ('not-following','requested'):
                    continue
            yield handle

    def _profile(self, handle):
        for ui, node, candidate in self._mutuals():
            if candidate == handle:
                # The immediately preceding exact row proved mutuality;
                # the opened profile must prove the same username. A new
                # explicit Follow/Requested state contradicts that proof.
                pair=self._wait(self._tap(ui,node),lambda v:_header(v)==handle)
                status,_=_relationship(pair[0],handle)
                if status in ('not-following','requested'):
                    raise StudyUnavailable('Mutual follow no longer verified')
                return pair
        raise StudyUnavailable('Mutual follow no longer verified')

    def _requested_profile(self, handle, *, relationship=False):
        """Use the native Users tab. Neither a query nor a result card proves identity."""
        import phone_control as android
        pair=self._read()
        ui=pair[0]
        # Back is the normal Android way to leave a focused editor; it
        # does not submit, clear or write text. Reobserve the actual UI.
        if ui['package'] in PACKAGES and any(n.get('editable') and n.get('focused') for n in ui['nodes']) and not _search_field(ui):
            pair=self._send(ui,'back')
            ui=pair[0]
        if relationship and not self.account:
            ui=self._self()
        elif _header(ui)==handle and getattr(self,'thumbnail_reopen',None)!=handle:
            return pair
        force_profile=getattr(self,'thumbnail_reopen',None)==handle
        if force_profile:self.thumbnail_reopen=None
        # The normal Android public App Link/VIEW intent avoids a layout-
        # specific search path. It cannot authorize a relationship: only a
        # newly observed exact TikTok profile and native control can do that.
        if (ui['package'] in PACKAGES and (force_profile or handle not in self.link_attempts or handle in self.verified_links)
                and ui.get('internet')):
            self.link_attempts.add(handle)
            try:
                linked=self._send(ui,'browse',url=_profile_url(handle),package=ui['package'])
                result=self._wait(linked,lambda v:_header(v)==handle,search=True,
                   private_profile=handle if relationship else None,
                   error='Public profile link did not resolve to the exact TikTok account')
                self.verified_links.add(handle)
                return result
            except StudyUnavailable as exc:
                # Only a normal unavailable app-link route returns to search.
                # Never swallow actual protected/login/content errors.
                if str(exc) not in ('Public profile link did not resolve to the exact TikTok account',
                        'Android control unavailable','No unique installed Android link handler',
                        'Requested app is not in the foreground. Check the screen.'):raise
                fresh=self._read(newer=True)
                ui=fresh[0]
                if ui['package'] not in PACKAGES:raise
                _guard(ui,search=True,private_profile=handle if relationship else None)
                if _header(ui)==handle:
                    self.verified_links.add(handle)
                    return fresh
                # A failed VIEW intent that never started does not prove
                # the app's Search control is unavailable. On an actual
                # player, recover the verified profile route from a new
                # paired observation instead of terminating the producer
                # or issuing a stale/unverified search gesture.
                if getattr(exc,'before_dispatch',False) and _movie(ui):
                    self.thumbnail_reopen=handle
                    raise NavigationReobserve('Public profile route did not start; reobserve current player') from exc
        # Reuse the actual current search surface instead of walking Back
        # through the user's prior search or re-opening our own profile.
        if not _search_field(ui):
            if ui['package'] not in PACKAGES:
                ui=self._self()
            if not _search_button(ui):
                # A profile screen may have only an edit icon. The observed
                # global Home tab is a legitimate route to Search regardless
                # of whether a variant labels every profile header element.
                home=self._navigation_tab(ui,('home',),(0,820,320,1000))
                if home:ui,_=home
            if not _search_field(ui):
                # A native Search transition can land on a suggestion
                # destination rather than the editable search surface.
                # Reobserve the actual new window's Search control, not
                # an old tap or an indefinitely waiting unrelated screen.
                attempted=set()
                while not _search_field(ui):
                    self.check()
                    _guard(ui,search=True)
                    window=(ui.get('focusWindow') or {}).get('windowId')
                    button=_search_button(ui)
                    location=(window, tuple(button.get('bounds') or ()) if button else None)
                    if location not in attempted:
                        search_pair=self._tap(ui,button,search=True) if button else self._navigation_tab(ui,('search','search tiktok'),(0,0,1000,230))
                        if not search_pair:raise StudyUnavailable('Visible TikTok Search control unavailable')
                        attempted.add(location)
                    else:
                        search_pair=self._read(newer=True)
                    ui,_=search_pair
                    if ui['package'] not in PACKAGES:
                        raise StudyUnavailable('Android left TikTok while opening Search')
        field = _search_field(ui)
        if not field.get('focused'):
            ui, _ = self._wait(self._tap(ui, field, search=True),
                               lambda v: _search_field(v) and _search_field(v).get('focused'), search=True)
        editor = android.observed_editor(ui)
        if not editor:
            raise StudyUnavailable('TikTok search field has no native identity')

        def entered(v):
            current = android.observed_editor(v)
            return (current and current['id'] == editor['id'] and current['window'] == editor['window']
                    and current['existingText'] == handle)

        if not entered(ui):
            ui, _ = self._wait(self._send(ui, 'query', text=handle, search=True), entered, search=True)

        def users(v):
            if any(_label(n) in ('no results', 'no results found', 'no users found') for n in v['nodes']):
                raise StudyUnavailable('TikTok found no matching account')
            if (not any(n['y'] < 230 and _label(n) == handle for n in v['nodes'])
                    or not any(_label(n) in ('top', 'search results') for n in v['nodes'])):
                return None
            return _one(n for n in v['nodes'] if n['y'] < 350 and _label(n) in ('users', 'accounts'))

        def matching(v):
            tab = users(v)
            # Native labels may expose a result but omit the selected Users
            # state or split the username from its actionable row.
            actions = ('follow', 'following', 'friends', 'message', 'remove', 'requested',
                       'unfollow', 'share', 'repost', 'like', 'send', 'post', 'subscribe')
            if tab and _selected(tab):
                node=_one(n for n in v['nodes'] if n['y'] > tab['y'] and n['x'] < 670
                          and not n.get('editable') and _label(n) in (handle, handle[1:])
                          and _label(n) not in actions)
                if node:return dict(node=node)
            if not self.last_pair or self.last_pair[:2]!=(v.get('view'),v.get('capturedAt')):return None
            regions=[r for r in v.get('scrollRegions',()) if 'recyclerview' in str(r.get('label','')).casefold() and r.get('bounds')]
            region=_one(regions)
            if not region:return None
            left,top,right,bottom=region['bounds']
            rows=self._menu_ocr_rows((v,self.last_pair[2]))
            # Exact query above the measured result list, actual Users
            # control, and unique exact username inside its native bounds.
            # No social control can become a result target.
            query=any(r.get('bounds') and r['bounds'][3]<=top and _label(r).lstrip('< ').strip()==handle for r in rows)
            visible_tab=tab or _one(r for r in rows if r.get('bounds') and r['bounds'][3]<=top and _label(r) in ('users','accounts'))
            if not (query and visible_tab):return None
            row=_one(r for r in rows if r.get('bounds') and left<=r['x']<=right and top<=r['y']<=bottom
                     and _label(r) in (handle,handle[1:]) and _label(r) not in actions)
            if not row:return None
            x1,y1,x2,y2=row['bounds']
            return dict(point=dict(x=row['x'],y=row['y']),box=dict(x1=x1/1000,y1=y1/1000,x2=x2/1000,y2=y2/1000))

        # Only tap an explicit Search action. A generic keyboard Enter could send text.
        pair = self._wait(self._tap(ui, _search_button(ui), search=True), lambda v:users(v) or matching(v), search=True)
        tab = users(pair[0])
        if tab and not _selected(tab) and not matching(pair[0]):
            pair = self._tap(pair[0], tab, search=True)
        ui, _ = self._wait(pair, matching, search=True, error='No unique exact TikTok username in Users results')
        chosen=matching(ui)
        if chosen.get('node') is not None:
            opened=self._tap(ui,chosen['node'],search=True)
        else:
            opened=self._send(ui,'tap',search=True,visual_navigation=True,visual_boxes=[chosen['box']],**chosen['point'])
        pair = self._wait(opened, _header, search=True,
                          private_profile=handle if relationship else None)
        if _header(pair[0]) != handle:
            raise StudyUnavailable('Opened TikTok account does not match the requested username')
        return pair

    def ensure_follow(self, handle, added):
        """Only owner-created nominations reach this path; observe before acting."""
        from tiktok_study import follow_request
        w=self.service.world
        with w.lock:
            self.check()
            auth=follow_request(w.db,handle,added)
            if not auth:raise StudyUnavailable('Explicit nomination unavailable')
        pair=self._requested_profile(handle,relationship=True)
        relation,node=_relationship(pair[0],handle)
        if not relation:raise StudyUnavailable('Profile relationship unavailable')
        def observed(ui,status):
            with w.lock,w.db:
                self.check()
                if not follow_request(w.db,handle,added):
                    raise StudyUnavailable('Explicit nomination removed')
                w.db.execute("""UPDATE tiktok_study_follow_requests SET status=?,account=?,observed=?,frame=?,bridge=?,
                                used=CASE WHEN ? IN ('following','requested','mutual') THEN 1 ELSE used END
                                WHERE handle=? AND added=?""",
                             (status,self.account,ui['capturedAt'],ui['frameSequence'],ui['bridgeInstance'],status,handle,added))
            return status
        # A verified existing Following, Friends or Requested never issues
        # input. After an uncertain issue, re-observe only; no automatic retry.
        if relation!='not-following' or auth[0] is not None or auth[2]:
            return observed(pair[0],relation)
        data=_relationship_point(pair[0],node)
        visual=None
        if data is None:
            stats=_following(pair[0])
            if stats:
                # Only the exact verified profile's header relationship area;
                # list rows elsewhere cannot become this owner-granted Follow.
                visual=self._visible_navigation(pair[0],(_label(node),),
                         (0,stats['y'],1000,550),return_box=True)
                if visual:data=_relationship_point(pair[0],node,visual=visual)
        if data is None:
            raise StudyUnavailable('Exact Follow label has no unique measured native or visible hit')
        observed(pair[0],relation)
        nomination=dict(handle=handle,added=added,account=self.account,visual=visual)
        pair=self._send(pair[0],'tap',owner_follow=nomination,**data)
        pair=self._wait(pair,lambda v:_relationship(v,handle)[0] in ('following','requested','mutual'),
                        private_profile=handle,error='Follow input outcome not verified')
        return observed(pair[0],_relationship(pair[0],handle)[0])

    @staticmethod
    def _photo_page(ui):
        for node in ui['nodes']:
            label=_label(node)
            m=re.fullmatch(r'(?:photo|image|slide)\s+(\d+)\s*(?:of|/)\s*(\d+)',label)
            if m:return int(m[1]),int(m[2])
        return None

    def _photo_post(self,pair,key):
        """Positive actual photo-format label, never infer a video ended
        from a stationary frame. Preserve the visible image(s) as content."""
        ui,frame=pair
        explicit=any(re.fullmatch(r'photo(?: mode| post)?',_label(n)) for n in ui['nodes'])
        page=self._photo_page(ui)
        horizontal=[r for r in ui.get('scrollRegions',[]) if set(r.get('nativeActions',()))&{'left','right'}]
        if not explicit and not page:
            # Actual TikTok exposes a visible Photo format badge but may
            # omit it from accessibility. Local OCR reads that exact label
            # from the paired image; no saved screen coordinate.
            explicit=bool(self._visible_navigation(ui,('photo','photo mode','photo post'),(0,0,1000,1000),return_box=True))
        if not explicit and not page:return None
        # When actual native photo pager is present, traverse its observed
        # pages. Do not swipe a vertical player/feed for an imagined slide.
        frames=[];texts=[];seen=set();current=pair
        while True:
            ui,frame=current
            ident=_movie(ui)
            if not ident:raise StudyUnavailable('Photo post identity changed')
            page=self._photo_page(ui)
            signature=(page,hashlib.sha256(frame).digest())
            if signature not in seen:
                seen.add(signature);frames.append(_url(frame));texts.append(dict(frame=len(frames)-1,text=ident[1]))
            regions=[r for r in ui.get('scrollRegions',[]) if set(r.get('nativeActions',()))&{'left','right'}]
            # The actual horizontal pager or visible page index owns slide
            # continuation; no estimated video time or synthetic frame.
            if page and page[0]>=page[1]:break
            if not regions:break
            region=regions[0];actions=set(region.get('nativeActions',()))
            if 'right' not in actions and 'left' not in actions:break
            left,top,right,bottom=region['bounds'];y=(top+bottom)//2
            if right<=left:break
            # Android next photo is the actual leftward drag over the
            # measured horizontal media pager.
            later=self._send(ui,'swipe',x=right-1,y=y,x2=left+1,y2=y)
            if self._photo_page(later[0])==page and later[1]==frame:break
            current=later
        return current[0],dict(key=key,text=texts[0]['text'],frames=frames,visibleTextSamples=texts,
           mediaLabels=_player_media_labels(current[0]),playback='authored photo post',audio=dict(status='not-applicable'))

    @staticmethod
    def _joined_menu_rows(rows):
        """Reconstruct measured vertically split labels in the same button."""
        normalized=lambda x:' '.join(str(x).casefold().split())
        source=[(normalized(n.get('label','')),n.get('bounds')) for n in rows]
        source=[(t,b) for t,b in source if t and isinstance(b,(list,tuple)) and len(b)==4]
        result=list(source)
        for t,b in source:
            for u,c in source:
                # Two text lines belonging to one measured control must
                # align horizontally and be adjacent within their actual
                # line heights, not arbitrary concatenation across columns.
                if b[3]<=c[1] and c[1]-b[3]<=max(b[3]-b[1],c[3]-c[1]) and max(b[0],c[0])<min(b[2],c[2]):
                    result.append((t+' '+u,[min(b[0],c[0]),b[1],max(b[2],c[2]),c[3]]))
        return result

    def _menu_ocr_rows(self,pair):
        import tiktok_study_notes as notes
        frame=pair[1];key=hashlib.sha256(frame).digest()
        cached=getattr(self,'_menu_ocr_cache',None)
        if cached and cached[0]==key:return cached[1]
        rows=notes._comment_ocr({'frame':_url(frame)})
        self._menu_ocr_cache=(key,rows)
        return rows

    def _menu_action(self,pair,labels,*,prefer_visual=False):
        ui,frame=pair
        import tiktok_study_notes as notes
        desired={' '.join(s.casefold().split()) for s in labels}
        nodes=[n for n in ui['nodes'] if ' '.join(_label(n).split()) in desired and not n.get('editable')]
        native=(dict(node=nodes[0],label=' '.join(_label(nodes[0]).split())) if len(nodes)==1 and len(' '.join(_label(nodes[0]).split()).split())==max(len(x.split()) for x in desired) else None)
        if native and not prefer_visual:return native
        # Some real accessibility providers expose a generic parent and
        # separate drawn label lines; bind the unique measured on-screen
        # phrase and its actual local parent/hit region.
        rows=self._joined_menu_rows(self._menu_ocr_rows(pair))
        matching=[(t,b) for t,b in rows if t in desired]
        if not matching:return native
        words=max(len(t.split()) for t,b in matching)
        hits=[(label,bounds) for label,bounds in matching if len(label.split())==words]
        if len(hits)!=1:return native
        label,(l,t,r,b)=hits[0]
        return dict(label=label,point={'x':round((l+r)/2),'y':round((t+b)/2)},
                    box={'x1':l/1000,'y1':t/1000,'x2':r/1000,'y2':b/1000})

    def _tap_menu_action(self,pair,action,labels):
        # A predispatch proof rejection means this native action never ran.
        # Reobserve and bind the same actual visible menu item, rather than
        # treating a changed surrounding control as unsupported speed/save.
        # Never repeat a dispatched action on an uncertain native receipt.
        ui,_=pair
        exact=action.get('label') or (' '.join(_label(action['node']).split()) if action.get('node') is not None else None)
        def tap(current,chosen):
            if chosen.get('node') is not None:
                targets={' '.join(s.casefold().split()) for s in labels}
                return self._tap_public_readonly(current,chosen['node'],lambda n:' '.join(_label(n).split()) in targets)
            import phone_control as android
            point=chosen['point'];hit=android.control(current,'tap',point)
            if hit and hit.get('editable'):raise StudyUnavailable('Measured menu target overlaps an editor')
            return self._send(current,'tap',visual_navigation=True,visual_boxes=[chosen['box']],**point)
        try:
            return tap(ui,action)
        except NavigationReobserve:
            if not exact:raise
            fresh=self._read(newer=True)
            share,speed,_,_=self._media_sheet(fresh)
            if fresh[0].get('package')!=ui.get('package') or not (share or speed):raise
            # If native semantic proof failed, the actual uniquely measured
            # same OCR label may support its own local visual proof. Do not
            # substitute a coordinate or choose a different menu option.
            rebound=self._menu_action(fresh,(exact,),prefer_visual=action.get('node') is not None)
            if not rebound:raise
            print('Room study reobserved native menu action: '+exact,flush=True)
            return tap(fresh[0],rebound)

    def _media_sheet(self,pair):
        """Actual share/speed drawer labels, including native omissions."""
        ui,frame=pair
        import tiktok_study_notes as notes
        labels={_label(n) for n in ui['nodes']}
        ocr=self._menu_ocr_rows(pair)
        visible={_label(n) for n in ocr}|{t for t,_ in self._joined_menu_rows(ocr)}
        all_labels=labels|visible
        share=any(re.fullmatch(r'(?:send to|share to|share with|copy link|share as gif)',x) for x in all_labels)
        hold_hint=any('press and hold a post' in x and 'playback speed' in x for x in all_labels)
        speed=bool(self._playback_speed_node(ui,1) and self._playback_speed_node(ui,2) or ('playback speed' in all_labels and ('normal' in all_labels or 'report' in all_labels or 'captions' in all_labels)))
        return share,speed,hold_hint,visible

    def _restore_movie(self,pair,identity):
        while True:
            ui,frame=pair
            share,speed,hint,_=self._media_sheet(pair)
            if hint:self._study_hold_hint=True
            if not (share or speed):
                actual=_movie(ui)
                if not actual or actual[0]!=identity:raise StudyUnavailable('Original authored player not restored after native media menu')
                return pair
            # Bind native Back to an actual visible modal title/action,
            # not changing video pixels behind it. Prefer native semantic
            # labels; measured static OCR geometry is also valid.
            anchor=self._menu_action(pair,('playback speed','share with','send to','share to','copy link','report','captions'))
            # Multiple menu actions can be present. Choose one distinctive
            # exact observed anchor instead of requiring all to be unique.
            if anchor is None:
                for title in ('playback speed','share with','send to','share to','copy link','report','captions'):
                    anchor=self._menu_action(pair,(title,))
                    if anchor:break
            node=anchor.get('node') if anchor else None
            box=anchor.get('box') if anchor else None
            if node and node.get('bounds'):
                l,t,r,b=node['bounds'];box=dict(x1=l/1000,y1=t/1000,x2=r/1000,y2=b/1000)
            try:
                pair=self._send(ui,'back',visual_navigation=bool(box),visual_boxes=[box] if box else (),
                                semantic_navigation=node)
            except StudyUnavailable as exc:
                if not isinstance(exc,NavigationReobserve):raise
                # The rejected input never executed. Reobserve before
                # deciding whether the exact actual modal is still open.
                pair=self._read(newer=True)


    def _hold_media_point(self,ui):
        from android import interaction_proof
        measured={}
        binding=interaction_proof.media_hold_binding(ui,diagnostic=measured)
        print('Room study native media hold candidate: '+json.dumps(measured),flush=True)
        return binding[0] if binding else None

    @staticmethod
    def _saved_audio_eligible(ui):
        # Named tracks are deliberately not acquired from an external
        # source. Original sound or no named track leaves ordinary video
        # analysis available; speech classification excludes music/singing.
        for label in _player_media_labels(ui):
            name=str(label).casefold()
            if re.search(r'\b(?:sound|music|audio)\b',name) and 'original sound' not in name:
                return False
        return True

    def _try_native_saved_video(self,pair,key):
        import tiktok_study_audio as audio
        import tempfile,shutil
        ui,frame=pair;identity,text=_movie(ui)
        if not self._saved_audio_eligible(ui):return pair,None
        try:storage=audio.NativeSavedVideo(self.service,ui,self.check)
        except (OSError,ValueError,KeyError,subprocess.SubprocessError):return pair,None
        try:storage.bind_attempt(key,identity)
        except (OSError,ValueError):return pair,None
        share=lambda n:bool(re.fullmatch(r'(?:share|share video|share this video)',_label(n)))
        # Match the actual existing paired observation cadence, not a
        # frame budget. The saved file is decoded locally.
        previous=ui;fresh=self._read(newer=True)
        if not _movie(fresh[0]) or _movie(fresh[0])[0]!=identity:return fresh,None
        pair=fresh;ui,frame=pair
        elapsed=ui['capturedAt']-previous['capturedAt'];sequences=ui['frameSequence']-previous['frameSequence']
        rate=getattr(self,'_study_capture_rate',None) or (sequences/elapsed if elapsed>0 and sequences>0 else None)
        if rate is None:return pair,None
        recovered=storage.recover_ready()
        if recovered is not None:
            return self._prepare_native_saved_video(pair,key,storage,recovered,time.time(),rate)
        if storage.attempt and not storage.attempt.get("notStarted"):
            # An exact item-specific acquisition intent already existed.
            # It may have dispatched or lost its receipt. Never repeat Save
            # merely because its MediaStore row was not yet bound.
            storage.before={int(k):None for k in storage.attempt.get("before",())}
            if storage.attempt.get("row") is not None:return pair,None
            if storage.attempt.get("dispatched"):
                while True:
                    self.check()
                    rows={k:v for k,v in storage.rows().items() if k not in storage.before}
                    if len(rows)!=1:break
                    candidate,(pending,size)=next(iter(rows.items()))
                    if not pending and size>0:
                        return self._prepare_native_saved_video(pair,key,storage,candidate,storage.attempt["started"],rate)
                    if not pending:break
                    pair=self._read(newer=True)
                    current_movie=_movie(pair[0])
                    if not current_movie or current_movie[0]!=identity:return pair,None
            # No positive acquired row, or uncertain ownership: normal
            # playback can proceed while the exact journal stays intact.
            return pair,None
        point=self._hold_media_point(ui)
        if point:
            try:pair=self._send(ui,'hold',visual_navigation=True,media_hold=True,**point)
            except StudyUnavailable as exc:
                if not isinstance(exc,NavigationReobserve):raise
                return self._read(newer=True),None
            pair=self._read(newer=True)
        else:
            share_node=_one(n for n in ui['nodes'] if share(n))
            if not share_node:return pair,None
            try:pair=self._tap_public_readonly(ui,share_node,share)
            except StudyUnavailable as exc:
                if not isinstance(exc,NavigationReobserve):raise
                return self._read(newer=True),None
            pair=self._read(newer=True)
        ui,frame=pair
        sheet,menu,hint,visible=self._media_sheet(pair)
        if hint:self._study_hold_hint=True
        labels=('save video','download video','download')
        action=self._menu_action(pair,labels)
        if not action or not (sheet or menu) or not any(x in visible for x in labels):
            return self._restore_movie(pair,identity),None
        started=time.time();self._study_operation('saving creator-enabled native video')
        storage.attempt=None;storage.write_attempt(started=started)
        try:pair=self._tap_menu_action(pair,action,labels)
        except StudyUnavailable as exc:
            if getattr(exc,"before_dispatch",False):
                storage.write_attempt(notStarted=True)
            if not isinstance(exc,NavigationReobserve):raise
            return self._restore_movie(self._read(newer=True),identity),None
        storage.write_attempt(dispatched=True)
        key_id=None
        try:
            while True:
                self.check()
                key_id=storage.new_ready()
                if key_id is not None:break
                ui,frame=pair
                # Wait only for actual native download progress or a
                # MediaStore row in flight, never an invented success.
                new_rows={k:v for k,v in storage.rows().items() if k not in storage.before}
                if len(new_rows)>1:break
                pending=bool(new_rows)
                saving=any(re.search(r'\b(?:saving|downloading)\b',_label(n)) for n in ui['nodes'])
                if not pending and not saving:break
                pair=self._read(newer=True)
            if key_id is None:
                if not _movie(pair[0]) or _movie(pair[0])[0]!=identity:pair=self._send(pair[0],'back')
                if not _movie(pair[0]) or _movie(pair[0])[0]!=identity:raise StudyUnavailable('Original player changed after native save')
                return pair,None
            if not _movie(pair[0]) or _movie(pair[0])[0]!=identity:pair=self._send(pair[0],'back')
            if not _movie(pair[0]) or _movie(pair[0])[0]!=identity:raise StudyUnavailable('Original player changed after native save')
            return self._prepare_native_saved_video(pair,key,storage,key_id,started,rate)
        except (OSError,ValueError,subprocess.SubprocessError) as exc:
            print('Room study native save acquisition unavailable: '+type(exc).__name__,flush=True)
            return pair,None

    def _prepare_native_saved_video(self,pair,key,storage,key_id,started,rate):
        import tiktok_study_audio as audio
        import tempfile,shutil
        identity,text=_movie(pair[0])
        try:
            receipt=storage.record_ready(key_id)
            self._study_native_saved_receipt=receipt
            with tempfile.TemporaryDirectory(prefix='room-study-native-save-') as t:
                from pathlib import Path
                dest=Path(t)/'video.mp4';storage.read(key_id,dest)
                duration,middle,pcm=audio.inspect_saved_video(dest,self.check)
                self._study_operation('processing locally saved authored video')
                # Read the original decoded video imagery without the app's
                # chrome. The same actual device observation rate is
                # sufficient to preserve existing temporal text fidelity.
                ffmpeg=shutil.which('ffmpeg') or '/opt/homebrew/bin/ffmpeg'
                outdir=Path(t)/'frames';outdir.mkdir()
                subprocess.run([ffmpeg,'-hide_banner','-loglevel','error','-i',str(dest),'-map','0:v:0',
                                '-vf',f'fps={rate}','-q:v','2',str(outdir/'frame-%09d.jpg')],
                               capture_output=True,check=True)
                files=sorted(outdir.glob('frame-*.jpg'))
                frames=[(i/rate,f.read_bytes()) for i,f in enumerate(files)]
                if not frames:raise ValueError('No saved video OCR frames')
                rows=_keyframe_text_observations(frames,{},self.check,preserve_spelling=True)
                whole=_whole_clip_text(frames,{},rows)
                midpoint_rows=_keyframe_text_observations([(duration/2,middle)],{},self.check,preserve_spelling=True)
                capture_id=hashlib.sha256(repr((key,identity,self.bridge,self.session)).encode()).hexdigest()
                ended=time.time()
                received=(dict(pcm=pcm,started=started,ended=ended,identity=capture_id,
                               timing='native saved file media timestamps',source='creator-enabled-native-save/local-asr') if pcm else None)
                print('Room study native save: duration=%.3f preparedSeconds=%.3f OCRFrames=%d selected=1'%(duration,ended-started,len(frames)),flush=True)
                return pair,dict(key=key,text=text,frames=[_url(middle)],visibleTextSamples=[],
                    ocrSamples=[dict(frame=0,text=midpoint_rows[0])],wholeClipText=whole,
                    mediaLabels=_player_media_labels(pair[0]),audio=dict(status='unavailable'),
                    _audioCapture=received,audioIdentity=capture_id,audioClipEnd=ended,
                    playback='creator-enabled native Save video',watchedSeconds=duration,capturedAt=started,_nativeSavedReceipt=receipt)
        except (OSError,ValueError,subprocess.SubprocessError) as exc:
            print('Room study native save preparation unavailable: '+type(exc).__name__,flush=True)
            return pair,None

    @staticmethod
    def _playback_speed_node(ui, speed):
        choice=rf'{speed}(?:\.0)?\s*[x×]' if speed!=1 else r'(?:normal|1(?:\.0)?\s*[x×])'
        pattern=rf'(?:playback speed[: ]+)?{choice}(?:\s*[,·-]?\s*(?:selected|checked))?'
        return _one(n for n in ui['nodes'] if re.fullmatch(pattern,_label(n)))

    @staticmethod
    def _speed_selected(node):
        return bool(node and (node.get('selected') or node.get('checked')
                             or re.search(r'\b(?:selected|checked)$',_label(node))))

    @staticmethod
    def _speed_labels(speed):
        return ('normal','1x','1.0x','1×','1.0×') if speed==1 else (f'{speed}x',f'{speed}.0x',f'{speed}×',f'{speed}.0×')

    def _speed_options(self,pair):
        ui,_=pair
        if not self._menu_action(pair,('playback speed',)):return False
        if self._playback_speed_node(ui,1) and self._playback_speed_node(ui,2):return True
        return bool(self._menu_action(pair,self._speed_labels(1)) and self._menu_action(pair,self._speed_labels(2)))

    def _speed_selected_in_pair(self,pair,speed):
        ui,frame=pair;node=self._playback_speed_node(ui,speed)
        if self._speed_selected(node):return True
        # Native submenu's actual selected checkmark appears in the right
        # side of one speed row. Derive the selected color signal from the
        # other actual rows of this same menu, not a hardcoded color/style.
        import tiktok_study_notes as notes
        rows=self._menu_ocr_rows(pair)
        labels={' '.join(_label(n).split()):n.get('bounds') for n in rows}
        if 'playback speed' not in labels:return False
        options={n:b for n,b in labels.items() if re.fullmatch(r'(?:normal|[\d.]+[x×])',n) and b}
        desired=[n for n in options if n in self._speed_labels(speed)]
        if len(desired)!=1 or len(options)<2:return False
        with Image.open(io.BytesIO(frame)) as image:
            image=image.convert('RGB')
            height=min(b[3]-b[1] for b in options.values())
            centers=sorted((b[1]+b[3])/2 for b in options.values())
            if len(centers)>1:height=min(y-x for x,y in zip(centers,centers[1:]))/2
            # The observed checkmark is aligned with the actual menu rows,
            # beyond all option text. Compare identical right-side bands.
            right=max(b[2] for b in options.values());start=(right+1000)/2
            chroma={}
            for name,b in options.items():
                y=(b[1]+b[3])/2
                band=image.crop((round(start*image.width/1000),round((y-height/2)*image.height/1000),
                                 image.width,round((y+height/2)*image.height/1000)))
                chroma[name]=sum(max(rgb)-min(rgb) for rgb in band.getdata())
        value=chroma.get(desired[0],0)
        return bool(value>sum(v for name,v in chroma.items() if name!=desired[0]))

    def _speed_menu(self,pair,identity):
        # Only the current paired observation can bind the next native
        # gesture. Previous menu inspection may already have advanced it.
        ui,frame=pair
        if not self.last_pair or self.last_pair[:2]!=(ui.get('view'),ui.get('capturedAt')):
            pair=self._read();ui,frame=pair
        def open_heading(current,heading):
            # Native tap ACK is not the submenu's selected-state readback.
            # Observe the next actual paired frame after the transition.
            self._tap_menu_action(current,heading,('playback speed','speed'))
            return self._read(newer=True)
        if self._speed_options(pair):return pair
        # If already inside the actual native hold menu, use its visible
        # measured label. Some builds draw that phrase across two lines.
        sheet,speed,_,_=self._media_sheet(pair)
        heading=self._menu_action(pair,('playback speed','speed')) if sheet or speed else None
        if heading:return open_heading(pair,heading)
        point=self._hold_media_point(ui)
        if point:
            try:menu=self._send(ui,'hold',visual_navigation=True,media_hold=True,**point)
            except StudyUnavailable as exc:
                if not isinstance(exc,NavigationReobserve):raise
                return None
            menu=self._read(newer=True)
            if self._speed_options(menu):return menu
            heading=self._menu_action(menu,('playback speed','speed'))
            if heading:return open_heading(menu,heading)
            print('Room study native speed heading unavailable after observed hold',flush=True)
            self._restore_movie(menu,identity)
            return None
        return None

    @staticmethod
    def _playhead_sample(pair):
        ui,frame=pair
        for n in ui['nodes']:
            m=re.fullmatch(r'(?:playback |video )?(?:progress[,:]? )?(\d+):([0-5]\d)\s*(?:/|of)\s*(\d+):([0-5]\d)',_label(n))
            if m:
                phase=int(m[1])*60+int(m[2]);total=int(m[3])*60+int(m[4])
                if total and 0<=phase<=total:return (ui['capturedAt'],phase,total,1.,'seconds')
        clock=_visual_seek_clock(ui,frame)
        if clock:
            region=_one(r for r in ui.get('scrollRegions',()) if str(r.get('label','')).casefold()=='seekbar')
            if region and region.get('bounds'):
                width=(region['bounds'][2]-region['bounds'][0])*ui.get('width',0)/1000
                if width>0:
                    # Same actual native-track spatial precision used by
                    # the two-row visual boundary estimator.
                    error=max(1.,1000*max(1,round(width*.003))/width)
                    return (ui['capturedAt'],clock[0],clock[1],error,'fraction')
        return None

    def _measure_playhead(self,pair,identity):
        first=self._playhead_sample(pair)
        if first is None:return pair,None
        latest=self._read(newer=True);second=self._playhead_sample(latest)
        actual=_movie(latest[0])
        if not actual or actual[0]!=identity or second is None or second[2:]!=first[2:]:return latest,None
        elapsed=second[0]-first[0];advance=(second[1]-first[1])%first[2]
        if elapsed<=0 or advance>first[2]/2:return latest,None
        # Eight source-resolution units of motion bound the relative
        # slope uncertainty to 25% from both endpoint errors, enough
        # to distinguish a doubled slope from normal.
        # For absolute media seconds the measurement window is derived from
        # that exact time quantization; for normalized seek positions it
        # follows the actual observed motion rather than a fixed timeout.
        if first[4]=='seconds':
            if first[2]<=8*first[3]:return latest,None
            window=8*first[3]
        else:
            # A normalized seekbar may not advance on every physical
            # frame. Observe its own measured quantization window rather
            # than assuming a still first sample means no clock.
            limit=elapsed*max(2.,8*first[3])
            while not advance and elapsed<limit:
                latest=self._read(newer=True);second=self._playhead_sample(latest);actual=_movie(latest[0])
                if not actual or actual[0]!=identity or second is None or second[2:]!=first[2:]:return latest,None
                elapsed=second[0]-first[0];advance=(second[1]-first[1])%first[2]
                if advance>first[2]/2:return latest,None
            if not advance:return latest,None
            window=elapsed*8*first[3]/advance
        previous=second;distance=advance
        while elapsed<window and distance<8*first[3]:
            current_pair=self._read(newer=True);current=self._playhead_sample(current_pair);actual=_movie(current_pair[0])
            if not actual or actual[0]!=identity or current is None or current[2:]!=first[2:]:return current_pair,None
            step=(current[1]-previous[1])%first[2]
            if step>first[2]/2:return current_pair,None
            distance+=step;previous=current;latest=current_pair;elapsed=current[0]-first[0]
        if not elapsed or distance<=2*first[3]:return latest,None
        return latest,(max(0.,distance-2*first[3])/elapsed,(distance+2*first[3])/elapsed,first[4],first[2])

    @staticmethod
    def _double_slope_verified(measured,baseline):
        if not measured:return False
        lo,hi,kind,total=measured
        if kind=='seconds':return lo>1 and lo<=2<=hi
        if not baseline or baseline[2:]!=(kind,total) or baseline[0]<=0:return False
        return lo/baseline[1]>1 and lo/baseline[1]<=2<=hi/baseline[0]

    def _confirmed_speed_menu(self,pair,identity):
        # A successful speed tap may have closed the menu, or a following
        # heading tap may still be animating. Reobserve the live submenu
        # rather than reusing the stale player captured before it opened.
        latest=self._read()
        if self._speed_options(latest):return latest
        menu=self._speed_menu(latest,identity)
        if menu is not None:
            latest=self._read(newer=True)
            if self._speed_options(latest):return latest
        else:
            latest=self._read()
            if self._speed_options(latest):return latest
        return None

    def _restore_normal_speed(self,pair,identity):
        menu=self._confirmed_speed_menu(pair,identity)
        if menu is None:raise StudyUnavailable('Native normal playback rate cannot be restored after speed selection')
        one=self._menu_action(menu,self._speed_labels(1))
        if not one:raise StudyUnavailable('Native Normal playback option unavailable')
        if not self._speed_selected_in_pair(menu,1):
            selected=self._tap_menu_action(menu,one,self._speed_labels(1))
            menu=self._confirmed_speed_menu(selected,identity)
            if not menu or not self._speed_selected_in_pair(menu,1):
                raise StudyUnavailable('Native normal playback rate restoration not verified')
        self._study_pending_speed=False
        return self._restore_movie(menu,identity)

    def _observed_playback_speed(self,pair):
        """Use only a selected native speed and independently measured media slope."""
        ui,frame=pair;identity=_movie(ui)[0]
        # A normal baseline is useful only when this native menu later
        # confirms the original 1x selection.
        pair,baseline=self._measure_playhead(pair,identity)
        menu=self._speed_menu(pair,identity)
        if menu is None:
            latest=self._read()
            if not _movie(latest[0]) or _movie(latest[0])[0]!=identity:raise StudyUnavailable('Original video changed during speed inspection')
            return latest,1
        ui,_=menu
        two=self._menu_action(menu,self._speed_labels(2))
        one=self._menu_action(menu,self._speed_labels(1))
        selected_two=self._speed_selected_in_pair(menu,2)
        selected_one=self._speed_selected_in_pair(menu,1)
        if not two or not one or not (selected_two or selected_one):
            return self._restore_movie(menu,identity),1
        qualified=getattr(self.service,'tiktok_study_speed_qualification',None)==(self.bridge,self.session,ui['package'])
        if selected_two:
            self._study_pending_speed=True
            baseline=None
            restored=self._restore_movie(menu,identity)
        else:
            self._study_pending_speed=True
            chosen=self._tap_menu_action(menu,two,self._speed_labels(2))
            confirm=self._confirmed_speed_menu(chosen,identity)
            if confirm is None:
                # This does not establish Normal, and the requested 2x
                # action may have already executed. Do not reset based on
                # a stale player; recover actual native selected state.
                raise NavigationReobserve('Native playback speed selection needs current menu readback')
            if self._speed_selected_in_pair(confirm,2):
                restored=self._restore_movie(confirm,identity)
            elif self._speed_selected_in_pair(confirm,1):
                self._study_pending_speed=False
                return self._restore_movie(confirm,identity),1
            else:
                raise NavigationReobserve('Native playback speed selected state needs reobservation')
        restored,measured=self._measure_playhead(restored,identity)
        if self._double_slope_verified(measured,baseline):
            self.service.tiktok_study_speed_qualification=(self.bridge,self.session,restored[0]['package'])
            print('Room study verified playback slope: normal=%s accelerated=%s'%(baseline,measured),flush=True)
            return restored,2
        # A genuinely selected native 2x is sufficient for the requested
        # accelerated playback even if this particular video has no clock.
        # A measured contradiction is different: return to actual Normal.
        contradictory=False
        if measured:
            lo,hi,kind,total=measured
            if kind=='seconds':contradictory=not (lo<=2<=hi)
            elif baseline and baseline[2:]==(kind,total) and baseline[0]>0:
                contradictory=not (lo/baseline[1]<=2<=hi/baseline[0])
        if contradictory:
            print('Room study native speed contradicted by measured clock; restoring Normal',flush=True)
            return self._restore_normal_speed(restored,identity),1
        print('Room study actual native 2x selected; independent slope unavailable or inconclusive',flush=True)
        return restored,2


    def _watch(self, pair, key):
        self._study_pending_speed=False
        self._study_native_saved_receipt=None
        import tiktok_study_audio as audio
        ui, frame = self._wait(pair, _movie)
        self._study_operation('observing authored post')
        # A photo is explicitly a different real post format, not a
        # stalled/shortened video. No arbitrary playback deadline.
        if _clock(ui) is None and _visual_seek_clock(ui,frame) is None:
            photo=self._photo_post((ui,frame),key)
            if photo:return photo
        # Speed inspection is a native read-only navigation operation. Keep
        # the full clip audio/visual observations after the chosen speed.
        (ui,frame),saved=self._try_native_saved_video((ui,frame),key)
        if saved is not None:return ui,saved
        try:(ui,frame),speed=self._observed_playback_speed((ui,frame))
        except NavigationReobserve:
            original=_movie(ui)[0]
            latest=self._read()
            if getattr(self,'_study_pending_speed',False):
                confirm=self._confirmed_speed_menu(latest,original)
                if confirm is None:raise
                if self._speed_selected_in_pair(confirm,2):speed=2
                elif self._speed_selected_in_pair(confirm,1):speed=1
                else:raise
                ui,frame=self._restore_movie(confirm,original)
                if speed==2:
                    (ui,frame),measured=self._measure_playhead((ui,frame),original)
                    if measured and measured[2]=='seconds' and not measured[0]<=2<=measured[1]:
                        (ui,frame),speed=self._restore_normal_speed((ui,frame),original),1
                self._study_pending_speed=False
                print('Room study reobserved selected native playback rate: %d'%speed,flush=True)
            else:
                # No pending speed selection; observe original actual player.
                ui,frame=self._restore_movie(latest,original)
                speed=1
        identity, text = _movie(ui)
        print('Room study observed playback mode: speed=%d'%speed,flush=True)
        media_duration=None
        playback = _Playback(ui['capturedAt']); visible={};media={};controls={}
        audio_id=hashlib.sha256(repr((key,identity,self.bridge,self.session)).encode()).hexdigest()
        capture=audio.start_for_study(self.service,ui,audio_id)
        ocr=None
        try:
            ocr=_PlaybackOCR()
            while True:
                self.check()
                _guard(ui)
                movie = _movie(ui)
                if ui['package'] not in PACKAGES or not movie or movie[0] != identity:
                    raise StudyUnavailable('Player identity changed')
                stamp=ui['capturedAt']
                for n in ui['nodes']:
                    clock_match=re.fullmatch(r'(?:playback |video )?(?:progress[,:]? )?(\d+):([0-5]\d)\s*(?:/|of)\s*(\d+):([0-5]\d)',_label(n))
                    if clock_match:
                        media_duration=int(clock_match[3])*60+int(clock_match[4]);break
                visual_clock=_visual_seek_clock(ui,frame)
                if visual_clock is not None:playback.using_visual_clock=True
                # Retain the same clock scale across momentary endpoint
                # occlusion; never mix visual fractions with native seconds.
                clock=visual_clock if playback.using_visual_clock else _clock(ui)
                evidence = playback.feed(stamp, frame, clock)
                ocr.submit(frame)
                # Retain visible text only at actually retained frames, including
                # changing captions. They are screen labels, never a transcript.
                visible[stamp]=movie[1];media[stamp]=_player_media_labels(ui)
                controls[stamp]=[dict(label=n.get('label',''),bounds=n.get('bounds')) for n in ui['nodes'] if n.get('clickable') or n.get('editable')]
                if evidence:
                    received=capture.stop(valid=True,clip_start=playback.start,clip_end=playback.last,wrap_at=getattr(playback,'wrap_at',None)) if capture else None
                    if media_duration and playback.last>playback.start:
                        elapsed=playback.last-playback.start
                        ratio=media_duration/elapsed
                        print('Room study observed playback slope: selected=%d secondsMedia=%.3f secondsWall=%.3f ratio=%.3f'%(speed,media_duration,elapsed,ratio),flush=True)
                        # Native whole-second labels have one second of
                        # endpoint uncertainty; normal rate must fit while
                        # 2x does not, before overriding the selected rate.
                        if speed==2 and abs(media_duration-elapsed)<=2 and abs(media_duration-2*elapsed)>2:
                            speed=1
                            print('Room study actual complete media cycle verified normal tempo; no correction',flush=True)
                    if received is not None:received["playbackSpeed"]=speed
                    capture=None
                    raw_count=len(playback.frames);selection_started=time.monotonic()
                    if playback.last>playback.start:self._study_capture_rate=raw_count/(playback.last-playback.start)
                    retained_media=list(dict.fromkeys(label for t,_ in playback.frames for label in media.get(t,())))
                    selection_check=getattr(self,"capture_check",None) or self.check
                    self._study_operation('processing captured playback text')
                    prepared=ocr.finish(playback.frames,selection_check)
                    print("Room study playback OCR: captured=%d reused=%d"%(len(playback.frames),sum(frame in prepared for _,frame in playback.frames)),flush=True)
                    playback.frames=playback.midpoint(visible,media,controls,selection_check,prepared)
                    print("Room study midpoint: raw=%d selected=%d wholeText=%d selectionSeconds=%.3f"%(raw_count,len(playback.frames),len(playback.whole_clip_text),time.monotonic()-selection_started),flush=True)
                    captions=[dict(frame=i,text=visible[t]) for i,(t,_) in enumerate(playback.frames) if t in visible]
                    return ui, dict(key=key, text=text, frames=[_url(jpeg) for _,jpeg in playback.frames],
                                    visibleTextSamples=captions,
                                    ocrSamples=[dict(frame=i,text=getattr(playback,"selected_ocr",{}).get(t,[])) for i,(t,_) in enumerate(playback.frames)],
                                    wholeClipText=playback.whole_clip_text,
                                    mediaLabels=retained_media,
                                    audio=dict(status='unavailable',reason='no paired digital speech source'),
                                    _audioCapture=received,audioIdentity=audio_id,audioClipEnd=playback.last,
                                    playback=evidence, playbackSpeed=speed, watchedSeconds=round(playback.last-playback.start,3),
                                    capturedAt=playback.start,_nativeSavedReceipt=self._study_native_saved_receipt)
                ui, frame = self._read(newer=True)
        finally:
            if ocr:ocr.close()
            if capture: capture.stop(valid=False)

    @staticmethod
    def _comments_panel(ui):
        labels={_label(n) for n in ui['nodes']}
        composer=any(n.get('editable') and re.search(r'\bcomment\b',n.get('hint','') or n.get('label',''),re.I) for n in ui['nodes'])
        heading=any(re.fullmatch(r'(?:[\d,.]+[km]? )?comments?(?:[., ]+[\d,.]+[km]?)?',x) for x in labels)
        close=bool(labels&{'close comments','close comments panel','dismiss','close'})
        return (heading and (composer or close or 'reply' in labels)) or (composer and close)

    @staticmethod
    def _comment_drawer_bounds(ui):
        # A public drawer is a child of the video player. Scroll only a
        # native region actually inside its measured heading/composer
        # extent, not the full-screen player/pager behind the sheet.
        headings=[n for n in ui['nodes'] if re.fullmatch(r'(?:[\d,.]+[km]? )?comments?(?:[., ]+[\d,.]+[km]?)?',_label(n))]
        close=[n for n in ui['nodes'] if _label(n) in ('close comments','close comments panel','dismiss','close')]
        editors=[n for n in ui['nodes'] if n.get('editable') and re.search(r'\bcomment\b',n.get('hint','') or n.get('label',''),re.I)]
        top_nodes=[n for n in headings+close if n.get('bounds')]
        bottom_nodes=[n for n in editors if n.get('bounds')]
        if not top_nodes:return {}
        # An actual heading/close control identifies the sheet's upper
        # edge; the actual composer identifies its lower edge if exposed.
        top=min(n['bounds'][1] for n in top_nodes)
        bottom=max((n['bounds'][3] for n in bottom_nodes),default=1000)
        return [0,top,1000,bottom]

    @staticmethod
    def _comment_list_region(ui):
        bounds=Browser._comment_drawer_bounds(ui)
        if not bounds:return {}
        _,top,_,bottom=bounds
        regions=[r for r in ui.get('scrollRegions',()) if r.get('bounds')
                 and top<=r['bounds'][1]<r['bounds'][3]<=bottom]
        return _study_list_region(dict(scrollRegions=regions))

    def _comments_unavailable(self,ui):
        if any(re.fullmatch(r'(?:comments (?:are |have been )?(?:turned off|disabled|unavailable)|no comments(?: yet)?|0 comments|comments are limited|add 1st|add first comment)',_label(n)) for n in ui['nodes']):return True
        # A native empty discussion sheet can show a generic "Comments"
        # heading and a stale forward action. Its actual explicit empty
        # message, not a blank viewport or a disabled swipe, establishes
        # that no messages exist. Bind the wording to the measured drawer
        # so unrelated authored video text cannot qualify it.
        if self._comments_panel(ui):
            region=self._comment_list_region(ui)
            if region and _comment_advertised_count(ui) in (None,0):
                rows=_comment_region_nodes(ui,region)
                if not _comment_message_actions([(_label(n),n["bounds"]) for n in rows]):
                    empty=r"(?:enjoy this post\?\s*)?be the first to comment[.!]?"
                    if any(re.fullmatch(empty,_label(n)) for n in rows):return True
                    labels=("enjoy this post? be the first to comment.",
                            "enjoy this post? be the first to comment",
                            "be the first to comment.","be the first to comment")
                    if self._visible_navigation(ui,labels,region["bounds"],return_box=True):return True
        # TikTok's actual empty discussion button reads 'Add 1st' on
        # the player. Accessibility may omit this visible label. Read
        # the unchanged full paired screen using the existing local OCR.
        if _movie(ui) and self._visible_navigation(ui,('add 1st','add first comment'),(0,0,1000,1000),return_box=True):return True
        return False

    @staticmethod
    def _reply_expander(node):
        return (not node.get('editable') and re.fullmatch(
            r'(?:(?:view|show|see|load)(?:\s+\d+)?(?:\s+more)?\s+repl(?:y|ies)(?:\s*\([\d,.]+\))?|(?:view|show|see|load)\s+[\d,.]+\s+more)',_label(node)))

    def _study_operation(self,operation):
        with self.service.world.lock:
            status=getattr(self.service,'tiktok_study_status',None)
            if isinstance(status,dict):status["operation"]=operation
        report=getattr(self,"pipeline_operation",None)
        if report:report(operation)

    @staticmethod
    def _comment_button_label(node):
        return not node.get('editable') and re.fullmatch(
            r'(?:read or add )?comments?(?:[., ]+[\d,.]+[km]?(?: comments?)?)?',_label(node))

    def _tap_public_readonly(self,ui,node,predicate):
        """Use the actual native target, preserving its measured visible label."""
        import phone_control as android
        semantic=node
        canonical=ui['nodes'][android.canonical_control_index(ui,ui['nodes'].index(node))]
        # For a passive native label the existing canonical resolver proves
        # the unique measured clickable parent, including a generic wrapper.
        # The child's exact semantics are verified again at dispatch.
        if canonical.get('clickable') and (canonical is not node or predicate(canonical)):
            point=dict(x=canonical['x'],y=canonical['y'])
            hit=android.control(ui,'tap',point)
            if hit==canonical:
                return self._send(ui,'tap',visual_navigation=True,semantic_navigation=semantic,**point)
        point=dict(x=node['x'],y=node['y'])
        hit=android.control(ui,'tap',point)
        if hit is not None and not predicate(hit):
            raise StudyUnavailable('Observed native hit is not the requested public comments control')
        return self._send(ui,'tap',visual_navigation=True,semantic_navigation=semantic,**point)

    def _public_creator_comments(self,ui,handle):
        """Read the existing authored video's public drawer; never compose/send."""
        self._study_operation('opening public comments')
        movie=_movie(ui)
        if not movie:raise StudyUnavailable('The authored video is not currently observed')
        tried=set()
        pair=self._read()
        while True:
            v,frame=pair
            # Native Save can finish its local processing long before a
            # delayed Android share drawer appears or closes. The retained
            # item belongs to the observed original player; dismiss an actual
            # media overlay from the newly paired frame, not the stale player
            # passed in before offline preparation. No replay of its video.
            share,speed,_,_=self._media_sheet(pair)
            if share or speed:
                pair=self._restore_movie(pair,movie[0]);v,frame=pair
            actual=_movie(v)
            if not actual or actual[0]!=movie[0]:
                if v.get('package') in PACKAGES:
                    raise NavigationReobserve('Original authored player needs reobservation before public comments')
                raise StudyUnavailable('Original authored player is not observed')
            if self._comments_unavailable(v):return v,[]
            candidates=[n for n in v['nodes'] if self._comment_button_label(n)]
            # Actual accessible read-or-add semantics are more specific
            # than a bare count/title but no fixed screen coordinate.
            candidates.sort(key=lambda n:(_label(n).startswith('read or add'),bool(n.get('clickable'))),reverse=True)
            pending=[n for n in candidates if (_label(n),n['x'],n['y']) not in tried]
            if not pending:raise StudyUnavailable('No remaining observed public comments navigation control')
            node=pending[0];tried.add((_label(node),node['x'],node['y']))
            try:pair=self._tap_public_readonly(v,node,self._comment_button_label)
            except StudyUnavailable as exc:
                # A changed paired target did not dispatch. Re-observe the
                # same authored player rather than repeatedly returning to
                # the profile and reopening the already captured clip.
                if 'navigation target changed; reobserve' not in str(exc):raise
                pair=self._read(newer=True)
                actual=_movie(pair[0])
                if not actual or actual[0]!=movie[0]:raise
                tried.discard((_label(node),node['x'],node['y']))
                continue
            # A real drawer can load across observations. Return through
            # the actual OS if a different screen opened, rather than
            # waiting forever for an unrelated Search result.
            while not self._comments_panel(pair[0]) and not self._comments_unavailable(pair[0]):
                current=pair[0]
                if _header(current)==handle:raise StudyUnavailable('Public comments navigation returned to the profile')
                if current['package'] not in PACKAGES:raise StudyUnavailable('Android left TikTok while opening public comments')
                if any(_label(n) in LOADING for n in current['nodes']):
                    pair=self._read(newer=True);continue
                visible=_movie(current)
                if visible and visible[0]==movie[0]:break
                pair=self._send(current,'back')
            if self._comments_unavailable(pair[0]):return pair[0],[]
            if self._comments_panel(pair[0]):break
        self._study_operation('reading public comment threads')
        frames=[];seen_views=set();expanded=set();ocr_cache={};captured_pages={}
        import tiktok_study_notes as notes
        def region(v):return self._comment_list_region(v)
        def capture_bounds(v):return (region(v) or {}).get('bounds') or self._comment_drawer_bounds(v)
        def bounded(nodes,bounds):
            if not bounds:return []
            return [n for n in nodes if isinstance(n.get("bounds"),(list,tuple)) and len(n["bounds"])==4
                    and bounds[0]<=(n["bounds"][0]+n["bounds"][2])/2<=bounds[2]
                    and bounds[1]<=(n["bounds"][1]+n["bounds"][3])/2<=bounds[3]]
        def ocr_for(pair):
            v,frame=pair;key=hashlib.sha256(frame).hexdigest()
            if key not in ocr_cache:
                self.check()
                ocr_cache[key]=notes._comment_ocr({"frame":_url(frame)})
            if key in captured_pages:captured_pages[key]["ocrNodes"]=ocr_cache[key]
            return ocr_cache[key]
        def layouts_for(pair):
            v,frame=pair;bounds=capture_bounds(v)
            native=_comment_region_nodes(v,dict(bounds=bounds))
            visible=bounded(ocr_for(pair),bounds)
            return notes._comment_layout(visible),notes._comment_layout([*native,*visible])
        def coherent(before,after):
            # Real comment text and measured geometry, not a single shared
            # resource-ID label or independent background video pixels.
            a,b=layouts_for(before);c,d=layouts_for(after)
            return bool(a and c and notes._comment_stitch([a,c])
                        or b and d and notes._comment_stitch([b,d]))
        def collect(pair):
            v,frame=pair
            # Only public drawer content enters this analysis, not unrelated
            # typed drafts. Back leaves the editor without sending or erasing.
            if any(n.get('editable') and n.get('focused') and n.get('textUnits',0) for n in v['nodes']):return False
            public=[n['label'] for n in v['nodes'] if not n.get('editable') and n.get('label')]
            nodes=[dict(label=n['label'],x=n['x'],y=n['y'],bounds=n.get('bounds')) for n in v['nodes'] if not n.get('editable') and n.get('label')]
            identity=(v['view'],tuple(public))
            if identity not in seen_views:
                seen_views.add(identity)
                key=hashlib.sha256(frame).hexdigest()
                page=dict(frame=_url(frame),text=public,nodes=nodes,commentBounds=capture_bounds(v))
                if key in ocr_cache:page["ocrNodes"]=ocr_cache[key]
                frames.append(page);captured_pages[key]=page
            return True
        attempted=set()
        def advance(pair,*,reverse=False,limit=None):
            v,frame=pair;sr=region(v)
            if not sr:return pair,False
            before=_comment_viewport(v,sr)
            for point in _comment_scroll_points(v,sr,reverse=reverse,limit=limit):
                signature=(before,reverse,tuple(point.values()))
                if signature in attempted:continue
                attempted.add(signature)
                measured=_measured_study_scroll(v,sr,point)
                if not measured:continue
                moved=self._wait(self._send(v,'swipe',measured_scroll=measured,**point),
                                 lambda x:self._comments_panel(x) or self._comments_unavailable(x))
                fresh=region(moved[0])
                if not fresh or _comment_viewport(moved[0],fresh)!=before:return moved,True
                # An accepted input can precede the next rendered list
                # frame. Reobserve one actual newer paired frame before
                # concluding that this measured route did not move.
                later=self._read(newer=True)
                if self._comments_panel(later[0]):
                    moved=later;fresh=region(moved[0])
                    if not fresh or _comment_viewport(moved[0],fresh)!=before:return moved,True
                # A native receipt can be accepted while the divider, an
                # empty edge or stale scroll action leaves the list unmoved.
                # Re-observe this actual list and try another measured route.
                pair=moved;v,frame=pair;sr=fresh
            return pair,False
        # A reopened drawer can retain its old offset. Measure the real
        # start before collecting; never assume its previously held offset.
        while True:
            self.check();v,frame=pair;sr=region(v)
            if not sr or not set(sr.get('nativeActions',())).intersection(('backward','up')):break
            pair,moved=advance(pair,reverse=True)
            if not moved:
                if _comment_first_observed(pair[0],region(pair[0])):break
                raise StudyUnavailable('Public comment beginning did not move from measured reverse control')
        scroll_limit=None
        while True:
            self.check();v,frame=pair
            if self._comments_unavailable(v):break
            if not self._comments_panel(v):raise StudyUnavailable('Public comments drawer is no longer open')
            if not collect(pair):
                pair=self._send(v,'back');continue
            # Expansion is read-only; never press an actual reply composer.
            bounds=capture_bounds(v)
            choices=[n for n in bounded(v['nodes'],bounds) if self._reply_expander(n)]
            pending=[n for n in choices if (v['view'],n['label'],n['x'],n['y']) not in expanded]
            if pending:
                node=pending[0];expanded.add((v['view'],node['label'],node['x'],node['y']))
                pair=self._wait(self._tap_public_readonly(v,node,self._reply_expander),lambda x:self._comments_panel(x) or self._comments_unavailable(x))
                continue
            # A collapsed nested thread can expose “View N more” in
            # the rendered drawer but omit its label from accessibility.
            # Use the exact current text rectangle of that read-only
            # expander inside the measured comment list, never the player.
            # If the native label already exists, its canonical route wins.
            visual=[n for n in bounded(ocr_for(pair),bounds) if self._reply_expander(n)
                    and not any(_label(n)==_label(other) and
                        max(n['bounds'][0],other['bounds'][0])<min(n['bounds'][2],other['bounds'][2]) and
                        max(n['bounds'][1],other['bounds'][1])<min(n['bounds'][3],other['bounds'][3]) for other in choices)]
            pending=[n for n in visual if (v['view'],n['label'],n['x'],n['y']) not in expanded]
            if pending:
                node=pending[0];expanded.add((v['view'],node['label'],node['x'],node['y']))
                l,t,r,b=node['bounds'];box=dict(x1=l/1000,y1=t/1000,x2=r/1000,y2=b/1000)
                pair=self._wait(self._send(v,'tap',visual_navigation=True,visual_boxes=[box],x=node['x'],y=node['y']),lambda x:self._comments_panel(x) or self._comments_unavailable(x))
                continue
            sr=region(v);bounds=sr.get('bounds') if sr else None
            actions=set(sr.get('nativeActions',())) if sr else set()
            labels={_label(n) for n in v['nodes']}
            if any(END.fullmatch(x) or re.fullmatch(r'no more (?:comments|replies)|end of comments',x) for x in labels) or sr and not actions.intersection(('forward','down')):
                break
            if not bounds:
                # A collapsed or short drawer can have no native scrollbar.
                # Its visible heading/composer still define a real comment
                # area, and visible expanders above have to be exhausted.
                # If a displayed total exists, count actual message rows
                # instead of treating a complete accessibility tree as a
                # completed comment thread.
                count=_comment_advertised_count(v)
                if count is not None and _comment_exact_coverage(v,dict(bounds=capture_bounds(v)),frames):break
                if count is not None:
                    a,b=layouts_for(pair)
                    if _comment_message_actions(a)==count or _comment_message_actions(b)==count:break
                    raise StudyUnavailable('Public comment population incomplete in measured non-scrollable drawer')
                if v.get('hierarchyComplete') and capture_bounds(v):break
                pair=self._read(newer=True);continue
            # A real exact displayed count and all of its actual Reply
            # rows can establish coverage even when Android leaves
            # the forward accessibility action enabled at the bottom.
            if _comment_exact_coverage(v,sr,frames):break
            before_pair=pair
            pair,moved=advance(pair,limit=scroll_limit)
            if not moved:
                collect(pair)
                if _comment_exact_coverage(pair[0],region(pair[0]),frames):break
                # Accessibility may omit the Reply action on a visible
                # comment, while OCR observes the actual date/Reply line.
                # Reuse the original captured views, merge measured text
                # rectangles, and require the exact displayed native total.
                # No additional swipe, guessed end, or raw memory metadata.
                layout_sets=[[],[]]
                for page in frames:
                    self.check()
                    if "ocrNodes" not in page:page["ocrNodes"]=notes._comment_ocr(page)
                    bounds=page.get("commentBounds")
                    visible=bounded(page.get("ocrNodes") or [],bounds)
                    native=bounded(page.get("nodes") or [],bounds)
                    layout_sets[0].append(notes._comment_layout(visible))
                    layout_sets[1].append(notes._comment_layout([*native,*visible]))
                count=_comment_advertised_count(pair[0])
                results=[]
                for layouts in layout_sets:
                    stitched=notes._comment_stitch(layouts) if layouts and all(layouts) else None
                    counts=[_comment_message_actions(x) for x in layouts]
                    joined=_comment_message_actions(stitched[0]) if stitched else None
                    anchored=_comment_anchored_total(layouts)
                    results.append((counts,joined,anchored))
                if count is not None and any(_comment_exact_layout_total(layouts,count) for layouts in layout_sets):break
                sr=region(pair[0]) or {}
                print("Room study comment endpoint unresolved: advertised=%s measuredText/nativeRows=%s nativeActions=%s region=%s"%(count,results,sr.get("nativeActions"),sr.get("bounds")),flush=True)
                raise StudyUnavailable('Public comment viewport unchanged after measured interior scroll; endpoint unverified')
            if not coherent(before_pair,pair):
                # Recover proven contiguous message geometry, not a single
                # coincidental label. Smaller actual reverse motion is
                # derived from the measured list extent. The next forward
                # move reuses the successful measured extent.
                current=region(pair[0])
                back=(current['bounds'][3]-current['bounds'][1])//2 if current else 0
                recovered_overlap=False
                while back>0:
                    pair,recovered=advance(pair,reverse=True,limit=back)
                    if coherent(before_pair,pair):
                        recovered_overlap=True;scroll_limit=back;break
                    if not recovered:break
                    back//=2
                if not recovered_overlap:
                    raise StudyUnavailable('Public comment adjacent viewport has no shared measured message geometry')
        collect(pair)
        # Return the actual same video through normal Back. The supplied
        # player identity is independent of the contents of its drawer.
        pair=self._send(pair[0],'back')
        while self._comments_panel(pair[0]):
            pair=self._send(pair[0],'back')
        pair=self._wait(pair,lambda x:_movie(x) and _movie(x)[0]==movie[0])
        self._study_operation('returning from public comments')
        return pair[0],frames

    def _tap_readonly_profile(self,pair,handle,section,node,*,key=None):
        ui,frame=pair
        if node.get('_visualGridRow'):
            box=node['bounds'];l,t,r,b=box
            binding=dict(kind='visual-grid-tile',handle=handle,section=section,row=node['_visualGridRow'],column=node['_visualColumn'],visualReposts=self.visual_reposts)
            data=_readonly_profile_point(ui,frame,binding)
            if not data:raise NavigationReobserve('Measured visual grid row changed; reobserve')
            return self._send(ui,'tap',readonly_navigation=binding,visual_boxes=[dict(x1=l/1000,y1=t/1000,x2=r/1000,y2=b/1000)],**data)
        # Prefer the existing named-control route. A proven tab or keyed
        # visible tile may have no unambiguous native clickable center.
        # The visually verified default Posts tab has no native selected-tab
        # binding. Use the existing raw paired local proof directly, rather
        # than a named native control that can change when remeasured.
        if not (key is not None and (section=='posts' and self.visual_posts or section=='reposts' and self.visual_reposts)):
            try:return self._tap(ui,node)
            except StudyUnavailable as exc:
                if not str(exc).startswith('Ambiguous measured navigation target'):raise
        binding=dict(kind='tab' if key is None else 'tile',handle=handle,section=section)
        if key is not None:
            # Canonical durable identities and current measured tile keys
            # are separate. The latter alone identifies this native point.
            covers={}
            raw=_tiles(ui,frame,section,verified_top=self._section_top(ui,section,handle),covers=covers)
            current=_one((k,n) for k,n,_ in raw if n is node or n==node)
            if not current:raise StudyUnavailable('Measured current tile unavailable')
            binding['key']=current[0]
            if id(current[1]) in covers:
                resolver=getattr(self,'cover_identities',None)
                binding.update(cover=covers[id(current[1])].hex(),variation=resolver.variation if resolver else 0.,bounds=node.get('bounds'),point={'x':node['x'],'y':node['y']})
            if section=='posts' and self.visual_posts:binding['visualPosts']=self.visual_posts
            if section=='reposts' and self.visual_reposts:binding['visualReposts']=self.visual_reposts
        data=_readonly_profile_point(ui,frame,binding)
        if not data:raise StudyUnavailable('Measured '+binding['kind']+' target unavailable')
        return self._send(ui,'tap',readonly_navigation=binding,**data)

    def _return_from_item(self,profile,section,handle,expected_followed=None):
        def returned(v):
            return self._section_top(v,section,handle) is not None if section in TABS else (bool(self._following_tab_for(v,handle)) if section=='following' else _active(v,section))

        def back(current):
            # Preserve the live Following iterator when an actual Back
            # validation proves no native input started. A fresh paired
            # observation must be the returned list, its subject header,
            # or the same opened account in the same focused window.
            expected=expected_followed or _header(current)
            original_window=current.get('focusWindow') or {}
            unavailable=any(_label(n)=='account not found' for n in current['nodes'])
            movie=_movie(current)
            attempted={current.get('view')}
            while True:
                try:return self._send(current,'back')
                except NavigationReobserve:
                    fresh=self._read(newer=True)
                    ui,frame=fresh
                    if returned(ui) or _header(ui)==handle:
                        return fresh
                    window=ui.get('focusWindow') or {}
                    if ui['package'] not in PACKAGES or window!=original_window:
                        raise
                    if section!='following':
                        # A rejected Back never started. Rebind only a
                        # genuinely new measured view of the same actual
                        # opened player; do not discard the live grid
                        # iterator or repeatedly submit identical proof.
                        now_movie=_movie(ui)
                        if not (movie and now_movie and now_movie[0]==movie[0]) or ui.get('view') in attempted:raise
                        attempted.add(ui.get('view'));current=ui;continue
                    actual=_header(ui)
                    if not actual:actual,_=self._profile_header_measurement(ui['nodes'])
                    if not actual:actual,_=self._profile_header_measurement(self._menu_ocr_rows(fresh))
                    if not (expected and actual==expected or unavailable and
                            any(_label(n)=='account not found' for n in ui['nodes'])):
                        raise
                    # No previous gesture ran; use this new paired view.
                    current=ui

        if _header(profile)==handle:
            pair=self._read()
        else:
            pair=back(profile)
        while not returned(pair[0]):
            ui,frame=pair
            if ui['package'] not in PACKAGES:raise StudyUnavailable('Android left TikTok while returning from an item')
            _guard(ui)
            if _header(ui)==handle:
                if section=='posts':
                    selected=self._observe_default_posts(pair,handle)
                    if selected:return selected
                elif section=='following':
                    return self._list(ui,subject=handle)
                else:
                    tab=_tab(ui,section)
                    if tab:return self._wait(self._tap_readonly_profile(pair,handle,section,tab),returned)
                    if section=='reposts':
                        selected=self._observe_reposts(pair,handle)
                        if selected:return selected
                # Same profile but the requested tab still needs actual
                # observation; do not press Back out of the profile.
                pair=self._read(newer=True)
                continue
            # A player, empty/retained editor or profile detail may require
            # an ordinary Back before the same actual list becomes visible.
            # No typing/submission/draft deletion occurs.
            if _movie(ui) or any(n.get('editable') and n.get('focused') for n in ui['nodes']) or _header(ui):
                pair=back(ui)
            else:
                pair=self._read(newer=True)
        return pair

    @staticmethod
    def _thumbnail(page,node):
        # Actual measured grid cell; never use a later player frame
        # or reconstruct a thumbnail from unseen media.
        ui,frame=page
        bounds=node.get('bounds')
        if not bounds:raise NavigationReobserve('Measured post thumbnail unavailable')
        with Image.open(io.BytesIO(frame)) as image:
            x1,y1,x2,y2=[round(v*d/1000) for v,d in zip(bounds,image.size*2)]
            x1,y1=max(0,x1),max(0,y1);x2,y2=min(image.width,x2),min(image.height,y2)
            if x2<=x1 or y2<=y1:raise NavigationReobserve('Measured post thumbnail unavailable')
            out=io.BytesIO();image.crop((x1,y1,x2,y2)).convert('RGB').save(out,format='JPEG')
        return out.getvalue()

    def _thumbnail_item(self,page,node,opened,key,handle,section):
        # One immediate native player observation supplies title/caption,
        # hashtags and displayed credit. No playback loop, download, audio
        # capture, comment traversal, or video-content reconstruction.
        self._study_operation('reading post thumbnail and caption')
        attempted=set()
        while True:
            self.check();profile,frame=opened;_guard(profile)
            # A measured tile may open the Reposts information drawer over
            # its player. It is not the actual media observation, and no
            # Repost or text-submission control belongs to this study.
            if not _movie(profile) and _header(profile)!=handle:
                labels={_label(n) for n in profile['nodes']}
                visible={_label(n) for n in self._menu_ocr_rows(opened)}
                all_labels=labels|visible
                if ('reposts' in all_labels and 'repost' in all_labels
                        and any(x.startswith('add to your repost') for x in all_labels)):
                    try:
                        opened=self._send(profile,'back')
                    except NavigationReobserve:
                        opened=self._read(newer=True)
                    continue
            if _movie(profile):break
            if _header(profile)==handle:
                # A delivered tap may leave the same profile surface.
                # Observe a genuinely newer frame before any new read-only
                # navigation. Never assert the prior tap did not start.
                fresh=self._read(newer=True);ui,image=fresh
                if _movie(ui):opened=fresh;continue
                if _header(ui)==handle:
                    top=self._section_top(ui,section,handle)
                    if top is not None:
                        covers={};rows=_tiles(ui,image,section,verified_top=top,covers=covers)
                        slots=getattr(self,'thumbnail_slots',None)
                        resolver=getattr(self,'cover_identities',None)
                        if slots:
                            region=_study_list_region(ui)
                            for ident in _clipped_tiles(rows,region):covers.pop(ident,None)
                            rows=slots.visual_rows(ui,image,rows,covers,slots.keys()-{key})
                            rows=slots.resolve(ui,rows,covers,extend=False,receipt=getattr(self,'last_navigation_receipt',None),frame=image,terminal=True)
                        elif resolver:rows=resolver.resolve(ui,rows,covers)
                        measured=_one(n for k,n,_ in rows if k==key)
                        if measured:
                            signature=(ui.get('view'),ui.get('surface'),key,tuple(measured.get('bounds') or ()))
                            if signature not in attempted:
                                attempted.add(signature);page,node=fresh,measured
                                opened=self._tap_readonly_profile(fresh,handle,section,measured,key=key)
                                continue
                    # The profile is actual, but the native grid/target is
                    # no longer measured or the same delivered tap yielded
                    # no new destination. Reopen its exact app link, not
                    # the stale coordinates or an unrelated video.
                    self.thumbnail_reopen=handle
                    raise ThumbnailRouteReobserve('Delivered thumbnail tap remained on the profile; reobserve exact grid')
                opened=fresh;continue
            opened=self._read(newer=True)
        identity,text=_movie(profile)
        thumbnail=self._thumbnail(page,node)
        observed=_keyframe_text_observations([(0,frame)],{},self.check,preserve_spelling=True)
        slots=getattr(self,'thumbnail_slots',None)
        if slots:slots.source(key,profile,identity,text,list(observed[0]) if observed else [],_player_media_labels(profile))
        return profile,dict(key=key,text=text,frames=[_url(thumbnail)],
                            metadataOCR=list(observed[0]) if observed else [],
                            mediaLabels=_player_media_labels(profile),
                            capturedAt=profile['capturedAt'],studyScope='thumbnail')

    @staticmethod
    def _profile_header_measurement(rows):
        """Actual profile statistic row and the visible account handle above it."""
        from itertools import product
        groups=[[n for n in rows if n.get('bounds') and _stat(n)==label]
                for label in ('following','followers','likes')]
        matches=[]
        for triple in product(*groups):
            boxes=[n['bounds'] for n in triple]
            if max(b[1] for b in boxes)<min(b[3] for b in boxes):
                matches.append(min(b[1] for b in boxes))
        if not matches:return None,None
        top=min(matches)
        handles=set()
        for n in rows:
            b=n.get('bounds')
            if not b or (b[1]+b[3])/2>=top:continue
            # Native verification/status suffixes and OCR's separate badge
            # glyph aren't part of the actual visible @username.
            m=re.match(r'^('+HANDLE+r')(?=$|[^\w.])',_label(n))
            if m:handles.add(m[1])
        return _one(handles),top

    def _opened_followed_profile(self,pair):
        # The actual measured row tap already produced this fresh paired
        # observation. The list's label is not authoritative over the
        # opened profile, especially public verified-name variants.
        while True:
            self.check()
            ui,frame=pair
            if ui['package'] not in PACKAGES:
                raise StudyUnavailable('Android left TikTok while opening followed profile')
            actual=_header(ui)
            if actual:return pair,actual
            native,top=self._profile_header_measurement(ui['nodes'])
            if native:return pair,native
            visual,visual_top=self._profile_header_measurement(self._menu_ocr_rows(pair))
            if visual:return pair,visual
            if top is not None or visual_top is not None:
                raise StudyUnavailable('Opened profile has no unambiguous visible account identity')
            if not _active(ui,'following') and any(_label(n)=='account not found' for n in ui['nodes']):
                return pair,None
            _guard(ui)
            pair=self._read(newer=True)

    def _followed_profile_item(self,profile,frame,key,followed):
        # The account's own profile header/metadata only. Never enter its
        # authored grid or interpret any of its visible post thumbnails.
        tabs=[_tab(profile,section) for section in TABS]
        tabs=[n for n in tabs if n and n.get('bounds')]
        edge=min((n['bounds'][1] for n in tabs),default=None)
        if edge is None:
            # Icon-only profile tabs may be absent from accessibility; the
            # measured native grid starts below the actual profile header.
            region=_study_list_region(profile)
            if region and 'grid' in str(region.get('label','')).casefold() and region.get('bounds'):
                candidate=region['bounds'][1]
                _,stat_top=self._profile_header_measurement(profile['nodes'])
                if stat_top is None:
                    _,stat_top=self._profile_header_measurement(self._menu_ocr_rows((profile,frame)))
                if stat_top is not None and candidate>stat_top:edge=candidate
        if edge is None:
            # Existing verified profile-header observation (no post image).
            labels=[n['label'] for n in profile['nodes'] if n.get('label') and n['y']<550]
            frames=[];ocr=[]
        else:
            labels=[n['label'] for n in profile['nodes'] if n.get('label') and n['y']<edge]
            with Image.open(io.BytesIO(frame)) as image:
                out=io.BytesIO()
                image.crop((0,0,image.width,round(edge*image.height/1000))).convert('RGB').save(out,format='JPEG')
            header=out.getvalue()
            frames=[_url(header)]
            observed=_keyframe_text_observations([(0,header)],{},self.check,preserve_spelling=True)
            ocr=list(observed[0]) if observed else []
        return dict(key=key,followed=followed,text=labels,frames=frames,
                    metadataOCR=ocr,capturedAt=profile['capturedAt'],studyScope='profile')

    def items(self, handle, section, known, *, requested=False):
        if not re.fullmatch(HANDLE, handle) or section not in (*TABS,'following'):
            raise ValueError('Invalid study subject or section')
        self.section_coverage_evidence=None
        pair=None
        if section=='following' and requested:
            candidate=self._read()
            if self._following_tab_for(candidate[0],handle):
                # The actual selected nominated list already supplies the
                # exact population; do not reopen a known complete list
                # merely to corroborate its physical motion.
                pair=candidate
        if pair is None:
            pair = self._requested_profile(handle) if requested else self._profile(handle)
        ui = pair[0]
        if section == 'following':
            if not self._following_tab_for(ui,handle):pair = self._list(ui,subject=handle)
        elif not _active(ui,section):
            visual=self._observe_default_posts(pair,handle) if section=='posts' else None
            if visual:pair=visual
            else:
                tab=_tab(ui,section)
                if not tab and section=='likes':
                    measured=_profile_two_tab_strip(ui,pair[1])
                    if measured and _header(ui)==handle:
                        # Real full tab strip exposes Posts and Reposts only.
                        # This is unavailable, not a private/empty assertion.
                        self.section_coverage_evidence=dict(kind='visible-tab-unavailable',subject=handle,
                            section='likes',visibleTabs=['posts','reposts'],frameSequence=ui['frameSequence'],
                            capturedAt=ui.get('capturedAt'),region=measured['region'],
                            window=(ui.get('focusWindow') or {}).get('windowId'))
                        raise Unavailable('Likes tab not exposed in the actual profile')
                if not tab and section=='reposts':
                    visual=self._observe_reposts(pair,handle)
                    if visual:pair=visual
                    else:raise StudyUnavailable('No measured reposts profile tab; visibility unverified')
                elif tab:
                    pair=self._wait(self._tap_readonly_profile(pair,handle,section,tab),lambda v:_active(v,section))
                else:raise StudyUnavailable('No measured '+section+' profile tab; visibility unverified')
        incomplete = False
        for page, (key,node,followed) in self._pages(pair, section, subject=handle, known=known):
            if section=='following' and followed and node.get('_unavailableContact'):
                yield dict(key=key,followed=followed,text=['account not found'],frames=[],
                           capturedAt=page[0]['capturedAt'],studyScope='profile-unavailable')
                continue
            opened = (self._tap_readonly_profile(page,handle,section,node,key=key)
                      if section in TABS else self._tap_following_profile(page,node,handle))
            try:
                if followed:
                    (profile,frame),actual=self._opened_followed_profile(opened)
                    if actual is None:
                        item=dict(key=key,followed=followed,text=['account not found'],frames=[],
                                  capturedAt=profile['capturedAt'],studyScope='profile-unavailable')
                    else:
                        if actual==handle or (_label(node).startswith('@') and actual!=followed):
                            raise StudyUnavailable('Opened profile differs from the measured following row')
                        # The opened measured profile supplies the canonical
                        # identity even when a list nickname/verified badge
                        # differs. Producer deduplicates exact known keys.
                        item=self._followed_profile_item(profile,frame,_hash(actual),actual)
                elif section in ('likes','reposts'):
                    profile,item=self._thumbnail_item(page,node,opened,key,handle,section)
                else:
                    pending=getattr(self.service,'tiktok_study_pending_capture',None)
                    if pending is None:
                        pending={};self.service.tiktok_study_pending_capture=pending
                    capture_key=(handle,section,key)
                    saved=pending.get(capture_key)
                    if saved is not None:
                        profile,_=self._wait(opened,_movie)
                        if _movie(profile)[0]!=saved[0]:
                            raise StudyUnavailable('Reopened item does not match retained playback')
                        item=saved[1]
                    else:
                        profile,item=self._watch(opened,key)
                        if section=='posts':pending[capture_key]=(_movie(profile)[0],item)
                    if section=='posts':
                        profile,item['commentFrames']=self._public_creator_comments(profile,handle)
                        pending.pop(capture_key,None)
            except ThumbnailRouteReobserve:
                raise
            except StudyUnavailable as exc:
                # A transient failure opening or observing an earlier
                # visible item is not permission to silently jump to a later
                # tile. Recover navigation and retry that unresolved item
                # from the measured section beginning. Only an actual
                # displayed inaccessible-content state can be recorded as a
                # genuine unavailable item, never a successful observation.
                profile=self._read()[0]
                if profile['package'] not in PACKAGES or not (
                        _movie(profile) or _header(profile) or
                        any(HIDDEN.fullmatch(_label(n)) for n in profile['nodes'])):
                    raise
                inaccessible=any(HIDDEN.fullmatch(_label(n)) for n in profile['nodes'])
                if getattr(self.service,'tiktok_study_pending_capture',{}).get((handle,section,key)):inaccessible=False
                if not inaccessible:
                    try:self._return_from_item(profile,section,handle)
                    except StudyUnavailable:pass
                    raise exc
                incomplete=True
                item=None
            # Normally return before Qwen starts. A navigation failure
            # after genuine complete playback must not discard that capture.
            return_error=None
            try:self._return_from_item(profile,section,handle,
                                       expected_followed=item.get('followed') if item and section=='following' else None)
            except StudyUnavailable as exc:
                if not item:raise
                return_error=exc
            except Exception as exc:
                from tiktok_study import Interrupted
                # A complete observation belongs to the pipeline even when
                # an owner handoff interrupts the return-to-grid gesture.
                if not item or not isinstance(exc,Interrupted):raise
                return_error=exc
            if item:
                from pathlib import Path
                import tiktok_study_audio as audio
                captured=None if getattr(self,"defer_audio",False) else item.pop('_audioCapture',None)
                if captured is not None:
                    # Do not keep looping the clip while local ASR or Qwen
                    # works. The transient returned speech is never a note.
                    self.check()
                    item['audio']=audio.transcribe(captured,Path.home()/'.local/share/biome-room/auxiliary-speech/v1.9.6',self.check)
                yield item
            if return_error:raise return_error
        if incomplete:
            raise StudyUnavailable('One or more items could not be fully observed')

, '', _label(n))
    # The profile statistic is singular when its measured count is one.
    return {'like': 'likes', 'follower': 'followers'}.get(label, label)


def _one(rows):
    rows = list(rows)
    return rows[0] if len(rows) == 1 else None


def _hash(*parts):
    return hashlib.sha256('\0'.join(parts).encode()).hexdigest()


def _url(frame):
    return 'data:image/jpeg;base64,' + base64.b64encode(frame).decode('ascii')


def _header(ui, own=False):
    nodes = [n for n in ui['nodes'] if n['y'] < 550]
    names = {_stat(n) for n in nodes}
    # Current profile variants expose an edit icon and explicit personal
    # profile-management controls instead of the old "Edit profile" button.
    own_controls={name.lstrip('+ ').strip() for name in names}
    personal=bool(own_controls & {'edit profile','edit bio','add bio','add college','edit college'})
    if not {'followers', 'following', 'likes'} <= names or personal != own:
        return None
    identities=set()
    for n in nodes:
        if n['y']>=360:continue
        label=_label(n)
        match=re.fullmatch('('+HANDLE+r')(?:[, ]+\d+)?',label)
        if match:identities.add(match[1])
    return _one(identities)


def _following(ui):
    # The statistic shares a row with Followers. The relationship toggle does not.
    followers = _one(n for n in ui['nodes'] if _stat(n) == 'followers' and n['y'] < 550)
    return followers and _one(n for n in ui['nodes'] if _stat(n) == 'following'
                              and abs(n['y'] - followers['y']) < 36 and n['x'] < followers['x'])


def _relationship(ui, handle):
    """One measured relationship on the exact opened profile, never a list badge."""
    if not _eligible(ui) or ui['package'] not in PACKAGES or _header(ui)!=handle:
        return None,None
    stats=_following(ui)
    if not stats:
        return None,None
    candidates=[n for n in ui['nodes'] if n is not stats and not n.get('editable')
                and stats['y']+36 < n['y'] < 550
                and _label(n) in ('follow','follow back','following','friends','requested')]
    # Resolve duplicate visible labels only through the existing exact
    # native actionable-parent proof. A different relationship or overlapping
    # effect remains ambiguous and cannot use the one-shot owner grant.
    import phone_control as android
    canonical=[]
    for n in candidates:
        i=android.canonical_control_index(ui,ui['nodes'].index(n))
        target=ui['nodes'][i]
        if _label(target)==_label(n) and target not in canonical:canonical.append(target)
        elif _label(target)!=_label(n) and n not in canonical:canonical.append(n)
    node=_one(canonical)
    if not node:return None,None
    label=_label(node)
    if label in ('follow','follow back'):return 'not-following',node
    if label=='requested':return 'requested',node
    if label=='friends' or any(_label(n)=='follows you' and n['y']<550 for n in ui['nodes']):
        return 'mutual',node
    return 'following',node


def _tab(ui, section):
    if section in ROWS:
        choices=[n for n in ui['nodes'] if _stat(n)==section]
        return _one(n for n in choices if _selected(n)) or _one(choices)
    stats = _following(ui)
    return _one(n for n in ui['nodes'] if _label(n) in TABS[section]
                and (not stats or n['y'] > stats['y'] + 36)
                and (_label(n) != 'likes' or 'tab' in n['label'].lower()))


def _active(ui, section):
    tab = _tab(ui, section)
    if not tab or _header(ui, True):
        return False
    if section in ROWS and (_header(ui) or any(_label(n) == 'home' and n['y'] > 800 for n in ui['nodes'])):
        return False
    # Selection can be a node flag or an accessible state in the name.
    return bool(_selected(tab))


def _relationship_point(ui,node,*,visual=None):
    import phone_control as android
    if not node or node not in ui['nodes'] or _label(node) not in ('follow','follow back'):return None
    if visual is not None:
        # A genuinely unique actual OCR label on the authenticated target
        # profile. It need not coincide with a non-clickable native child's
        # center; the exact OCR rectangle and raw local pixel proof own it.
        box=visual.get('box') if isinstance(visual,dict) else None
        stats=_following(ui)
        if not stats or not isinstance(box,dict) or not all(isinstance(box.get(k),(int,float)) and 0<=box[k]<=1 for k in ('x1','y1','x2','y2')):return None
        data=dict(x=round(500*(box['x1']+box['x2'])),y=round(500*(box['y1']+box['y2'])))
        if not (box['x1']<box['x2'] and box['y1']<box['y2'] and stats['y']<data['y']<550):return None
        # Existing native semantic evidence may be incomplete. A proven
        # conflicting labeled effect, however, is not the visible Follow.
        hit=android.control(ui,'tap',data)
        if hit and _label(hit) in ('unfollow','following','friends','requested','message','send','share','like','post','repost','remove'):return None
        return data if android.resident_effect_safe(ui,'tap',data) else None
    i=ui['nodes'].index(node)
    canonical=android.canonical_control_index(ui,i)
    target=ui['nodes'][canonical]
    if target.get('clickable'):
        try:return android.named_control_input(ui,'tap',canonical,{})
        except ValueError:return None
    return None


def _search_button(ui):
    return _one(n for n in ui['nodes'] if not n.get('editable')
                and _label(n) in ('search', 'search tiktok'))


def _search_field(ui, *, writing=False):
    """Require a search-specific header, not a generic editor on a feed."""
    editors=[n for n in ui['nodes'] if n.get('editable')]
    explicit=[n for n in editors if re.match(r'^search\b',n.get('hint','').strip().lower() or (_label(n) if n.get('showingHint') else ''))]
    field=_one(explicit) or _one(n for n in editors if n.get('focused')) or _one(editors)
    if not field:return None
    hint = field.get('hint', '').strip().lower()
    if re.match(r'^search\b', hint or (_label(field) if field.get('showingHint') else '')):
        return field
    # Some builds stop exposing the hint once the query is filled. A
    # unique top single-line editor plus an explicit Search action and
    # native search-result context (or its exact @handle) still identifies
    # search. For writing, require actual native editor metadata as well.
    names={_label(n) for n in ui['nodes']}
    results=bool(names & {'top','search results'}) and bool(names & {'users','accounts'})
    empty_search=field.get('editorState')=='empty' and _label(field) in ('search','search tiktok')
    known=bool(field.get('editorId')) and field.get('editorState') in ('empty','text')
    if not hint and _search_button(ui) and (re.fullmatch(HANDLE,_label(field)) or results or empty_search) and (not writing or known):
        return field


def _guard(ui, *, search=False, private_profile=None):
    names = {_label(n) for n in ui['nodes']}
    if any(HIDDEN.fullmatch(v) for v in names) and not (private_profile and _header(ui)==private_profile):
        raise Hidden('TikTok reports a private profile or list')
    # A deleted/unavailable account can be displayed as an ordinary row
    # inside a still-scrollable Following list. Its title is not an app-wide
    # attention state. Keep actual whole-screen errors and other blocks.
    if 'account not found' in names and _active(ui,'following'):
        region=_study_list_region(ui)
        bounds=region.get('bounds')
        unavailable=[n for n in ui['nodes'] if _label(n)=='account not found']
        if bounds and region.get('nativeActions') and unavailable and all(
                n.get('bounds') and bounds[0]<=n['x']<=bounds[2] and bounds[1]<n['y']<bounds[3]
                for n in unavailable):
            names.discard('account not found')
    blocked=next((v for v in sorted(names) if BLOCKED.fullmatch(v)),None)
    if blocked:
        raise StudyUnavailable('TikTok reports an attention/unavailable state: '+blocked[:120])
def _contact_rows(ui):
    """Bind actual relationship evidence to one unambiguous profile row."""
    friends_tab = _active(ui, 'friends')
    header = _tab(ui, 'friends' if friends_tab else 'following')
    if not header or not _active(ui, 'friends' if friends_tab else 'following'):
        raise StudyUnavailable('Unverified account list')
    rows = [n for n in ui['nodes'] if n['y'] > header['y'] + 20]
    states = ('friends', 'following', 'follow back', 'follow', 'requested', 'message', 'remove')
    badges = [n for n in rows if n['x'] >= 670 and _label(n) in states]
    links = [n for n in rows if n['x'] < 670 and re.fullmatch(HANDLE, _label(n))]
    # On builds that omit @, require a username next to a status, and
    # verify the actual @handle on the opened profile before trusting it.
    for badge in badges:
        if any(abs(n['y'] - badge['y']) < 40 for n in links):
            continue
        names = [n for n in rows if 120 < n['x'] < 670 and abs(n['y'] - badge['y']) < 40
                 and re.fullmatch(HANDLE, '@' + _label(n)) and _label(n) not in states]
        if names:
            links.append(max(names, key=lambda n:n['y']))
    result = []
    # A selected Friends tab can contain suggestions, and Follows you alone
    # establishes only the inbound direction. Associate each relationship
    # badge with exactly one candidate row; never borrow a neighbor's state.
    indicators=badges+[b for b in rows if _label(b)=='follows you']
    for n in sorted(links, key=lambda row:row['y']):
        local={_label(b) for b in indicators
               if _one(row for row in links if abs(row['y']-b['y'])<40) is n}
        negative=local & {'follow','follow back','requested'}
        confirmed=not negative and ('friends' in local or {'following','follows you'}<=local)
        state=('mutual' if confirmed else 'unverified' if negative and local & {'friends','following'}
               else 'not-confirmed' if local & {'follow','follow back','requested','following','follows you'} else 'unverified')
        handle = '@' + _label(n).lstrip('@')
        result.append(((_hash(handle), n, handle),state))
    return result


def _contacts(ui, mutual):
    """Read profile links. Never let a tab or a follower alone prove friendship."""
    return [row for row,state in _contact_rows(ui) if not mutual or state=='mutual']


def _cover_descriptor(image,box):
    x1,y1,x2,y2=[round(v*d/1000) for v,d in zip(box,image.size*2)]
    w,h=x2-x1,y2-y1
    return image.crop((x1+w//6,y1+h//4,x2-w//6,y2-h//4)).convert('RGB').resize((8,8),Image.Resampling.BOX).tobytes()


def _cover_distance(a,b):
    return sum(abs(x-y) for x,y in zip(a,b))/len(a) if a and len(a)==len(b) else float('inf')


class _CoverIdentities:
    """Operational tile identity; no frame, text, or semantic memory storage.

    Native post IDs remain exact. For covers, measured repeat variation and
    unique reciprocal nearest correspondence avoid exact JPEG hash drift.
    Ambiguous covers remain independent new candidates, never silently skipped.
    """
    def __init__(self,records=()):
        self.records={key:bytes(cover) for key,cover,variation in records if cover}
        self.variation=max((float(v) for _,cover,v in records if cover),default=0.)
        self.last=None
        self.prior_resolved=None
        self.motion=None
        self.reported=False
    def measured_motion(self,before,after,receipt):
        # A native accepted gesture, same focused window, and the actual
        # observed before/after views permit a geometric correspondence
        # test. No assumed screenshot similarity from an unrelated visit.
        if receipt and (before.get('focusWindow') or {}).get('windowId')==(after.get('focusWindow') or {}).get('windowId'):
            self.motion=(before.get('view'),after.get('view'),receipt)
    def resolve(self,ui,rows,covers):
        observed=[(i,k,covers[id(n)]) for i,(k,n,_) in enumerate(rows) if k and id(n) in covers]
        shape=(ui.get('view'),tuple((n.get('bounds'),n.get('label')) for _,n,_ in rows))
        if self.last and self.last[0]==shape:
            prior=self.last[1]
            if len(prior)==len(observed):
                for i,(_,_,value) in enumerate(observed):
                    d=_cover_distance(prior[i],value)
                    alternatives=[_cover_distance(a,value) for j,a in enumerate(prior) if j!=i]+[_cover_distance(prior[i],a) for j,(_,_,a) in enumerate(observed) if j!=i]
                    # Actual same viewport and reciprocal distinct measured
                    # features establish noise; no fixed similarity threshold.
                    if d<float('inf') and (not alternatives or d<min(alternatives)):
                        self.variation=max(self.variation,d)
        self.last=(shape,[a for _,_,a in observed])
        previous=dict(self.records);mapped={}
        motion,self.motion=self.motion,None
        if motion and self.prior_resolved and self.prior_resolved[0]==motion[0] and ui.get('view')==motion[1]:
            prior=self.prior_resolved[1]
            # Match actual reciprocal-nearest cover content then corroborate
            # the same physical displacement of multiple separate cells.
            # Matching only after a proven native gesture prevents a
            # screenshot alias being treated as a new item after the header
            # scrolls. Distances are measured from these actual identities.
            pairs=[]
            for i,legacy,value in observed:
                distances=sorted((_cover_distance(value,pcover),j) for j,(_,pcover,_,_) in enumerate(prior))
                if not distances or len(distances)>1 and distances[0][0]>=distances[1][0]:continue
                distance,j=distances[0]
                key,pcover,pbounds,plabel=prior[j]
                label=re.sub(r'\b[\d.,]+[kmb]?(?:\s+(?:views?|likes?|plays?|days? ago))?\b|\bpinned\b','',_label(rows[i][1])).strip(' ,.')
                if label!=plabel:continue
                if not key or any(other_i!=i and _cover_distance(other,pcover)<=distance for other_i,_,other in observed):continue
                bounds=rows[i][1].get('bounds')
                if not bounds or not pbounds:continue
                dx0,dy0,dx1,dy1=[a-b for a,b in zip(bounds,pbounds)]
                pairs.append((i,key,distance,(min(dx0,dx1),max(dx0,dx1),min(dy0,dy1),max(dy0,dy1))))
            groups=[]
            for _,_,_,a in pairs:
                for _,_,_,b in pairs:
                    x0=max(a[0],b[0]);x1=min(a[1],b[1]);y0=max(a[2],b[2]);y1=min(a[3],b[3])
                    if x0>x1 or y0>y1 or x0<=0<=x1 and y0<=0<=y1:continue
                    group=tuple((i,k,d) for i,k,d,c in pairs if c[0]<=x0<=c[1] and c[2]<=y0<=c[3])
                    if len(group)>1 and group not in groups:groups.append(group)
            groups.sort(key=len,reverse=True)
            if groups and (len(groups)==1 or len(groups[0])>len(groups[1])):
                for i,key,distance in groups[0]:
                    mapped[i]=key;self.variation=max(self.variation,distance)
        for i,legacy,value in observed:
            if i in mapped:continue
            if legacy in previous:mapped[i]=legacy;continue
            distances=sorted((_cover_distance(value,a),key) for key,a in previous.items())
            if not distances:continue
            d,key=distances[0]
            if d>self.variation or len(distances)>1 and distances[1][0]<=d:continue
            # Don't borrow another visible tile's identity even if two
            # authored covers happen to be nearly identical.
            if any(j!=i and _cover_distance(other,previous[key])<=d for j,_,other in observed):continue
            mapped[i]=key
        if previous and not self.reported and observed:
            # One operational geometry diagnostic, no pixels or text.
            self.reported=True
            print('Room study cover geometry: '+json.dumps(dict(variation=self.variation,rows=[dict(bounds=rows[i][1].get('bounds'),known=legacy in previous or i in mapped,nearest=min((_cover_distance(value,a) for a in previous.values()),default=None)) for i,legacy,value in observed])),flush=True)
        for i,legacy,value in observed:
            key=mapped.get(i,legacy)
            if key not in self.records:self.records[key]=value
        self.prior_resolved=(ui.get('view'),[(mapped.get(i,k),value,rows[i][1].get('bounds'),re.sub(r'\b[\d.,]+[kmb]?(?:\s+(?:views?|likes?|plays?|days? ago))?\b|\bpinned\b','',_label(rows[i][1])).strip(' ,.')) for i,k,value in observed])
        return [(mapped.get(i,k),n,f) for i,(k,n,f) in enumerate(rows)]
    def record(self,key):
        value=self.records.get(key)
        return (value,self.variation) if value else None


class _ThumbnailSlots:
    """Durable ordered grid identity, separate from semantic video memories.

    A cover is an anchor for a row, not a post ID. Identical covers in
    different observed slots remain different posts. A fresh viewport can
    extend the crawl only through an observed common contiguous row.
    """
    def __init__(self,data,scope,variation=0.):
        import pathlib
        self.scope=list(scope)
        self.path=pathlib.Path(data)/'tiktok-study-thumbnail-slots'/(_hash(*map(str,scope))+'.json')
        self.rows=[];self.sources={};self.variation=float(variation);self.last=None
        self.bound=False;self.current=[];self.last_ui=None;self.layout=None;self.gap=False;self.seeking=False
        if self.path.exists():
            prior=json.loads(self.path.read_text())
            if prior['scope']!=self.scope:raise ValueError('Thumbnail crawl scope mismatch')
            self.rows=prior['rows'];self.sources=prior['sources'];self.layout=prior.get('layout')
            self.variation=max(self.variation,prior['variation'])
    @staticmethod
    def _groups(rows,covers):
        groups=[]
        for i,(key,n,_) in enumerate(rows):
            if not key or id(n) not in covers:continue
            l,t,r,b=n['bounds']
            group=next((g for g in groups if min(b,g[1])>max(t,g[0])),None)
            if group is None:group=[t,b,[]];groups.append(group)
            group[0]=max(group[0],t);group[1]=min(group[1],b)
            group[2].append((i,key,n,bytes(covers[id(n)]).hex()))
        return [sorted(g[2],key=lambda e:e[2]['bounds'][0]) for g in sorted(groups,key=lambda g:g[0])]
    @staticmethod
    def _distance(old,new):
        if len(old)!=len(new):return float('inf')
        return sum(_cover_distance(bytes.fromhex(a),bytes.fromhex(b[3])) for a,b in zip(old,new))/len(old)
    def _write(self,ui=None):
        import os,tempfile
        self.path.parent.mkdir(parents=True,exist_ok=True)
        payload=dict(scope=self.scope,rows=self.rows,sources=self.sources,variation=self.variation,layout=self.layout,
                     viewport=dict(offsets=self.current,frameSequence=ui.get('frameSequence'),
                         window=(ui.get('focusWindow') or {}).get('windowId'),
                         region=_study_list_region(ui).get('id')) if ui else None)
        fd,name=tempfile.mkstemp(dir=self.path.parent)
        try:
            with os.fdopen(fd,'w') as out:
                json.dump(payload,out,allow_nan=False,separators=(',',':'));out.flush();os.fsync(out.fileno())
            os.replace(name,self.path)
        finally:
            if os.path.exists(name):os.unlink(name)
    def _complete_groups(self,groups,frame,terminal):
        # Column count and full-cell dimensions come from genuinely measured
        # grid rows, not an app-specific number. A clipped/auxiliary widget
        # must not become a new ordinal row.
        prior_width=max((len(r['keys']) for r in self.rows),default=0)
        width=max(prior_width,max((len(g) for g in groups),default=0))
        if not width:return []
        full=[g for g in groups if len(g)==width]
        if full and self.layout is None:
            boxes=[[e[2]['bounds'] for e in g] for g in full]
            self.layout=dict(columns=[[min(b[j][0] for b in boxes),max(b[j][2] for b in boxes)] for j in range(width)],
                             height=[min(b[3]-b[1] for row in boxes for b in row),max(b[3]-b[1] for row in boxes for b in row)])
        if self.layout is None:return []
        columns=self.layout['columns'];heights=self.layout['height']
        # Native coordinates are normalized; an actual pixel of measurement
        # rounding follows the paired image dimensions.
        if frame:
            with Image.open(io.BytesIO(frame)) as im:
                correction_x=1000/im.width;correction_y=1000/im.height
        else:correction_x=correction_y=0
        def column(entry):
            l,t,r,b=entry[2]['bounds'];h=b-t
            if h<heights[0]-correction_y or h>heights[1]+correction_y:return None
            choices=[j for j,(x,z) in enumerate(columns) if l>=x-correction_x and r<=z+correction_x and l<=x+correction_x and r>=z-correction_x]
            return _one(choices)
        result=[]
        for i,g in enumerate(groups):
            col=[column(e) for e in g]
            if col==list(range(len(columns))):result.append(g);continue
            if not (terminal and i==len(groups)-1 and frame and col==list(range(len(g))) and len(g)<len(columns)):continue
            # A genuine final incomplete row has actual blank grid cells,
            # not missing accessibility controls over visible thumbnails.
            top=max(e[2]['bounds'][1] for e in g);bottom=min(e[2]['bounds'][3] for e in g)
            with Image.open(io.BytesIO(frame)) as im:
                blanks=[]
                for left,right in columns[len(g):]:
                    x1,y1,x2,y2=[round(v*d/1000) for v,d in zip((left,top,right,bottom),im.size*2)]
                    cell=im.crop((x1,y1,x2,y2)).convert('RGB')
                    extrema=cell.getextrema();blanks.append(all(a==b for a,b in extrema))
            if blanks and all(blanks):result.append(g)
        return result
    def visual_rows(self,ui,frame,rows,covers,known):
        """Measure already anchored missing rows from actual paired pixels.

        Native accessibility can omit a full visible row. Only a complete
        measured layout and the unique ordered, previously observed row
        anchor may supply these read-only tile bounds.
        """
        if not frame or not self.layout:return rows
        region=_study_list_region(ui)
        if not region or 'grid' not in str(region.get('label','')).casefold():return rows
        columns=self.layout['columns'];height=min(self.layout['height']);top,bottom=region['bounds'][1],region['bounds'][3]
        missing=[r for r in self.rows if len(r['keys'])==len(columns) and any(k not in known for k in r['keys'])]
        if not missing:return rows
        native=self._complete_groups(self._groups(rows,covers),frame,False)
        missing=[r for r in missing if not any(len(r['covers'])==len(g) and all(_cover_distance(bytes.fromhex(a),bytes.fromhex(b[3]))<=self.variation for a,b in zip(r['covers'],g)) for g in native)]
        if not missing:return rows
        with Image.open(io.BytesIO(frame)) as image:
            matches={i:[] for i in range(len(missing))}
            # Search the measured tile height within the actual native grid,
            # not a fixed screen location. The whole row must match.
            for y in range(top,bottom-height+1):
                boxes=[[l,y,r,y+height] for l,r in columns]
                actual=[_cover_descriptor(image,b) for b in boxes]
                for i,row in enumerate(missing):
                    ds=[_cover_distance(a,bytes.fromhex(b)) for a,b in zip(actual,row['covers'])]
                    if all(d<=self.variation for d in ds):matches[i].append((sum(ds)/len(ds),y,boxes,actual))
            selected=[]
            for i,found in matches.items():
                if not found:continue
                found.sort(key=lambda x:x[:2]);best=found[0]
                # Nearby vertical samples are the same actual row. Another
                # independently visible matching row would be ambiguous.
                if any(abs(other[1]-best[1])>=height and other[0]<=best[0] for other in found[1:]):continue
                if any(abs(other[1]-best[1])<height for other in selected):continue
                selected.append(best)
            for _,y,boxes,actual in selected:
                # Replace incomplete accessibility fragments only within
                # this independently measured full row.
                rows=[(k,n,f) for k,n,f in rows if not (y<=n.get('y',-1)<y+height)]
                binding=dict(boxes=boxes,covers=[a.hex() for a in actual],variation=self.variation)
                for col,(box,cover) in enumerate(zip(boxes,actual)):
                    x1,y1,x2,y2=box
                    node=dict(bounds=box,x=(x1+x2)//2,y=(y1+y2)//2,editable=False,clickable=False,
                              _visualGridRow=binding,_visualColumn=col)
                    covers[id(node)]=cover
                    rows.append((_hash('visual-thumbnail',cover.hex()),node,None))
        return sorted(rows,key=lambda x:(x[1]['y'],x[1]['x']))
    def seek_direction(self,known):
        if not self.current:return None
        missing=next((pos for pos,row in enumerate(self.rows) if any(k not in known for k in row['keys'])),None)
        if missing is None or missing in self.current:return None
        if missing<min(self.current):return 'backward'
        if missing>max(self.current):return 'forward'
        return None
    def resolve(self,ui,rows,covers,*,top=False,extend=True,receipt=None,frame=None,terminal=False):
        groups=self._complete_groups(self._groups(rows,covers),frame,terminal)
        if not groups:return [(None,n,f) for _,n,f in rows]
        # A missing native row may still occupy real visible grid space.
        # Never treat two separated measured rows as adjacent merely because
        # the accessibility hierarchy omitted the tiles between them.
        runs=[]
        height=min(self.layout['height'])
        for group in groups:
            if not runs:runs.append([group]);continue
            prev=runs[-1][-1]
            gap=min(e[2]['bounds'][1] for e in group)-max(e[2]['bounds'][3] for e in prev)
            if gap>=height:runs.append([group])
            else:runs[-1].append(group)
        self.gap=len(runs)>1
        if top:groups=runs[0]
        elif len(runs)>1:
            # Only a run sharing an actual durable row can extend coverage.
            # Prefer the strongest contiguous match, never splice two runs.
            matches=[]
            for run in runs:
                for start in range(len(self.rows)):
                    common=min(len(run),len(self.rows)-start)
                    if not common:continue
                    ds=[self._distance(self.rows[start+j]['covers'],run[j]) for j in range(common)]
                    if all(d<=self.variation for d in ds):matches.append((common,sum(ds)/common,run))
            if not matches:return [(None,n,f) for _,n,f in rows]
            matches.sort(key=lambda x:(-x[0],x[1]))
            if len(matches)>1 and matches[0][:2]==matches[1][:2] and matches[0][2] is not matches[1][2]:return [(None,n,f) for _,n,f in rows]
            groups=matches[0][2]
        shape=tuple(tuple(tuple(e[2]['bounds']) for e in g) for g in groups)
        same=self.last and self.last[0]==shape and self.last[1]==(receipt,(ui.get('focusWindow') or {}).get('windowId'))
        if same and len(self.last[2])==len(groups):
            self.variation=max(self.variation,max(self._distance(a,b) for a,b in zip(self.last[2],groups)))
        self.last=(shape,(receipt,(ui.get('focusWindow') or {}).get('windowId')),[[e[3] for e in g] for g in groups])
        if not self.rows:
            if not top:return [(None,n,f) for _,n,f in rows]
            offset=0
        else:
            candidates=[]
            # Match ordered complete row sequences; local thumbnail ties
            # cannot create extra independent posts.
            for start in range(len(self.rows)):
                common=min(len(groups),len(self.rows)-start)
                if not common:continue
                ds=[self._distance(self.rows[start+j]['covers'],groups[j]) for j in range(common)]
                if all(d<=self.variation for d in ds):
                    candidates.append((common,sum(ds)/common,start))
            if top:candidates=[x for x in candidates if x[2]==0]
            candidates.sort(key=lambda x:(-x[0],x[1]))
            if not candidates or len(candidates)>1 and candidates[0][:2]==candidates[1][:2]:
                return [(None,n,f) for _,n,f in rows]
            offset=candidates[0][2]
            if offset+len(groups)>len(self.rows):
                if not extend or not self.bound and not top:return [(None,n,f) for _,n,f in rows]
                if self.current and not set(self.current).intersection(range(offset,min(offset+len(groups),len(self.rows)))):
                    return [(None,n,f) for _,n,f in rows]
        if top or self.rows:self.bound=True
        mapped={}
        for j,g in enumerate(groups):
            pos=offset+j
            if pos==len(self.rows):
                if not extend:break
                self.rows.append(dict(covers=[e[3] for e in g],
                    keys=[_hash('thumbnail-slot-v1',*map(str,self.scope),str(pos),str(col)) for col in range(len(g))]))
            if pos>=len(self.rows) or len(g)!=len(self.rows[pos]['keys']):continue
            for e,key in zip(g,self.rows[pos]['keys']):mapped[e[0]]=key
        self.current=list(range(offset,offset+len(groups)))
        self.last_ui=ui;self._write(ui)
        return [(mapped.get(i),n,f) for i,(_,n,f) in enumerate(rows)]
    def keys(self):
        return {key for row in self.rows for key in row['keys']}
    def can_resume(self,known):
        return bool(self.current and all(key in known for row in self.rows[:self.current[0]] for key in row['keys']))
    def record(self,key):
        for row in self.rows:
            if key in row['keys']:return bytes.fromhex(row['covers'][row['keys'].index(key)]),self.variation
        return None
    def source(self,key,ui,identity,text,ocr,labels):
        native=sorted(set(m.group(1) for n in ui['nodes'] for m in re.finditer(r'(?:/video/|(?:video|post) id[: ]+)(\d{5,})\b',str(n.get('label','')),re.I)))
        # Raw measured author/caption/credit values, independent of Qwen.
        previous=self.sources.get(key)
        if previous and (previous['author']!=identity[0] or previous['nativePostIds'] and native and set(previous['nativePostIds']).isdisjoint(native)):
            raise ThumbnailRouteReobserve('Opened player differs from the durable ordered thumbnail slot')
        self.sources[key]=dict(nativePostIds=native,author=identity[0],sound=list(identity[1]),
                               text=text,metadataOCR=ocr,mediaLabels=labels)
        self._write(self.last_ui)

def _tiles(ui, frame, section, *, verified_top=None, covers=None):
    """Native post ID when exposed, otherwise the visible cover and stable label.

    Mask view totals and relative dates. Never use a screen position, rank or
    today's view count as identity. A wholly unlabelled, blank cell is pending.
    """
    if verified_top is None and not _active(ui, section):
        raise StudyUnavailable('Unverified profile tab')
    from PIL import ImageStat
    top = _tab(ui, section)['y'] if verified_top is None else verified_top
    region=_study_list_region(ui)
    region_bounds=region.get('bounds') if region else None
    cells = []
    with Image.open(io.BytesIO(frame)) as image:
        for n in ui['nodes']:
            box = n.get('bounds')
            if not box or not n.get('clickable') or n['y'] <= top or n.get('editable'):
                continue
            left, y, right, bottom = box
            if not (right>left and bottom>y and y>=top):continue
            if region_bounds and (box==list(region_bounds) or not (region_bounds[0]<=n['x']<=region_bounds[2] and region_bounds[1]<=n['y']<=region_bounds[3])):continue
            label = _label(n)
            if label in ('drafts','shop','follow','message','subscribe','add friends','create','unfollow','friends','following','repost','share','report','remove','favorite','like','comment'):
                continue
            native = re.search(r'(?:/video/|(?:video|post) id[: ]+)(\d{5,})\b', label)
            if native:
                key = _hash('video', native[1])
            else:
                x1, y1, x2, y2 = [round(v * d/1000) for v,d in zip(box, image.size * 2)]
                w, h = x2-x1, y2-y1
                patch = image.crop((x1+w//6, y1+h//4, x2-w//6, y2-h//4)).convert('RGB').resize((8,8))
                if not label and not any(ImageStat.Stat(patch).stddev):
                    cells.append((None,n,None))
                    continue
                stable = re.sub(r'\b[\d.,]+[kmb]?(?:\s+(?:views?|likes?|plays?|days? ago))?\b|'
                                r'\bpinned\b', '', label).strip(' ,.')
                cover = bytes(v//24 for v in patch.tobytes())
                key = _hash('cover', stable, cover.hex())
            if covers is not None:covers[id(n)]=_cover_descriptor(image,box)
            cells.append((key, n, None))
    return sorted(cells, key=lambda row:(row[1]['y'], row[1]['x']))


def _clipped_tiles(rows,region):
    bounds=region.get('bounds') if region else None
    if not bounds:return {}
    visible=[]
    for _,n,_ in rows:
        box=n.get('bounds')
        if not box:continue
        top=max(bounds[1],box[1]);bottom=min(bounds[3],box[3])
        if bottom>top:visible.append((n,top,bottom))
    full=max((b-t for _,t,b in visible),default=0)
    clipped={}
    for n,t,b in visible:
        if b-t>=full:continue
        if t==bounds[1]:clipped[id(n)]='top'
        elif b==bounds[3]:clipped[id(n)]='bottom'
    return clipped


def _study_list_region(ui):
    """Use actual vertical content, not an overlapping tab pager."""
    candidates=[]
    for region in ui.get('scrollRegions', ()):
        bounds=region.get('bounds')
        if not isinstance(bounds,(list,tuple)) or len(bounds)!=4:continue
        l,t,r,b=bounds
        if r<=l or b<=t:continue
        actions=set(region.get('nativeActions', ()))
        if actions.intersection(('left','right')):continue
        label=str(region.get('label','')).lower().replace(' ','')
        # GridView and its enclosing ViewPager can have identical bounds.
        # A short profile grid can fit entirely in the selected ViewPager
        # while its separate Story Highlights rail exposes a smaller
        # RecyclerView. Prefer the actual profile content pane when there
        # is no nested vertical grid/list; do not confuse the highlight
        # rail with the content below its tab strip.
        if 'pager' in label:
            nodes=ui.get('nodes') or []
            # Header text can scroll out of the actual viewport while a
            # short Posts grid remains visible in the same content pane.
            # Positive native tile geometry (separate clickable siblings,
            # aligned in a row inside the pane) identifies this content
            # without treating a plain horizontal pager as a vertical list.
            cells=[n['bounds'] for n in nodes if n.get('clickable') and not n.get('editable')
                   and n.get('bounds') and len(n['bounds'])==4 and
                   l<=n['bounds'][0]<n['bounds'][2]<=r and t<=n['bounds'][1]<n['bounds'][3]<=b
                   and tuple(n['bounds'])!=(l,t,r,b)]
            grid_row=any(a[1]==z[1] and a[3]==z[3] and (a[2]<=z[0] or z[2]<=a[0])
                         for i,a in enumerate(cells) for z in cells[i+1:])
            if nodes and (_header(ui) or grid_row):
                candidates.append((1,-(r-l)*(b-t),t,region))
            continue
        is_list=any(k in label for k in ('grid','list','recycler','scroll'))
        # A nested actual content grid remains authoritative. Other lists
        # within a profile pager retain preference over the enclosing pane.
        priority=2 if 'grid' in label else (1 if is_list else 0)
        candidates.append((priority,-(r-l)*(b-t),t,region))
    pagers=[x for x in candidates if 'pager' in str(x[3].get('label','')).lower()]
    if pagers:
        def in_pager(x):
            a,b,c,e=x[3]['bounds']
            return any(p[3]['bounds'][0]<=a and p[3]['bounds'][1]<=b and c<=p[3]['bounds'][2] and e<=p[3]['bounds'][3] for p in pagers)
        candidates=[x for x in candidates if in_pager(x)] or candidates
    return max(candidates,key=lambda x:x[:3],default=(False,0,0,{}))[3]


def _measured_study_scroll(ui,region,point):
    from android import scroll_regions
    x,y,x2,y2=(point[k] for k in ('x','y','x2','y2'))
    finger=('up' if x==x2 and y2<y else 'down' if x==x2 and y2>y else 'left' if y==y2 and x2<x else 'right' if y==y2 and x2>x else None)
    if not region or not finger:return None
    binding=dict(regionId=region['id'],regionDigest=scroll_regions.region_digest(region),fingerDirection=finger,gesture=point)
    return binding if scroll_regions.resolve(ui,binding) else None


def _observed_following_tab(ui,frame,subject,rows):
    """Exact visible subject, actual tab text and measured selected underline."""
    if not frame or not subject:return None
    region=_study_list_region(ui)
    if not region or 'recycler' not in str(region.get('label','')).casefold():return None
    panes=[r for r in ui.get('scrollRegions',()) if 'pager' in str(r.get('label','')).casefold()
           and r.get('bounds') and r['bounds'][0]<=region['bounds'][0] and
           r['bounds'][1]<=region['bounds'][1] and region['bounds'][2]<=r['bounds'][2]]
    if not panes:return None
    pane=min(panes,key=lambda r:region['bounds'][1]-r['bounds'][1])
    tabs=[n for n in rows if n.get('bounds') and n['bounds'][3]<=pane['bounds'][1]
          and _stat(n) in ('following','followers','suggested')]
    following=_one(n for n in tabs if _stat(n)=='following')
    followers=_one(n for n in tabs if _stat(n)=='followers')
    if not following or not followers:return None
    if not any(_label(n) in (subject,subject.lstrip('@')) and n.get('bounds') and n['bounds'][3]<following['bounds'][1] for n in rows):return None
    # Measure the actual band between the labels and the content pane.
    # A full-width divider is not a selected underline; an isolated line
    # spans the real Following label while leaving the adjacent tab clear.
    import numpy as np
    with Image.open(io.BytesIO(frame)) as image:
        w,h=image.size
        top=round(max(n['bounds'][3] for n in tabs)*h/1000)
        bottom=round(pane['bounds'][1]*h/1000)
        if bottom<=top:return None
        ar=np.asarray(image.convert('L'))[top:bottom]
    x0,x1=(round(following['bounds'][i]*w/1000) for i in (0,2))
    others=[round(n['x']*w/1000) for n in tabs if n is not following]
    lo,hi=int(ar.min()),int(ar.max())
    if hi<=lo or x1<=x0:return None
    dark=ar<(lo+hi)/2
    if not any(row[x0:x1].all() and all(not row[min(w-1,x)] for x in others) for row in dark):return None
    return following


def _following_row_pitch(rows):
    """Measure actual native list card spacing, not the username glyph height."""
    from statistics import median
    centers=sorted({node['y'] for _,node,_ in rows if isinstance(node.get('y'),(int,float))})
    spacing=[b-a for a,b in zip(centers,centers[1:]) if b>a]
    return median(spacing) if spacing else None


def _following_row_progress(before,after,*,reverse=False):
    """Actual shared row displacement, independent of minor OCR-box jitter.

    No common row is a coverage gap handled by the existing anchor recovery,
    rather than evidence of a motionless viewport.
    """
    from statistics import median
    old={key:node for key,node,_ in before if key}
    new={key:node for key,node,_ in after if key}
    shared=set(old)&set(new)
    if not shared:return bool(old or new)
    pitches=[p for p in (_following_row_pitch(before),_following_row_pitch(after)) if p]
    if not pitches:
        return [(k,n['y']) for k,n,_ in before]!=[(k,n['y']) for k,n,_ in after]
    # A full row displacement, allowing for the actual measured text box
    # extent, is useful progress. Tiny OCR center differences are not.
    extent=[n['bounds'][3]-n['bounds'][1] for n in (*old.values(),*new.values()) if n.get('bounds')]
    pitch=min(pitches)
    text_extent=median(extent) if extent else 0
    movement=median((new[k]['y']-old[k]['y'] if reverse else old[k]['y']-new[k]['y']) for k in shared)
    return movement>=max(0,pitch-text_extent) and movement>0


def _study_scroll_step(region,top,rows,limit=None,*,row_pitch=None,forward=False,thumbnail_floor=None):
    """Keep measured complete interior items available to overlap."""
    import math
    l,t,r,b=region.get('bounds',(0,top,1000,920))
    t=max(t,top)
    span=b-t
    if span<=0:raise StudyUnavailable('Scroll area unavailable')
    complete=[]
    for key,node,_ in rows:
        box=node.get('bounds')
        if key and box and t<box[1]<box[3]<b:
            complete.append(box[3]-box[1])
    reserve=max(max(complete,default=0),math.ceil(row_pitch) if row_pitch else 0)
    maximum=max(1,span-reserve)
    step=maximum if limit is None else min(maximum,limit)
    if row_pitch and forward:
        # A recovered overlap must not shrink the next forward gesture to a
        # sub-row tap. The floor is the measured current row spacing.
        step=max(step,min(maximum,math.ceil(row_pitch)))
    if thumbnail_floor:
        # An overlap correction must remain a genuine gesture, not
        # degenerate into a tap inside a clickable thumbnail.
        step=max(step,min(span,math.ceil(thumbnail_floor)))
    return (l+r)//2,(t+b)//2,step


def _observed_selected_grid(ui, frame):
    """Positive structural measurement of the selected grid, with no fixed
    image sizes, contrast, glyph aspect ratios, or saved screen coordinates."""
    region=_study_list_region(ui)
    surface=str(region.get('label','')).lower() if region else ''
    if not region or not ('grid' in surface or 'pager' in surface) or not frame:return None
    import numpy as np
    with Image.open(io.BytesIO(frame)) as image:
        w,h=image.size
        x0,y0,x1,_=[round(v*dim/1000) for v,dim in zip(region['bounds'],(w,h,w,h))]
        if y0<=0 or x1<=x0:return None
        ar=np.array(image.convert('L'))[:y0,x0:x1]
    hist=np.bincount(ar.ravel(),minlength=256);prob=hist/hist.sum()
    weight=np.cumsum(prob);mu=np.cumsum(prob*np.arange(256));total=mu[-1]
    contrast=np.divide((total*weight-mu)**2,weight*(1-weight),out=np.zeros_like(weight),where=(weight>0)&(weight<1))
    threshold=int(contrast.argmax());bg=int(hist.argmax())
    mask=ar<=threshold if bg>threshold else ar>threshold
    # Connected components from actual image rows, without an external
    # shape model or prior geometry. Full original pixels remain the input.
    parent=[];bounds=[]
    def root(i):
        while parent[i]!=i:
            parent[i]=parent[parent[i]];i=parent[i]
        return i
    previous=[]
    for y,row in enumerate(mask):
        edges=np.flatnonzero(np.diff(np.r_[False,row,False].astype(np.int8)))
        current=[]
        for a,b in zip(edges[::2],edges[1::2]):
            i=len(parent);parent.append(i);bounds.append((int(a),y,int(b),y+1));current.append((a,b,i))
            for c,e,j in previous:
                if c<b and a<e:parent[root(j)]=root(i)
        previous=current
    groups={}
    for i,(a,b,c,e) in enumerate(bounds):
        j=root(i);old=groups.get(j)
        groups[j]=(min(a,old[0]),min(b,old[1]),max(c,old[2]),max(e,old[3])) if old else (a,b,c,e)
    boxes=list(groups.values())
    # A selected-tab underline is the bottommost horizontal component
    # adjacent to the grid, not a divider spanning the entire native pane.
    lines=[b for b in boxes if b[2]-b[0]>b[3]-b[1] and b[2]-b[0]<x1-x0]
    if not lines:return None
    # The bottommost dark fragment can be the first thumbnail boundary.
    # Select the first measured underline with a positive grid structure,
    # preferring the actual two nearest aligned glyph rows over page text.
    for underline in sorted(lines,key=lambda b:(b[3],b[2]-b[0]),reverse=True):
        candidates=[b for b in boxes if underline[0]<=b[0]<b[2]<=underline[2] and b[3]<=underline[1]]
        matches={}
        for a in candidates:
            for b in candidates:
                if a[3]>b[1] or max(a[0],b[0])>=min(a[2],b[2]):continue
                matches.setdefault((a[1],a[3],b[1],b[3]),set()).add((max(a[0],b[0]),min(a[2],b[2])))
        layouts=[(k,cols) for k,cols in matches.items() if len(cols)>1]
        if not layouts:continue
        rows,cols=max(layouts,key=lambda r:(r[0][3],r[0][1],len(r[1])))
        left,right=min(a for a,b in cols)+x0,max(b for a,b in cols)+x0
        top,bottom=rows[0],rows[3]
        break
    else:return None
    return dict(state='selected',box=dict(x1=left/w,y1=top/h,x2=right/w,y2=bottom/h),
                top=round(1000*y0/h),region=region.get('id'),surface=ui.get('surface'))


def _profile_two_tab_strip(ui,frame):
    """Measure the real complete Posts/Reposts strip, including opposed arrows.

    A positively selected Posts grid binds the actual glyph row. Components
    are grouped by measured glyph height rather than saved tab positions.
    Two opposed, equally sized arrow components identify Reposts; a third
    tab or ambiguous icon is not evidence that Likes is absent.
    """
    measured=_observed_selected_grid(ui,frame)
    if not measured:return None
    import numpy as np
    from collections import deque
    with Image.open(io.BytesIO(frame)) as image:
        w,h=image.size;box=measured['box']
        top,bottom=round(box['y1']*h),round(box['y2']*h)
        ar=np.array(image.convert('L'))[top:bottom,:]
    if not ar.size:return None
    hist=np.bincount(ar.ravel(),minlength=256);prob=hist/hist.sum()
    weight=np.cumsum(prob);mu=np.cumsum(prob*np.arange(256));contrast=np.divide((mu[-1]*weight-mu)**2,weight*(1-weight),out=np.zeros_like(weight),where=(weight>0)&(weight<1))
    threshold=int(contrast.argmax())
    if hist.argmax()<=threshold:return None
    mask=ar<=threshold
    seen=set();components=[]
    for y,x in zip(*np.nonzero(mask)):
        if (y,x) in seen:continue
        queue=deque([(int(y),int(x))]);seen.add((y,x));points=[]
        while queue:
            yy,xx=queue.popleft();points.append((yy,xx))
            for dy,dx in ((0,1),(0,-1),(1,0),(-1,0)):
                cy,cx=yy+dy,xx+dx
                if 0<=cy<mask.shape[0] and 0<=cx<mask.shape[1] and mask[cy,cx] and (cy,cx) not in seen:
                    seen.add((cy,cx));queue.append((cy,cx))
        bounds=(min(p[1] for p in points),min(p[0] for p in points),max(p[1] for p in points)+1,max(p[0] for p in points)+1)
        components.append((bounds,points))
    groups=[]
    for component in sorted(components,key=lambda r:r[0][0]):
        bounds=component[0]
        if groups and bounds[0]-max(c[0][2] for c in groups[-1])<=bottom-top:
            groups[-1].append(component)
        else:groups.append([component])
    if len(groups)!=2:return None
    posts=[g for g in groups if min(c[0][0] for c in g)<=box['x1']*w and max(c[0][2] for c in g)>=box['x2']*w]
    if len(posts)!=1:return None
    other=next(g for g in groups if g is not posts[0])
    if len(other)!=2:return None
    (a,ap),(b,bp)=other
    aw,ah=a[2]-a[0],a[3]-a[1];bw,bh=b[2]-b[0],b[3]-b[1]
    if not (ah>aw and bh>bw and abs(aw-bw)<=1 and abs(ah-bh)<=1 and max(a[1],b[1])<min(a[3],b[3])):return None
    def bitmap(bounds,points):
        z=np.zeros((bounds[3]-bounds[1],bounds[2]-bounds[0]),dtype=np.uint8)
        for y,x in points:z[y-bounds[1],x-bounds[0]]=255
        return np.array(Image.fromarray(z).resize((max(aw,bw),max(ah,bh)),Image.Resampling.NEAREST))>0
    aa,bb=bitmap(a,ap),bitmap(b,bp)
    if np.count_nonzero(aa!=np.rot90(bb,2))>=np.count_nonzero(aa!=bb):return None
    repost=dict(x1=min(a[0],b[0])/w,y1=(top+min(a[1],b[1]))/h,x2=max(a[2],b[2])/w,y2=(top+max(a[3],b[3]))/h)
    return dict(posts=box,reposts=repost,gridTop=measured['top'],region=measured['region'],
                surface=measured['surface'],threshold=threshold)


def _visual_reposts_top(ui,frame,handle,evidence):
    """Retain only a positively observed selected arrow tab on the same native surface."""
    if not evidence or evidence.get('handle')!=handle or _header(ui) not in (None,handle) or not _eligible(ui) or not frame:return None
    region=_study_list_region(ui)
    if not region or 'grid' not in str(region.get('label','')).lower():return None
    if evidence.get('selected') and region.get('id')==evidence.get('region') and ui.get('surface')==evidence.get('surface'):
        if _header(ui) is None:return region['bounds'][1]
    if _header(ui)!=handle:return None
    # A selected Posts glyph visibly contradicts selected Reposts.
    if _observed_selected_grid(ui,frame):return None
    import numpy as np
    box=evidence['reposts'];shift=(region['bounds'][1]-evidence['gridTop'])/1000
    with Image.open(io.BytesIO(frame)) as image:
        w,h=image.size;ar=np.array(image.convert('L'))
        top=round((box['y2']+shift)*h);bottom=round(region['bounds'][1]*h/1000)
        left,right=round(box['x1']*w),round(box['x2']*w);center=(left+right)/2
    if not 0<=top<bottom<=h:return None
    # Actual underline sits below the measured arrow glyph, spans its width,
    # and is not the full-width page divider.
    for row in ar[top:bottom]:
        edges=np.flatnonzero(np.diff(np.r_[False,row<=evidence['threshold'],False].astype(np.int8)))
        if any(a<center<b and right-left<=b-a<w for a,b in zip(edges[::2],edges[1::2])):
            return region['bounds'][1]
    return None


def _visual_posts_top(ui,frame,handle,evidence):
    if not isinstance(evidence,dict) or evidence.get('handle')!=handle or _header(ui) not in (None,handle):
        return None
    if ui.get('package') not in PACKAGES or not _eligible(ui) or not frame:return None
    if evidence.get('mode')=='observed-grid-structure':
        measured=_observed_selected_grid(ui,frame)
        if measured:return measured['top']
        region=_study_list_region(ui)
        # Same native grid and foreground window retain observed tab
        # selection during scrolling; no guessed selected tab after a
        # different native surface or region.
        if region and region.get('id')==evidence.get('region') and ui.get('surface')==evidence.get('surface'):
            return region['bounds'][1]
        return None
    from android import interaction_proof
    coord=evidence.get('point');proof=evidence.get('proof')
    if not isinstance(coord,dict) or interaction_proof.verify(proof,ui,frame,'tap',coord).get('status')!='verified':return None
    return coord['y']


def _readonly_profile_point(ui,frame,binding):
    if not isinstance(binding,dict) or not frame:return None
    section=binding.get('section');handle=binding.get('handle')
    if section not in TABS or not re.fullmatch(HANDLE,handle or ''):return None
    if binding.get('kind')=='visual-grid-tile':
        if section not in ('likes','reposts') or not _eligible(ui) or _header(ui) not in (None,handle):return None
        top=_visual_reposts_top(ui,frame,handle,binding.get('visualReposts')) if section=='reposts' else None
        if top is None and not _active(ui,section):return None
        region=_study_list_region(ui);row=binding.get('row') or {};boxes=row.get('boxes');refs=row.get('covers')
        col=binding.get('column')
        if not region or 'grid' not in str(region.get('label','')).casefold() or not isinstance(boxes,list) or not isinstance(refs,list) or len(boxes)!=len(refs) or type(col) is not int or not 0<=col<len(boxes):return None
        l,t,r,b=region['bounds']
        if any(not (len(box)==4 and l<=box[0]<box[2]<=r and t<=box[1]<box[3]<=b) for box in boxes):return None
        with Image.open(io.BytesIO(frame)) as image:
            for box,ref in zip(boxes,refs):
                if _cover_distance(_cover_descriptor(image,box),bytes.fromhex(ref))>row.get('variation',0.):return None
        box=boxes[col];node=dict(x=(box[0]+box[2])//2,y=(box[1]+box[3])//2)
        data=dict(x=node['x'],y=node['y'])
        import phone_control as android
        hit=android.control(ui,'tap',data)
        if hit and _label(hit) in ('follow','follow back','unfollow','like','share','send','post','repost','message','remove','requested','friends','following'):return None
        return data if android.resident_effect_safe(ui,'tap',data) else None
    if binding.get('kind')=='visual-tab':
        if section not in ('posts','reposts') or _header(ui)!=handle or not _eligible(ui):return None
        evidence=binding.get('visualPosts') if section=='posts' else binding.get('visualReposts')
        if not isinstance(evidence,dict) or evidence.get('handle')!=handle:return None
        from android import interaction_proof
        data=evidence.get('point');proof=evidence.get('proof')
        if not isinstance(data,dict) or interaction_proof.verify(proof,ui,frame,'tap',data).get('status')!='verified':return None
        stats=_following(ui);region=_study_list_region(ui)
        if not stats or not region or not stats['y']<data['y']<=region['bounds'][1]:return None
        import phone_control as android
        hit=android.control(ui,'tap',data)
        if hit and _label(hit) in ('follow','follow back','unfollow','like','share','send','post','repost','message','remove','requested','friends','following'):return None
        return data if android.resident_effect_safe(ui,'tap',data) else None
    if binding.get('kind')=='tab':
        if _header(ui)!=handle:return None
        node=_tab(ui,section)
    elif binding.get('kind')=='tile':
        if _header(ui) not in (None,handle):return None
        top=(_visual_posts_top(ui,frame,handle,binding.get('visualPosts')) if section=='posts' else
             _visual_reposts_top(ui,frame,handle,binding.get('visualReposts')) if section=='reposts' else None)
        if top is None and not _active(ui,section):return None
        covers={}
        rows=_tiles(ui,frame,section,verified_top=top,covers=covers)
        node=_one(n for key,n,_ in rows if key==binding.get('key'))
        if node is None and binding.get('cover'):
            # A measured unchanged native point + actual cover identity can
            # rebind across observed JPEG variation; never guess another tile.
            try:reference=bytes.fromhex(binding['cover'])
            except (TypeError,ValueError):return None
            node=_one(n for _,n,_ in rows if n.get('bounds')==binding.get('bounds')
                      and {'x':n['x'],'y':n['y']}==binding.get('point')
                      and id(n) in covers and _cover_distance(covers[id(n)],reference)<=binding.get('variation',0.))
    else:return None
    if not node or node.get('editable'):return None
    data=dict(x=node['x'],y=node['y'])
    import phone_control as android
    hit=android.control(ui,'tap',data)
    # Do not allow a measured read-only destination to overlap an actual
    # distinct external-effect control. No accessibility hit is mandatory.
    if hit and hit!=node and _label(hit) in ('follow','follow back','unfollow','like','share','send',
                    'post','repost','message','remove','requested','friends','following'):return None
    return data if android.resident_effect_safe(ui,'tap',data) else None


def _visual_seek_clock(ui,frame):
    """Measured visible playback fraction from an actual native SeekBar.

    A progress label is not guaranteed on every player. Never tap or scrub
    to reveal it; require a real native horizontal region and a visible,
    coherent two-plateau track in the paired frame.
    """
    if not frame:return None
    region=_one(r for r in ui.get('scrollRegions',())
                if str(r.get('label','')).casefold()=='seekbar'
                and set(r.get('nativeActions',())).intersection(('forward','backward')))
    if not region:return None
    bounds=region.get('bounds')
    if not isinstance(bounds,(list,tuple)) or len(bounds)!=4:return None
    with Image.open(io.BytesIO(frame)) as original:
        im=original.convert('L');w,h=im.size
        x0,y0,x1,y1=[round(v*d/1000) for v,d in zip(bounds,(w,h,w,h))]
        if not (0<=x0<x1<=w and 0<=y0<y1<=h and x1-x0>y1-y0):return None
        n=x1-x0;middle=(y0+y1)//2;half=max(2,(y1-y0)//6);pix=im.load()
        rows=[]
        margin=max(2,n//100)
        if n<=2*margin:return None
        for y in range(max(y0,middle-half),min(y1,middle+half+1)):
            sums=[0];squares=[0]
            for x in range(x0,x1):
                v=pix[x,y];sums.append(sums[-1]+v);squares.append(squares[-1]+v*v)
            def variance(a,b):
                return max(0.,squares[b]-squares[a]-(sums[b]-sums[a])**2/(b-a))
            split=min(range(margin,n-margin+1),key=lambda j:variance(0,j)+variance(j,n))
            left=sums[split]/split;right=(sums[n]-sums[split])/(n-split)
            contrast=abs(left-right);error=(variance(0,split)+variance(split,n))/n
            # Track separation must dominate actual residual pixel noise.
            # Adjacent native-track rows independently corroborate the
            # same boundary, rather than accepting a video-edge artifact.
            if contrast>=16 and error*16<=contrast*contrast:
                rows.append((y,split,error))
        tolerance=max(1,round(n*.003))
        pairs=[(a[2]+b[2],(a[1]+b[1])/2) for a in rows for b in rows
               if b[0]==a[0]+1 and abs(a[1]-b[1])<=tolerance]
        if not pairs:return None
        _,split=min(pairs)
        return round(1000*split/n),1000


def _clock(ui):
    for n in ui['nodes']:
        match = re.fullmatch(r'(?:playback |video )?(?:progress[,:]? )?(\d+):([0-5]\d)\s*(?:/|of)\s*(\d+):([0-5]\d)', _label(n))
        if match:
            m, s, end_m, end_s = map(int, match.groups())
            if 0 <= m*60+s <= end_m*60+end_s and end_m*60+end_s:
                return m*60+s, end_m*60+end_s
        percent = re.fullmatch(r'(?:(?:playback|video) )?(?:progress|seek bar)[,:]? (\d{1,3})%', _label(n))
        if percent and int(percent[1]) <= 100:
            return int(percent[1]), 100


def _player_media_labels(ui):
    # Actual content-related media labels only, not generic navigation.
    labels=[]
    for n in ui['nodes']:
        label=_label(n)
        media=(label.startswith(('sound','original sound','music','audio')) or
               n.get('clickable') and re.match(r'^(?:sound|effect)(?:\s*[:·-]\s*|\s+)',label) or
               re.match(r'^(?:sound|effect)\s*[:·-]\s*\S',label))
        if media and label not in ('sound','effect','sound button','effect button','sound tab','effect tab'):
            labels.append(n['label'])
    return labels


def _player_content_text(ui,creator):
    """Native accessibility roles are context, not authored video text.
    All labels and full original pixels remain available to the model."""
    text=[];controls=[]
    for node in ui['nodes']:
        label=node.get('label')
        if not label:continue
        target=controls if node.get('editable') or node.get('clickable') else text
        if label not in target:target.append(label)
    return dict(visibleText=text,interfaceControls=controls)


def _movie(ui):
    # An opened media player needs its own identity, not the grid title.
    nodes = ui['nodes']
    rail = nodes
    if not any(re.match(r'^(?:un)?like video\b|^like$|^video liked$|^read or add comments\b|^comments?$', _label(n)) for n in rail):
        return
    creator = _one(_label(n) for n in rail if _label(n).endswith(' profile'))
    if not creator:
        creator = _one(_label(n) for n in nodes if re.fullmatch(HANDLE, _label(n)))
    if not creator:return
    sound = [_label(n) for n in rail if _label(n).startswith('sound')]
    return (creator, tuple(sound)), _player_content_text(ui,creator)


def _sample(frame):
    with Image.open(io.BytesIO(frame)) as image:
        w, h = image.size
        return image.crop((w//8, h//5, 3*w//4, 3*h//4)).convert('L').resize((12,12)).tobytes()


def _distance(a, b):
    return sum(abs(x-y) for x,y in zip(a,b)) / len(a)


def _recurrent_visual_cycle(history):
    from bisect import bisect_left
    from statistics import median
    if len(history)<3:return None
    times=[t for t,_ in history];samples=[v for _,v in history]
    adjacent=[_distance(a,b) for a,b in zip(samples,samples[1:])]
    noise=median(adjacent) if adjacent else 0
    now=times[-1];current=samples[-1]
    for j in range(len(history)-2,0,-1):
        if _distance(samples[j],current)>noise:continue
        period=now-times[j];start=times[j]-period
        if start<times[0]:continue
        first=bisect_left(times,start,0,j)
        matched=[];last=j-1
        for k in range(first,j):
            if any(_distance(samples[k],v)<=noise for v in matched):continue
            m=bisect_left(times,times[k]+period,j,len(times))
            options=[i for i in (m-1,m) if j<=i<len(times) and i>last and _distance(samples[k],samples[i])<=noise]
            if options:
                last=min(options,key=lambda i:abs(times[i]-(times[k]+period)))
                matched.append(samples[k])
        # A recurring sequence needs more than one distinct observed state.
        if len(matched)>1:return period
    return None


# Reuse the same full-image Vision request for both batch and streaming OCR.
_VISION_RECOGNIZE_SWIFT=r'''
import Foundation
import Vision
func recognize(_ path:String) -> [[String:Any]]? {
 return autoreleasepool {
  let req=VNRecognizeTextRequest()
  do {
   try VNImageRequestHandler(url:URL(fileURLWithPath:path)).perform([req])
   return (req.results ?? []).compactMap { row in
    guard let t=row.topCandidates(1).first?.string else{return nil}
    let b=row.boundingBox
    return ["text":t,"x":Double(b.midX)*1000,"y":Double(1-b.midY)*1000]
   }
  } catch { return nil }
 }
}
'''


class _PlaybackOCR:
    """One process, transient image inputs, exact-frame observations during playback."""
    _script=_VISION_RECOGNIZE_SWIFT+r'''
// Vision manages its own parallelism. Keep one external request in
// flight: concurrent request submission can deadlock its capacity queue.
while let input=readLine() {
 let fields=input.split(separator:"\t",maxSplits:1,omittingEmptySubsequences:false)
 guard fields.count==2,let index=Int(fields[0]) else {continue}
 let path=String(fields[1])
 let rows=recognize(path)
 try? FileManager.default.removeItem(atPath:path)
 let packet:[String:Any]=["index":index,"rows":rows as Any? ?? NSNull()]
 if var data=try? JSONSerialization.data(withJSONObject:packet) {
  data.append(10)
  FileHandle.standardOutput.write(data)
 }
}
'''
    def __init__(self):
        import sys,tempfile,subprocess,queue,threading
        self._frames={};self._results={};self._pending=queue.Queue()
        self._stop=threading.Event();self._sealed=False;self._proc=None
        self._directory=None;self._writer=None;self._reader=None
        if sys.platform!='darwin':return
        try:
            self._directory=tempfile.TemporaryDirectory(prefix='room-playback-ocr-')
            self._proc=subprocess.Popen(['/usr/bin/swift','-e',self._script],stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,bufsize=1)
        except OSError:
            if self._directory:self._directory.cleanup()
            self._directory=None;return
        self._writer=threading.Thread(target=self._write,name="TikTok playback OCR input",daemon=True)
        self._reader=threading.Thread(target=self._read,name="TikTok playback OCR results",daemon=True)
        self._writer.start();self._reader.start()

    def submit(self,frame):
        # No disk write or model wait on the handset's observation loop.
        if self._proc is None or self._sealed or self._proc.poll() is not None:return
        if frame in self._frames:return
        index=len(self._frames);self._frames[frame]=index
        self._pending.put_nowait((index,frame))

    def _write(self):
        from pathlib import Path
        try:
            while not self._stop.is_set():
                item=self._pending.get()
                if item is None:break
                index,frame=item
                path=Path(self._directory.name)/f'{index}.jpg'
                path.write_bytes(frame)
                self._proc.stdin.write(f'{index}\t{path}\n');self._proc.stdin.flush()
        except (OSError,ValueError):pass
        finally:
            try:self._proc.stdin.close()
            except (OSError,ValueError):pass

    def _read(self):
        import json
        try:
            for line in self._proc.stdout:
                try:
                    packet=json.loads(line);index=packet['index'];rows=packet['rows']
                    if type(index) is int and isinstance(rows,list):self._results[index]=rows
                except (KeyError,ValueError,TypeError):continue
        except (OSError,ValueError):pass

    def finish(self,frames,check):
        if self._proc is None:return {}
        # Close input only after all observed frames were queued. Any
        # unfinished, failed or missing image is retried by the exact batch
        # path, not treated as evidence that it contained no text.
        if not self._sealed:self._sealed=True;self._pending.put_nowait(None)
        while self._proc.poll() is None:
            check()
            self._reader.join(timeout=.2)
        self._writer.join();self._reader.join()
        return {frame:self._results[self._frames[frame]] for _,frame in frames
                if frame in self._frames and self._frames[frame] in self._results}

    def close(self):
        self._stop.set()
        if not self._sealed:self._sealed=True;self._pending.put_nowait(None)
        if self._proc:
            if self._proc.poll() is None:
                self._proc.terminate()
                try:self._proc.wait(timeout=2)
                except __import__('subprocess').TimeoutExpired:self._proc.kill();self._proc.wait()
            if self._writer:self._writer.join()
            if self._reader:self._reader.join()
            try:self._proc.stdout.close()
            except (OSError,ValueError):pass
        if self._directory:self._directory.cleanup()
        self._frames.clear();self._results.clear()


def _keyframe_text_observations(frames,controls_by_time,check,raw_by_frame=None,*,preserve_spelling=False):
    import tempfile,subprocess,json,sys
    from pathlib import Path
    if sys.platform!='darwin':return [[] if preserve_spelling else set() for _ in frames]
    swift=_VISION_RECOGNIZE_SWIFT+r'''
import Dispatch
let paths=Array(CommandLine.arguments.dropFirst(2))
let workers=min(paths.count,max(1,Int(CommandLine.arguments[1]) ?? ProcessInfo.processInfo.activeProcessorCount))
var result=[[[String:Any]]](repeating: [],count:paths.count)
var failed=[Int]()
let lock=NSLock()
// Every worker has its own Vision request and image handler, and writes
// into the original index under a lock. Utility QoS leaves interactive
// work to the host's scheduler rather than enforcing a frame limit.
if workers>0 {
 DispatchQueue.global(qos:.utility).sync {
  DispatchQueue.concurrentPerform(iterations:workers) { worker in
   for i in stride(from:worker,to:paths.count,by:workers) {
    let rows=recognize(paths[i])
    lock.lock()
    if let rows=rows {result[i]=rows} else {failed.append(i)}
    lock.unlock()
   }
  }
 }
}
// If any simultaneous Vision request failed, try that exact image in
// isolation before returning the same empty observation as the old path.
for i in failed {result[i]=recognize(paths[i]) ?? []}
print(String(data:try JSONSerialization.data(withJSONObject:result),encoding:.utf8)!)
'''
    raw_by_frame=raw_by_frame or {}
    try:
        with tempfile.TemporaryDirectory() as directory:
            paths=[]
            by_frame={}
            original_indices=[]
            # Reuse OCR only for identical JPEG bytes (dict equality checks
            # the full source). Never infer text continuity from motion or
            # a changed thumbnail. Native controls are matched separately
            # for each original timestamp after expanding these results.
            for _,frame in frames:
                check()
                if frame in raw_by_frame:
                    original_indices.append(None);continue
                index=by_frame.get(frame)
                if index is None:
                    index=len(paths);by_frame[frame]=index
                    p=Path(directory)/f'{index}.jpg';p.write_bytes(frame);paths.append(str(p))
                original_indices.append(index)
            import os
            workers=min(len(paths),os.cpu_count() or 1)
            def recognize(worker_count):
                work=subprocess.Popen(['/usr/bin/swift','-e',swift,str(worker_count),*paths],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
                try:
                    while True:
                        check()
                        try:out,err=work.communicate(timeout=.5);break
                        except subprocess.TimeoutExpired:continue
                finally:
                    if work.poll() is None:work.terminate();work.communicate()
                return None if work.returncode else json.loads(out)
            decoded=recognize(workers) if paths else []
            if (decoded is None or len(decoded)!=len(paths)) and workers>1:
                check();decoded=recognize(1)
            if decoded is None or len(decoded)!=len(paths):decoded=[[] for _ in paths]
            decoded=[raw_by_frame[frame] if index is None else decoded[index] for (_,frame),index in zip(frames,original_indices)]
    except (OSError,ValueError):decoded=[raw_by_frame.get(frame,[]) for _,frame in frames]
    if len(decoded)!=len(frames):return [[] if preserve_spelling else set() for _ in frames]
    result=[]
    for (stamp,_),rows in zip(frames,decoded):
        controls=controls_by_time.get(stamp,())
        text=set();actual=[]
        if preserve_spelling:rows=sorted(rows,key=lambda row:(row.get('y',0),row.get('x',0)))
        for row in rows:
            original=' '.join(str(row['text']).split())
            label=original.casefold()
            if not label:continue
            tokens=set(re.findall(r'\w+',label))
            native=False
            for control in controls:
                bounds=control.get('bounds')
                if not bounds or not (bounds[0]<=row['x']<=bounds[2] and bounds[1]<=row['y']<=bounds[3]):continue
                own=' '.join(str(control.get('label','')).casefold().split())
                if label==own or tokens and tokens<=set(re.findall(r'\w+',own)):
                    native=True;break
            if not native and label not in text:
                text.add(label);actual.append(original)
        result.append(actual if preserve_spelling else text)
    return result



def _ocr_line_tokens(value):
    import unicodedata
    return tuple(re.findall(r'\w+',unicodedata.normalize('NFKC',value).casefold()))


def _same_ocr_line(a,b):
    # For selection, repeated/cropped lines and single-character recognition
    # variants aren't a new visual event. The full text evidence keeps
    # distinct actual readings even when a visual frame is not selected.
    if not a or not b:return False
    if a==b:return True
    short,long=sorted((a,b),key=len)
    if any(long[j:j+len(short)]==short for j in range(len(long)-len(short)+1)):return True
    x,y=' '.join(a),' '.join(b)
    if abs(len(x)-len(y))>1:return False
    if len(x)==len(y):return sum(p!=q for p,q in zip(x,y))<=1
    x,y=sorted((x,y),key=len)
    return any(y[:j]+y[j+1:]==x for j in range(len(y)))


def _whole_clip_text(frames,text_by_time,found):
    """Distinct actual text evidence across the clip, independent of image count."""
    import unicodedata
    def original(value):return ' '.join(value.split()) if isinstance(value,str) else ''
    def normalized(value):return unicodedata.normalize('NFKC',original(value)).casefold()
    records={};per_frame=[]
    for i,((stamp,_),image_text) in enumerate(zip(frames,found)):
        source=text_by_time.get(stamp) or {}
        if isinstance(source,dict):
            controls={normalized(x) for x in source.get('interfaceControls',[])}
            native=[x for x in source.get('visibleText',[]) if normalized(x) not in controls]
        else:native=[source] if isinstance(source,str) else []
        native_keys={normalized(x) for x in native if normalized(x)}
        seen=set()
        # Vision readings are in measured reading order; supplement with
        # actual native visible text unavailable to OCR. Known native action
        # labels are already excluded, not invented/filtered by topic.
        for value in [*image_text,*native]:
            key=normalized(value)
            if not key or key in seen:continue
            seen.add(key)
            row=records.setdefault(key,dict(text=original(value),frames=set(),native=False,alternate=[]))
            row['frames'].add(i)
            row['native'] |= key in native_keys
        per_frame.append(seen)
    folded=set()
    # Only associate an isolated, similar OCR reading with a single exact
    # line observed on BOTH adjacent frames. Never delete the alternative
    # text, and never fold an actual native reading or repeated new line.
    # Ambiguous or fleeting unrelated text remains its own evidence.
    for key,row in records.items():
        if row['native'] or len(row['frames'])!=1:continue
        i=next(iter(row['frames']))
        if i==0 or i+1==len(per_frame):continue
        tokens=_ocr_line_tokens(key)
        matches=[k for k in per_frame[i-1]&per_frame[i+1] if k!=key and
                 _same_ocr_line(tokens,_ocr_line_tokens(k))]
        if len(matches)==1:
            records[matches[0]]['alternate'].append(row['text'])
            folded.add(key)
    return [dict(text=row['text'],alternateReadings=row['alternate']) if row['alternate'] else row['text']
            for key,row in records.items() if key not in folded]


class _Playback:
    """Use a clock or a moving sequence returning to its opening frames."""
    def __init__(self, start):
        self.start = self.last = start
        self.frames = []
        self.samples_by_time={}
        self.clock = None
        self.clock_progress=False
        self.using_visual_clock=False
        self.visual_history=[]

    def _complete_cycle(self, evidence):
        # A playback observed from a nonzero phase is still complete after
        # a genuine wrap and return to that phase. Put the actual beginning
        # before the captured tail, without inventing or resampling frames.
        if self.wrap_index is not None:
            self.wrap_at=self.frames[self.wrap_index][0]
            self.frames=self.frames[self.wrap_index:]+self.frames[:self.wrap_index]
        return evidence

    def feed(self, stamp, frame, clock):
        if stamp <= self.last and self.frames:
            return
        self.last = stamp
        self.frames.append((stamp,frame))
        if clock:
            previous=self.clock
            if not previous or previous[1]!=clock[1]:
                self.first_clock=clock[0]
                self.start=stamp
                self.frames=[(stamp,frame)]
                self.wrap_index=None
                self.pending_wrap=None
                self.wrap_at=None
                self.clock_progress=False
                self.phase_epoch=0
                self.phase_anchors={clock[0]:(0,0)}
                self.phase_end_candidate=None
                self.clock=clock
                print("Room study playback phase start: phase=%s scale=%s"%(clock[0],clock[1]),flush=True)
            elif previous[0]!=clock[0]:
                phase,total=clock
                prior=previous[0]
                forward=(phase-prior)%total if total else 0
                backward=(prior-phase)%total if total else 0
                confirmed_wrap=False
                low_index=None
                low=None
                if self.pending_wrap is not None:
                    candidate,index=self.pending_wrap
                    advance=(phase-candidate)%total if total else 0
                    reverse=(candidate-phase)%total if total else 0
                    # Do not move the accepted high cursor on a single
                    # low estimate or a backwards/outlier sample. A later
                    # distinct forward observation on the measured low
                    # side of the same cyclic scale corroborates the wrap.
                    if phase>candidate and advance<reverse and phase<prior and forward<backward:
                        low,index=self.pending_wrap
                        low_index=index
                        self.wrap_index=index
                        self.phase_epoch+=1
                        self.phase_end_candidate=None
                        self.pending_wrap=None
                        confirmed_wrap=True
                        print("Room study playback observed wrap: epoch=%s high=%s low=%s next=%s"%(self.phase_epoch,prior,low,phase),flush=True)
                    elif phase<candidate and phase<prior and forward<backward:
                        self.pending_wrap=(phase,len(self.frames)-1)
                    elif phase!=candidate:
                        self.pending_wrap=None
                accepted=confirmed_wrap or phase>prior and forward<backward
                if accepted:
                    self.clock_progress=True
                    index=len(self.frames)-1
                    # Any previously measured phase is a valid cycle
                    # anchor. It need not be the first phase or one
                    # particular low sample near an occluded endpoint.
                    # Match a previous epoch's actual phase across the
                    # corroborated current forward arc.
                    lower=low if confirmed_wrap else prior
                    if self.phase_end_candidate is not None:
                        old_index,end_index,wrap_index,edge,epoch=self.phase_end_candidate
                        if epoch==self.phase_epoch and phase>edge:
                            return self._complete_phase_interval(old_index,end_index,wrap_index)
                    if self.phase_epoch:
                        candidates=[(q,i) for q,(epoch,i) in self.phase_anchors.items()
                                    if epoch==self.phase_epoch-1 and lower<=q<=phase and i<self.wrap_index]
                        if candidates:
                            q,old_index=max(candidates)
                            if confirmed_wrap:
                                end_index=low_index if q==low else index
                                return self._complete_phase_interval(old_index,end_index,self.wrap_index)
                            self.phase_end_candidate=(old_index,index,self.wrap_index,phase,self.phase_epoch)
                    if confirmed_wrap:
                        # Keep the actual first low observation and only
                        # the current/previous cycle's discrete phases.
                        self.phase_anchors={q:r for q,r in self.phase_anchors.items() if r[0]>=self.phase_epoch-1}
                        self.phase_anchors[low]=(self.phase_epoch,low_index)
                    self.phase_anchors[phase]=(self.phase_epoch,index)
                    self.clock=clock
                    if self.phase_epoch==0 and self.first_clock==0 and phase==total:
                        return 'playback clock end'
                elif (phase<prior and (forward<backward or prior==total and phase==0)
                      and self.clock_progress and self.pending_wrap is None):
                    self.pending_wrap=(phase,len(self.frames)-1)
                # Backwards/ambiguous raw samples are not an accepted
                # cursor. Preserve the last real forward measurement so
                # a transient track artefact cannot spoil wrap detection.
        if not self.clock_progress:
            sample=_sample(frame)
            self.sample=sample
            if not self.visual_history or self.visual_history[-1][1]!=sample:
                self.visual_history.append((stamp,sample))
                period=_recurrent_visual_cycle(self.visual_history)
                if period is not None:
                    self.visual_period=period
                    return 'visual loop (estimated; repeated ordered visual states)'

    def _complete_phase_interval(self,start_index,end_index,wrap_index):
        """Trim one measured recurrence, with actual observed cyclic order."""
        self.start=self.frames[start_index][0]
        self.last=self.frames[end_index][0]
        self.frames=self.frames[start_index:end_index+1]
        self.wrap_index=wrap_index-start_index
        print("Room study playback phase closure: seconds=%.3f frames=%d"%(self.last-self.start,len(self.frames)),flush=True)
        return self._complete_cycle('playback clock full cycle')

    def midpoint(self,text_by_time,media_by_time,controls_by_time=None,check=None,raw_by_frame=None):
        """One unmodified observed in-video frame nearest the temporal midpoint.

        All captured text is retained independently of this visual choice.
        A wrapped capture is ordered by actual playback phase, not wall-clock
        capture order. No scene histograms or synthetic image are needed.
        """
        if not self.frames:return []
        check=check or (lambda:None)
        found=_keyframe_text_observations(self.frames,controls_by_time or {},check,raw_by_frame,preserve_spelling=True)
        self.whole_clip_text=_whole_clip_text(self.frames,text_by_time,found)
        wrap=getattr(self,'wrap_at',None)
        elapsed=self.last-self.start
        ordered_times=[stamp+(elapsed if wrap is not None and stamp<wrap else 0)
                       for stamp,_ in self.frames]
        # An observed repeated visual cycle provides a real period even
        # without a seek clock. Select within that last complete cycle.
        period=getattr(self,'visual_period',None)
        start=ordered_times[-1]-period if period is not None else ordered_times[0]
        target=(start+ordered_times[-1])/2
        chosen=min(range(len(self.frames)),key=lambda i:abs(ordered_times[i]-target))
        stamp,frame=self.frames[chosen]
        self.selected_ocr={stamp:list(found[chosen])}
        return [(stamp,frame)]

    # Compatibility for callers/tests of the existing private adapter API.
    keyframes=midpoint


def _comment_region_nodes(ui, region):
    b=region.get('bounds')
    if not b:return []
    l,t,r,z=b
    return [n for n in ui['nodes'] if n.get('label') and not n.get('editable')
            and n.get('bounds') and l<=n['x']<=r and t<=n['y']<=z]


def _comment_viewport(ui, region):
    # Player animation and capture sequence are not comment-list movement.
    return tuple(sorted((_label(n),tuple(n['bounds'])) for n in _comment_region_nodes(ui,region)))


def _comment_message_actions(rows):
    """Distinct actual Reply action lines, not OCR counts or generic buttons."""
    spans=[]
    for text,b in sorted(rows,key=lambda row:row[1][1]):
        if not (re.fullmatch(r'reply(?: to .+)?',text) or
                re.fullmatch(r'(?:\d{1,2}[-/]\d{1,2}(?:[-/]\d{2,4})?|\d+(?:s|m|h|d|w|y)(?: ago)?) reply',text)):continue
        if spans and b[1]<spans[-1][1]:
            spans[-1]=(min(spans[-1][0],b[1]),max(spans[-1][1],b[3]))
        else:spans.append((b[1],b[3]))
    return len(spans)


def _comment_first_observed(ui,region):
    """Actual first-comment marker and its fully present heading/body."""
    rows=_comment_region_nodes(ui,region);t=region['bounds'][1]
    for marker in rows:
        if _label(marker)!='first comment':continue
        preceding=[n for n in rows if t<n['bounds'][1] and n['bounds'][3]<=marker['bounds'][1]
                   and not re.fullmatch(r'reply|like|share|close|dismiss|[\d,.-]+',_label(n))]
        if len({(_label(n),tuple(n['bounds'])) for n in preceding})>1:return True
    return False


def _comment_advertised_count(ui):
    counts=set()
    for n in ui['nodes']:
        import unicodedata
        label=''.join(c for c in _label(n) if unicodedata.category(c)!='Cf')
        m=re.fullmatch(r'([\d,]+) comments?',label)
        if m:counts.add(int(m.group(1).replace(',','')))
    return next(iter(counts)) if len(counts)==1 else None


def _comment_anchored_total(layouts):
    """Count distinct measured message rows across coherent adjacent views.

    A Reply action may move farther than its body when a clipped row expands.
    Use its actual preceding message-text anchor, not only translated action
    coordinates; identical text on separate rows is not globally deduplicated.
    """
    import tiktok_study_notes as notes
    if not layouts or not all(layouts):return None
    stitched=notes._comment_stitch(layouts)
    if not stitched:return None
    _,placed=stitched
    def controls(text):
        return bool(re.fullmatch(r'reply(?: to .+)?',text) or re.fullmatch(r'(?:\d{1,2}[-/]\d{1,2}(?:[-/]\d{2,4})?|\d+(?:s|m|h|d|w|y)(?: ago)?) reply',text))
    parent=[];prior=[]
    def root(i):
        while parent[i]!=i:
            parent[i]=parent[parent[i]];i=parent[i]
        return i
    for rows in placed:
        action_groups=[]
        for t,b in sorted(rows,key=lambda v:v[1][1]):
            if not controls(t):continue
            if action_groups and b[1]<action_groups[-1][3]:
                a=action_groups[-1];action_groups[-1]=(min(a[0],b[0]),min(a[1],b[1]),max(a[2],b[2]),max(a[3],b[3]))
            else:action_groups.append(b)
        current=[];last=None
        for a in action_groups:
            candidates=[(t,b) for t,b in rows if b[3]<=a[1] and (last is None or b[1]>=last[3])
                        and not notes._comment_structure_label(t) and not re.fullmatch(r"[\d.,]+ comments?\s*=?",t) and b[0]<=a[2]]
            last=a
            if not candidates:continue
            y=max(b[3] for _,b in candidates)
            nearest=[(t,b) for t,b in candidates if b[3]==y]
            if len(nearest)!=1:continue
            text,b=nearest[0]
            ident=len(parent);parent.append(ident)
            current.append((ident,text,b))
        # Only shared uniquely observed anchors in adjacent views may
        # identify a repeated message. No cross-thread global text dedup.
        for ident,text,b in current:
            if sum(t==text for _,t,_ in current)!=1:continue
            matching=[(j,bb) for j,t,bb in prior if t==text and max(b[0],bb[0])<min(b[2],bb[2]) and
                      max(b[1],bb[1])<min(b[3],bb[3])]
            if len(matching)==1:parent[root(ident)]=root(matching[0][0])
        prior=current
    return len({root(i) for i in range(len(parent))})


def _comment_message_view_runs(layouts):
    """Only contiguous actual views with a measured comment action.

    A drawer may initially show loading/chrome rather than any messages.
    Such a view cannot contribute message geometry, nor invalidate later
    independently complete coverage. Preserve all original pages for
    creator analysis; this helper only establishes the exact count.
    """
    runs=[];current=[]
    for layout in layouts:
        if _comment_message_actions(layout):
            current.append(layout)
        elif current:
            runs.append(current);current=[]
    if current:runs.append(current)
    return runs


def _comment_exact_layout_total(layouts,count):
    import tiktok_study_notes as notes
    for run in _comment_message_view_runs(layouts):
        # Require a coherent measured stitch or exact single viewport,
        # never count distinct text globally or infer omitted comments.
        if any(_comment_message_actions(view)==count for view in run):return True
        stitched=notes._comment_stitch(run)
        if stitched and (_comment_message_actions(stitched[0])==count
                         or _comment_anchored_total(run)==count):return True
    return False


def _comment_exact_coverage(ui,region,frames):
    """An exact displayed total can disambiguate a stale native scroll action."""
    count=_comment_advertised_count(ui)
    if count is None:return False
    current=[(_label(n),n['bounds']) for n in _comment_region_nodes(ui,region)]
    if _comment_message_actions(current)==count:return True
    # For longer drawers use the same independently measured overlapping
    # message geometry as creator-thread verification. No guessed page count.
    import tiktok_study_notes as notes
    layouts=[notes._comment_layout(page.get('nodes') or []) for page in frames]
    return _comment_exact_layout_total(layouts,count)


def _comment_scroll_points(ui,region,*,reverse=False,limit=None):
    """Try actual interior message rows; edge dividers/composers are not touch origins."""
    l,t,r,b=region['bounds'];span=b-t
    measured=[n for n in _comment_region_nodes(ui,region)
              if t<n['bounds'][1]<n['bounds'][3]<b
              and not re.fullmatch(r'reply(?: to .+)?|like|share|close|dismiss|[\d,.]+',_label(n))]
    ys=sorted(set(n['y'] for n in measured if t<n['y']<b))
    # Start/end inside actual list content, not its one-pixel boundary.
    # Use the complete visible message extent and the geometry's middle
    # interval as independent candidate routes.
    if len(ys)>1:edges=[(ys[0],ys[-1])]
    else:edges=[]
    edges.append((t+span//4,b-span//4))
    cols=[(l+r)//2]
    if measured:
        from statistics import median
        cols.append(round(median(n['x'] for n in measured)))
    seen=set()
    for lo,hi in edges:
        if limit is not None and hi-lo>limit:
            mid=(lo+hi)//2;lo=mid-limit//2;hi=lo+limit
        if not t<lo<hi<b:continue
        y,y2=(lo,hi) if reverse else (hi,lo)
        # Actual unoccupied horizontal gaps at the touch origin can
        # avoid a nested media card/control which consumes a drag.
        intervals=sorted((max(l,n["bounds"][0]),min(r,n["bounds"][2]))
                         for n in _comment_region_nodes(ui,region)
                         if n["bounds"][1]<=y<=n["bounds"][3] and (n["bounds"][0]>l or n["bounds"][2]<r))
        gaps=[];edge=l
        for left,right in intervals:
            if left>edge:gaps.append((edge,left))
            edge=max(edge,right)
        if edge<r:gaps.append((edge,r))
        routes=cols+[(a+b)//2 for a,b in sorted(gaps,key=lambda v:v[1]-v[0],reverse=True) if b>a]
        for x in routes:
            if not l<x<r:continue
            key=(x,y,y2)
            if key in seen:continue
            seen.add(key)
            yield dict(x=x,y=y,x2=x,y2=y2)


class Browser:
    def __init__(self, service, check):
        self.service, self.check = service, check
        self.bridge = self.session = self.account = None
        self.sequence = 0
        self.last_pair = None
        self.link_attempts=set()
        self.verified_links=set()
        self.visual_posts=None
        self.visual_reposts=None

    def _read(self, *, newer=False, receipt=None, timeout=None):
        """Read controls and JPEG together, never from the separate owner preview."""
        service = self.service
        world = service.world
        while True:
            self.check()
            with world.lock:
                dev, now = world.device, time.time()
                if (world.s.get('paused') and not getattr(self, 'owner_read', False)) or dev.manual or dev.await_next:
                    raise StudyUnavailable('Android in owner use')
                ui = dev.current(now)
                if self.bridge and (self.session != dev.session or
                                    ui and self.bridge != ui.get('bridgeInstance')):
                    raise StudyUnavailable('Android session changed')
                if ui and (ui.get('blocked') in ('private','authentication') or (ui.get('device'),ui.get('physical')) not in (('play',False),('physical',True))):
                    raise StudyUnavailable('Android display protected or outside the paired device')
                if (_eligible(ui) and (not newer or ui['frameSequence'] > self.sequence)
                        and (not receipt or dev.lineage.get('afterReceipt') == receipt)
                        and service.screen_view == ui['view'] and service.screen_at == ui.get('capturedAt')):
                    frame = service.display(now)
                    if frame and frame.startswith(b'\xff\xd8'):
                        self.sequence = ui['frameSequence']
                        self.bridge, self.session = ui['bridgeInstance'], dev.session
                        self.last_pair=(ui.get('view'),ui.get('capturedAt'),frame)
                        return ui, frame
                ready = service.phone_ready
            self.check()
            ready.wait(.25)

    def _wait(self, pair, predicate, *, timeout=None, search=False, private_profile=None, error='Expected TikTok screen was not verified'):
        while True:
            self.check()
            ui, _ = pair
            if ui['package'] in PACKAGES:
                _guard(ui, search=search, private_profile=private_profile)
                if not any(_label(n) in LOADING for n in ui['nodes']) and predicate(ui):
                    return pair
            pair=self._read(newer=True)

    def _send(self, ui, target, *, search=False, owner_follow=None, visual_navigation=False, readonly_navigation=None, semantic_navigation=None, measured_scroll=None, media_hold=False, visual_boxes=(), **data):
        import phone_control as android
        self.check()
        if target == 'open':
            if data.get('package') not in PACKAGES:
                raise StudyUnavailable('Not TikTok')
        elif target=='browse':
            # Exact public owner-nominated profile URL, through the existing
            # Android VIEW route. Never fetch or scrape the page from host.
            if (ui['package'] not in PACKAGES or data.get('package')!=ui['package']
                    or not _is_profile_url(data.get('url',''))):
                raise StudyUnavailable('Not an exact public TikTok profile link and installed handler')
            _guard(ui,search=True)
        elif ui['package'] not in PACKAGES or target not in ('back','tap','hold','swipe','query'):
            raise StudyUnavailable('Outside TikTok navigation')
        elif target != 'back':
            _guard(ui, search=search, private_profile=owner_follow['handle'] if owner_follow else None)
        uid = 'study-' + uuid.uuid4().hex
        try:
            if target == 'query':
                field = _search_field(ui, writing=True)
                editor = android.observed_editor(ui)
                if not search or not field or not editor or not re.fullmatch(HANDLE, data['text']):
                    raise StudyUnavailable('Could not bind the TikTok search editor')
                edit = android.bound_edit(editor, data['text'], uid)
                target, data = edit['target'], edit['input']
            plan = android.plan(ui, dict(view=ui['view'], target=target, input=data))
        except ValueError as exc:
            raise StudyUnavailable('Android control unavailable') from exc
        if owner_follow:
            relation,node=_relationship(ui,owner_follow['handle'])
            if (target!='tap' or self.account!=owner_follow['account'] or self.account==owner_follow['handle']
                    or relation!='not-following' or not node
                    or data!=_relationship_point(ui,node,visual=owner_follow.get('visual'))):
                raise StudyUnavailable('Exact nominated relationship control not verified')
            # Only this durable Add covers the exact follow target. Native
            # full-view recheck remains in force; no other effect is approved.
        if not android.resident_effect_safe(ui, target, data):
            raise StudyUnavailable('Android control unavailable')
        w = self.service.world
        # Admission contention is not a failed section or a dispatched input.
        # Wait for the actual prior operation to release custody, then reopen
        # navigation from a fresh measured observation rather than stale plan.
        waited_for_input=False
        while True:
            self.check()
            with w.lock:
                if w.s.get('paused'):
                    raise StudyUnavailable('Android in owner use')
                if not (getattr(w,'study_input',None) or _busy(w) or w.device.manual or w.device.await_next):
                    break
                waited_for_input=True
                ready=self.service.phone_ready
            self.check()
            ready.wait(.25)
        if waited_for_input:
            if owner_follow:
                raise StudyUnavailable('Android input was pending; reobserve nominated relationship')
            raise NavigationReobserve('Android input channel released; reobserve')
        with w.lock:
            self.check()
            if w.s.get('paused'):
                raise StudyUnavailable('Android in owner use')
            if getattr(w,'study_input',None) or _busy(w) or w.device.manual or w.device.await_next:
                if owner_follow:
                    raise StudyUnavailable('Android input already pending')
                raise NavigationReobserve('Android input already pending; reobserve')
            ticket = dict(id=uid, action='phone', target=target, **plan, generation=w.sleep_generation,
                          session=self.session, bridge=self.bridge,
                          pausedAt=w.s.get('pauseTime'))
            if owner_follow:
                from tiktok_study import follow_request
                auth=follow_request(w.db,owner_follow['handle'],owner_follow['added'])
                if not auth or auth[0] is not None or auth[2]:
                    raise StudyUnavailable('Explicit nomination no longer authorizes a new follow')
                ticket['ownerFollow']=dict(owner_follow)
            if readonly_navigation:
                if not self.last_pair or self.last_pair[:2]!=(ui.get('view'),ui.get('capturedAt')) or data!=_readonly_profile_point(ui,self.last_pair[2],readonly_navigation):
                    raise NavigationReobserve('Exact read-only profile navigation proof unavailable')
                ticket['readOnlyNavigation']=dict(readonly_navigation)
            if target in android.TOUCH or target=='back' and visual_boxes:
                # Obtain the original authenticated paired JPEG, if still
                # exactly the observation whose measured target we selected.
                # No arbitrary rebind if the source is already unavailable.
                if self.last_pair and self.last_pair[:2]==(ui.get('view'),ui.get('capturedAt')):
                    from android import interaction_proof
                    frame=self.last_pair[2]
                    visual=owner_follow.get('visual') if owner_follow else None
                    control=None if visual or readonly_navigation else android.control(ui,target,data)
                    proof=interaction_proof.create(ui,frame,target,data,
                         boxes=[visual['box']] if visual else visual_boxes,control=control,
                         semantic=semantic_navigation,scroll=measured_scroll,media=media_hold)
                    if proof:ticket['interactionProof']=proof
            if semantic_navigation is not None:ticket['studyNavigationPurpose']='public-comment-control'
            elif readonly_navigation:ticket['studyNavigationPurpose']='profile-navigation'
            elif measured_scroll:ticket['studyNavigationPurpose']='measured-study-scroll'
            else:ticket['studyNavigationPurpose']=target
            if (visual_navigation or readonly_navigation or measured_scroll or owner_follow and owner_follow.get('visual')) and not ticket.get('interactionProof'):
                if owner_follow:raise StudyUnavailable('Measured visible navigation proof unavailable')
                print('Room study local navigation proof unavailable: '+json.dumps(dict(target=target,paired=bool(self.last_pair and self.last_pair[:2]==(ui.get('view'),ui.get('capturedAt'))),readonly=bool(readonly_navigation),semantic=semantic_navigation is not None,scroll=bool(measured_scroll),media=bool(media_hold),boxes=len(visual_boxes))),flush=True)
                raise NavigationReobserve('Measured visible navigation proof unavailable')
            w.study_input = ticket
        try:
            while True:
                self.check()
                with w.lock:
                    if 'ok' in ticket:
                        if not ticket['ok']:
                            reason=ticket.get('error') or 'Android declined study navigation'
                            # World admission is not native dispatch. The
                            # actual physical receipt explicitly attests
                            # inputStarted=False, with uncertainty excluded.
                            before_dispatch=(not ticket.get('issued') or ticket.get('notStarted') is True)
                            stale_navigation=(reason in ('Android input already pending','Android focused surface or coordinate mapping changed','Screen changed, inspect it again','Android focused window changed','Android focused modal mapping changed','Observed native modal no longer available','Android modal controls changed','Android observed modal label changed',
                                'Android gesture coordinates changed','Android measured scroll region or direction changed',
                                'Current authenticated Android target image unavailable','Android measured media surface or local actionable controls changed',
                                'Android gesture target or overlapping actionable controls changed',
                                'Android measured scroll overlapping actionable controls changed',
                                'Android gesture target or overlapping controls changed','Android measured native semantic target changed',
                                'Android measured gesture target changed','Android native target semantic child changed',
                                'Android gesture target pixels changed; reobserve')
                                or any(reason==prefix or reason.startswith(prefix+':') for prefix in (
                                    'Observed Android navigation target changed; reobserve',
                                    'Measured Android navigation target changed; reobserve',
                                    'Measured read-only profile navigation changed; reobserve',
                                    'Verified TikTok search editor changed')))
                            if stale_navigation:
                                if before_dispatch and not owner_follow:
                                    raise NavigationReobserve('Measured Android navigation target changed; reobserve: '+reason)
                                exc=StudyUnavailable('Measured Android navigation target changed; reobserve: '+reason)
                                exc.before_dispatch=before_dispatch
                                exc.navigation_reobserve=not owner_follow
                                raise exc
                            exc=StudyUnavailable(reason)
                            exc.before_dispatch=before_dispatch
                            raise exc
                        break
                    ready = self.service.phone_ready
                self.check()
                ready.wait(.25)
            paired=self._read(newer=True, receipt=uid)
            self.last_navigation_receipt=uid
            return paired
        finally:
            with w.lock:
                if getattr(w,'study_input',None) is ticket:
                    del w.study_input

    def _tap(self, ui, n, *, search=False):
        import phone_control as android
        if (not n or n not in ui['nodes']
                or n.get('editable') and not (search and n == _search_field(ui))):
            raise StudyUnavailable('Navigation target missing')
        try:
            index=ui['nodes'].index(n)
            index=android.canonical_control_index(ui,index)
            n=ui['nodes'][index]
            data=android.named_control_input(ui,'tap',index,{})
        except ValueError:
            # Native clickable parent may differ from its label. A
            # present measured node's actual center gives the same paired
            # read-only navigation proof; follow remains separately bound.
            data=dict(x=n['x'],y=n['y'])
            actual=android.control(ui,'tap',data)
            if actual and actual!=n and _label(actual) in ('follow','follow back','unfollow','like','share','send','post','repost','message','remove'):
                raise StudyUnavailable('Measured target is a different external action')
            return self._send(ui,'tap',search=search,visual_navigation=True,**data)
        return self._send(ui,'tap',search=search,**data)

    def _visible_navigation(self, ui, labels, region, contains=None, return_box=False):
        # The exact paired JPEG used for this view. No screenshot substitution
        # and no coordinates retained from a previous observed application.
        if not self.last_pair or self.last_pair[:2]!=(ui.get('view'),ui.get('capturedAt')):return None
        import tempfile,subprocess,json
        from pathlib import Path
        # Platform OCR is local; only exact requested navigation labels and
        # measured bounds leave the OCR process. No inference or network.
        swift=r'''
import Foundation
import Vision
let url=URL(fileURLWithPath:CommandLine.arguments[1])
let wanted=Set(CommandLine.arguments.dropFirst(2).map{$0.lowercased()})
let req=VNRecognizeTextRequest()
try VNImageRequestHandler(url:url).perform([req])
var rows:[[Double]]=[]
for row in req.results ?? [] {
 guard let text=row.topCandidates(1).first?.string.trimmingCharacters(in:.whitespacesAndNewlines).lowercased(),wanted.contains(text) else {continue}
 let b=row.boundingBox
 rows.append([Double(b.minX)*1000,Double(1-b.maxY)*1000,Double(b.maxX)*1000,Double(1-b.minY)*1000])
}
let data=try JSONSerialization.data(withJSONObject:rows)
print(String(data:data,encoding:.utf8)!)
'''
        try:
            with tempfile.TemporaryDirectory() as directory:
                path=Path(directory)/'paired.jpg';path.write_bytes(self.last_pair[2])
                r=subprocess.run(['/usr/bin/swift','-e',swift,str(path),*labels],capture_output=True,text=True)
                if r.returncode:return None
                rows=json.loads(r.stdout)
        except (OSError,ValueError,subprocess.TimeoutExpired):return None
        x0,y0,x1,y1=region
        if contains is not None:
            x,y=contains
            boxes=[(a,b,c,e) for a,b,c,e in rows if a<=x<=c and b<=y<=e]
            return contains if len(boxes)==1 else None
        selected=[(a,b,c,e) for a,b,c,e in rows
                  if x0<=(a+c)*.5<=x1 and y0<=(b+e)*.5<=y1]
        if len(selected)!=1:return None
        a,b,c,e=selected[0]
        if return_box:return dict(box=dict(x1=a/1000,y1=b/1000,x2=c/1000,y2=e/1000))
        return (round((a+c)*.5),round((b+e)*.5))

    def _own_profile_identity(self,ui):
        native=_header(ui,True)
        if native:return native
        if not self.last_pair or self.last_pair[:2]!=(ui.get('view'),ui.get('capturedAt')):return None
        # Only try the measured self-edit controls, not arbitrary profile
        # metadata or another person's biography or content.
        import tempfile,subprocess,json
        from pathlib import Path
        swift=r'''
import Foundation
import Vision
let req=VNRecognizeTextRequest()
try VNImageRequestHandler(url:URL(fileURLWithPath:CommandLine.arguments[1])).perform([req])
var labels:[String]=[]
for row in req.results ?? [] where row.boundingBox.midY>0.64 {
 guard let v=row.topCandidates(1).first?.string.trimmingCharacters(in:.whitespacesAndNewlines).lowercased() else {continue}
 let t=v.trimmingCharacters(in:CharacterSet(charactersIn:"+ "))
 if t.hasPrefix("@") || ["following","followers","likes","edit profile","add bio","add college","edit bio","edit college"].contains(t) {labels.append(t)}
}
print(String(data:try JSONSerialization.data(withJSONObject:labels),encoding:.utf8)!)
'''
        try:
            with tempfile.TemporaryDirectory() as directory:
                path=Path(directory)/'paired.jpg';path.write_bytes(self.last_pair[2])
                r=subprocess.run(['/usr/bin/swift','-e',swift,str(path)],capture_output=True,text=True)
                if r.returncode:return None
                rows=set(json.loads(r.stdout))
        except (OSError,ValueError,subprocess.TimeoutExpired):return None
        if not {'followers','following','likes'}<=rows or not rows&{'edit profile','add bio','add college','edit bio','edit college'}:return None
        ids=set()
        for row in rows:
            match=re.fullmatch('('+HANDLE+r')(?:[, ]+\d+)?',row)
            if match:ids.add(match[1])
        return _one(ids)

    def _navigation_tab(self,ui,labels,region):
        import phone_control as android
        x0,y0,x1,y1=region
        candidates=[]
        for i,n in enumerate(ui['nodes']):
            if x0<=n['x']<=x1 and y0<=n['y']<=y1 and _label(n) in labels:
                i=android.canonical_control_index(ui,i)
                if ui['nodes'][i] not in candidates:candidates.append(ui['nodes'][i])
        node=_one(candidates)
        if node and android.control(ui,'tap',dict(x=node['x'],y=node['y']))==node:
            return self._tap(ui,node)
        point=self._visible_navigation(ui,labels,region)
        if not point:return None
        # Only a measured nav label on the exact camera pair, with native
        # local pixel/control proof and existing operation authorization.
        return self._send(ui,'tap',visual_navigation=True,x=point[0],y=point[1])

    def _self(self):
        pair = self._read()
        ui = pair[0]
        if ui['package'] not in PACKAGES:
            app = _one(p for p in ui.get('apps', ()) if p in PACKAGES)
            if not app:
                raise StudyUnavailable('Cannot identify one installed TikTok app')
            pair = self._wait(self._send(ui, 'open', package=app), lambda v:bool(v['nodes']))
        visited = set()
        while True:
            ui = pair[0]
            if ui['package'] not in PACKAGES or ui['view'] in visited:
                raise StudyUnavailable('Cannot reach own profile')
            visited.add(ui['view'])
            nav_signature=tuple(sorted((_label(n),n['x'],n['y'],bool(n.get('focused')))
                for n in ui['nodes'] if n.get('editable') or n['y']>845))
            state_key=('nav',ui.get('surface'),nav_signature)
            if state_key in visited:raise StudyUnavailable('Repeated unchanged native navigation surface')
            visited.add(state_key)
            try:
                _guard(ui, search=True)
            except Hidden:
                pair = self._send(ui, 'back')
                continue
            if any(n.get('editable') and n.get('focused') for n in ui['nodes']):
                # Here _guard verified the existing search editor. Leave
                # its keyboard/search surface via ordinary Back before
                # touching own-profile navigation. Do not write into it.
                pair=self._send(ui,'back')
                continue
            own = self._own_profile_identity(ui)
            if own:
                if self.account and self.account != own:
                    raise StudyUnavailable('TikTok account changed')
                self.account = own
                return ui
            profile = self._navigation_tab(ui,('profile','me'),(680,845,1000,1000))
            if profile:
                pair = self._wait(profile, self._own_profile_identity)
            else:
                # The native receipt already returns a newer paired frame.
                # Reinspect it in this loop rather than rejecting a normal
                # intermediate focused keyboard before a second Back.
                pair=self._send(ui,'back')

    def _following_tab_for(self,ui,subject):
        if _active(ui,'following'):return _tab(ui,'following')
        if not subject or not self.last_pair or self.last_pair[:2]!=(ui.get('view'),ui.get('capturedAt')):return None
        pair=(ui,self.last_pair[2])
        window=(ui.get('focusWindow') or {}).get('windowId')
        pane=next((r for r in ui.get('scrollRegions',()) if 'pager' in str(r.get('label','')).casefold() and r.get('bounds')),None)
        if not pane:return None
        with Image.open(io.BytesIO(pair[1])) as image:
            w,h=image.size
            header=image.crop((0,0,w,round(h*pane['bounds'][1]/1000))).tobytes()
        identity=(subject,window,pane['id'],hashlib.sha256(header).digest())
        cached=getattr(self,'_following_visual_selection',None)
        if cached and cached[0]==identity:return cached[1]
        actual=_observed_following_tab(ui,pair[1],subject,self._menu_ocr_rows(pair))
        self._following_visual_selection=(identity,actual)
        return actual

    def _list(self, ui, *, mutual=False,subject=None):
        if subject and self._following_tab_for(ui,subject):
            return ui,self.last_pair[2]
        pair = self._wait(self._tap(ui, _following(ui)),
                          lambda v:bool(self._following_tab_for(v,subject)) if subject else (_active(v,'following') or mutual and _active(v,'friends')))
        friends = _tab(pair[0], 'friends')
        if mutual and friends and not _active(pair[0], 'friends'):
            pair = self._wait(self._tap(pair[0], friends), lambda v:_active(v,'friends'))
        return pair

    def _section_top(self,ui,section,subject):
        if section in ('likes','reposts'):
            region=_study_list_region(ui)
            empty=any(re.fullmatch(EMPTY[section],_label(n)) for n in ui['nodes'])
            if not empty and (not region or 'grid' not in str(region.get('label','')).lower()):
                return None
        if _active(ui,section):return _tab(ui,section)['y']
        if section not in ('posts','reposts') or not self.last_pair or self.last_pair[:2]!=(ui.get('view'),ui.get('capturedAt')):return None
        return (_visual_posts_top(ui,self.last_pair[2],subject,self.visual_posts) if section=='posts' else
                _visual_reposts_top(ui,self.last_pair[2],subject,self.visual_reposts))

    def _observe_default_posts(self,pair,handle,*,allow_navigation=True):
        ui,frame=pair
        if _header(ui)!=handle:return None
        if _active(ui,'posts'):
            self.visual_posts=None
            return pair
        # A paired frame delivered immediately after a profile transition
        # can precede the fully rendered native selected-grid icon. Use
        # the actual current observation, not a long model call about that
        # now-displaced frame. The existing structural detector determines
        # whether selection is positively established.
        current=self._read()
        if _header(current[0])==handle:
            pair=current
            ui,frame=pair
        observed=_observed_selected_grid(ui,frame)
        if not observed:
            fresh=self._read(newer=True)
            if _header(fresh[0])==handle:
                pair=fresh
                ui,frame=pair
                observed=_observed_selected_grid(ui,frame)
            else:return None
        # A retained mid-scroll profile may hide the tab strip entirely.
        # Classifying that image cannot establish selection. Return the
        # actual vertical grid to its measured upper endpoint first, while
        # keeping the exact profile/window and native scroll proof.
        while not observed and allow_navigation and not _tab(ui,'posts'):
            region=_study_list_region(ui)
            if not (region and 'grid' in str(region.get('label','')).lower()
                    and set(region.get('nativeActions',())).intersection(('up','backward'))):
                break
            left,top,right,bottom=region['bounds']
            point=dict(x=(left+right)//2,y=top+1,x2=(left+right)//2,y2=bottom-1)
            scroll=_measured_study_scroll(ui,region,point)
            if not scroll:raise StudyUnavailable('Measured profile reverse scroll unavailable')
            before=(region['bounds'],tuple(region.get('nativeActions',())),
                    tuple((n.get('label'),n.get('bounds')) for n in ui['nodes']))
            window=(ui.get('focusWindow') or {}).get('windowId')
            pair=self._send(ui,'swipe',measured_scroll=scroll,**point)
            ui,frame=pair
            if (_header(ui)!=handle or (ui.get('focusWindow') or {}).get('windowId')!=window
                    or ui.get('package') not in PACKAGES):
                raise StudyUnavailable('Profile identity changed during measured reverse scroll')
            if _active(ui,'posts'):
                self.visual_posts=None
                return pair
            observed=_observed_selected_grid(ui,frame)
            region=_study_list_region(ui)
            if not observed and region and before==(region['bounds'],tuple(region.get('nativeActions',())),
                    tuple((n.get('label'),n.get('bounds')) for n in ui['nodes'])):
                raise StudyUnavailable('Native reverse movement did not expose the profile tab')
        if observed:
            self.visual_posts=dict(handle=handle,mode='observed-grid-structure',region=observed['region'],surface=observed['surface'])
            return pair
        if _active(ui,'posts'):
            self.visual_posts=None
            return pair
        native_tab=_tab(ui,'posts')
        if native_tab and allow_navigation:
            opened=self._tap_readonly_profile(pair,handle,'posts',native_tab)
            return self._observe_default_posts(opened,handle,allow_navigation=False)
        import brain
        import tiktok_study_notes as notes
        from android import interaction_proof
        box_schema=notes._object({k:dict(type='number',minimum=0,maximum=1) for k in ('x1','y1','x2','y2')})
        schema=notes._object(dict(state=dict(type='string',enum=['selected','unselected','unknown']),box=box_schema))
        class GridReady(Exception):pass
        recovered={}
        inspected=ui.get("frameSequence")
        def check_fresh_grid():
            nonlocal inspected
            self.check()
            service=self.service;world=service.world
            with world.lock:
                now=time.time();dev=world.device;current=dev.current(now)
                if (not _eligible(current) or current.get("frameSequence")==inspected
                        or _header(current)!=handle or current.get("bridgeInstance")!=self.bridge
                        or dev.session!=self.session or dev.manual or dev.await_next
                        or service.screen_view!=current.get("view") or service.screen_at!=current.get("capturedAt")):return
                fresh_frame=service.display(now)
                inspected=current.get("frameSequence")
            observed=_observed_selected_grid(current,fresh_frame)
            if observed:
                recovered.update(ui=current,frame=fresh_frame,observed=observed)
                raise GridReady()
        try:
            answer=notes._ask(self.service,check_fresh_grid,brain.read_config(self.service.data),
                'Locate the actual Posts grid tab on this TikTok profile. Return its actual visible normalized rectangle and selected state (selected, unselected, or unknown).',
                dict(field='visible Posts profile tab',exactProfile=handle),schema,[_url(frame)],lane='tiktok-study-navigation',routine=True)
        except GridReady:
            fresh_ui,fresh_frame=recovered["ui"],recovered["frame"]
            observed=recovered["observed"]
            self.sequence=fresh_ui["frameSequence"]
            self.last_pair=(fresh_ui["view"],fresh_ui["capturedAt"],fresh_frame)
            self.visual_posts=dict(handle=handle,mode="observed-grid-structure",region=observed["region"],surface=observed["surface"])
            return fresh_ui,fresh_frame
        if not isinstance(answer,dict) or answer.get('state') not in ('selected','unselected'):return None
        box=answer.get('box')
        if not isinstance(box,dict) or not all(isinstance(box.get(k),(int,float)) and 0<=box[k]<=1 for k in ('x1','y1','x2','y2')):return None
        point=dict(x=round(500*(box['x1']+box['x2'])),y=round(500*(box['y1']+box['y2'])))
        stats=_following(ui);region=_study_list_region(ui)
        if not (stats and box['x1']<box['x2'] and box['y1']<box['y2'] and stats['y']<point['y']):return None
        if region and point['y']>region['bounds'][1]:return None
        if answer['state']=='unselected' and (not allow_navigation or not region):return None
        if answer['state']=='selected' and not (_tiles(ui,frame,'posts',verified_top=point['y']) or
                any(re.fullmatch(EMPTY['posts'],_label(n)) for n in ui['nodes'])):return None
        proof=interaction_proof.create(ui,frame,'tap',point,boxes=[box])
        if not proof:return None
        evidence=dict(handle=handle,point=point,proof=proof,mode='visual-model')
        fresh=self._read()
        if _header(fresh[0])!=handle:return None
        if answer['state']=='selected' and _visual_posts_top(fresh[0],fresh[1],handle,evidence) is None:return None
        if answer['state']=='unselected' and interaction_proof.verify(proof,fresh[0],fresh[1],'tap',point).get('status')!='verified':return None
        if answer['state']=='selected':
            self.visual_posts=evidence
            return fresh
        # Same-profile tab navigation only, bound to the paired pixels and
        # measured tab strip. Selection itself needs independent readback.
        binding=dict(kind='visual-tab',handle=handle,section='posts',visualPosts=evidence)
        data=_readonly_profile_point(fresh[0],fresh[1],binding)
        if not data:return None
        opened=self._send(fresh[0],'tap',readonly_navigation=binding,**data)
        opened=self._wait(opened,lambda v:_header(v)==handle)
        return self._observe_default_posts(opened,handle,allow_navigation=False)

    def _observe_reposts(self,pair,handle):
        """Open the measured native Reposts arrow and verify its selected underline."""
        ui,frame=pair
        if _header(ui)!=handle:return None
        if _active(ui,'reposts'):return pair
        if _visual_reposts_top(ui,frame,handle,self.visual_reposts):return pair
        measured=_profile_two_tab_strip(ui,frame)
        if not measured:return None
        from android import interaction_proof
        box=measured['reposts'];point=dict(x=round(500*(box['x1']+box['x2'])),y=round(500*(box['y1']+box['y2'])))
        proof=interaction_proof.create(ui,frame,'tap',point,boxes=[box])
        if not proof:return None
        evidence=dict(measured,handle=handle,point=point,proof=proof)
        binding=dict(kind='visual-tab',handle=handle,section='reposts',visualReposts=evidence)
        data=_readonly_profile_point(ui,frame,binding)
        if not data:return None
        opened=self._send(ui,'tap',readonly_navigation=binding,**data)
        while True:
            self.check();ui,frame=opened
            if ui['package'] not in PACKAGES:raise StudyUnavailable('Android left TikTok while selecting Reposts')
            _guard(ui)
            if _header(ui) not in (None,handle):raise StudyUnavailable('Opened a different profile while selecting Reposts')
            if _active(ui,'reposts'):return opened
            if _visual_reposts_top(ui,frame,handle,evidence):
                region=_study_list_region(ui)
                self.visual_reposts=dict(evidence,selected=True,region=region['id'],surface=ui.get('surface'))
                return opened
            if any(re.fullmatch(EMPTY['reposts'],_label(n)) for n in ui['nodes']):
                # Explicit empty is distinct from an absent tab. Native
                # selected-tab evidence is still required by ordinary scan.
                return opened if _active(ui,'reposts') else None
            opened=self._read(newer=True)

    def _following_profile_rows(self,pair,subject):
        """Actual measured two-line following rows, not relationship controls.

        Only the owner's selected subject's Following section uses this
        fallback. Automatic friend/mutual discovery remains native-only.
        """
        ui,frame=pair
        if not self._following_tab_for(ui,subject):
            raise StudyUnavailable('Unverified account list')
        # A positively measured explicit Following tab can lack a native
        # selected flag. In that case native mutual/contact classification
        # is not applicable; the existing paired visual row path supplies
        # the actual profile labels and read-only targets below.
        native=_contacts(ui,False) if _active(ui,'following') else []
        region=_study_list_region(ui)
        if not region or not region.get('bounds'):return native
        left,top,right,bottom=region['bounds']
        rows=[n for n in self._menu_ocr_rows(pair) if n.get('bounds') and
              left<=n['x']<=right and top<n['y']<bottom]
        actions={'follow','follow back','following','friends','requested','message','remove'}
        buttons=sorted([n for n in rows if _label(n) in actions],key=lambda n:n['y'])
        result=list(native)
        for i,button in enumerate(buttons):
            lo=top if i==0 else (buttons[i-1]['y']+button['y'])/2
            hi=bottom if i==len(buttons)-1 else (button['y']+buttons[i+1]['y'])/2
            # The actual list title may report that this account no longer
            # exists; capture its measured username without opening it.
            unavailable=any(lo<n['y']<hi and _label(n)=='account not found'
                            and n['bounds'][2]<button['bounds'][0] for n in rows)
            # Existing positively identified native row owns this card,
            # except when actual visible row metadata reports unavailable.
            if not unavailable and any(lo<n['y']<hi for _,n,_ in native):continue
            candidates=sorted([n for n in rows if lo<n['y']<hi
                               and n['bounds'][2]<button['bounds'][0]
                               and _label(n) not in actions|{'follows you'}],key=lambda n:n['y'])
            # Actual row structure is a display title followed by its bare
            # username. Never treat a lone nickname as a verified handle.
            def same_column(a,b):
                return max(a['bounds'][0],b['bounds'][0])<min(a['bounds'][2],b['bounds'][2])
            possible=[n for n in candidates if re.fullmatch(HANDLE,'@'+_label(n).lstrip('@'))
                      and any(m['bounds'][3]<=n['bounds'][1] and same_column(m,n) for m in candidates)]
            if possible:
                # Text on an avatar is not the row's profile label. The
                # actual title/username column is the aligned text column
                # next to its measured relationship button.
                nearest=max(possible,key=lambda n:n['bounds'][0])
                possible=[n for n in possible if same_column(n,nearest)]
            if not possible:
                # An actually visible complete row without a readable
                # identity remains a coverage gap, never an empty endpoint.
                actions_here=set(region.get('nativeActions',()))
                clipped=(button['bounds'][1]<=top and actions_here.intersection(('up','backward')) or
                         button['bounds'][3]>=bottom and actions_here.intersection(('forward','down')))
                if not clipped:result.append((None,button,None))
                continue
            explicit=[n for n in possible if _label(n).startswith('@')]
            node=_one(explicit) if explicit else _one(possible)
            # Extra displayed relationship text below a username is not a
            # different profile target. Only distinct candidate username
            # lines are ambiguous, not other ordinary row metadata.
            if node is None:
                result.append((None,button,None));continue
            handle='@'+_label(node).lstrip('@')
            row=dict(node,_visualContact=True)
            if unavailable:
                row['_unavailableContact']=True
                result=[r for r in result if not lo<r[1]['y']<hi]
            result.append((_hash(handle),row,handle))
        return sorted(result,key=lambda r:r[1]['y'])

    def _tap_following_profile(self,pair,node,subject=None):
        if not node.get('_visualContact'):return self._tap(pair[0],node)
        import phone_control as android
        ui,frame=pair
        if not self._following_tab_for(ui,subject) or not self.last_pair or self.last_pair[:2]!=(ui.get('view'),ui.get('capturedAt')):
            raise NavigationReobserve('Measured following row requires current paired list')
        point=dict(x=round(node['x']),y=round(node['y']))
        hit=android.control(ui,'tap',point)
        if hit and (hit.get('editable') or _label(hit) in ('follow','follow back','following','unfollow','friends','requested','message','remove')):
            raise StudyUnavailable('Measured following row overlaps an external action')
        l,t,r,b=node['bounds']
        return self._send(ui,'tap',visual_navigation=True,visual_boxes=[dict(x1=l/1000,y1=t/1000,x2=r/1000,y2=b/1000)],**point)

    def _following_population(self,pair,subject,known):
        """Exact displayed integer population on the nominated selected list."""
        ui,frame=pair
        tab=self._following_tab_for(ui,subject)
        if not tab:return None
        region=_study_list_region(ui)
        if not region or 'recycler' not in str(region.get('label','')).casefold():return None
        rows=[*ui['nodes'],*self._menu_ocr_rows(pair)]
        identities={_label(n) for n in rows if n.get('y',1000)<tab['y']}
        if not {subject,subject.lstrip('@')}.intersection(identities):return None
        totals=set()
        for node in rows:
            text=_label(node)
            match=re.fullmatch(r'(?:following ([0-9]+(?:,[0-9]{3})*)|([0-9]+(?:,[0-9]{3})*) following)',text)
            if match and (node is tab or node.get('y',1000)<region['bounds'][1]):
                totals.add(int((match[1] or match[2]).replace(',','')))
        if len(totals)!=1:return None
        total=next(iter(totals))
        if total!=len(set(known)):return None
        return dict(subject=subject,displayedTotal=total,verifiedDistinct=len(set(known)),
                    keysDigest=_hash(*sorted(set(known))),frameSequence=ui['frameSequence'],
                    capturedAt=ui.get('capturedAt'),region=region['id'],
                    window=(ui.get('focusWindow') or {}).get('windowId'))

    def _following_population_receipt(self,before,before_rows,after,after_rows,subject,known):
        """Population exhausted by exact identities and corroborated motion, not a guessed endpoint."""
        from statistics import median
        first=self._following_population(before,subject,known)
        last=self._following_population(after,subject,known)
        if not first or not last or first['region']!=last['region'] or first['window']!=last['window']:return None
        old={k:n for k,n,_ in before_rows if k};new={k:n for k,n,_ in after_rows if k}
        shared=set(old)&set(new)
        old_order=[k for k,_,_ in before_rows if k];new_order=[k for k,_,_ in after_rows if k]
        if len(shared)<2 or not old_order or not new_order:return None
        if old_order[0]!=new_order[0] or old_order[-1]!=new_order[-1]:return None
        if [k for k in old_order if k in shared]!=[k for k in new_order if k in shared]:return None
        sizes=[n['bounds'][3]-n['bounds'][1] for n in (*old.values(),*new.values()) if n.get('bounds')]
        displacement=median(abs(old[k]['y']-new[k]['y']) for k in shared)
        if not sizes or displacement>median(sizes) or _following_row_progress(before_rows,after_rows):return None
        receipt=getattr(self,'last_navigation_receipt',None)
        if not receipt or last['frameSequence']<=first['frameSequence']:return None
        return dict(last,kind='following-measured-population',beforeFrameSequence=first['frameSequence'],
                    sharedAnchors=len(shared),measuredMedianRowDisplacement=displacement,
                    gestureReceipt=receipt,nativeForwardAdvertised=bool(set(_study_list_region(after[0]).get('nativeActions',())).intersection(('forward','down'))),
                    nativeEndpointClaimed=False)

    def _pages(self, pair, section, *, mutual=False, subject=None, known=()):
        """Re-anchor every item on the current viewport after back or analysis.

        Require overlap while advancing. A repeated page by itself is not proof
        of completion if the native scroll container still offers forward.
        """
        def active(v):
            if section in TABS and _header(v) not in (None, subject):
                raise StudyUnavailable('Returned to a different account')
            return self._section_top(v,section,subject) is not None if section in TABS else (bool(self._following_tab_for(v,subject)) if section=='following' and subject is not None and not mutual else (_active(v,section) or mutual and _active(v,'friends')))

        slots=getattr(self,'thumbnail_slots',None) if section in ('likes','reposts') else None
        slots_active=False
        slots_top=False
        slots_terminal=False
        def entries(snapshot):
            ui, frame = snapshot
            if section in ROWS:
                if section=='following' and subject is not None and not mutual:
                    return self._following_profile_rows(snapshot,subject)
                return _contacts(ui, False)
            covers={}
            rows=_tiles(ui,frame,section,verified_top=self._section_top(ui,section,subject),covers=covers)
            region=_study_list_region(ui);actions=set(region.get('nativeActions',())) if region else set()
            clipped=_clipped_tiles(rows,region)
            for ident,edge in clipped.items():
                if slots_active and slots or edge=='top' and actions.intersection(('up','backward')) or edge=='bottom' and actions.intersection(('forward','down')):
                    covers.pop(ident,None)
            if slots_active and slots:
                rows=slots.visual_rows(ui,frame,rows,covers,known)
                resolved=slots.resolve(ui,rows,covers,top=slots_top,receipt=getattr(self,'last_navigation_receipt',None),frame=frame,terminal=slots_terminal)
                if not any(k for k,_,_ in resolved) and slots.rows:
                    # A visible known row can restore actual navigation
                    # custody even when all native tile labels are omitted.
                    rows=slots.visual_rows(ui,frame,rows,covers,set())
                    resolved=slots.resolve(ui,rows,covers,top=slots_top,receipt=getattr(self,'last_navigation_receipt',None),frame=frame,terminal=slots_terminal)
                return resolved
            resolver=getattr(self,'cover_identities',None)
            return resolver.resolve(ui,rows,covers) if resolver else rows

        def wait_grid(snapshot):
            # A scroll receipt alone does not prove it retained a grid.
            # Return an actually opened player to the selected profile
            # without recording or analyzing an unrelated clip.
            if section not in ('likes','reposts'):return self._wait(snapshot,active)
            while True:
                self.check();ui,frame=snapshot
                if ui['package'] in PACKAGES:
                    _guard(ui)
                    if active(ui):return snapshot
                    player=bool(_movie(ui))
                    if not player:
                        labels={_label(n) for n in ui['nodes']}
                        player=(any(v.startswith('add comment') for v in labels) and
                                any(re.match(r'^(?:un)?like video\b|^read or add comments\b|^comments?$',v) for v in labels))
                    if player:return self._return_from_item(ui,section,subject)
                snapshot=self._read(newer=True)

        def advance(snapshot, rows, *, reverse=False, limit=None):
            ui=snapshot[0]
            top=self._section_top(ui,section,subject) if section in TABS else ((self._following_tab_for(ui,subject) if section=='following' and subject is not None and not mutual else _tab(ui,'friends' if mutual and _active(ui,'friends') else section)) or {}).get('y')
            if top is None:raise StudyUnavailable('Current selected profile tab evidence unavailable')
            pitch=_following_row_pitch(rows) if section=='following' and subject is not None and not mutual else None
            region=_study_list_region(ui);tile_floor=None
            if section in ('likes','reposts'):
                bounds=region.get('bounds')
                heights=[n['bounds'][3]-n['bounds'][1] for k,n,_ in rows if k and n.get('bounds') and bounds and bounds[1]<=n['bounds'][1]<n['bounds'][3]<=bounds[3]]
                if heights:tile_floor=max(heights)
            if slots and (slots.gap or slots.seeking) and slots.layout:
                # Shorten an overlapping gesture when actual native rows
                # omitted a complete physical row; retain the last anchor.
                measured_half=max(1,min(slots.layout['height'])//2)
                limit=measured_half if limit is None else min(limit,measured_half)
                tile_floor=None
            x,y,step=_study_scroll_step(region,top,rows,limit,row_pitch=pitch,forward=not reverse,thumbnail_floor=tile_floor)
            half=step//2
            start,end=(y-half,y+step-half) if reverse else (y+step-half,y-half)
            point=dict(x=x,y=start,x2=x,y2=end)
            moved=self._send(ui,'swipe',measured_scroll=_measured_study_scroll(ui,_study_list_region(ui),point),**point)
            receipt=getattr(self,'last_navigation_receipt',None)
            moved=wait_grid(moved)
            resolver=getattr(self,'cover_identities',None)
            if resolver and section in TABS and not slots:
                resolver.measured_motion(ui,moved[0],receipt)
            return moved,step

        def anchor(rows):
            return {k for k,_,_ in rows if k}

        def observed(snapshot):
            # A selected tab can appear before its native list and labels
            # settle, especially immediately after returning from a profile.
            # Every consumer of Following rows must use the same populated
            # paired observation, including reverse/forward scroll and endpoint.
            while True:
                rows=entries(snapshot)
                if section!='following' or subject is None or mutual or any(k for k,_,_ in rows):
                    return snapshot,rows
                if any(re.fullmatch(EMPTY[section],_label(n)) for n in snapshot[0]['nodes']):
                    return snapshot,rows
                self._study_operation('waiting for measured Following rows')
                snapshot=self._wait(self._read(newer=True),active)

        # A profile page can retain its previous scroll offset across
        # navigation, a restarted study, or a new section attempt. Begin
        # at the measured native upper endpoint, not whichever items are
        # currently displayed. Already indexed identities remain deduplicated.
        pair=self._wait(pair,active)
        measured_following=section=='following' and subject is not None and not mutual
        if measured_following:
            pair,rows=observed(pair)
            basis=self._following_population(pair,subject,known)
            region=_study_list_region(pair[0])
            if basis and set(region.get('nativeActions',())).intersection(('forward','down')):
                before=pair;before_rows=rows
                left,top,right,bottom=region['bounds'];point=dict(x=(left+right)//2,y=bottom-1,x2=(left+right)//2,y2=top+1)
                pair=wait_grid(self._send(pair[0],'swipe',measured_scroll=_measured_study_scroll(pair[0],region,point),**point))
                pair,rows=observed(pair)
                evidence=self._following_population_receipt(before,before_rows,pair,rows,subject,known)
                if evidence:
                    self.section_coverage_evidence=evidence
                    return
        # Resume a previously anchored complete prefix at the actual live
        # viewport; otherwise re-establish the genuine profile beginning.
        if slots and slots.rows:
            slots_active=True
            _,resume_rows=observed(pair)
            resume=any(k for k,_,_ in resume_rows)
            slots_active=resume
        else:resume=False
        while not resume:
            self.check()
            pair,rows=observed(pair)
            ui=pair[0]
            region=_study_list_region(ui)
            backward=bool(set(region.get('nativeActions',())).intersection(('up','backward')))
            first_visible=(section not in TABS or _header(ui)==subject and not any(edge=='top' for edge in _clipped_tiles(rows,region).values()))
            if not backward and first_visible:break
            before=[(k,n.get('bounds')) for k,n,_ in rows]
            pair,_=advance(pair,rows,reverse=True)
            pair,observed_rows=observed(pair)
            after=[(k,n.get('bounds')) for k,n,_ in observed_rows]
            if before==after and (set(_study_list_region(pair[0]).get('nativeActions',())).intersection(('up','backward')) or section in TABS and (_header(pair[0])!=subject or any(edge=='top' for edge in _clipped_tiles(entries(pair),_study_list_region(pair[0])).values()))):
                # Use the actual full measured reverse extent when the
                # smaller overlapping gesture did not move the viewport.
                region=_study_list_region(pair[0])
                left,top,right,bottom=region['bounds']
                point=dict(x=(left+right)//2,y=top+1,x2=(left+right)//2,y2=bottom-1)
                pair=wait_grid(self._send(pair[0],'swipe',measured_scroll=_measured_study_scroll(pair[0],region,point),**point))
                pair,observed_rows=observed(pair)
                after=[(k,n.get('bounds')) for k,n,_ in observed_rows]
                if before==after and (set(_study_list_region(pair[0]).get('nativeActions',())).intersection(('up','backward')) or section in TABS and (_header(pair[0])!=subject or any(edge=='top' for edge in _clipped_tiles(entries(pair),_study_list_region(pair[0])).values()))):
                    raise StudyUnavailable('Native reverse movement did not expose the actual profile beginning')
        # Observe the actual same measured grid twice before assigning
        # navigation aliases; this measures local JPEG/cover variation, not
        # a fixed image similarity threshold or guessed item rank.
        if slots:
            slots_active=True;slots_top=not resume
        if section in TABS and getattr(self,'cover_identities',None):
            entries(pair)
            fresh=self._read(newer=True)
            if active(fresh[0]):pair=fresh;entries(pair)
        slots_top=False
        seen, previous, stalled, partial = set(), None, 0, set()
        scroll_limit=None
        while True:
            self.check()
            pair = self._wait(pair, active)
            pair,rows=observed(pair)
            ui = pair[0]
            names = {_label(n) for n in ui['nodes']}
            actual = 'friends' if mutual and _active(ui,'friends') else section
            if any(re.fullmatch(EMPTY[actual], v) for v in names):
                return
            keys = [row[0] for row in rows if row[0]]
            direction=slots.seek_direction(set(known)|seen) if slots and keys else None
            if direction:
                # Seek the first genuinely unresolved anchored row in either
                # direction. Measured sub-row overlap avoids whole-grid
                # rewind and the observed large-swipe overshoot.
                slots.seeking=True
                try:pair,_=advance(pair,rows,reverse=direction=='backward',limit=max(1,min(slots.layout['height'])//2))
                finally:slots.seeking=False
                continue
            if not keys:
                if slots:raise ThumbnailRouteReobserve('Ordered thumbnail viewport needs measured overlap')
                raise StudyUnavailable('No identifiable list entries or explicit empty marker')
            if section=='following' and subject is not None and not mutual:
                self._study_operation('reading followed profile list')
            # A legacy bridge may have truncated actual measured controls.
            # The new complete native hierarchy is not bounded by model
            # projection size; duplicate/unidentified tiles still are gaps.
            if ui.get('hierarchyComplete') is False:
                partial.add('legacy native hierarchy truncated')
            if slots:
                if not keys:raise ThumbnailRouteReobserve('Ordered thumbnail viewport needs measured overlap')
            elif len(rows)!=len(set(keys)):partial.add('unidentified or duplicate visible items')
            viewport = [(k,n['y']) for k,n,_ in rows]
            if previous and not set(keys).intersection(k for k,_ in previous):
                partial.add('adjacent viewport has no shared item anchor')
            stalled = stalled + 1 if previous == viewport else 0
            previous = viewport
            current_rows = rows
            while True:
                viewport_region=_study_list_region(pair[0])
                actions=set(viewport_region.get('nativeActions',()))
                clipped=_clipped_tiles(current_rows,viewport_region)
                def complete_tile(node):
                    # Actual clipped top/bottom cells have different cover
                    # coordinates. Reconcile only a complete measured cell
                    # when the native list can expose it, not its crop.
                    edge=clipped.get(id(node)) if section in TABS else None
                    return not (edge=='top' and actions.intersection(('backward','up')) or edge=='bottom' and actions.intersection(('forward','down')))
                candidates=[k for k,n,_ in current_rows if k and k not in seen and k not in known and complete_tile(n)]
                if not candidates:break
                key=candidates[0]
                seen.add(key)
                if mutual and key not in {k for k,_,_ in _contacts(pair[0],True)}:
                    state=_one(state for row,state in _contact_rows(pair[0]) if row[0]==key)
                    if state=='unverified':partial.add('mutual relationship unverified')
                    continue
                current = _one(row for row in current_rows if row[0] == key)
                if not current or mutual and current not in _contacts(pair[0], True):
                    partial.add('visible item changed before opening')
                    continue
                yield pair, current
                pair = self._wait(self._read(), active)
                pair,current_rows = observed(pair)
            ui = pair[0]
            if not set(keys).intersection(row[0] for row in current_rows):
                partial.add('list position changed after returning')
            # Refresh endpoint evidence after returning from the last item.
            names={_label(n) for n in ui['nodes']}
            region=_study_list_region(ui)
            actions = set(region.get('nativeActions', ()))
            forward = bool(actions.intersection(('forward','down')))
            if any(END.fullmatch(v) for v in names) or not forward and actions.intersection(('up','backward')):
                if section in TABS:
                    # A transient post-scroll accessibility affordance once
                    # marked a populated Reposts grid complete although a
                    # subsequent measured forward gesture genuinely moved it.
                    # Reobserve the same selected native grid and its actual
                    # visible anchors before concluding it is at the end.
                    endpoint=pair
                    endpoint_rows=current_rows
                    fresh=self._wait(self._read(newer=True),active)
                    fresh,fresh_rows=observed(fresh)
                    fresh_ui=fresh[0];fresh_region=_study_list_region(fresh_ui)
                    fresh_actions=set(fresh_region.get('nativeActions',()))
                    fresh_names={_label(n) for n in fresh_ui['nodes']}
                    explicit=any(END.fullmatch(v) for v in fresh_names)
                    confirmed=bool(explicit or not fresh_actions.intersection(('forward','down')) and fresh_actions.intersection(('up','backward')))
                    same_grid=(region.get('id')==fresh_region.get('id') and
                               (ui.get('focusWindow') or {}).get('windowId')==(fresh_ui.get('focusWindow') or {}).get('windowId') and
                               'grid' in str(fresh_region.get('label','')).casefold())
                    same_anchors=anchor(endpoint_rows)==anchor(fresh_rows)
                    if not (confirmed and same_grid and same_anchors and anchor(fresh_rows)<=set(known)|seen):
                        pair=fresh
                        previous=[(k,n['y']) for k,n,_ in endpoint_rows]
                        continue
                    if slots:
                        slots_terminal=True
                        pair,fresh_rows=observed(fresh)
                        if anchor(fresh_rows)-set(known)-seen:continue
                    self.section_coverage_evidence=dict(kind='observed-native-grid-endpoint',subject=subject,section=section,
                        region=fresh_region['id'],window=(fresh_ui.get('focusWindow') or {}).get('windowId'),
                        firstFrame=endpoint[0]['frameSequence'],frameSequence=fresh_ui['frameSequence'],
                        firstNativeActions=sorted(actions),nativeActions=sorted(fresh_actions),
                        explicitEnd=explicit,visibleKeysDigest=_hash(*sorted(anchor(fresh_rows))),
                        verifiedDistinct=len(set(known)|seen))
                if slots and not slots.keys()<=set(known)|seen:partial.add('unobserved ordered thumbnail slots')
                if partial:
                    raise StudyUnavailable('Incomplete list evidence: '+'; '.join(sorted(partial)))
                return
            # Advance from the actual post-return viewport.
            previous=[(k,n['y']) for k,n,_ in current_rows]
            prior=anchor(current_rows)
            pair,step=advance(pair,current_rows,limit=scroll_limit)
            pair,after=observed(pair)
            measured_following=section=='following' and subject is not None and not mutual
            no_progress=(not _following_row_progress(current_rows,after) if measured_following else
                         previous==[(k,n['y']) for k,n,_ in after])
            if no_progress:
                # Re-observe the actual available scroll extent; a larger
                # native swipe is a different operation, never a fake end.
                region=_study_list_region(pair[0]);bounds=region.get('bounds')
                if bounds and forward and (not measured_following or
                        set(region.get('nativeActions',())).intersection(('forward','down'))):
                    left,top,right,bottom=bounds
                    if bottom>top:
                        x=(left+right)//2
                        point=dict(x=x,y=bottom-1,x2=x,y2=top+1)
                        before_full=pair;before_full_rows=after
                        dispatch_began=time.monotonic()
                        pair=self._send(pair[0],'swipe',measured_scroll=_measured_study_scroll(pair[0],region,point),**point)
                        pair=wait_grid(pair)
                        pair,after=observed(pair)
                        if section in TABS:
                            # Some real native grids retain a forward action
                            # at the lower endpoint. A delivered swipe alone
                            # proves nothing. Corroborate the stationary full
                            # forward gesture by moving backward, returning
                            # to the same measured endpoint, and confirming
                            # actual forward motion is exhausted again.
                            def grid_identity(snapshot):
                                v=snapshot[0];r=_study_list_region(v)
                                # A short native content pager changes bounds
                                # as the profile header itself scrolls. Its
                                # measured selected grid and actual same
                                # window remain valid; row anchors below
                                # still prove real reverse/return movement.
                                identity=r.get('id')
                                if 'pager' in str(r.get('label','')).lower() and (_active(v,section) or section=='posts' and _visual_posts_top(v,snapshot[1],subject,self.visual_posts) is not None):
                                    identity=('selected-profile-pane',section)
                                return ((v.get('focusWindow') or {}).get('windowId'),identity)
                            def viewport_signature(rows):
                                return [(k,tuple(n.get('bounds') or ())) for k,n,_ in rows if k]
                            def settle(snapshot,items,dispatch_duration):
                                # A postreceipt frame can precede actual
                                # kinetic motion (observed on this grid).
                                # Observe real paired row movement until the
                                # view remains stationary for the measured
                                # gesture roundtrip, not an invented delay.
                                identity=grid_identity(snapshot)
                                signature=viewport_signature(items)
                                since=snapshot[0]['capturedAt']
                                while True:
                                    self.check()
                                    fresh=wait_grid(self._read(newer=True))
                                    fresh,rows=observed(fresh)
                                    current=viewport_signature(rows)
                                    if grid_identity(fresh)!=identity:return fresh,rows
                                    if current!=signature:
                                        signature=current;since=fresh[0]['capturedAt']
                                    snapshot,items=fresh,rows
                                    if fresh[0]['capturedAt']-since>=dispatch_duration:return snapshot,items
                            def extent(snapshot, reverse=False):
                                v=snapshot[0];r=_study_list_region(v);l,t,rgt,b=r['bounds'];x=(l+rgt)//2
                                point=dict(x=x,y=t+1 if reverse else b-1,x2=x,y2=b-1 if reverse else t+1)
                                began=time.monotonic()
                                moved=wait_grid(self._send(v,'swipe',measured_scroll=_measured_study_scroll(v,r,point),**point))
                                receipt=getattr(self,'last_navigation_receipt',None)
                                moved,items=observed(moved)
                                moved,items=settle(moved,items,time.monotonic()-began)
                                return moved,items,receipt
                            first_id=grid_identity(before_full)
                            first_signature=viewport_signature(before_full_rows)
                            first_receipt=getattr(self,'last_navigation_receipt',None)
                            pair,after=settle(pair,after,time.monotonic()-dispatch_began)
                            same_stationary=(first_signature and first_signature==viewport_signature(after)
                                and first_id==grid_identity(pair))
                            if same_stationary:
                                stationary=pair;stationary_rows=after
                                reverse,reverse_rows,reverse_receipt=extent(stationary,reverse=True)
                                if grid_identity(reverse)!=first_id or viewport_signature(reverse_rows)==first_signature:
                                    raise StudyUnavailable('Measured grid did not move in either direction; endpoint unverified')
                                returned,returned_rows,return_receipt=extent(reverse)
                                if (grid_identity(returned)==first_id and anchor(returned_rows).intersection(anchor(stationary_rows))
                                        and anchor(returned_rows)<=set(known)|seen):
                                    final,final_rows,final_receipt=extent(returned)
                                    if (grid_identity(final)==first_id and viewport_signature(final_rows)==viewport_signature(returned_rows)
                                            and anchor(final_rows)<=set(known)|seen):
                                        if slots:
                                            slots_terminal=True
                                            pair,verified_rows=observed(final)
                                            if anchor(verified_rows)-set(known)-seen:continue
                                        if slots and not slots.keys()<=set(known)|seen:partial.add('unobserved ordered thumbnail slots')
                                        if partial:
                                            raise StudyUnavailable('Incomplete list evidence: '+'; '.join(sorted(partial)))
                                        self.section_coverage_evidence=dict(kind='observed-grid-motion-endpoint',subject=subject,section=section,
                                            region=_study_list_region(final[0]).get('id'),firstRegion=_study_list_region(before_full[0]).get('id'),window=first_id[0],
                                            firstFrame=before_full[0]['frameSequence'],stationaryFrame=stationary[0]['frameSequence'],
                                            reverseFrame=reverse[0]['frameSequence'],returnFrame=returned[0]['frameSequence'],
                                            frameSequence=final[0]['frameSequence'],
                                            firstForwardReceipt=first_receipt,reverseReceipt=reverse_receipt,
                                            returnReceipt=return_receipt,finalForwardReceipt=final_receipt,
                                            nativeActions=sorted(_study_list_region(final[0]).get('nativeActions',())),
                                            visibleKeysDigest=_hash(*sorted(anchor(final_rows))),verifiedDistinct=len(set(known)|seen),
                                            nativeEndpointClaimed=False)
                                        return
                                    pair,after=final,final_rows
                                else:
                                    pair,after=returned,returned_rows
                        if measured_following:
                            evidence=self._following_population_receipt(before_full,before_full_rows,pair,after,subject,known)
                            if evidence:
                                self.section_coverage_evidence=evidence
                                return
                            # Reverse overlap recovery must use the actual
                            # larger dispatched extent, not the stalled
                            # smaller command's displacement.
                            step=abs(point['y']-point['y2'])

            if prior.intersection(anchor(after)):
                continue
            # A lost anchor is not proof of a skipped item or completion.
            # Recover on the same measured list before advancing, using
            # smaller reverse swipes bounded by the failed displacement.
            remaining=step
            correction=max(1,step//2)
            while remaining>0 and not prior.intersection(anchor(after)):
                reverse_actions=set(_study_list_region(pair[0]).get('nativeActions',()))
                if not reverse_actions.intersection(('up','backward')):break
                before_reverse=[(k,n['y']) for k,n,_ in after]
                pair,actual_step=advance(pair,after,reverse=True,limit=min(remaining,correction))
                pair,after=observed(pair)
                remaining-=actual_step
                if before_reverse==[(k,n['y']) for k,n,_ in after]:break
            if prior.intersection(anchor(after)):
                # Retain recovered evidence and reduce the next advance.
                scroll_limit=max(1,step//2)
                stalled=0
            else:
                partial.add('adjacent viewport has no shared item anchor')
                scroll_limit=max(1,step//2)

    def _mutuals(self):
        pair = self._list(self._self(), mutual=True)
        for page, (_, n, handle) in self._pages(pair, 'following', mutual=True):
            yield page[0], n, handle

    def friends(self):
        for ui, node, handle in self._mutuals():
            if not _label(node).startswith('@'):
                opened = self._wait(self._tap(ui,node), lambda v:_header(v) == handle)
                status,_=_relationship(opened[0],handle)
                self._send(opened[0],'back')
                if status in ('not-following','requested'):
                    continue
            yield handle

    def _profile(self, handle):
        for ui, node, candidate in self._mutuals():
            if candidate == handle:
                # The immediately preceding exact row proved mutuality;
                # the opened profile must prove the same username. A new
                # explicit Follow/Requested state contradicts that proof.
                pair=self._wait(self._tap(ui,node),lambda v:_header(v)==handle)
                status,_=_relationship(pair[0],handle)
                if status in ('not-following','requested'):
                    raise StudyUnavailable('Mutual follow no longer verified')
                return pair
        raise StudyUnavailable('Mutual follow no longer verified')

    def _requested_profile(self, handle, *, relationship=False):
        """Use the native Users tab. Neither a query nor a result card proves identity."""
        import phone_control as android
        pair=self._read()
        ui=pair[0]
        # Back is the normal Android way to leave a focused editor; it
        # does not submit, clear or write text. Reobserve the actual UI.
        if ui['package'] in PACKAGES and any(n.get('editable') and n.get('focused') for n in ui['nodes']) and not _search_field(ui):
            pair=self._send(ui,'back')
            ui=pair[0]
        if relationship and not self.account:
            ui=self._self()
        elif _header(ui)==handle and getattr(self,'thumbnail_reopen',None)!=handle:
            return pair
        force_profile=getattr(self,'thumbnail_reopen',None)==handle
        if force_profile:self.thumbnail_reopen=None
        # The normal Android public App Link/VIEW intent avoids a layout-
        # specific search path. It cannot authorize a relationship: only a
        # newly observed exact TikTok profile and native control can do that.
        if (ui['package'] in PACKAGES and (force_profile or handle not in self.link_attempts or handle in self.verified_links)
                and ui.get('internet')):
            self.link_attempts.add(handle)
            try:
                linked=self._send(ui,'browse',url=_profile_url(handle),package=ui['package'])
                result=self._wait(linked,lambda v:_header(v)==handle,search=True,
                   private_profile=handle if relationship else None,
                   error='Public profile link did not resolve to the exact TikTok account')
                self.verified_links.add(handle)
                return result
            except StudyUnavailable as exc:
                # Only a normal unavailable app-link route returns to search.
                # Never swallow actual protected/login/content errors.
                if str(exc) not in ('Public profile link did not resolve to the exact TikTok account',
                        'Android control unavailable','No unique installed Android link handler',
                        'Requested app is not in the foreground. Check the screen.'):raise
                fresh=self._read(newer=True)
                ui=fresh[0]
                if ui['package'] not in PACKAGES:raise
                _guard(ui,search=True,private_profile=handle if relationship else None)
                if _header(ui)==handle:
                    self.verified_links.add(handle)
                    return fresh
                # A failed VIEW intent that never started does not prove
                # the app's Search control is unavailable. On an actual
                # player, recover the verified profile route from a new
                # paired observation instead of terminating the producer
                # or issuing a stale/unverified search gesture.
                if getattr(exc,'before_dispatch',False) and _movie(ui):
                    self.thumbnail_reopen=handle
                    raise NavigationReobserve('Public profile route did not start; reobserve current player') from exc
        # Reuse the actual current search surface instead of walking Back
        # through the user's prior search or re-opening our own profile.
        if not _search_field(ui):
            if ui['package'] not in PACKAGES:
                ui=self._self()
            if not _search_button(ui):
                # A profile screen may have only an edit icon. The observed
                # global Home tab is a legitimate route to Search regardless
                # of whether a variant labels every profile header element.
                home=self._navigation_tab(ui,('home',),(0,820,320,1000))
                if home:ui,_=home
            if not _search_field(ui):
                # A native Search transition can land on a suggestion
                # destination rather than the editable search surface.
                # Reobserve the actual new window's Search control, not
                # an old tap or an indefinitely waiting unrelated screen.
                attempted=set()
                while not _search_field(ui):
                    self.check()
                    _guard(ui,search=True)
                    window=(ui.get('focusWindow') or {}).get('windowId')
                    button=_search_button(ui)
                    location=(window, tuple(button.get('bounds') or ()) if button else None)
                    if location not in attempted:
                        search_pair=self._tap(ui,button,search=True) if button else self._navigation_tab(ui,('search','search tiktok'),(0,0,1000,230))
                        if not search_pair:raise StudyUnavailable('Visible TikTok Search control unavailable')
                        attempted.add(location)
                    else:
                        search_pair=self._read(newer=True)
                    ui,_=search_pair
                    if ui['package'] not in PACKAGES:
                        raise StudyUnavailable('Android left TikTok while opening Search')
        field = _search_field(ui)
        if not field.get('focused'):
            ui, _ = self._wait(self._tap(ui, field, search=True),
                               lambda v: _search_field(v) and _search_field(v).get('focused'), search=True)
        editor = android.observed_editor(ui)
        if not editor:
            raise StudyUnavailable('TikTok search field has no native identity')

        def entered(v):
            current = android.observed_editor(v)
            return (current and current['id'] == editor['id'] and current['window'] == editor['window']
                    and current['existingText'] == handle)

        if not entered(ui):
            ui, _ = self._wait(self._send(ui, 'query', text=handle, search=True), entered, search=True)

        def users(v):
            if any(_label(n) in ('no results', 'no results found', 'no users found') for n in v['nodes']):
                raise StudyUnavailable('TikTok found no matching account')
            if (not any(n['y'] < 230 and _label(n) == handle for n in v['nodes'])
                    or not any(_label(n) in ('top', 'search results') for n in v['nodes'])):
                return None
            return _one(n for n in v['nodes'] if n['y'] < 350 and _label(n) in ('users', 'accounts'))

        def matching(v):
            tab = users(v)
            # Native labels may expose a result but omit the selected Users
            # state or split the username from its actionable row.
            actions = ('follow', 'following', 'friends', 'message', 'remove', 'requested',
                       'unfollow', 'share', 'repost', 'like', 'send', 'post', 'subscribe')
            if tab and _selected(tab):
                node=_one(n for n in v['nodes'] if n['y'] > tab['y'] and n['x'] < 670
                          and not n.get('editable') and _label(n) in (handle, handle[1:])
                          and _label(n) not in actions)
                if node:return dict(node=node)
            if not self.last_pair or self.last_pair[:2]!=(v.get('view'),v.get('capturedAt')):return None
            regions=[r for r in v.get('scrollRegions',()) if 'recyclerview' in str(r.get('label','')).casefold() and r.get('bounds')]
            region=_one(regions)
            if not region:return None
            left,top,right,bottom=region['bounds']
            rows=self._menu_ocr_rows((v,self.last_pair[2]))
            # Exact query above the measured result list, actual Users
            # control, and unique exact username inside its native bounds.
            # No social control can become a result target.
            query=any(r.get('bounds') and r['bounds'][3]<=top and _label(r).lstrip('< ').strip()==handle for r in rows)
            visible_tab=tab or _one(r for r in rows if r.get('bounds') and r['bounds'][3]<=top and _label(r) in ('users','accounts'))
            if not (query and visible_tab):return None
            row=_one(r for r in rows if r.get('bounds') and left<=r['x']<=right and top<=r['y']<=bottom
                     and _label(r) in (handle,handle[1:]) and _label(r) not in actions)
            if not row:return None
            x1,y1,x2,y2=row['bounds']
            return dict(point=dict(x=row['x'],y=row['y']),box=dict(x1=x1/1000,y1=y1/1000,x2=x2/1000,y2=y2/1000))

        # Only tap an explicit Search action. A generic keyboard Enter could send text.
        pair = self._wait(self._tap(ui, _search_button(ui), search=True), lambda v:users(v) or matching(v), search=True)
        tab = users(pair[0])
        if tab and not _selected(tab) and not matching(pair[0]):
            pair = self._tap(pair[0], tab, search=True)
        ui, _ = self._wait(pair, matching, search=True, error='No unique exact TikTok username in Users results')
        chosen=matching(ui)
        if chosen.get('node') is not None:
            opened=self._tap(ui,chosen['node'],search=True)
        else:
            opened=self._send(ui,'tap',search=True,visual_navigation=True,visual_boxes=[chosen['box']],**chosen['point'])
        pair = self._wait(opened, _header, search=True,
                          private_profile=handle if relationship else None)
        if _header(pair[0]) != handle:
            raise StudyUnavailable('Opened TikTok account does not match the requested username')
        return pair

    def ensure_follow(self, handle, added):
        """Only owner-created nominations reach this path; observe before acting."""
        from tiktok_study import follow_request
        w=self.service.world
        with w.lock:
            self.check()
            auth=follow_request(w.db,handle,added)
            if not auth:raise StudyUnavailable('Explicit nomination unavailable')
        pair=self._requested_profile(handle,relationship=True)
        relation,node=_relationship(pair[0],handle)
        if not relation:raise StudyUnavailable('Profile relationship unavailable')
        def observed(ui,status):
            with w.lock,w.db:
                self.check()
                if not follow_request(w.db,handle,added):
                    raise StudyUnavailable('Explicit nomination removed')
                w.db.execute("""UPDATE tiktok_study_follow_requests SET status=?,account=?,observed=?,frame=?,bridge=?,
                                used=CASE WHEN ? IN ('following','requested','mutual') THEN 1 ELSE used END
                                WHERE handle=? AND added=?""",
                             (status,self.account,ui['capturedAt'],ui['frameSequence'],ui['bridgeInstance'],status,handle,added))
            return status
        # A verified existing Following, Friends or Requested never issues
        # input. After an uncertain issue, re-observe only; no automatic retry.
        if relation!='not-following' or auth[0] is not None or auth[2]:
            return observed(pair[0],relation)
        data=_relationship_point(pair[0],node)
        visual=None
        if data is None:
            stats=_following(pair[0])
            if stats:
                # Only the exact verified profile's header relationship area;
                # list rows elsewhere cannot become this owner-granted Follow.
                visual=self._visible_navigation(pair[0],(_label(node),),
                         (0,stats['y'],1000,550),return_box=True)
                if visual:data=_relationship_point(pair[0],node,visual=visual)
        if data is None:
            raise StudyUnavailable('Exact Follow label has no unique measured native or visible hit')
        observed(pair[0],relation)
        nomination=dict(handle=handle,added=added,account=self.account,visual=visual)
        pair=self._send(pair[0],'tap',owner_follow=nomination,**data)
        pair=self._wait(pair,lambda v:_relationship(v,handle)[0] in ('following','requested','mutual'),
                        private_profile=handle,error='Follow input outcome not verified')
        return observed(pair[0],_relationship(pair[0],handle)[0])

    @staticmethod
    def _photo_page(ui):
        for node in ui['nodes']:
            label=_label(node)
            m=re.fullmatch(r'(?:photo|image|slide)\s+(\d+)\s*(?:of|/)\s*(\d+)',label)
            if m:return int(m[1]),int(m[2])
        return None

    def _photo_post(self,pair,key):
        """Positive actual photo-format label, never infer a video ended
        from a stationary frame. Preserve the visible image(s) as content."""
        ui,frame=pair
        explicit=any(re.fullmatch(r'photo(?: mode| post)?',_label(n)) for n in ui['nodes'])
        page=self._photo_page(ui)
        horizontal=[r for r in ui.get('scrollRegions',[]) if set(r.get('nativeActions',()))&{'left','right'}]
        if not explicit and not page:
            # Actual TikTok exposes a visible Photo format badge but may
            # omit it from accessibility. Local OCR reads that exact label
            # from the paired image; no saved screen coordinate.
            explicit=bool(self._visible_navigation(ui,('photo','photo mode','photo post'),(0,0,1000,1000),return_box=True))
        if not explicit and not page:return None
        # When actual native photo pager is present, traverse its observed
        # pages. Do not swipe a vertical player/feed for an imagined slide.
        frames=[];texts=[];seen=set();current=pair
        while True:
            ui,frame=current
            ident=_movie(ui)
            if not ident:raise StudyUnavailable('Photo post identity changed')
            page=self._photo_page(ui)
            signature=(page,hashlib.sha256(frame).digest())
            if signature not in seen:
                seen.add(signature);frames.append(_url(frame));texts.append(dict(frame=len(frames)-1,text=ident[1]))
            regions=[r for r in ui.get('scrollRegions',[]) if set(r.get('nativeActions',()))&{'left','right'}]
            # The actual horizontal pager or visible page index owns slide
            # continuation; no estimated video time or synthetic frame.
            if page and page[0]>=page[1]:break
            if not regions:break
            region=regions[0];actions=set(region.get('nativeActions',()))
            if 'right' not in actions and 'left' not in actions:break
            left,top,right,bottom=region['bounds'];y=(top+bottom)//2
            if right<=left:break
            # Android next photo is the actual leftward drag over the
            # measured horizontal media pager.
            later=self._send(ui,'swipe',x=right-1,y=y,x2=left+1,y2=y)
            if self._photo_page(later[0])==page and later[1]==frame:break
            current=later
        return current[0],dict(key=key,text=texts[0]['text'],frames=frames,visibleTextSamples=texts,
           mediaLabels=_player_media_labels(current[0]),playback='authored photo post',audio=dict(status='not-applicable'))

    @staticmethod
    def _joined_menu_rows(rows):
        """Reconstruct measured vertically split labels in the same button."""
        normalized=lambda x:' '.join(str(x).casefold().split())
        source=[(normalized(n.get('label','')),n.get('bounds')) for n in rows]
        source=[(t,b) for t,b in source if t and isinstance(b,(list,tuple)) and len(b)==4]
        result=list(source)
        for t,b in source:
            for u,c in source:
                # Two text lines belonging to one measured control must
                # align horizontally and be adjacent within their actual
                # line heights, not arbitrary concatenation across columns.
                if b[3]<=c[1] and c[1]-b[3]<=max(b[3]-b[1],c[3]-c[1]) and max(b[0],c[0])<min(b[2],c[2]):
                    result.append((t+' '+u,[min(b[0],c[0]),b[1],max(b[2],c[2]),c[3]]))
        return result

    def _menu_ocr_rows(self,pair):
        import tiktok_study_notes as notes
        frame=pair[1];key=hashlib.sha256(frame).digest()
        cached=getattr(self,'_menu_ocr_cache',None)
        if cached and cached[0]==key:return cached[1]
        rows=notes._comment_ocr({'frame':_url(frame)})
        self._menu_ocr_cache=(key,rows)
        return rows

    def _menu_action(self,pair,labels,*,prefer_visual=False):
        ui,frame=pair
        import tiktok_study_notes as notes
        desired={' '.join(s.casefold().split()) for s in labels}
        nodes=[n for n in ui['nodes'] if ' '.join(_label(n).split()) in desired and not n.get('editable')]
        native=(dict(node=nodes[0],label=' '.join(_label(nodes[0]).split())) if len(nodes)==1 and len(' '.join(_label(nodes[0]).split()).split())==max(len(x.split()) for x in desired) else None)
        if native and not prefer_visual:return native
        # Some real accessibility providers expose a generic parent and
        # separate drawn label lines; bind the unique measured on-screen
        # phrase and its actual local parent/hit region.
        rows=self._joined_menu_rows(self._menu_ocr_rows(pair))
        matching=[(t,b) for t,b in rows if t in desired]
        if not matching:return native
        words=max(len(t.split()) for t,b in matching)
        hits=[(label,bounds) for label,bounds in matching if len(label.split())==words]
        if len(hits)!=1:return native
        label,(l,t,r,b)=hits[0]
        return dict(label=label,point={'x':round((l+r)/2),'y':round((t+b)/2)},
                    box={'x1':l/1000,'y1':t/1000,'x2':r/1000,'y2':b/1000})

    def _tap_menu_action(self,pair,action,labels):
        # A predispatch proof rejection means this native action never ran.
        # Reobserve and bind the same actual visible menu item, rather than
        # treating a changed surrounding control as unsupported speed/save.
        # Never repeat a dispatched action on an uncertain native receipt.
        ui,_=pair
        exact=action.get('label') or (' '.join(_label(action['node']).split()) if action.get('node') is not None else None)
        def tap(current,chosen):
            if chosen.get('node') is not None:
                targets={' '.join(s.casefold().split()) for s in labels}
                return self._tap_public_readonly(current,chosen['node'],lambda n:' '.join(_label(n).split()) in targets)
            import phone_control as android
            point=chosen['point'];hit=android.control(current,'tap',point)
            if hit and hit.get('editable'):raise StudyUnavailable('Measured menu target overlaps an editor')
            return self._send(current,'tap',visual_navigation=True,visual_boxes=[chosen['box']],**point)
        try:
            return tap(ui,action)
        except NavigationReobserve:
            if not exact:raise
            fresh=self._read(newer=True)
            share,speed,_,_=self._media_sheet(fresh)
            if fresh[0].get('package')!=ui.get('package') or not (share or speed):raise
            # If native semantic proof failed, the actual uniquely measured
            # same OCR label may support its own local visual proof. Do not
            # substitute a coordinate or choose a different menu option.
            rebound=self._menu_action(fresh,(exact,),prefer_visual=action.get('node') is not None)
            if not rebound:raise
            print('Room study reobserved native menu action: '+exact,flush=True)
            return tap(fresh[0],rebound)

    def _media_sheet(self,pair):
        """Actual share/speed drawer labels, including native omissions."""
        ui,frame=pair
        import tiktok_study_notes as notes
        labels={_label(n) for n in ui['nodes']}
        ocr=self._menu_ocr_rows(pair)
        visible={_label(n) for n in ocr}|{t for t,_ in self._joined_menu_rows(ocr)}
        all_labels=labels|visible
        share=any(re.fullmatch(r'(?:send to|share to|share with|copy link|share as gif)',x) for x in all_labels)
        hold_hint=any('press and hold a post' in x and 'playback speed' in x for x in all_labels)
        speed=bool(self._playback_speed_node(ui,1) and self._playback_speed_node(ui,2) or ('playback speed' in all_labels and ('normal' in all_labels or 'report' in all_labels or 'captions' in all_labels)))
        return share,speed,hold_hint,visible

    def _restore_movie(self,pair,identity):
        while True:
            ui,frame=pair
            share,speed,hint,_=self._media_sheet(pair)
            if hint:self._study_hold_hint=True
            if not (share or speed):
                actual=_movie(ui)
                if not actual or actual[0]!=identity:raise StudyUnavailable('Original authored player not restored after native media menu')
                return pair
            # Bind native Back to an actual visible modal title/action,
            # not changing video pixels behind it. Prefer native semantic
            # labels; measured static OCR geometry is also valid.
            anchor=self._menu_action(pair,('playback speed','share with','send to','share to','copy link','report','captions'))
            # Multiple menu actions can be present. Choose one distinctive
            # exact observed anchor instead of requiring all to be unique.
            if anchor is None:
                for title in ('playback speed','share with','send to','share to','copy link','report','captions'):
                    anchor=self._menu_action(pair,(title,))
                    if anchor:break
            node=anchor.get('node') if anchor else None
            box=anchor.get('box') if anchor else None
            if node and node.get('bounds'):
                l,t,r,b=node['bounds'];box=dict(x1=l/1000,y1=t/1000,x2=r/1000,y2=b/1000)
            try:
                pair=self._send(ui,'back',visual_navigation=bool(box),visual_boxes=[box] if box else (),
                                semantic_navigation=node)
            except StudyUnavailable as exc:
                if not isinstance(exc,NavigationReobserve):raise
                # The rejected input never executed. Reobserve before
                # deciding whether the exact actual modal is still open.
                pair=self._read(newer=True)


    def _hold_media_point(self,ui):
        from android import interaction_proof
        measured={}
        binding=interaction_proof.media_hold_binding(ui,diagnostic=measured)
        print('Room study native media hold candidate: '+json.dumps(measured),flush=True)
        return binding[0] if binding else None

    @staticmethod
    def _saved_audio_eligible(ui):
        # Named tracks are deliberately not acquired from an external
        # source. Original sound or no named track leaves ordinary video
        # analysis available; speech classification excludes music/singing.
        for label in _player_media_labels(ui):
            name=str(label).casefold()
            if re.search(r'\b(?:sound|music|audio)\b',name) and 'original sound' not in name:
                return False
        return True

    def _try_native_saved_video(self,pair,key):
        import tiktok_study_audio as audio
        import tempfile,shutil
        ui,frame=pair;identity,text=_movie(ui)
        if not self._saved_audio_eligible(ui):return pair,None
        try:storage=audio.NativeSavedVideo(self.service,ui,self.check)
        except (OSError,ValueError,KeyError,subprocess.SubprocessError):return pair,None
        try:storage.bind_attempt(key,identity)
        except (OSError,ValueError):return pair,None
        share=lambda n:bool(re.fullmatch(r'(?:share|share video|share this video)',_label(n)))
        # Match the actual existing paired observation cadence, not a
        # frame budget. The saved file is decoded locally.
        previous=ui;fresh=self._read(newer=True)
        if not _movie(fresh[0]) or _movie(fresh[0])[0]!=identity:return fresh,None
        pair=fresh;ui,frame=pair
        elapsed=ui['capturedAt']-previous['capturedAt'];sequences=ui['frameSequence']-previous['frameSequence']
        rate=getattr(self,'_study_capture_rate',None) or (sequences/elapsed if elapsed>0 and sequences>0 else None)
        if rate is None:return pair,None
        recovered=storage.recover_ready()
        if recovered is not None:
            return self._prepare_native_saved_video(pair,key,storage,recovered,time.time(),rate)
        if storage.attempt and not storage.attempt.get("notStarted"):
            # An exact item-specific acquisition intent already existed.
            # It may have dispatched or lost its receipt. Never repeat Save
            # merely because its MediaStore row was not yet bound.
            storage.before={int(k):None for k in storage.attempt.get("before",())}
            if storage.attempt.get("row") is not None:return pair,None
            if storage.attempt.get("dispatched"):
                while True:
                    self.check()
                    rows={k:v for k,v in storage.rows().items() if k not in storage.before}
                    if len(rows)!=1:break
                    candidate,(pending,size)=next(iter(rows.items()))
                    if not pending and size>0:
                        return self._prepare_native_saved_video(pair,key,storage,candidate,storage.attempt["started"],rate)
                    if not pending:break
                    pair=self._read(newer=True)
                    current_movie=_movie(pair[0])
                    if not current_movie or current_movie[0]!=identity:return pair,None
            # No positive acquired row, or uncertain ownership: normal
            # playback can proceed while the exact journal stays intact.
            return pair,None
        point=self._hold_media_point(ui)
        if point:
            try:pair=self._send(ui,'hold',visual_navigation=True,media_hold=True,**point)
            except StudyUnavailable as exc:
                if not isinstance(exc,NavigationReobserve):raise
                return self._read(newer=True),None
            pair=self._read(newer=True)
        else:
            share_node=_one(n for n in ui['nodes'] if share(n))
            if not share_node:return pair,None
            try:pair=self._tap_public_readonly(ui,share_node,share)
            except StudyUnavailable as exc:
                if not isinstance(exc,NavigationReobserve):raise
                return self._read(newer=True),None
            pair=self._read(newer=True)
        ui,frame=pair
        sheet,menu,hint,visible=self._media_sheet(pair)
        if hint:self._study_hold_hint=True
        labels=('save video','download video','download')
        action=self._menu_action(pair,labels)
        if not action or not (sheet or menu) or not any(x in visible for x in labels):
            return self._restore_movie(pair,identity),None
        started=time.time();self._study_operation('saving creator-enabled native video')
        storage.attempt=None;storage.write_attempt(started=started)
        try:pair=self._tap_menu_action(pair,action,labels)
        except StudyUnavailable as exc:
            if getattr(exc,"before_dispatch",False):
                storage.write_attempt(notStarted=True)
            if not isinstance(exc,NavigationReobserve):raise
            return self._restore_movie(self._read(newer=True),identity),None
        storage.write_attempt(dispatched=True)
        key_id=None
        try:
            while True:
                self.check()
                key_id=storage.new_ready()
                if key_id is not None:break
                ui,frame=pair
                # Wait only for actual native download progress or a
                # MediaStore row in flight, never an invented success.
                new_rows={k:v for k,v in storage.rows().items() if k not in storage.before}
                if len(new_rows)>1:break
                pending=bool(new_rows)
                saving=any(re.search(r'\b(?:saving|downloading)\b',_label(n)) for n in ui['nodes'])
                if not pending and not saving:break
                pair=self._read(newer=True)
            if key_id is None:
                if not _movie(pair[0]) or _movie(pair[0])[0]!=identity:pair=self._send(pair[0],'back')
                if not _movie(pair[0]) or _movie(pair[0])[0]!=identity:raise StudyUnavailable('Original player changed after native save')
                return pair,None
            if not _movie(pair[0]) or _movie(pair[0])[0]!=identity:pair=self._send(pair[0],'back')
            if not _movie(pair[0]) or _movie(pair[0])[0]!=identity:raise StudyUnavailable('Original player changed after native save')
            return self._prepare_native_saved_video(pair,key,storage,key_id,started,rate)
        except (OSError,ValueError,subprocess.SubprocessError) as exc:
            print('Room study native save acquisition unavailable: '+type(exc).__name__,flush=True)
            return pair,None

    def _prepare_native_saved_video(self,pair,key,storage,key_id,started,rate):
        import tiktok_study_audio as audio
        import tempfile,shutil
        identity,text=_movie(pair[0])
        try:
            receipt=storage.record_ready(key_id)
            self._study_native_saved_receipt=receipt
            with tempfile.TemporaryDirectory(prefix='room-study-native-save-') as t:
                from pathlib import Path
                dest=Path(t)/'video.mp4';storage.read(key_id,dest)
                duration,middle,pcm=audio.inspect_saved_video(dest,self.check)
                self._study_operation('processing locally saved authored video')
                # Read the original decoded video imagery without the app's
                # chrome. The same actual device observation rate is
                # sufficient to preserve existing temporal text fidelity.
                ffmpeg=shutil.which('ffmpeg') or '/opt/homebrew/bin/ffmpeg'
                outdir=Path(t)/'frames';outdir.mkdir()
                subprocess.run([ffmpeg,'-hide_banner','-loglevel','error','-i',str(dest),'-map','0:v:0',
                                '-vf',f'fps={rate}','-q:v','2',str(outdir/'frame-%09d.jpg')],
                               capture_output=True,check=True)
                files=sorted(outdir.glob('frame-*.jpg'))
                frames=[(i/rate,f.read_bytes()) for i,f in enumerate(files)]
                if not frames:raise ValueError('No saved video OCR frames')
                rows=_keyframe_text_observations(frames,{},self.check,preserve_spelling=True)
                whole=_whole_clip_text(frames,{},rows)
                midpoint_rows=_keyframe_text_observations([(duration/2,middle)],{},self.check,preserve_spelling=True)
                capture_id=hashlib.sha256(repr((key,identity,self.bridge,self.session)).encode()).hexdigest()
                ended=time.time()
                received=(dict(pcm=pcm,started=started,ended=ended,identity=capture_id,
                               timing='native saved file media timestamps',source='creator-enabled-native-save/local-asr') if pcm else None)
                print('Room study native save: duration=%.3f preparedSeconds=%.3f OCRFrames=%d selected=1'%(duration,ended-started,len(frames)),flush=True)
                return pair,dict(key=key,text=text,frames=[_url(middle)],visibleTextSamples=[],
                    ocrSamples=[dict(frame=0,text=midpoint_rows[0])],wholeClipText=whole,
                    mediaLabels=_player_media_labels(pair[0]),audio=dict(status='unavailable'),
                    _audioCapture=received,audioIdentity=capture_id,audioClipEnd=ended,
                    playback='creator-enabled native Save video',watchedSeconds=duration,capturedAt=started,_nativeSavedReceipt=receipt)
        except (OSError,ValueError,subprocess.SubprocessError) as exc:
            print('Room study native save preparation unavailable: '+type(exc).__name__,flush=True)
            return pair,None

    @staticmethod
    def _playback_speed_node(ui, speed):
        choice=rf'{speed}(?:\.0)?\s*[x×]' if speed!=1 else r'(?:normal|1(?:\.0)?\s*[x×])'
        pattern=rf'(?:playback speed[: ]+)?{choice}(?:\s*[,·-]?\s*(?:selected|checked))?'
        return _one(n for n in ui['nodes'] if re.fullmatch(pattern,_label(n)))

    @staticmethod
    def _speed_selected(node):
        return bool(node and (node.get('selected') or node.get('checked')
                             or re.search(r'\b(?:selected|checked)$',_label(node))))

    @staticmethod
    def _speed_labels(speed):
        return ('normal','1x','1.0x','1×','1.0×') if speed==1 else (f'{speed}x',f'{speed}.0x',f'{speed}×',f'{speed}.0×')

    def _speed_options(self,pair):
        ui,_=pair
        if not self._menu_action(pair,('playback speed',)):return False
        if self._playback_speed_node(ui,1) and self._playback_speed_node(ui,2):return True
        return bool(self._menu_action(pair,self._speed_labels(1)) and self._menu_action(pair,self._speed_labels(2)))

    def _speed_selected_in_pair(self,pair,speed):
        ui,frame=pair;node=self._playback_speed_node(ui,speed)
        if self._speed_selected(node):return True
        # Native submenu's actual selected checkmark appears in the right
        # side of one speed row. Derive the selected color signal from the
        # other actual rows of this same menu, not a hardcoded color/style.
        import tiktok_study_notes as notes
        rows=self._menu_ocr_rows(pair)
        labels={' '.join(_label(n).split()):n.get('bounds') for n in rows}
        if 'playback speed' not in labels:return False
        options={n:b for n,b in labels.items() if re.fullmatch(r'(?:normal|[\d.]+[x×])',n) and b}
        desired=[n for n in options if n in self._speed_labels(speed)]
        if len(desired)!=1 or len(options)<2:return False
        with Image.open(io.BytesIO(frame)) as image:
            image=image.convert('RGB')
            height=min(b[3]-b[1] for b in options.values())
            centers=sorted((b[1]+b[3])/2 for b in options.values())
            if len(centers)>1:height=min(y-x for x,y in zip(centers,centers[1:]))/2
            # The observed checkmark is aligned with the actual menu rows,
            # beyond all option text. Compare identical right-side bands.
            right=max(b[2] for b in options.values());start=(right+1000)/2
            chroma={}
            for name,b in options.items():
                y=(b[1]+b[3])/2
                band=image.crop((round(start*image.width/1000),round((y-height/2)*image.height/1000),
                                 image.width,round((y+height/2)*image.height/1000)))
                chroma[name]=sum(max(rgb)-min(rgb) for rgb in band.getdata())
        value=chroma.get(desired[0],0)
        return bool(value>sum(v for name,v in chroma.items() if name!=desired[0]))

    def _speed_menu(self,pair,identity):
        # Only the current paired observation can bind the next native
        # gesture. Previous menu inspection may already have advanced it.
        ui,frame=pair
        if not self.last_pair or self.last_pair[:2]!=(ui.get('view'),ui.get('capturedAt')):
            pair=self._read();ui,frame=pair
        def open_heading(current,heading):
            # Native tap ACK is not the submenu's selected-state readback.
            # Observe the next actual paired frame after the transition.
            self._tap_menu_action(current,heading,('playback speed','speed'))
            return self._read(newer=True)
        if self._speed_options(pair):return pair
        # If already inside the actual native hold menu, use its visible
        # measured label. Some builds draw that phrase across two lines.
        sheet,speed,_,_=self._media_sheet(pair)
        heading=self._menu_action(pair,('playback speed','speed')) if sheet or speed else None
        if heading:return open_heading(pair,heading)
        point=self._hold_media_point(ui)
        if point:
            try:menu=self._send(ui,'hold',visual_navigation=True,media_hold=True,**point)
            except StudyUnavailable as exc:
                if not isinstance(exc,NavigationReobserve):raise
                return None
            menu=self._read(newer=True)
            if self._speed_options(menu):return menu
            heading=self._menu_action(menu,('playback speed','speed'))
            if heading:return open_heading(menu,heading)
            print('Room study native speed heading unavailable after observed hold',flush=True)
            self._restore_movie(menu,identity)
            return None
        return None

    @staticmethod
    def _playhead_sample(pair):
        ui,frame=pair
        for n in ui['nodes']:
            m=re.fullmatch(r'(?:playback |video )?(?:progress[,:]? )?(\d+):([0-5]\d)\s*(?:/|of)\s*(\d+):([0-5]\d)',_label(n))
            if m:
                phase=int(m[1])*60+int(m[2]);total=int(m[3])*60+int(m[4])
                if total and 0<=phase<=total:return (ui['capturedAt'],phase,total,1.,'seconds')
        clock=_visual_seek_clock(ui,frame)
        if clock:
            region=_one(r for r in ui.get('scrollRegions',()) if str(r.get('label','')).casefold()=='seekbar')
            if region and region.get('bounds'):
                width=(region['bounds'][2]-region['bounds'][0])*ui.get('width',0)/1000
                if width>0:
                    # Same actual native-track spatial precision used by
                    # the two-row visual boundary estimator.
                    error=max(1.,1000*max(1,round(width*.003))/width)
                    return (ui['capturedAt'],clock[0],clock[1],error,'fraction')
        return None

    def _measure_playhead(self,pair,identity):
        first=self._playhead_sample(pair)
        if first is None:return pair,None
        latest=self._read(newer=True);second=self._playhead_sample(latest)
        actual=_movie(latest[0])
        if not actual or actual[0]!=identity or second is None or second[2:]!=first[2:]:return latest,None
        elapsed=second[0]-first[0];advance=(second[1]-first[1])%first[2]
        if elapsed<=0 or advance>first[2]/2:return latest,None
        # Eight source-resolution units of motion bound the relative
        # slope uncertainty to 25% from both endpoint errors, enough
        # to distinguish a doubled slope from normal.
        # For absolute media seconds the measurement window is derived from
        # that exact time quantization; for normalized seek positions it
        # follows the actual observed motion rather than a fixed timeout.
        if first[4]=='seconds':
            if first[2]<=8*first[3]:return latest,None
            window=8*first[3]
        else:
            # A normalized seekbar may not advance on every physical
            # frame. Observe its own measured quantization window rather
            # than assuming a still first sample means no clock.
            limit=elapsed*max(2.,8*first[3])
            while not advance and elapsed<limit:
                latest=self._read(newer=True);second=self._playhead_sample(latest);actual=_movie(latest[0])
                if not actual or actual[0]!=identity or second is None or second[2:]!=first[2:]:return latest,None
                elapsed=second[0]-first[0];advance=(second[1]-first[1])%first[2]
                if advance>first[2]/2:return latest,None
            if not advance:return latest,None
            window=elapsed*8*first[3]/advance
        previous=second;distance=advance
        while elapsed<window and distance<8*first[3]:
            current_pair=self._read(newer=True);current=self._playhead_sample(current_pair);actual=_movie(current_pair[0])
            if not actual or actual[0]!=identity or current is None or current[2:]!=first[2:]:return current_pair,None
            step=(current[1]-previous[1])%first[2]
            if step>first[2]/2:return current_pair,None
            distance+=step;previous=current;latest=current_pair;elapsed=current[0]-first[0]
        if not elapsed or distance<=2*first[3]:return latest,None
        return latest,(max(0.,distance-2*first[3])/elapsed,(distance+2*first[3])/elapsed,first[4],first[2])

    @staticmethod
    def _double_slope_verified(measured,baseline):
        if not measured:return False
        lo,hi,kind,total=measured
        if kind=='seconds':return lo>1 and lo<=2<=hi
        if not baseline or baseline[2:]!=(kind,total) or baseline[0]<=0:return False
        return lo/baseline[1]>1 and lo/baseline[1]<=2<=hi/baseline[0]

    def _confirmed_speed_menu(self,pair,identity):
        # A successful speed tap may have closed the menu, or a following
        # heading tap may still be animating. Reobserve the live submenu
        # rather than reusing the stale player captured before it opened.
        latest=self._read()
        if self._speed_options(latest):return latest
        menu=self._speed_menu(latest,identity)
        if menu is not None:
            latest=self._read(newer=True)
            if self._speed_options(latest):return latest
        else:
            latest=self._read()
            if self._speed_options(latest):return latest
        return None

    def _restore_normal_speed(self,pair,identity):
        menu=self._confirmed_speed_menu(pair,identity)
        if menu is None:raise StudyUnavailable('Native normal playback rate cannot be restored after speed selection')
        one=self._menu_action(menu,self._speed_labels(1))
        if not one:raise StudyUnavailable('Native Normal playback option unavailable')
        if not self._speed_selected_in_pair(menu,1):
            selected=self._tap_menu_action(menu,one,self._speed_labels(1))
            menu=self._confirmed_speed_menu(selected,identity)
            if not menu or not self._speed_selected_in_pair(menu,1):
                raise StudyUnavailable('Native normal playback rate restoration not verified')
        self._study_pending_speed=False
        return self._restore_movie(menu,identity)

    def _observed_playback_speed(self,pair):
        """Use only a selected native speed and independently measured media slope."""
        ui,frame=pair;identity=_movie(ui)[0]
        # A normal baseline is useful only when this native menu later
        # confirms the original 1x selection.
        pair,baseline=self._measure_playhead(pair,identity)
        menu=self._speed_menu(pair,identity)
        if menu is None:
            latest=self._read()
            if not _movie(latest[0]) or _movie(latest[0])[0]!=identity:raise StudyUnavailable('Original video changed during speed inspection')
            return latest,1
        ui,_=menu
        two=self._menu_action(menu,self._speed_labels(2))
        one=self._menu_action(menu,self._speed_labels(1))
        selected_two=self._speed_selected_in_pair(menu,2)
        selected_one=self._speed_selected_in_pair(menu,1)
        if not two or not one or not (selected_two or selected_one):
            return self._restore_movie(menu,identity),1
        qualified=getattr(self.service,'tiktok_study_speed_qualification',None)==(self.bridge,self.session,ui['package'])
        if selected_two:
            self._study_pending_speed=True
            baseline=None
            restored=self._restore_movie(menu,identity)
        else:
            self._study_pending_speed=True
            chosen=self._tap_menu_action(menu,two,self._speed_labels(2))
            confirm=self._confirmed_speed_menu(chosen,identity)
            if confirm is None:
                # This does not establish Normal, and the requested 2x
                # action may have already executed. Do not reset based on
                # a stale player; recover actual native selected state.
                raise NavigationReobserve('Native playback speed selection needs current menu readback')
            if self._speed_selected_in_pair(confirm,2):
                restored=self._restore_movie(confirm,identity)
            elif self._speed_selected_in_pair(confirm,1):
                self._study_pending_speed=False
                return self._restore_movie(confirm,identity),1
            else:
                raise NavigationReobserve('Native playback speed selected state needs reobservation')
        restored,measured=self._measure_playhead(restored,identity)
        if self._double_slope_verified(measured,baseline):
            self.service.tiktok_study_speed_qualification=(self.bridge,self.session,restored[0]['package'])
            print('Room study verified playback slope: normal=%s accelerated=%s'%(baseline,measured),flush=True)
            return restored,2
        # A genuinely selected native 2x is sufficient for the requested
        # accelerated playback even if this particular video has no clock.
        # A measured contradiction is different: return to actual Normal.
        contradictory=False
        if measured:
            lo,hi,kind,total=measured
            if kind=='seconds':contradictory=not (lo<=2<=hi)
            elif baseline and baseline[2:]==(kind,total) and baseline[0]>0:
                contradictory=not (lo/baseline[1]<=2<=hi/baseline[0])
        if contradictory:
            print('Room study native speed contradicted by measured clock; restoring Normal',flush=True)
            return self._restore_normal_speed(restored,identity),1
        print('Room study actual native 2x selected; independent slope unavailable or inconclusive',flush=True)
        return restored,2


    def _watch(self, pair, key):
        self._study_pending_speed=False
        self._study_native_saved_receipt=None
        import tiktok_study_audio as audio
        ui, frame = self._wait(pair, _movie)
        self._study_operation('observing authored post')
        # A photo is explicitly a different real post format, not a
        # stalled/shortened video. No arbitrary playback deadline.
        if _clock(ui) is None and _visual_seek_clock(ui,frame) is None:
            photo=self._photo_post((ui,frame),key)
            if photo:return photo
        # Speed inspection is a native read-only navigation operation. Keep
        # the full clip audio/visual observations after the chosen speed.
        (ui,frame),saved=self._try_native_saved_video((ui,frame),key)
        if saved is not None:return ui,saved
        try:(ui,frame),speed=self._observed_playback_speed((ui,frame))
        except NavigationReobserve:
            original=_movie(ui)[0]
            latest=self._read()
            if getattr(self,'_study_pending_speed',False):
                confirm=self._confirmed_speed_menu(latest,original)
                if confirm is None:raise
                if self._speed_selected_in_pair(confirm,2):speed=2
                elif self._speed_selected_in_pair(confirm,1):speed=1
                else:raise
                ui,frame=self._restore_movie(confirm,original)
                if speed==2:
                    (ui,frame),measured=self._measure_playhead((ui,frame),original)
                    if measured and measured[2]=='seconds' and not measured[0]<=2<=measured[1]:
                        (ui,frame),speed=self._restore_normal_speed((ui,frame),original),1
                self._study_pending_speed=False
                print('Room study reobserved selected native playback rate: %d'%speed,flush=True)
            else:
                # No pending speed selection; observe original actual player.
                ui,frame=self._restore_movie(latest,original)
                speed=1
        identity, text = _movie(ui)
        print('Room study observed playback mode: speed=%d'%speed,flush=True)
        media_duration=None
        playback = _Playback(ui['capturedAt']); visible={};media={};controls={}
        audio_id=hashlib.sha256(repr((key,identity,self.bridge,self.session)).encode()).hexdigest()
        capture=audio.start_for_study(self.service,ui,audio_id)
        ocr=None
        try:
            ocr=_PlaybackOCR()
            while True:
                self.check()
                _guard(ui)
                movie = _movie(ui)
                if ui['package'] not in PACKAGES or not movie or movie[0] != identity:
                    raise StudyUnavailable('Player identity changed')
                stamp=ui['capturedAt']
                for n in ui['nodes']:
                    clock_match=re.fullmatch(r'(?:playback |video )?(?:progress[,:]? )?(\d+):([0-5]\d)\s*(?:/|of)\s*(\d+):([0-5]\d)',_label(n))
                    if clock_match:
                        media_duration=int(clock_match[3])*60+int(clock_match[4]);break
                visual_clock=_visual_seek_clock(ui,frame)
                if visual_clock is not None:playback.using_visual_clock=True
                # Retain the same clock scale across momentary endpoint
                # occlusion; never mix visual fractions with native seconds.
                clock=visual_clock if playback.using_visual_clock else _clock(ui)
                evidence = playback.feed(stamp, frame, clock)
                ocr.submit(frame)
                # Retain visible text only at actually retained frames, including
                # changing captions. They are screen labels, never a transcript.
                visible[stamp]=movie[1];media[stamp]=_player_media_labels(ui)
                controls[stamp]=[dict(label=n.get('label',''),bounds=n.get('bounds')) for n in ui['nodes'] if n.get('clickable') or n.get('editable')]
                if evidence:
                    received=capture.stop(valid=True,clip_start=playback.start,clip_end=playback.last,wrap_at=getattr(playback,'wrap_at',None)) if capture else None
                    if media_duration and playback.last>playback.start:
                        elapsed=playback.last-playback.start
                        ratio=media_duration/elapsed
                        print('Room study observed playback slope: selected=%d secondsMedia=%.3f secondsWall=%.3f ratio=%.3f'%(speed,media_duration,elapsed,ratio),flush=True)
                        # Native whole-second labels have one second of
                        # endpoint uncertainty; normal rate must fit while
                        # 2x does not, before overriding the selected rate.
                        if speed==2 and abs(media_duration-elapsed)<=2 and abs(media_duration-2*elapsed)>2:
                            speed=1
                            print('Room study actual complete media cycle verified normal tempo; no correction',flush=True)
                    if received is not None:received["playbackSpeed"]=speed
                    capture=None
                    raw_count=len(playback.frames);selection_started=time.monotonic()
                    if playback.last>playback.start:self._study_capture_rate=raw_count/(playback.last-playback.start)
                    retained_media=list(dict.fromkeys(label for t,_ in playback.frames for label in media.get(t,())))
                    selection_check=getattr(self,"capture_check",None) or self.check
                    self._study_operation('processing captured playback text')
                    prepared=ocr.finish(playback.frames,selection_check)
                    print("Room study playback OCR: captured=%d reused=%d"%(len(playback.frames),sum(frame in prepared for _,frame in playback.frames)),flush=True)
                    playback.frames=playback.midpoint(visible,media,controls,selection_check,prepared)
                    print("Room study midpoint: raw=%d selected=%d wholeText=%d selectionSeconds=%.3f"%(raw_count,len(playback.frames),len(playback.whole_clip_text),time.monotonic()-selection_started),flush=True)
                    captions=[dict(frame=i,text=visible[t]) for i,(t,_) in enumerate(playback.frames) if t in visible]
                    return ui, dict(key=key, text=text, frames=[_url(jpeg) for _,jpeg in playback.frames],
                                    visibleTextSamples=captions,
                                    ocrSamples=[dict(frame=i,text=getattr(playback,"selected_ocr",{}).get(t,[])) for i,(t,_) in enumerate(playback.frames)],
                                    wholeClipText=playback.whole_clip_text,
                                    mediaLabels=retained_media,
                                    audio=dict(status='unavailable',reason='no paired digital speech source'),
                                    _audioCapture=received,audioIdentity=audio_id,audioClipEnd=playback.last,
                                    playback=evidence, playbackSpeed=speed, watchedSeconds=round(playback.last-playback.start,3),
                                    capturedAt=playback.start,_nativeSavedReceipt=self._study_native_saved_receipt)
                ui, frame = self._read(newer=True)
        finally:
            if ocr:ocr.close()
            if capture: capture.stop(valid=False)

    @staticmethod
    def _comments_panel(ui):
        labels={_label(n) for n in ui['nodes']}
        composer=any(n.get('editable') and re.search(r'\bcomment\b',n.get('hint','') or n.get('label',''),re.I) for n in ui['nodes'])
        heading=any(re.fullmatch(r'(?:[\d,.]+[km]? )?comments?(?:[., ]+[\d,.]+[km]?)?',x) for x in labels)
        close=bool(labels&{'close comments','close comments panel','dismiss','close'})
        return (heading and (composer or close or 'reply' in labels)) or (composer and close)

    @staticmethod
    def _comment_drawer_bounds(ui):
        # A public drawer is a child of the video player. Scroll only a
        # native region actually inside its measured heading/composer
        # extent, not the full-screen player/pager behind the sheet.
        headings=[n for n in ui['nodes'] if re.fullmatch(r'(?:[\d,.]+[km]? )?comments?(?:[., ]+[\d,.]+[km]?)?',_label(n))]
        close=[n for n in ui['nodes'] if _label(n) in ('close comments','close comments panel','dismiss','close')]
        editors=[n for n in ui['nodes'] if n.get('editable') and re.search(r'\bcomment\b',n.get('hint','') or n.get('label',''),re.I)]
        top_nodes=[n for n in headings+close if n.get('bounds')]
        bottom_nodes=[n for n in editors if n.get('bounds')]
        if not top_nodes:return {}
        # An actual heading/close control identifies the sheet's upper
        # edge; the actual composer identifies its lower edge if exposed.
        top=min(n['bounds'][1] for n in top_nodes)
        bottom=max((n['bounds'][3] for n in bottom_nodes),default=1000)
        return [0,top,1000,bottom]

    @staticmethod
    def _comment_list_region(ui):
        bounds=Browser._comment_drawer_bounds(ui)
        if not bounds:return {}
        _,top,_,bottom=bounds
        regions=[r for r in ui.get('scrollRegions',()) if r.get('bounds')
                 and top<=r['bounds'][1]<r['bounds'][3]<=bottom]
        return _study_list_region(dict(scrollRegions=regions))

    def _comments_unavailable(self,ui):
        if any(re.fullmatch(r'(?:comments (?:are |have been )?(?:turned off|disabled|unavailable)|no comments(?: yet)?|0 comments|comments are limited|add 1st|add first comment)',_label(n)) for n in ui['nodes']):return True
        # A native empty discussion sheet can show a generic "Comments"
        # heading and a stale forward action. Its actual explicit empty
        # message, not a blank viewport or a disabled swipe, establishes
        # that no messages exist. Bind the wording to the measured drawer
        # so unrelated authored video text cannot qualify it.
        if self._comments_panel(ui):
            region=self._comment_list_region(ui)
            if region and _comment_advertised_count(ui) in (None,0):
                rows=_comment_region_nodes(ui,region)
                if not _comment_message_actions([(_label(n),n["bounds"]) for n in rows]):
                    empty=r"(?:enjoy this post\?\s*)?be the first to comment[.!]?"
                    if any(re.fullmatch(empty,_label(n)) for n in rows):return True
                    labels=("enjoy this post? be the first to comment.",
                            "enjoy this post? be the first to comment",
                            "be the first to comment.","be the first to comment")
                    if self._visible_navigation(ui,labels,region["bounds"],return_box=True):return True
        # TikTok's actual empty discussion button reads 'Add 1st' on
        # the player. Accessibility may omit this visible label. Read
        # the unchanged full paired screen using the existing local OCR.
        if _movie(ui) and self._visible_navigation(ui,('add 1st','add first comment'),(0,0,1000,1000),return_box=True):return True
        return False

    @staticmethod
    def _reply_expander(node):
        return (not node.get('editable') and re.fullmatch(
            r'(?:(?:view|show|see|load)(?:\s+\d+)?(?:\s+more)?\s+repl(?:y|ies)(?:\s*\([\d,.]+\))?|(?:view|show|see|load)\s+[\d,.]+\s+more)',_label(node)))

    def _study_operation(self,operation):
        with self.service.world.lock:
            status=getattr(self.service,'tiktok_study_status',None)
            if isinstance(status,dict):status["operation"]=operation
        report=getattr(self,"pipeline_operation",None)
        if report:report(operation)

    @staticmethod
    def _comment_button_label(node):
        return not node.get('editable') and re.fullmatch(
            r'(?:read or add )?comments?(?:[., ]+[\d,.]+[km]?(?: comments?)?)?',_label(node))

    def _tap_public_readonly(self,ui,node,predicate):
        """Use the actual native target, preserving its measured visible label."""
        import phone_control as android
        semantic=node
        canonical=ui['nodes'][android.canonical_control_index(ui,ui['nodes'].index(node))]
        # For a passive native label the existing canonical resolver proves
        # the unique measured clickable parent, including a generic wrapper.
        # The child's exact semantics are verified again at dispatch.
        if canonical.get('clickable') and (canonical is not node or predicate(canonical)):
            point=dict(x=canonical['x'],y=canonical['y'])
            hit=android.control(ui,'tap',point)
            if hit==canonical:
                return self._send(ui,'tap',visual_navigation=True,semantic_navigation=semantic,**point)
        point=dict(x=node['x'],y=node['y'])
        hit=android.control(ui,'tap',point)
        if hit is not None and not predicate(hit):
            raise StudyUnavailable('Observed native hit is not the requested public comments control')
        return self._send(ui,'tap',visual_navigation=True,semantic_navigation=semantic,**point)

    def _public_creator_comments(self,ui,handle):
        """Read the existing authored video's public drawer; never compose/send."""
        self._study_operation('opening public comments')
        movie=_movie(ui)
        if not movie:raise StudyUnavailable('The authored video is not currently observed')
        tried=set()
        pair=self._read()
        while True:
            v,frame=pair
            # Native Save can finish its local processing long before a
            # delayed Android share drawer appears or closes. The retained
            # item belongs to the observed original player; dismiss an actual
            # media overlay from the newly paired frame, not the stale player
            # passed in before offline preparation. No replay of its video.
            share,speed,_,_=self._media_sheet(pair)
            if share or speed:
                pair=self._restore_movie(pair,movie[0]);v,frame=pair
            actual=_movie(v)
            if not actual or actual[0]!=movie[0]:
                if v.get('package') in PACKAGES:
                    raise NavigationReobserve('Original authored player needs reobservation before public comments')
                raise StudyUnavailable('Original authored player is not observed')
            if self._comments_unavailable(v):return v,[]
            candidates=[n for n in v['nodes'] if self._comment_button_label(n)]
            # Actual accessible read-or-add semantics are more specific
            # than a bare count/title but no fixed screen coordinate.
            candidates.sort(key=lambda n:(_label(n).startswith('read or add'),bool(n.get('clickable'))),reverse=True)
            pending=[n for n in candidates if (_label(n),n['x'],n['y']) not in tried]
            if not pending:raise StudyUnavailable('No remaining observed public comments navigation control')
            node=pending[0];tried.add((_label(node),node['x'],node['y']))
            try:pair=self._tap_public_readonly(v,node,self._comment_button_label)
            except StudyUnavailable as exc:
                # A changed paired target did not dispatch. Re-observe the
                # same authored player rather than repeatedly returning to
                # the profile and reopening the already captured clip.
                if 'navigation target changed; reobserve' not in str(exc):raise
                pair=self._read(newer=True)
                actual=_movie(pair[0])
                if not actual or actual[0]!=movie[0]:raise
                tried.discard((_label(node),node['x'],node['y']))
                continue
            # A real drawer can load across observations. Return through
            # the actual OS if a different screen opened, rather than
            # waiting forever for an unrelated Search result.
            while not self._comments_panel(pair[0]) and not self._comments_unavailable(pair[0]):
                current=pair[0]
                if _header(current)==handle:raise StudyUnavailable('Public comments navigation returned to the profile')
                if current['package'] not in PACKAGES:raise StudyUnavailable('Android left TikTok while opening public comments')
                if any(_label(n) in LOADING for n in current['nodes']):
                    pair=self._read(newer=True);continue
                visible=_movie(current)
                if visible and visible[0]==movie[0]:break
                pair=self._send(current,'back')
            if self._comments_unavailable(pair[0]):return pair[0],[]
            if self._comments_panel(pair[0]):break
        self._study_operation('reading public comment threads')
        frames=[];seen_views=set();expanded=set();ocr_cache={};captured_pages={}
        import tiktok_study_notes as notes
        def region(v):return self._comment_list_region(v)
        def capture_bounds(v):return (region(v) or {}).get('bounds') or self._comment_drawer_bounds(v)
        def bounded(nodes,bounds):
            if not bounds:return []
            return [n for n in nodes if isinstance(n.get("bounds"),(list,tuple)) and len(n["bounds"])==4
                    and bounds[0]<=(n["bounds"][0]+n["bounds"][2])/2<=bounds[2]
                    and bounds[1]<=(n["bounds"][1]+n["bounds"][3])/2<=bounds[3]]
        def ocr_for(pair):
            v,frame=pair;key=hashlib.sha256(frame).hexdigest()
            if key not in ocr_cache:
                self.check()
                ocr_cache[key]=notes._comment_ocr({"frame":_url(frame)})
            if key in captured_pages:captured_pages[key]["ocrNodes"]=ocr_cache[key]
            return ocr_cache[key]
        def layouts_for(pair):
            v,frame=pair;bounds=capture_bounds(v)
            native=_comment_region_nodes(v,dict(bounds=bounds))
            visible=bounded(ocr_for(pair),bounds)
            return notes._comment_layout(visible),notes._comment_layout([*native,*visible])
        def coherent(before,after):
            # Real comment text and measured geometry, not a single shared
            # resource-ID label or independent background video pixels.
            a,b=layouts_for(before);c,d=layouts_for(after)
            return bool(a and c and notes._comment_stitch([a,c])
                        or b and d and notes._comment_stitch([b,d]))
        def collect(pair):
            v,frame=pair
            # Only public drawer content enters this analysis, not unrelated
            # typed drafts. Back leaves the editor without sending or erasing.
            if any(n.get('editable') and n.get('focused') and n.get('textUnits',0) for n in v['nodes']):return False
            public=[n['label'] for n in v['nodes'] if not n.get('editable') and n.get('label')]
            nodes=[dict(label=n['label'],x=n['x'],y=n['y'],bounds=n.get('bounds')) for n in v['nodes'] if not n.get('editable') and n.get('label')]
            identity=(v['view'],tuple(public))
            if identity not in seen_views:
                seen_views.add(identity)
                key=hashlib.sha256(frame).hexdigest()
                page=dict(frame=_url(frame),text=public,nodes=nodes,commentBounds=capture_bounds(v))
                if key in ocr_cache:page["ocrNodes"]=ocr_cache[key]
                frames.append(page);captured_pages[key]=page
            return True
        attempted=set()
        def advance(pair,*,reverse=False,limit=None):
            v,frame=pair;sr=region(v)
            if not sr:return pair,False
            before=_comment_viewport(v,sr)
            for point in _comment_scroll_points(v,sr,reverse=reverse,limit=limit):
                signature=(before,reverse,tuple(point.values()))
                if signature in attempted:continue
                attempted.add(signature)
                measured=_measured_study_scroll(v,sr,point)
                if not measured:continue
                moved=self._wait(self._send(v,'swipe',measured_scroll=measured,**point),
                                 lambda x:self._comments_panel(x) or self._comments_unavailable(x))
                fresh=region(moved[0])
                if not fresh or _comment_viewport(moved[0],fresh)!=before:return moved,True
                # An accepted input can precede the next rendered list
                # frame. Reobserve one actual newer paired frame before
                # concluding that this measured route did not move.
                later=self._read(newer=True)
                if self._comments_panel(later[0]):
                    moved=later;fresh=region(moved[0])
                    if not fresh or _comment_viewport(moved[0],fresh)!=before:return moved,True
                # A native receipt can be accepted while the divider, an
                # empty edge or stale scroll action leaves the list unmoved.
                # Re-observe this actual list and try another measured route.
                pair=moved;v,frame=pair;sr=fresh
            return pair,False
        # A reopened drawer can retain its old offset. Measure the real
        # start before collecting; never assume its previously held offset.
        while True:
            self.check();v,frame=pair;sr=region(v)
            if not sr or not set(sr.get('nativeActions',())).intersection(('backward','up')):break
            pair,moved=advance(pair,reverse=True)
            if not moved:
                if _comment_first_observed(pair[0],region(pair[0])):break
                raise StudyUnavailable('Public comment beginning did not move from measured reverse control')
        scroll_limit=None
        while True:
            self.check();v,frame=pair
            if self._comments_unavailable(v):break
            if not self._comments_panel(v):raise StudyUnavailable('Public comments drawer is no longer open')
            if not collect(pair):
                pair=self._send(v,'back');continue
            # Expansion is read-only; never press an actual reply composer.
            bounds=capture_bounds(v)
            choices=[n for n in bounded(v['nodes'],bounds) if self._reply_expander(n)]
            pending=[n for n in choices if (v['view'],n['label'],n['x'],n['y']) not in expanded]
            if pending:
                node=pending[0];expanded.add((v['view'],node['label'],node['x'],node['y']))
                pair=self._wait(self._tap_public_readonly(v,node,self._reply_expander),lambda x:self._comments_panel(x) or self._comments_unavailable(x))
                continue
            # A collapsed nested thread can expose “View N more” in
            # the rendered drawer but omit its label from accessibility.
            # Use the exact current text rectangle of that read-only
            # expander inside the measured comment list, never the player.
            # If the native label already exists, its canonical route wins.
            visual=[n for n in bounded(ocr_for(pair),bounds) if self._reply_expander(n)
                    and not any(_label(n)==_label(other) and
                        max(n['bounds'][0],other['bounds'][0])<min(n['bounds'][2],other['bounds'][2]) and
                        max(n['bounds'][1],other['bounds'][1])<min(n['bounds'][3],other['bounds'][3]) for other in choices)]
            pending=[n for n in visual if (v['view'],n['label'],n['x'],n['y']) not in expanded]
            if pending:
                node=pending[0];expanded.add((v['view'],node['label'],node['x'],node['y']))
                l,t,r,b=node['bounds'];box=dict(x1=l/1000,y1=t/1000,x2=r/1000,y2=b/1000)
                pair=self._wait(self._send(v,'tap',visual_navigation=True,visual_boxes=[box],x=node['x'],y=node['y']),lambda x:self._comments_panel(x) or self._comments_unavailable(x))
                continue
            sr=region(v);bounds=sr.get('bounds') if sr else None
            actions=set(sr.get('nativeActions',())) if sr else set()
            labels={_label(n) for n in v['nodes']}
            if any(END.fullmatch(x) or re.fullmatch(r'no more (?:comments|replies)|end of comments',x) for x in labels) or sr and not actions.intersection(('forward','down')):
                break
            if not bounds:
                # A collapsed or short drawer can have no native scrollbar.
                # Its visible heading/composer still define a real comment
                # area, and visible expanders above have to be exhausted.
                # If a displayed total exists, count actual message rows
                # instead of treating a complete accessibility tree as a
                # completed comment thread.
                count=_comment_advertised_count(v)
                if count is not None and _comment_exact_coverage(v,dict(bounds=capture_bounds(v)),frames):break
                if count is not None:
                    a,b=layouts_for(pair)
                    if _comment_message_actions(a)==count or _comment_message_actions(b)==count:break
                    raise StudyUnavailable('Public comment population incomplete in measured non-scrollable drawer')
                if v.get('hierarchyComplete') and capture_bounds(v):break
                pair=self._read(newer=True);continue
            # A real exact displayed count and all of its actual Reply
            # rows can establish coverage even when Android leaves
            # the forward accessibility action enabled at the bottom.
            if _comment_exact_coverage(v,sr,frames):break
            before_pair=pair
            pair,moved=advance(pair,limit=scroll_limit)
            if not moved:
                collect(pair)
                if _comment_exact_coverage(pair[0],region(pair[0]),frames):break
                # Accessibility may omit the Reply action on a visible
                # comment, while OCR observes the actual date/Reply line.
                # Reuse the original captured views, merge measured text
                # rectangles, and require the exact displayed native total.
                # No additional swipe, guessed end, or raw memory metadata.
                layout_sets=[[],[]]
                for page in frames:
                    self.check()
                    if "ocrNodes" not in page:page["ocrNodes"]=notes._comment_ocr(page)
                    bounds=page.get("commentBounds")
                    visible=bounded(page.get("ocrNodes") or [],bounds)
                    native=bounded(page.get("nodes") or [],bounds)
                    layout_sets[0].append(notes._comment_layout(visible))
                    layout_sets[1].append(notes._comment_layout([*native,*visible]))
                count=_comment_advertised_count(pair[0])
                results=[]
                for layouts in layout_sets:
                    stitched=notes._comment_stitch(layouts) if layouts and all(layouts) else None
                    counts=[_comment_message_actions(x) for x in layouts]
                    joined=_comment_message_actions(stitched[0]) if stitched else None
                    anchored=_comment_anchored_total(layouts)
                    results.append((counts,joined,anchored))
                if count is not None and any(_comment_exact_layout_total(layouts,count) for layouts in layout_sets):break
                sr=region(pair[0]) or {}
                print("Room study comment endpoint unresolved: advertised=%s measuredText/nativeRows=%s nativeActions=%s region=%s"%(count,results,sr.get("nativeActions"),sr.get("bounds")),flush=True)
                raise StudyUnavailable('Public comment viewport unchanged after measured interior scroll; endpoint unverified')
            if not coherent(before_pair,pair):
                # Recover proven contiguous message geometry, not a single
                # coincidental label. Smaller actual reverse motion is
                # derived from the measured list extent. The next forward
                # move reuses the successful measured extent.
                current=region(pair[0])
                back=(current['bounds'][3]-current['bounds'][1])//2 if current else 0
                recovered_overlap=False
                while back>0:
                    pair,recovered=advance(pair,reverse=True,limit=back)
                    if coherent(before_pair,pair):
                        recovered_overlap=True;scroll_limit=back;break
                    if not recovered:break
                    back//=2
                if not recovered_overlap:
                    raise StudyUnavailable('Public comment adjacent viewport has no shared measured message geometry')
        collect(pair)
        # Return the actual same video through normal Back. The supplied
        # player identity is independent of the contents of its drawer.
        pair=self._send(pair[0],'back')
        while self._comments_panel(pair[0]):
            pair=self._send(pair[0],'back')
        pair=self._wait(pair,lambda x:_movie(x) and _movie(x)[0]==movie[0])
        self._study_operation('returning from public comments')
        return pair[0],frames

    def _tap_readonly_profile(self,pair,handle,section,node,*,key=None):
        ui,frame=pair
        if node.get('_visualGridRow'):
            box=node['bounds'];l,t,r,b=box
            binding=dict(kind='visual-grid-tile',handle=handle,section=section,row=node['_visualGridRow'],column=node['_visualColumn'],visualReposts=self.visual_reposts)
            data=_readonly_profile_point(ui,frame,binding)
            if not data:raise NavigationReobserve('Measured visual grid row changed; reobserve')
            return self._send(ui,'tap',readonly_navigation=binding,visual_boxes=[dict(x1=l/1000,y1=t/1000,x2=r/1000,y2=b/1000)],**data)
        # Prefer the existing named-control route. A proven tab or keyed
        # visible tile may have no unambiguous native clickable center.
        # The visually verified default Posts tab has no native selected-tab
        # binding. Use the existing raw paired local proof directly, rather
        # than a named native control that can change when remeasured.
        if not (key is not None and (section=='posts' and self.visual_posts or section=='reposts' and self.visual_reposts)):
            try:return self._tap(ui,node)
            except StudyUnavailable as exc:
                if not str(exc).startswith('Ambiguous measured navigation target'):raise
        binding=dict(kind='tab' if key is None else 'tile',handle=handle,section=section)
        if key is not None:
            # Canonical durable identities and current measured tile keys
            # are separate. The latter alone identifies this native point.
            covers={}
            raw=_tiles(ui,frame,section,verified_top=self._section_top(ui,section,handle),covers=covers)
            current=_one((k,n) for k,n,_ in raw if n is node or n==node)
            if not current:raise StudyUnavailable('Measured current tile unavailable')
            binding['key']=current[0]
            if id(current[1]) in covers:
                resolver=getattr(self,'cover_identities',None)
                binding.update(cover=covers[id(current[1])].hex(),variation=resolver.variation if resolver else 0.,bounds=node.get('bounds'),point={'x':node['x'],'y':node['y']})
            if section=='posts' and self.visual_posts:binding['visualPosts']=self.visual_posts
            if section=='reposts' and self.visual_reposts:binding['visualReposts']=self.visual_reposts
        data=_readonly_profile_point(ui,frame,binding)
        if not data:raise StudyUnavailable('Measured '+binding['kind']+' target unavailable')
        return self._send(ui,'tap',readonly_navigation=binding,**data)

    def _return_from_item(self,profile,section,handle,expected_followed=None):
        def returned(v):
            return self._section_top(v,section,handle) is not None if section in TABS else (bool(self._following_tab_for(v,handle)) if section=='following' else _active(v,section))

        def back(current):
            # Preserve the live Following iterator when an actual Back
            # validation proves no native input started. A fresh paired
            # observation must be the returned list, its subject header,
            # or the same opened account in the same focused window.
            expected=expected_followed or _header(current)
            original_window=current.get('focusWindow') or {}
            unavailable=any(_label(n)=='account not found' for n in current['nodes'])
            movie=_movie(current)
            attempted={current.get('view')}
            while True:
                try:return self._send(current,'back')
                except NavigationReobserve:
                    fresh=self._read(newer=True)
                    ui,frame=fresh
                    if returned(ui) or _header(ui)==handle:
                        return fresh
                    window=ui.get('focusWindow') or {}
                    if ui['package'] not in PACKAGES or window!=original_window:
                        raise
                    if section!='following':
                        # A rejected Back never started. Rebind only a
                        # genuinely new measured view of the same actual
                        # opened player; do not discard the live grid
                        # iterator or repeatedly submit identical proof.
                        now_movie=_movie(ui)
                        if not (movie and now_movie and now_movie[0]==movie[0]) or ui.get('view') in attempted:raise
                        attempted.add(ui.get('view'));current=ui;continue
                    actual=_header(ui)
                    if not actual:actual,_=self._profile_header_measurement(ui['nodes'])
                    if not actual:actual,_=self._profile_header_measurement(self._menu_ocr_rows(fresh))
                    if not (expected and actual==expected or unavailable and
                            any(_label(n)=='account not found' for n in ui['nodes'])):
                        raise
                    # No previous gesture ran; use this new paired view.
                    current=ui

        if _header(profile)==handle:
            pair=self._read()
        else:
            pair=back(profile)
        while not returned(pair[0]):
            ui,frame=pair
            if ui['package'] not in PACKAGES:raise StudyUnavailable('Android left TikTok while returning from an item')
            _guard(ui)
            if _header(ui)==handle:
                if section=='posts':
                    selected=self._observe_default_posts(pair,handle)
                    if selected:return selected
                elif section=='following':
                    return self._list(ui,subject=handle)
                else:
                    tab=_tab(ui,section)
                    if tab:return self._wait(self._tap_readonly_profile(pair,handle,section,tab),returned)
                    if section=='reposts':
                        selected=self._observe_reposts(pair,handle)
                        if selected:return selected
                # Same profile but the requested tab still needs actual
                # observation; do not press Back out of the profile.
                pair=self._read(newer=True)
                continue
            # A player, empty/retained editor or profile detail may require
            # an ordinary Back before the same actual list becomes visible.
            # No typing/submission/draft deletion occurs.
            if _movie(ui) or any(n.get('editable') and n.get('focused') for n in ui['nodes']) or _header(ui):
                pair=back(ui)
            else:
                pair=self._read(newer=True)
        return pair

    @staticmethod
    def _thumbnail(page,node):
        # Actual measured grid cell; never use a later player frame
        # or reconstruct a thumbnail from unseen media.
        ui,frame=page
        bounds=node.get('bounds')
        if not bounds:raise NavigationReobserve('Measured post thumbnail unavailable')
        with Image.open(io.BytesIO(frame)) as image:
            x1,y1,x2,y2=[round(v*d/1000) for v,d in zip(bounds,image.size*2)]
            x1,y1=max(0,x1),max(0,y1);x2,y2=min(image.width,x2),min(image.height,y2)
            if x2<=x1 or y2<=y1:raise NavigationReobserve('Measured post thumbnail unavailable')
            out=io.BytesIO();image.crop((x1,y1,x2,y2)).convert('RGB').save(out,format='JPEG')
        return out.getvalue()

    def _thumbnail_item(self,page,node,opened,key,handle,section):
        # One immediate native player observation supplies title/caption,
        # hashtags and displayed credit. No playback loop, download, audio
        # capture, comment traversal, or video-content reconstruction.
        self._study_operation('reading post thumbnail and caption')
        attempted=set()
        while True:
            self.check();profile,frame=opened;_guard(profile)
            # A measured tile may open the Reposts information drawer over
            # its player. It is not the actual media observation, and no
            # Repost or text-submission control belongs to this study.
            if not _movie(profile) and _header(profile)!=handle:
                labels={_label(n) for n in profile['nodes']}
                visible={_label(n) for n in self._menu_ocr_rows(opened)}
                all_labels=labels|visible
                if ('reposts' in all_labels and 'repost' in all_labels
                        and any(x.startswith('add to your repost') for x in all_labels)):
                    try:
                        opened=self._send(profile,'back')
                    except NavigationReobserve:
                        opened=self._read(newer=True)
                    continue
            if _movie(profile):break
            if _header(profile)==handle:
                # A delivered tap may leave the same profile surface.
                # Observe a genuinely newer frame before any new read-only
                # navigation. Never assert the prior tap did not start.
                fresh=self._read(newer=True);ui,image=fresh
                if _movie(ui):opened=fresh;continue
                if _header(ui)==handle:
                    top=self._section_top(ui,section,handle)
                    if top is not None:
                        covers={};rows=_tiles(ui,image,section,verified_top=top,covers=covers)
                        slots=getattr(self,'thumbnail_slots',None)
                        resolver=getattr(self,'cover_identities',None)
                        if slots:
                            region=_study_list_region(ui)
                            for ident in _clipped_tiles(rows,region):covers.pop(ident,None)
                            rows=slots.visual_rows(ui,image,rows,covers,slots.keys()-{key})
                            rows=slots.resolve(ui,rows,covers,extend=False,receipt=getattr(self,'last_navigation_receipt',None),frame=image,terminal=True)
                        elif resolver:rows=resolver.resolve(ui,rows,covers)
                        measured=_one(n for k,n,_ in rows if k==key)
                        if measured:
                            signature=(ui.get('view'),ui.get('surface'),key,tuple(measured.get('bounds') or ()))
                            if signature not in attempted:
                                attempted.add(signature);page,node=fresh,measured
                                opened=self._tap_readonly_profile(fresh,handle,section,measured,key=key)
                                continue
                    # The profile is actual, but the native grid/target is
                    # no longer measured or the same delivered tap yielded
                    # no new destination. Reopen its exact app link, not
                    # the stale coordinates or an unrelated video.
                    self.thumbnail_reopen=handle
                    raise ThumbnailRouteReobserve('Delivered thumbnail tap remained on the profile; reobserve exact grid')
                opened=fresh;continue
            opened=self._read(newer=True)
        identity,text=_movie(profile)
        thumbnail=self._thumbnail(page,node)
        observed=_keyframe_text_observations([(0,frame)],{},self.check,preserve_spelling=True)
        slots=getattr(self,'thumbnail_slots',None)
        if slots:slots.source(key,profile,identity,text,list(observed[0]) if observed else [],_player_media_labels(profile))
        return profile,dict(key=key,text=text,frames=[_url(thumbnail)],
                            metadataOCR=list(observed[0]) if observed else [],
                            mediaLabels=_player_media_labels(profile),
                            capturedAt=profile['capturedAt'],studyScope='thumbnail')

    @staticmethod
    def _profile_header_measurement(rows):
        """Actual profile statistic row and the visible account handle above it."""
        from itertools import product
        groups=[[n for n in rows if n.get('bounds') and _stat(n)==label]
                for label in ('following','followers','likes')]
        matches=[]
        for triple in product(*groups):
            boxes=[n['bounds'] for n in triple]
            if max(b[1] for b in boxes)<min(b[3] for b in boxes):
                matches.append(min(b[1] for b in boxes))
        if not matches:return None,None
        top=min(matches)
        handles=set()
        for n in rows:
            b=n.get('bounds')
            if not b or (b[1]+b[3])/2>=top:continue
            # Native verification/status suffixes and OCR's separate badge
            # glyph aren't part of the actual visible @username.
            m=re.match(r'^('+HANDLE+r')(?=$|[^\w.])',_label(n))
            if m:handles.add(m[1])
        return _one(handles),top

    def _opened_followed_profile(self,pair):
        # The actual measured row tap already produced this fresh paired
        # observation. The list's label is not authoritative over the
        # opened profile, especially public verified-name variants.
        while True:
            self.check()
            ui,frame=pair
            if ui['package'] not in PACKAGES:
                raise StudyUnavailable('Android left TikTok while opening followed profile')
            actual=_header(ui)
            if actual:return pair,actual
            native,top=self._profile_header_measurement(ui['nodes'])
            if native:return pair,native
            visual,visual_top=self._profile_header_measurement(self._menu_ocr_rows(pair))
            if visual:return pair,visual
            if top is not None or visual_top is not None:
                raise StudyUnavailable('Opened profile has no unambiguous visible account identity')
            if not _active(ui,'following') and any(_label(n)=='account not found' for n in ui['nodes']):
                return pair,None
            _guard(ui)
            pair=self._read(newer=True)

    def _followed_profile_item(self,profile,frame,key,followed):
        # The account's own profile header/metadata only. Never enter its
        # authored grid or interpret any of its visible post thumbnails.
        tabs=[_tab(profile,section) for section in TABS]
        tabs=[n for n in tabs if n and n.get('bounds')]
        edge=min((n['bounds'][1] for n in tabs),default=None)
        if edge is None:
            # Icon-only profile tabs may be absent from accessibility; the
            # measured native grid starts below the actual profile header.
            region=_study_list_region(profile)
            if region and 'grid' in str(region.get('label','')).casefold() and region.get('bounds'):
                candidate=region['bounds'][1]
                _,stat_top=self._profile_header_measurement(profile['nodes'])
                if stat_top is None:
                    _,stat_top=self._profile_header_measurement(self._menu_ocr_rows((profile,frame)))
                if stat_top is not None and candidate>stat_top:edge=candidate
        if edge is None:
            # Existing verified profile-header observation (no post image).
            labels=[n['label'] for n in profile['nodes'] if n.get('label') and n['y']<550]
            frames=[];ocr=[]
        else:
            labels=[n['label'] for n in profile['nodes'] if n.get('label') and n['y']<edge]
            with Image.open(io.BytesIO(frame)) as image:
                out=io.BytesIO()
                image.crop((0,0,image.width,round(edge*image.height/1000))).convert('RGB').save(out,format='JPEG')
            header=out.getvalue()
            frames=[_url(header)]
            observed=_keyframe_text_observations([(0,header)],{},self.check,preserve_spelling=True)
            ocr=list(observed[0]) if observed else []
        return dict(key=key,followed=followed,text=labels,frames=frames,
                    metadataOCR=ocr,capturedAt=profile['capturedAt'],studyScope='profile')

    def items(self, handle, section, known, *, requested=False):
        if not re.fullmatch(HANDLE, handle) or section not in (*TABS,'following'):
            raise ValueError('Invalid study subject or section')
        self.section_coverage_evidence=None
        pair=None
        if section=='following' and requested:
            candidate=self._read()
            if self._following_tab_for(candidate[0],handle):
                # The actual selected nominated list already supplies the
                # exact population; do not reopen a known complete list
                # merely to corroborate its physical motion.
                pair=candidate
        if pair is None:
            pair = self._requested_profile(handle) if requested else self._profile(handle)
        ui = pair[0]
        if section == 'following':
            if not self._following_tab_for(ui,handle):pair = self._list(ui,subject=handle)
        elif not _active(ui,section):
            visual=self._observe_default_posts(pair,handle) if section=='posts' else None
            if visual:pair=visual
            else:
                tab=_tab(ui,section)
                if not tab and section=='likes':
                    measured=_profile_two_tab_strip(ui,pair[1])
                    if measured and _header(ui)==handle:
                        # Real full tab strip exposes Posts and Reposts only.
                        # This is unavailable, not a private/empty assertion.
                        self.section_coverage_evidence=dict(kind='visible-tab-unavailable',subject=handle,
                            section='likes',visibleTabs=['posts','reposts'],frameSequence=ui['frameSequence'],
                            capturedAt=ui.get('capturedAt'),region=measured['region'],
                            window=(ui.get('focusWindow') or {}).get('windowId'))
                        raise Unavailable('Likes tab not exposed in the actual profile')
                if not tab and section=='reposts':
                    visual=self._observe_reposts(pair,handle)
                    if visual:pair=visual
                    else:raise StudyUnavailable('No measured reposts profile tab; visibility unverified')
                elif tab:
                    pair=self._wait(self._tap_readonly_profile(pair,handle,section,tab),lambda v:_active(v,section))
                else:raise StudyUnavailable('No measured '+section+' profile tab; visibility unverified')
        incomplete = False
        for page, (key,node,followed) in self._pages(pair, section, subject=handle, known=known):
            if section=='following' and followed and node.get('_unavailableContact'):
                yield dict(key=key,followed=followed,text=['account not found'],frames=[],
                           capturedAt=page[0]['capturedAt'],studyScope='profile-unavailable')
                continue
            opened = (self._tap_readonly_profile(page,handle,section,node,key=key)
                      if section in TABS else self._tap_following_profile(page,node,handle))
            try:
                if followed:
                    (profile,frame),actual=self._opened_followed_profile(opened)
                    if actual is None:
                        item=dict(key=key,followed=followed,text=['account not found'],frames=[],
                                  capturedAt=profile['capturedAt'],studyScope='profile-unavailable')
                    else:
                        if actual==handle or (_label(node).startswith('@') and actual!=followed):
                            raise StudyUnavailable('Opened profile differs from the measured following row')
                        # The opened measured profile supplies the canonical
                        # identity even when a list nickname/verified badge
                        # differs. Producer deduplicates exact known keys.
                        item=self._followed_profile_item(profile,frame,_hash(actual),actual)
                elif section in ('likes','reposts'):
                    profile,item=self._thumbnail_item(page,node,opened,key,handle,section)
                else:
                    pending=getattr(self.service,'tiktok_study_pending_capture',None)
                    if pending is None:
                        pending={};self.service.tiktok_study_pending_capture=pending
                    capture_key=(handle,section,key)
                    saved=pending.get(capture_key)
                    if saved is not None:
                        profile,_=self._wait(opened,_movie)
                        if _movie(profile)[0]!=saved[0]:
                            raise StudyUnavailable('Reopened item does not match retained playback')
                        item=saved[1]
                    else:
                        profile,item=self._watch(opened,key)
                        if section=='posts':pending[capture_key]=(_movie(profile)[0],item)
                    if section=='posts':
                        profile,item['commentFrames']=self._public_creator_comments(profile,handle)
                        pending.pop(capture_key,None)
            except ThumbnailRouteReobserve:
                raise
            except StudyUnavailable as exc:
                # A transient failure opening or observing an earlier
                # visible item is not permission to silently jump to a later
                # tile. Recover navigation and retry that unresolved item
                # from the measured section beginning. Only an actual
                # displayed inaccessible-content state can be recorded as a
                # genuine unavailable item, never a successful observation.
                profile=self._read()[0]
                if profile['package'] not in PACKAGES or not (
                        _movie(profile) or _header(profile) or
                        any(HIDDEN.fullmatch(_label(n)) for n in profile['nodes'])):
                    raise
                inaccessible=any(HIDDEN.fullmatch(_label(n)) for n in profile['nodes'])
                if getattr(self.service,'tiktok_study_pending_capture',{}).get((handle,section,key)):inaccessible=False
                if not inaccessible:
                    try:self._return_from_item(profile,section,handle)
                    except StudyUnavailable:pass
                    raise exc
                incomplete=True
                item=None
            # Normally return before Qwen starts. A navigation failure
            # after genuine complete playback must not discard that capture.
            return_error=None
            try:self._return_from_item(profile,section,handle,
                                       expected_followed=item.get('followed') if item and section=='following' else None)
            except StudyUnavailable as exc:
                if not item:raise
                return_error=exc
            except Exception as exc:
                from tiktok_study import Interrupted
                # A complete observation belongs to the pipeline even when
                # an owner handoff interrupts the return-to-grid gesture.
                if not item or not isinstance(exc,Interrupted):raise
                return_error=exc
            if item:
                from pathlib import Path
                import tiktok_study_audio as audio
                captured=None if getattr(self,"defer_audio",False) else item.pop('_audioCapture',None)
                if captured is not None:
                    # Do not keep looping the clip while local ASR or Qwen
                    # works. The transient returned speech is never a note.
                    self.check()
                    item['audio']=audio.transcribe(captured,Path.home()/'.local/share/biome-room/auxiliary-speech/v1.9.6',self.check)
                yield item
            if return_error:raise return_error
        if incomplete:
            raise StudyUnavailable('One or more items could not be fully observed')

