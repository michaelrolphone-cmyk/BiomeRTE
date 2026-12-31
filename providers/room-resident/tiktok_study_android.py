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
import re
import time
import uuid

from PIL import Image

PACKAGES = ('com.zhiliaoapp.musically', 'com.ss.android.ugc.trill')
HANDLE = r'@[a-z0-9_](?:[a-z0-9_.]{0,22}[a-z0-9_])?'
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


class Hidden(StudyUnavailable):
    """An explicit privacy notice, distinct from an empty or missing tab."""


class FocusedEditor(StudyUnavailable):
    """A current editor not yet verified as the study's search surface."""
    def __init__(self, empty):
        self.empty=empty
        super().__init__('TikTok has a focused editor outside verified search' if empty else
                         'TikTok has an unrelated focused editor with retained or unknown text')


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
        ticket.update(ok=False,error=reason)
    if not resident_sleep.asleep(world,now) or world.s.get('paused') or world.sleep_generation!=ticket['generation'] or world.s.get('pauseTime')!=ticket['pausedAt']:
        return decline('Study input no longer owns this sleep session')
    if ticket['session']!=dev.session:
        return decline('Paired Android session changed')
    if ticket['expires']<=now:
        return decline(ticket.get('waitingReason','No fresh paired Android input boundary'))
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
    elif ticket['view']!=ui['view']:
        if not ticket.get('interactionProof') or not android.rebind(ticket,ui,frame):
            ticket['waitingReason']='Observed Android navigation target changed; reobserve'
            return
    elif ticket.get('interactionProof') and not android.rebind(ticket,ui,frame):
        ticket['waitingReason']='Measured Android navigation target changed; reobserve'
        return
    navigation=ticket.get('readOnlyNavigation')
    if navigation and ticket['input']!=_readonly_profile_point(ui,frame,navigation):
        ticket['waitingReason']='Measured read-only profile navigation changed; reobserve'
        return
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


def acknowledge(world, uid, ok, error=None):
    """Consume late or repeated study receipts without touching any daytime input."""
    if not re.fullmatch(r'study-[a-f0-9]{32}', uid):
        return False
    ticket = getattr(world, 'study_input', None)
    if ticket and ticket['id'] == uid and ticket.get('issued'):
        first='ok' not in ticket
        ticket.setdefault('ok', ok)
        if first and not ok and error:ticket['error']=str(error)[:180]
        if first and ticket.get('ownerFollow'):
            world.db.execute("""UPDATE tiktok_study_follow_requests SET status=?
                                WHERE operation=? AND status='issued'""",
                             ('awaiting-readback' if ok else 'uncertain',uid))
    return True


def _label(n):
    value = ' '.join(n['label'].lower().replace('’', "'").split()).strip('\u200e\u200f')
    return re.sub(r'(?:,? (?:button|tab|(?:not )?selected|\d+ of \d+))+$', '', value)


def _selected(n):
    return n.get('selected') or n.get('checked') or re.search(r'(?<!not )\bselected\b', n['label'].lower())


def _stat(n):
    return re.sub(r'^(?:[\d.,]+[kmb]?\s+)|(?:\s+[\d.,]+[kmb]?)$', '', _label(n))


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
        return _one(n for n in ui['nodes'] if n['y'] < 235 and _stat(n) == section
                    and (n['x'] < 720 or 'tab' in n['label'].lower()))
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
    return _one(n for n in ui['nodes'] if n['y'] < 230 and not n.get('editable')
                and _label(n) in ('search', 'search tiktok'))


def _search_field(ui, *, writing=False):
    """Require a search-specific header, not a generic editor on a feed."""
    field = _one(n for n in ui['nodes'] if n.get('editable'))
    if (not field or field['y'] >= 230 or field.get('multiline')
            or any(_label(n) in ('send', 'reply', 'post', 'publish') for n in ui['nodes'])):
        return None
    hint = field.get('hint', '').strip().lower()
    if re.match(r'^search\b', hint or (_label(field) if field.get('showingHint') else '')):
        return field
    # Some builds stop exposing the hint once the query is filled. A
    # unique top single-line editor plus an explicit Search action and
    # native search-result context (or its exact @handle) still identifies
    # search. For writing, require actual native editor metadata as well.
    names={_label(n) for n in ui['nodes'] if n['y'] < 350}
    results=bool(names & {'top','search results'}) and bool(names & {'users','accounts'})
    empty_search=field.get('editorState')=='empty' and _label(field) in ('search','search tiktok')
    known=bool(field.get('editorId')) and field.get('editorState') in ('empty','text')
    if not hint and _search_button(ui) and (re.fullmatch(HANDLE,_label(field)) or results or empty_search) and (not writing or known):
        return field


def _guard(ui, *, search=False, private_profile=None):
    names = {_label(n) for n in ui['nodes']}
    if any(HIDDEN.fullmatch(v) for v in names) and not (private_profile and _header(ui)==private_profile):
        raise Hidden('TikTok reports a private profile or list')
    blocked=next((v for v in sorted(names) if BLOCKED.fullmatch(v)),None)
    if blocked:
        raise StudyUnavailable('TikTok reports an attention/unavailable state: '+blocked[:120])
    focused=[n for n in ui['nodes'] if n.get('editable') and n.get('focused')]
    if focused and not (search and len(focused)==1 and focused[0]==_search_field(ui)):
        # Only an objectively empty editor can be left without losing a
        # draft; unknown text is never silently interpreted as empty.
        raise FocusedEditor(all(n.get('editorState')=='empty' and n.get('textUnits')==0 for n in focused))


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


def _tiles(ui, frame, section, *, verified_top=None):
    """Native post ID when exposed, otherwise the visible cover and stable label.

    Mask view totals and relative dates. Never use a screen position, rank or
    today's view count as identity. A wholly unlabelled, blank cell is pending.
    """
    if verified_top is None and not _active(ui, section):
        raise StudyUnavailable('Unverified profile tab')
    from PIL import ImageStat
    top = _tab(ui, section)['y'] if verified_top is None else verified_top
    cells = []
    with Image.open(io.BytesIO(frame)) as image:
        for n in ui['nodes']:
            box = n.get('bounds')
            if not box or not n.get('clickable') or n['y'] <= top or n.get('editable'):
                continue
            left, y, right, bottom = box
            if not (235 <= right-left <= 370 and 100 <= bottom-y <= 440 and y >= top):
                continue
            label = _label(n)
            if re.match(r'^(?:drafts?|live|shop|follow|message|subscribe|add friends|create|'
                        r'unfollow|friends|following|repost|share|report|remove|favorite|like|comment)\b', label):
                continue
            native = re.search(r'(?:/video/|(?:video|post) id[: ]+)(\d{5,})\b', label)
            if native:
                key = _hash('video', native[1])
            else:
                x1, y1, x2, y2 = [round(v * d/1000) for v,d in zip(box, image.size * 2)]
                w, h = x2-x1, y2-y1
                patch = image.crop((x1+w//6, y1+h//4, x2-w//6, y2-h//4)).convert('RGB').resize((8,8))
                if max(ImageStat.Stat(patch).stddev) < 1:
                    cells.append((None,n,None))
                    continue
                stable = re.sub(r'\b[\d.,]+[kmb]?(?:\s+(?:views?|likes?|plays?|days? ago))?\b|'
                                r'\bpinned\b', '', label).strip(' ,.')
                cover = bytes(v//24 for v in patch.tobytes())
                key = _hash('cover', stable, cover.hex())
            cells.append((key, n, None))
    return sorted(cells, key=lambda row:(row[1]['y'], row[1]['x']))


def _study_list_region(ui):
    """Use actual vertical content, not an overlapping tab pager."""
    candidates=[]
    for region in ui.get('scrollRegions', ()):
        bounds=region.get('bounds')
        if not isinstance(bounds,(list,tuple)) or len(bounds)!=4:continue
        l,t,r,b=bounds
        if r-l<=550 or b-t<=250:continue
        actions=set(region.get('nativeActions', ()))
        if actions.intersection(('left','right')):continue
        label=str(region.get('label','')).lower().replace(' ','')
        # GridView and its enclosing ViewPager can have identical bounds.
        if 'pager' in label:continue
        is_list=any(k in label for k in ('grid','list','recycler','scroll'))
        candidates.append((is_list,-(r-l)*(b-t),t,region))
    return max(candidates,key=lambda x:x[:3],default=(False,0,0,{}))[3]


def _study_scroll_step(region,top,rows,limit=None):
    """Keep measured complete interior items available to overlap."""
    l,t,r,b=region.get('bounds',(0,top,1000,920))
    t=max(t,top)
    span=b-t
    if span<120:raise StudyUnavailable('Scroll area unavailable')
    complete=[]
    for key,node,_ in rows:
        box=node.get('bounds')
        if key and box and t<box[1]<box[3]<b:
            complete.append(box[3]-box[1])
    step=min(span*35//100,max(1,span-max(complete,default=span*3//4)-1))
    if limit is not None:step=min(step,limit)
    # Native drag should remain well above a tap-sized movement. Derive
    # the lower bound from actual visible item extent, not a page count.
    minimum=max(1,min(complete,default=span//4)//4)
    if step<minimum:raise StudyUnavailable('Measured overlap requires movement below a list drag')
    return (l+r)//2,(t+b)//2,step


def _measured_posts_icon(ui,frame):
    """Recognize a real grid glyph and selected underline in its measured tab strip.

    The current layout may expose only icon pixels, not a Posts accessibility
    label. Use the actual GridView boundary and repeated aligned glyph strokes,
    never a saved x/y or inference from the grid's content.
    """
    region=_study_list_region(ui)
    if not region or 'grid' not in str(region.get('label','')).lower() or not frame:return None
    from PIL import ImageStat
    with Image.open(io.BytesIO(frame)) as original:
        im=original.convert('L')
        w,h=im.size
        left,top,right,_=[round(v*d/1000) for v,d in zip(region['bounds'],(w,h,w,h))]
        span=right-left
        strip=max(1,round(span*.13));y0=max(0,top-strip)
        if span<1 or top-y0<1:return None
        bg=ImageStat.Stat(im.crop((left,y0,right,top))).median[0]
        pix=im.load()
        # Contrast relative to the actual background supports light/dark mode.
        def runs(y):
            out=[];start=None
            for x in range(left,right):
                ink=abs(pix[x,y]-bg)>=45
                if ink and start is None:start=x
                elif not ink and start is not None:
                    out.append((start,x));start=None
            if start is not None:out.append((start,right))
            return out
        lines=[]
        band=max(2,round(span*.018))
        for y in range(max(y0,top-band),top):
            for a,b in runs(y):
                if span*.025<=b-a<=span*.25:
                    hit=next((g for g in lines if abs((g[0]+g[1])-(a+b))<=span*.012),None)
                    if hit:
                        hit[0]=min(hit[0],a);hit[1]=max(hit[1],b);hit[3]=y
                    else:lines.append([a,b,y,y])
        lines=[g for g in lines if g[3]-g[2]+1<=band*.65]
        if len(lines)!=1:return None
        underline=lines[0]
        groups=[];tol=max(1.,span*.004)
        for y in range(y0,underline[2]):
            short=[(a,b) for a,b in runs(y) if span*.0015<=b-a<=span*.025]
            for j in range(len(short)-2):
                triple=short[j:j+3]
                centers=[(a+b)/2 for a,b in triple];widths=[b-a for a,b in triple]
                gaps=[centers[1]-centers[0],centers[2]-centers[1]]
                if min(gaps)<=0 or max(gaps)>min(gaps)*1.45 or max(widths)>min(widths)*2.5:continue
                if not span*.008<=min(gaps)<=span*.055 or max(widths)>=min(gaps)*.7:continue
                hit=next((g for g in groups if max(abs(a-b) for a,b in zip(g['centers'],centers))<=tol),None)
                if hit:
                    hit['ys'].add(y);hit['left']=min(hit['left'],triple[0][0]);hit['right']=max(hit['right'],triple[-1][1])
                else:groups.append(dict(centers=centers,ys={y},left=triple[0][0],right=triple[-1][1]))
        glyphs=[]
        for g in groups:
            ys=sorted(g['ys']);bands=[]
            for y in ys:
                if bands and y<=bands[-1][-1]+1:bands[-1].append(y)
                else:bands.append([y])
            # Repeated aligned strokes in at least two distinct rows, not
            # text, arrows or a single horizontal decoration.
            bands=[b for b in bands if len(b)>=max(2,round(span*.004))]
            if len(bands)<2:continue
            height=bands[-1][-1]-bands[0][0]+1;width=g['right']-g['left']
            if not .5<=height/max(1,width)<=2.5:continue
            if max(len(b) for b in bands)>min(len(b) for b in bands)*2.5:continue
            if bands[-1][0]-bands[0][-1]>width:continue
            glyphs.append((g['left'],bands[0][0],g['right'],bands[-1][-1]+1))
        # Several valid grid-like glyphs would be ambiguous.
        if len(glyphs)!=1:return None
        a,b,c,e=glyphs[0];cx=(a+c)/2
        state='selected' if underline[0]<=cx<=underline[1] else 'unselected'
        return dict(state=state,box=dict(x1=a/w,y1=b/h,x2=c/w,y2=e/h))


def _visual_posts_top(ui,frame,handle,evidence):
    if not isinstance(evidence,dict) or evidence.get('handle')!=handle or _header(ui) not in (None,handle):
        return None
    if ui.get('package') not in PACKAGES or not _eligible(ui) or not frame:return None
    if evidence.get('mode')=='measured-grid-icon':
        observed=_measured_posts_icon(ui,frame)
        if not observed or observed['state']!='selected':return None
        box=observed['box']
        return round(500*(box['y1']+box['y2']))
    from android import interaction_proof
    coord=evidence.get('point');proof=evidence.get('proof')
    if not isinstance(coord,dict) or interaction_proof.verify(proof,ui,frame,'tap',coord).get('status')!='verified':return None
    return coord['y']


def _readonly_profile_point(ui,frame,binding):
    if not isinstance(binding,dict) or not frame:return None
    section=binding.get('section');handle=binding.get('handle')
    if section not in TABS or not re.fullmatch(HANDLE,handle or ''):return None
    if binding.get('kind')=='visual-tab':
        if section!='posts' or _header(ui)!=handle or not _eligible(ui):return None
        evidence=binding.get('visualPosts')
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
        top=_visual_posts_top(ui,frame,handle,binding.get('visualPosts')) if section=='posts' else None
        if top is None and not _active(ui,section):return None
        node=_one(n for key,n,_ in _tiles(ui,frame,section,verified_top=top) if key==binding.get('key'))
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
        media=(n['x']>=765 and label.startswith('sound') or
               n.get('clickable') and re.match(r'^(?:sound|effect)(?:\s*[:·-]\s*|\s+)',label) or
               re.match(r'^(?:sound|effect)\s*[:·-]\s*\S',label))
        if media and label not in ('sound','effect','sound button','effect button','sound tab','effect tab'):
            labels.append(n['label'])
    return labels


def _player_content_text(ui,creator):
    # The playback identity/interaction rail is transport evidence.
    # Keep actual authored captions, including expandable text.
    name=creator.removesuffix(' profile')
    out=[];media=set(_player_media_labels(ui))
    controls=r"(?:like|unlike|like video|video liked|comments?|read or add comments|add comment|share|save|favorite|follow|following|follow back|repost|remove repost|send|back|home|friends|profile|search|more|more options|see more|see less|expand|collapse|play|pause|next|previous|mute|unmute|report)"
    count=r"(?:[\d.,]+[kmb]?\s+(?:likes?|comments?|shares?|saves?|reposts?|views?)|(?:likes?|comments?|shares?|saves?|reposts?|views?)\s+[\d.,]+[kmb]?)"
    for n in ui['nodes']:
        if n['x']>=770 or not 540<n['y']<930 or n.get('editable'):continue
        label=_label(n)
        if not label or label in (creator,name) or re.fullmatch(re.escape(name)+r"\s*(?:[·•]\s*)?\d+\s*(?:[dhm]|days?|hours?|minutes?)(?:\s+ago)?",label):continue
        if re.fullmatch(controls,label) and (n.get('clickable') or re.search(r'\b(?:button|tab)$',n['label'].casefold())):continue
        if re.fullmatch(count,label) and (n.get('clickable') or n['x']>=670):continue
        if n['label'] in media:continue
        if re.fullmatch(r'(?:playback |video )?(?:progress[,:]? )?\d+:[0-5]\d\s*(?:/|of)\s*\d+:[0-5]\d',label):continue
        out.append(n['label'])
    return '\n'.join(dict.fromkeys(out))


def _movie(ui):
    # An opened media player needs its own identity, not the grid title.
    nodes = ui['nodes']
    rail = [n for n in nodes if n['x'] >= 765]
    if not any(re.match(r'^(?:un)?like video\b|^like$|^video liked$|^read or add comments\b|^comments?$', _label(n)) for n in rail):
        return
    creator = _one(_label(n) for n in rail if _label(n).endswith(' profile'))
    if not creator:
        creator = _one(_label(n) for n in nodes if n['y'] > 540 and n['x'] < 770 and re.fullmatch(HANDLE, _label(n)))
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
    # A true repeating sequence may start mid-clip and its capture cadence
    # need not reproduce the first three exact frames. Match actual ordered
    # distinct visual states across two observed similar periods, with each
    # correspondence bracketed by the real observation timestamps.
    from bisect import bisect_left
    if len(history)<7:return None
    times=[t for t,_ in history];samples=[v for _,v in history]
    now=times[-1];current=samples[-1]
    # The same player may contain large scene cuts or subtle continuous
    # movement. Calibrate the existing distinct/match ratio against the
    # actual measured span of observed visual states, retaining the existing
    # movement noise floor and upper bounds. A static frame has no cycle.
    far=max(samples,key=lambda v:_distance(current,v))
    span=max(_distance(far,v) for v in samples)
    distinct_distance=max(2,min(18,span/3))
    match_distance=min(6,distinct_distance/3)
    for j in range(len(history)-2,0,-1):
        if _distance(samples[j],current)>match_distance:continue
        period=now-times[j];start=times[j]-period
        if start<times[0]:continue
        first=bisect_left(times,start,0,j)
        distinct=[];last_match=j-1
        for k in range(first,j):
            sample=samples[k]
            if any(_distance(sample,prior)<=distinct_distance for prior in distinct):continue
            m=bisect_left(times,times[k]+period,j,len(times))
            choices=[i for i in (m-1,m) if j<=i<len(times) and i>last_match and _distance(sample,samples[i])<=match_distance]
            # Transition frames may fall between paired captures. They
            # cannot erase independently matched distinct stable states.
            if not choices:continue
            match=min(choices,key=lambda i:abs(times[i]-(times[k]+period)))
            distinct.append(sample);last_match=match
        if len(distinct)>=3:
            return period
    return None


class _Playback:
    """Use a clock or a moving sequence returning to its opening frames."""
    def __init__(self, start):
        self.opened = self.start = self.moved = self.last = start
        self.frames = []
        self.opening = []
        self.far = False
        self.match = 0
        self.clock = None
        self.clock_progress=False
        self.using_visual_clock=False
        self.visual_history=[]

    def feed(self, stamp, frame, clock):
        if stamp <= self.last and self.frames:
            return
        self.last = stamp
        sample = _sample(frame)
        if self.frames and _distance(sample, self.sample) > 2:
            self.moved = stamp
        self.sample = sample
        if not self.frames or stamp-self.frames[-1][0] >= .45:
            self.frames.append((stamp, frame))
            if len(self.frames) > 8:
                # Thin dense intervals while keeping the start and latest sample.
                i = min(range(1, len(self.frames)-1), key=lambda j:self.frames[j+1][0]-self.frames[j-1][0])
                del self.frames[i]
        if clock:
            previous = self.clock
            if previous and previous[1] == clock[1] and previous[0] != clock[0]:
                self.clock_progress=True
                self.moved = stamp
                # A genuine end-to-start reset is large, unlike small
                # pixel quantization or clock jitter on a visible seekbar.
                if (previous[0]>=clock[1]*.75 and clock[0]<=clock[1]*.25
                        and previous[0]-clock[0]>=clock[1]*.5):
                    if self.near_start and len(self.frames) > 1:
                        return 'playback clock loop'
                    self.near_start = clock[0]<=max(1,clock[1]*.05)
                    self.start, self.frames = stamp, [(stamp,frame)]
                if self.near_start and previous[0] < clock[0] == clock[1]:
                    return 'playback clock end'
            elif not previous or previous[1] != clock[1]:
                self.near_start = clock[0] <= max(1, clock[1]*.05)
            self.clock = clock
        elif not self.clock:
            if not self.opening or len(self.opening) < 3 and _distance(self.opening[-1], sample) >= 8:
                self.opening.append(sample)
            elif len(self.opening) == 3:
                if all(_distance(a,sample) > 18 for a in self.opening):
                    self.far = True
                if self.far and _distance(self.opening[self.match],sample) <= 6:
                    self.match += 1
                    if self.match == 3:
                        return 'visual loop (estimated)'
                elif self.match and _distance(self.opening[self.match-1],sample) > 10:
                    self.match = 0
        if not self.clock_progress:
            if not self.visual_history or stamp-self.visual_history[-1][0]>=.45:
                self.visual_history.append((stamp,sample))
                period=_recurrent_visual_cycle(self.visual_history)
                if period is not None:
                    return 'visual loop (estimated; repeated ordered visual states)'
        if stamp-self.moved > 30:
            raise StudyUnavailable('Playback did not advance')
        # A moving stream, animated overlay or non-looping ad must not
        # monopolize an entire night. Never mark a timeout as watched.
        if stamp-self.opened > max(3600, 2*(self.clock or (0,0))[1]+30):
            raise StudyUnavailable('No observable playback boundary')


class Browser:
    def __init__(self, service, check):
        self.service, self.check = service, check
        self.bridge = self.session = self.account = None
        self.sequence = 0
        self.last_pair = None
        self.link_attempts=set()
        self.verified_links=set()
        self.visual_posts=None

    def _read(self, *, newer=False, receipt=None, timeout=15):
        """Read controls and JPEG together, never from the separate owner preview."""
        service = self.service
        world = service.world
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.check()
            with world.lock:
                dev, now = world.device, time.time()
                if world.s.get('paused') or dev.manual or dev.await_next:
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
        raise StudyUnavailable('No fresh paired Android frame after input')

    def _wait(self, pair, predicate, *, timeout=10, search=False, private_profile=None, error='Expected TikTok screen was not verified'):
        deadline = time.monotonic() + timeout
        while True:
            self.check()
            ui, _ = pair
            if ui['package'] in PACKAGES:
                _guard(ui, search=search, private_profile=private_profile)
                if not any(_label(n) in LOADING for n in ui['nodes']) and predicate(ui):
                    return pair
            if time.monotonic() >= deadline:
                raise StudyUnavailable(error)
            pair = self._read(newer=True)

    def _send(self, ui, target, *, search=False, owner_follow=None, visual_navigation=False, readonly_navigation=None, **data):
        import phone_control as android
        self.check()
        if target == 'open':
            if data.get('package') not in PACKAGES:
                raise StudyUnavailable('Not TikTok')
        elif target=='browse':
            # Exact public owner-nominated profile URL, through the existing
            # Android VIEW route. Never fetch or scrape the page from host.
            if (ui['package'] not in PACKAGES or data.get('package')!=ui['package']
                    or not re.fullmatch(r'https://www\.tiktok\.com/'+HANDLE,data.get('url',''))):
                raise StudyUnavailable('Not an exact public TikTok profile link and installed handler')
            _guard(ui,search=True)
        elif ui['package'] not in PACKAGES or target not in ('back','tap','swipe','query'):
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
        if (plan['approval'] and not owner_follow) or not android.resident_effect_safe(ui, target, data):
            raise StudyUnavailable('Android action requires review')
        w = self.service.world
        with w.lock:
            self.check()
            if w.s.get('paused') or getattr(w,'study_input',None) or _busy(w):
                raise StudyUnavailable('Android input already pending')
            ticket = dict(id=uid, action='phone', target=target, **plan, generation=w.sleep_generation,
                          session=self.session, bridge=self.bridge, expires=time.time()+10,
                          pausedAt=w.s.get('pauseTime'))
            if owner_follow:
                from tiktok_study import follow_request
                auth=follow_request(w.db,owner_follow['handle'],owner_follow['added'])
                if not auth or auth[0] is not None or auth[2]:
                    raise StudyUnavailable('Explicit nomination no longer authorizes a new follow')
                ticket['ownerFollow']=dict(owner_follow)
            if readonly_navigation:
                if not self.last_pair or self.last_pair[:2]!=(ui.get('view'),ui.get('capturedAt')) or data!=_readonly_profile_point(ui,self.last_pair[2],readonly_navigation):
                    raise StudyUnavailable('Exact read-only profile navigation proof unavailable')
                ticket['readOnlyNavigation']=dict(readonly_navigation)
            if target in android.TOUCH:
                # Obtain the original authenticated paired JPEG, if still
                # exactly the observation whose measured target we selected.
                # No arbitrary rebind if the source is already unavailable.
                if self.last_pair and self.last_pair[:2]==(ui.get('view'),ui.get('capturedAt')):
                    from android import interaction_proof
                    frame=self.last_pair[2]
                    visual=owner_follow.get('visual') if owner_follow else None
                    control=None if visual or readonly_navigation else android.control(ui,target,data)
                    proof=interaction_proof.create(ui,frame,target,data,
                         boxes=[visual['box']] if visual else (),control=control)
                    if proof:ticket['interactionProof']=proof
            if (visual_navigation or readonly_navigation or owner_follow and owner_follow.get('visual')) and not ticket.get('interactionProof'):
                raise StudyUnavailable('Measured visible navigation proof unavailable')
            w.study_input = ticket
        try:
            deadline = time.monotonic()+20
            while time.monotonic() < deadline:
                self.check()
                with w.lock:
                    if 'ok' in ticket:
                        if not ticket['ok']:
                            raise StudyUnavailable(ticket.get('error') or 'Android declined study navigation')
                        break
                    ready = self.service.phone_ready
                self.check()
                ready.wait(.25)
            else:
                raise StudyUnavailable('Study navigation receipt missing')
            return self._read(newer=True, receipt=uid)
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
        except ValueError as exc:
            raise StudyUnavailable('Ambiguous measured navigation target: '+str(exc)) from exc
        if any(m != n and m.get('clickable') and android.inside_control(m, data)
               and _label(m) in ('friends','following','follow','unfollow','follow back','message',
                                 'like','share','send','repost','post') for m in ui['nodes']):
            raise StudyUnavailable('Overlapping controls')
        return self._send(ui, 'tap', search=search, **data)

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
                r=subprocess.run(['/usr/bin/swift','-e',swift,str(path),*labels],capture_output=True,text=True,timeout=25)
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
                r=subprocess.run(['/usr/bin/swift','-e',swift,str(path)],capture_output=True,text=True,timeout=25)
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
            except FocusedEditor as exc:
                if not exc.empty:raise
                # Ordinary Back from a positively empty native editor.
                # Respect any resulting real protection/discard/error on
                # the next paired observation; never submit or discard.
                pair=self._send(ui,'back')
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

    def _list(self, ui, *, mutual=False):
        pair = self._wait(self._tap(ui, _following(ui)),
                          lambda v:_active(v,'following') or mutual and _active(v,'friends'))
        friends = _tab(pair[0], 'friends')
        if mutual and friends and not _active(pair[0], 'friends'):
            pair = self._wait(self._tap(pair[0], friends), lambda v:_active(v,'friends'))
        return pair

    def _section_top(self,ui,section,subject):
        if _active(ui,section):return _tab(ui,section)['y']
        if section!='posts' or not self.last_pair or self.last_pair[:2]!=(ui.get('view'),ui.get('capturedAt')):return None
        return _visual_posts_top(ui,self.last_pair[2],subject,self.visual_posts)

    def _observe_default_posts(self,pair,handle,*,allow_navigation=True):
        ui,frame=pair
        if _header(ui)!=handle:return None
        if _active(ui,'posts'):
            self.visual_posts=None
            return pair
        import brain
        import tiktok_study_notes as notes
        from android import interaction_proof
        box_schema=notes._object({k:dict(type='number',minimum=0,maximum=1) for k in ('x1','y1','x2','y2')})
        schema=notes._object(dict(state=dict(type='string',enum=['selected','unselected','unknown']),box=box_schema))
        answer=_measured_posts_icon(ui,frame)
        measured=bool(answer)
        if not answer:
            answer=notes._ask(self.service,self.check,brain.read_config(self.service.data),
                'Inspect this actual TikTok profile screenshot. Locate the visible Posts/video grid tab icon (repeated grid strokes, not Reposts/arrows, Likes/heart, or any relationship control). Give its normalized icon rectangle, top-left origin, and whether this exact icon is selected (visible underline/highlight) or unselected. If not visible or unsure return unknown. Never guess a location or infer selection from the grid contents.',
                dict(field='visible Posts profile tab',exactProfile=handle),schema,[_url(frame)],lane='tiktok-study-navigation')
        if not isinstance(answer,dict) or answer.get('state') not in ('selected','unselected'):return None
        box=answer.get('box')
        if not isinstance(box,dict) or not all(isinstance(box.get(k),(int,float)) and 0<=box[k]<=1 for k in ('x1','y1','x2','y2')):return None
        point=dict(x=round(500*(box['x1']+box['x2'])),y=round(500*(box['y1']+box['y2'])))
        stats=_following(ui);region=_study_list_region(ui)
        if not (stats and box['x1']<box['x2'] and box['y1']<box['y2'] and stats['y']<point['y']):return None
        if region and point['y']>region['bounds'][1]:return None
        if measured and answer['state']=='selected':
            # This is already selected, not a proposed touch. Independently
            # remeasure the next actual frame; tile action has its own proof.
            evidence=dict(handle=handle,point=point,mode='measured-grid-icon')
            fresh=self._read()
            if _header(fresh[0])==handle and _visual_posts_top(fresh[0],fresh[1],handle,evidence) is not None:
                self.visual_posts=evidence
                return fresh
            return None
        if answer['state']=='unselected' and (not allow_navigation or not region):return None
        if answer['state']=='selected' and not (_tiles(ui,frame,'posts',verified_top=point['y']) or
                any(re.fullmatch(EMPTY['posts'],_label(n)) for n in ui['nodes'])):return None
        proof=interaction_proof.create(ui,frame,'tap',point,boxes=[box])
        if not proof:return None
        evidence=dict(handle=handle,point=point,proof=proof,mode='measured-grid-icon' if measured else 'visual-model')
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
        until=opened[0]['capturedAt']+.65
        opened=self._wait(opened,lambda v:_header(v)==handle and v['capturedAt']>=until)
        return self._observe_default_posts(opened,handle,allow_navigation=False)

    def _pages(self, pair, section, *, mutual=False, subject=None, known=()):
        """Re-anchor every item on the current viewport after back or analysis.

        Require overlap while advancing. A repeated page by itself is not proof
        of completion if the native scroll container still offers forward.
        """
        def active(v):
            if section in TABS and _header(v) not in (None, subject):
                raise StudyUnavailable('Returned to a different account')
            return self._section_top(v,section,subject) is not None if section in TABS else (_active(v,section) or mutual and _active(v,'friends'))

        def entries(snapshot):
            ui, frame = snapshot
            if section in ROWS:
                return _contacts(ui, False)
            return _tiles(ui,frame,section,verified_top=self._section_top(ui,section,subject))

        def advance(snapshot, rows, *, reverse=False, limit=None):
            ui=snapshot[0]
            top=self._section_top(ui,section,subject) if section in TABS else _tab(ui,'friends' if mutual and _active(ui,'friends') else section)['y']
            if top is None:raise StudyUnavailable('Current selected profile tab evidence unavailable')
            x,y,step=_study_scroll_step(_study_list_region(ui),top,rows,limit)
            half=step//2
            start,end=(y-half,y+step-half) if reverse else (y+step-half,y-half)
            moved=self._send(ui,'swipe',x=x,y=start,x2=x,y2=end)
            until=moved[0]['capturedAt']+.65
            moved=self._wait(moved,lambda v:v['capturedAt']>=until and active(v))
            return moved,step

        def anchor(rows):
            return {k for k,_,_ in rows if k}

        seen, previous, stalled, partial = set(), None, 0, set()
        scroll_limit=None
        while True:
            self.check()
            pair = self._wait(pair, active)
            ui = pair[0]
            names = {_label(n) for n in ui['nodes']}
            actual = 'friends' if mutual and _active(ui,'friends') else section
            if any(re.fullmatch(EMPTY[actual], v) for v in names):
                return
            rows = entries(pair)
            keys = [row[0] for row in rows if row[0]]
            if not keys:
                raise StudyUnavailable('No identifiable list entries or explicit empty marker')
            # A legacy bridge may have truncated actual measured controls.
            # The new complete native hierarchy is not bounded by model
            # projection size; duplicate/unidentified tiles still are gaps.
            if not ui.get('hierarchyComplete') and len(ui['nodes'])>=48:
                partial.add('legacy native hierarchy truncated')
            if len(rows)!=len(set(keys)):partial.add('unidentified or duplicate visible items')
            viewport = [(k,n['y']) for k,n,_ in rows]
            if previous and not set(keys).intersection(k for k,_ in previous):
                partial.add('adjacent viewport has no shared item anchor')
            stalled = stalled + 1 if previous == viewport else 0
            previous = viewport
            confirmed = {k for k,_,_ in _contacts(ui, True)} if mutual else set()
            current_rows = rows
            for key in keys:
                if key in seen or key in known:
                    continue
                seen.add(key)
                if mutual and key not in confirmed:
                    state=_one(state for row,state in _contact_rows(ui) if row[0]==key)
                    if state=='unverified':partial.add('mutual relationship unverified')
                    continue
                current = _one(row for row in current_rows if row[0] == key)
                if not current or mutual and current not in _contacts(pair[0], True):
                    partial.add('visible item changed before opening')
                    continue
                yield pair, current
                pair = self._wait(self._read(), active)
                current_rows = entries(pair)
            ui = pair[0]
            if not set(keys).intersection(row[0] for row in current_rows):
                raise StudyUnavailable('Lost list position after returning')
            # Refresh endpoint evidence after returning from the last item.
            names={_label(n) for n in ui['nodes']}
            region=_study_list_region(ui)
            actions = set(region.get('nativeActions', ()))
            forward = bool(actions.intersection(('forward','down')))
            if any(END.fullmatch(v) for v in names) or not forward and actions.intersection(('up','backward')):
                if partial:
                    raise StudyUnavailable('Incomplete list evidence: '+'; '.join(sorted(partial)))
                return
            if stalled >= 2:
                raise StudyUnavailable('Android list stalled without verified native end')
            # Advance from the actual post-return viewport.
            previous=[(k,n['y']) for k,n,_ in current_rows]
            prior=anchor(current_rows)
            pair,step=advance(pair,current_rows,limit=scroll_limit)
            after=entries(pair)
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
                after=entries(pair)
                remaining-=actual_step
                if before_reverse==[(k,n['y']) for k,n,_ in after]:break
            if prior.intersection(anchor(after)):
                # Retain recovered evidence and reduce the next advance.
                scroll_limit=max(1,step//2)
                stalled=0
                if scroll_limit==step:
                    raise StudyUnavailable('Adjacent viewport overlap could not advance')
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
        # A cold study can resume on an ordinary, empty editor opened by
        # the just-finished player navigation. Reuse the normal Back receipt
        # path instead of repeatedly declining the nominated profile route.
        # Existing nonempty/unknown text is not edited, sent or discarded.
        while ui['package'] in PACKAGES:
            try:
                _guard(ui,search=True,private_profile=handle if relationship else None)
                break
            except FocusedEditor as exc:
                if not exc.empty:raise
                prior,prior_frame=pair
                pair=self._send(ui,'back')
                ui=pair[0]
                if ui.get('view')==prior.get('view') and pair[1]==prior_frame:
                    raise StudyUnavailable('Back did not change the empty editor surface')
        if relationship and not self.account:
            ui=self._self()
        elif _header(ui)==handle:
            return pair
        # The normal Android public App Link/VIEW intent avoids a layout-
        # specific search path. It cannot authorize a relationship: only a
        # newly observed exact TikTok profile and native control can do that.
        if (ui['package'] in PACKAGES and (handle not in self.link_attempts or handle in self.verified_links)
                and ui.get('internet')):
            self.link_attempts.add(handle)
            try:
                linked=self._send(ui,'browse',url='https://www.tiktok.com/'+handle,package=ui['package'])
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
                button=_search_button(ui)
                search_pair=self._tap(ui,button) if button else self._navigation_tab(ui,('search','search tiktok'),(0,0,1000,230))
                if not search_pair:raise StudyUnavailable('Visible TikTok Search control unavailable')
                ui,_=self._wait(search_pair,_search_field,search=True)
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
            if not tab or not _selected(tab):
                return None
            # Some app builds omit @ in results. A bare label like Follow
            # could be the relationship control, regardless of its location.
            actions = ('follow', 'following', 'friends', 'message', 'remove', 'requested',
                       'unfollow', 'share', 'repost', 'like', 'send', 'post', 'subscribe')
            return _one(n for n in v['nodes'] if n['y'] > tab['y'] and n['x'] < 670
                        and not n.get('editable') and _label(n) in (handle, handle[1:])
                        and _label(n) not in actions)

        # Only tap an explicit Search action. A generic keyboard Enter could send text.
        pair = self._wait(self._tap(ui, _search_button(ui), search=True), users, search=True)
        tab = users(pair[0])
        if not _selected(tab):
            pair = self._tap(pair[0], tab, search=True)
        ui, _ = self._wait(pair, matching, search=True, error='No unique exact TikTok username in Users results')
        pair = self._wait(self._tap(ui, matching(ui), search=True), _header, search=True,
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

    def _watch(self, pair, key):
        import tiktok_study_audio as audio
        ui, frame = self._wait(pair, _movie)
        identity, text = _movie(ui)
        playback = _Playback(ui['capturedAt']); visible={};media={}
        audio_id=hashlib.sha256(repr((key,identity,self.bridge,self.session)).encode()).hexdigest()
        capture=audio.start_for_study(self.service,ui,audio_id)
        try:
            while True:
                self.check()
                _guard(ui)
                movie = _movie(ui)
                if ui['package'] not in PACKAGES or not movie or movie[0] != identity:
                    raise StudyUnavailable('Player identity changed')
                stamp=ui['capturedAt']
                visual_clock=_visual_seek_clock(ui,frame)
                if visual_clock is not None:playback.using_visual_clock=True
                # Retain the same clock scale across momentary endpoint
                # occlusion; never mix visual fractions with native seconds.
                clock=visual_clock if playback.using_visual_clock else _clock(ui)
                evidence = playback.feed(stamp, frame, clock)
                # Retain visible text only at actually retained frames, including
                # changing captions. They are screen labels, never a transcript.
                visible[stamp]=movie[1];media[stamp]=_player_media_labels(ui)
                visible={t:visible[t] for t,_ in playback.frames if t in visible}
                media={t:media[t] for t,_ in playback.frames if t in media}
                if evidence:
                    sources=[dict(index=i,capturedAt=t,offsetSeconds=t-playback.start,
                                  sha256=hashlib.sha256(jpeg).hexdigest())
                             for i,(t,jpeg) in enumerate(playback.frames)]
                    captions=[dict(frame=i,text=visible[t]) for i,(t,_) in enumerate(playback.frames) if t in visible]
                    # Close the actual app-scoped stream before leaving this
                    # verified player. Raw PCM is transient until after Back.
                    received=capture.stop(valid=True,clip_start=playback.start,clip_end=playback.last) if capture else None
                    capture=None
                    return ui, dict(key=key, text=text, frames=[_url(jpeg) for _,jpeg in playback.frames],
                                    frameSources=sources,visibleTextSamples=captions,
                                    mediaLabels=list(dict.fromkeys(label for labels in media.values() for label in labels)),
                                    audio=dict(status='unavailable',reason='no paired digital speech source'),
                                    _audioCapture=received,audioIdentity=audio_id,audioClipEnd=playback.last,
                                    playback=evidence, watchedSeconds=round(playback.last-playback.start,3),
                                    capturedAt=playback.start)
                ui, frame = self._read(newer=True)
        finally:
            if capture: capture.stop(valid=False)

    def _tap_readonly_profile(self,pair,handle,section,node,*,key=None):
        ui,frame=pair
        # Prefer the existing named-control route. A proven tab or keyed
        # visible tile may have no unambiguous native clickable center.
        # The visually verified default Posts tab has no native selected-tab
        # binding. Use the existing raw paired local proof directly, rather
        # than a named native control that can change when remeasured.
        if not (section=='posts' and key is not None and self.visual_posts):
            try:return self._tap(ui,node)
            except StudyUnavailable as exc:
                if not str(exc).startswith('Ambiguous measured navigation target'):raise
        binding=dict(kind='tab' if key is None else 'tile',handle=handle,section=section)
        if key is not None:
            binding['key']=key
            if section=='posts' and self.visual_posts:binding['visualPosts']=self.visual_posts
        data=_readonly_profile_point(ui,frame,binding)
        if not data:raise StudyUnavailable('Measured '+binding['kind']+' target unavailable')
        return self._send(ui,'tap',readonly_navigation=binding,**data)

    def _return_from_item(self,profile,section,handle):
        def returned(v):
            return (self._section_top(v,section,handle) is not None if section in TABS else _active(v,section))
        try:
            return self._wait(self._send(profile,'back'),returned)
        except StudyUnavailable as exc:
            if str(exc) not in ('Observed Android navigation target changed; reobserve',
                    'Measured Android navigation target changed; reobserve','Expected TikTok screen was not verified'):
                raise
            fresh=self._read(newer=True)
            if returned(fresh[0]):return fresh
            # Reobserve the actual same player/detail before retrying a
            # failed navigation proof, never a different app/profile.
            now=fresh[0];before=_movie(profile);after=_movie(now)
            same=(now.get('package')==profile.get('package') and
                  now.get('focusWindow')==profile.get('focusWindow'))
            if same and before and after and before[0]==after[0]:
                return self._wait(self._send(now,'back'),returned)
            if same and section=='following' and _header(profile) and _header(now)==_header(profile):
                return self._wait(self._send(now,'back'),returned)
            raise

    def items(self, handle, section, known, *, requested=False):
        if not re.fullmatch(HANDLE, handle) or section not in (*TABS,'following'):
            raise ValueError('Invalid study subject or section')
        pair = self._requested_profile(handle) if requested else self._profile(handle)
        ui = pair[0]
        if section == 'following':
            pair = self._list(ui)
        elif not _active(ui,section):
            visual=self._observe_default_posts(pair,handle) if section=='posts' else None
            if visual:pair=visual
            else:
                tab=_tab(ui,section)
                if not tab:raise StudyUnavailable('No measured '+section+' profile tab; visibility unverified')
                pair=self._wait(self._tap_readonly_profile(pair,handle,section,tab),lambda v:_active(v,section))
        incomplete = False
        for page, (key,node,followed) in self._pages(pair, section, subject=handle, known=known):
            opened = (self._tap_readonly_profile(page,handle,section,node,key=key)
                      if section in TABS else self._tap(page[0],node))
            try:
                if followed:
                    profile, frame = self._wait(opened,lambda v:_header(v) == followed)
                    text = '\n'.join(n['label'] for n in profile['nodes'] if n['y'] < 650)
                    item = dict(key=key, followed=followed, text=text, frames=[_url(frame)],
                                frameSources=[dict(index=0,capturedAt=profile['capturedAt'],offsetSeconds=0.,
                                                   sha256=hashlib.sha256(frame).hexdigest())],
                                visibleTextSamples=[dict(frame=0,text=text)],audio=dict(status='not-applicable'),
                                capturedAt=profile['capturedAt'])
                else:
                    profile, item = self._watch(opened,key)
            except StudyUnavailable:
                # A private or unavailable item does not invalidate its
                # neighbors. Only go back from a recognized detail screen.
                profile = self._read()[0]
                if profile['package'] not in PACKAGES or not (
                        _movie(profile) or _header(profile) or
                        any(HIDDEN.fullmatch(_label(n)) for n in profile['nodes'])):
                    raise
                incomplete = True
                item = None
            # Normally return before Qwen starts. A navigation failure
            # after genuine complete playback must not discard that capture.
            return_error=None
            try:self._return_from_item(profile,section,handle)
            except StudyUnavailable as exc:
                if not item:raise
                return_error=exc
            if item:
                from pathlib import Path
                import tiktok_study_audio as audio
                captured=item.pop('_audioCapture',None)
                if captured is not None:
                    # Do not keep looping the clip while local ASR or Qwen
                    # works. The transient returned speech is never a note.
                    self.check()
                    item['audio']=audio.transcribe(captured,Path.home()/'.local/share/biome-room/auxiliary-speech/v1.9.6',self.check)
                yield item
            if return_error:raise return_error
        if incomplete:
            raise StudyUnavailable('One or more items could not be fully observed')

