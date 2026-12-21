"""Resolve a read request against the installed apps and the current safe UI.

Routes are ephemeral. Only the goal, kind and package belong in durable task
state. Each decision still goes through the normal view, approval and receipt
checks. No input is dispatched here.
"""
import re

import phone_control as android


TIKTOK = ('com.zhiliaoapp.musically', 'com.ss.android.ugc.trill')
LAUNCHERS = ('com.android.launcher3', 'com.google.android.apps.nexuslauncher',
             'com.android.launcher', 'com.android.launcher2')
APPS = {
    'TikTok': TIKTOK,
    'Clock': ('com.google.android.deskclock', 'com.android.deskclock'),
    'Settings': ('com.android.settings',),
    'Chrome': ('com.android.chrome',),
    'Firefox': ('org.mozilla.firefox', 'org.mozilla.fennec_fdroid'),
    'Browser': ('com.android.chrome', 'org.mozilla.firefox', 'org.mozilla.fennec_fdroid',
                'com.android.browser'),
    'Play Store': (android.PLAY,),
    'Photos': ('com.google.android.apps.photos', 'com.android.gallery3d'),
    'Files': ('com.google.android.documentsui', 'com.android.documentsui',
              'com.google.android.apps.nbu.files'),
    'Gmail': ('com.google.android.gm',),
    'YouTube': ('com.google.android.youtube',),
    'Calculator': ('com.google.android.calculator', 'com.android.calculator2'),
    'Maps': ('com.google.android.apps.maps',),
    'Calendar': ('com.google.android.calendar', 'com.android.calendar'),
    'Camera': ('com.android.camera2', 'com.google.android.GoogleCamera'),
}
ALIASES = {name.lower(): name for name in APPS}
ALIASES.update({'google chrome': 'Chrome', 'google play': 'Play Store',
                'google play store': 'Play Store', 'google photos': 'Photos',
                'google maps': 'Maps', 'gallery': 'Photos', 'web browser': 'Browser',
                'android settings': 'Settings', 'file manager': 'Files'})
OPEN = r'(?:open|launch|start|switch to|go to|pull up|bring up)'
NAV = rf'(?:{OPEN}|show(?: me)?|check|visit|view|tap)'


def route(text, apps=(), current=''):
    """Only match explicit commands. A partial app match cannot complete a task."""
    if not isinstance(text, str) or len(text) > 500:
        return None
    phrase = ' '.join(text.split()).strip(' .!?')
    phrase = re.sub(r'^(?:please |(?:can|would|could) you (?:please )?|on (?:your |the )?'
                    r'(?:android|phone),? )+', '', phrase, flags=re.I)
    phrase = re.sub(r'(?:,? please| for me| on (?:your |the )?(?:android|phone))$', '', phrase, flags=re.I)
    phrase = re.sub(r'\btik[ -]?tok\b', 'TikTok', phrase, flags=re.I)
    if (re.search(r"\b(?:stop|cancel|never|not|don['’]?t|instead|without|except)\b", phrase, re.I)
            or re.match(r'(?:why|who|where|what|when|how|did|have|has|are|will you tell|is|do you)\b',
                        phrase, re.I)):
        return None
    lower = phrase.casefold()
    if re.fullmatch(r'(?:(?:go|return|go back) (?:to )?|press |open )?(?:(?:the |your )?'
                    r'(?:android |phone )?)home(?: screen| button)?', lower):
        return dict(goal='Go to the Android home screen', kind='use', package='', mode='home')
    if re.fullmatch(r'(?:go |press |tap )?(?:the |android )?back(?: button| one screen)?', lower):
        return dict(goal='Go back one screen on Android', kind='use', package='', mode='back')

    def target(name, mode, goal, **extra):
        choices = APPS[name]
        package = current if current in choices else next((p for p in choices if p in apps), '')
        if apps and not package:
            return None
        return dict(goal=goal, kind='open' if mode=='open' else 'use', package=package,
                    mode=mode, **extra)

    launch = re.fullmatch(OPEN+r' (?:the |your )?(.+?)(?: app)?', lower)
    if launch:
        key = launch[1]
        if key in ALIASES:
            name = ALIASES[key]
            return target(name, 'open', 'Open '+name)
        # Only launch explicitly named packages present in the launcher list.
        package = next((p for p in apps if p.casefold()==key and android.PACKAGE.fullmatch(p)), '')
        if package:
            return dict(goal='Open Android app', kind='open', package=package, mode='open')

    explicit = bool(re.search(r'\btiktok\b', lower))
    if not explicit and current not in TIKTOK:
        return None
    if re.search(r'\b(?:install|download|uninstall|play store|google play|youtube|chrome|gmail)\b', lower):
        return None
    # Accept both "open TikTok and ..." and "... on TikTok".
    command = re.sub(rf'^(?:{OPEN}|use) (?:the )?TikTok(?: app)?(?:,? and | to |,? then )',
                     '', phrase, flags=re.I)
    command = re.sub(r'^(?:on |in )TikTok,? ', '', command, flags=re.I)
    command = re.sub(r' (?:on|in|to|of) TikTok$', '', command, flags=re.I)
    command = re.sub(r"\bTikTok(?:['’]s)? ", '', command, flags=re.I)
    cmd = command.casefold()

    def tik(mode, goal, **extra):
        return target('TikTok', mode, goal, **extra)

    query = re.fullmatch(r'(?:search(?: TikTok)?(?: for)?|find|look up) (.+)', command, re.I)
    if query:
        value = query[1].strip(' "\'“”')
        if (re.fullmatch(r'[ -~]{1,100}', value) and '%s' not in value
                and value.casefold() not in ('tiktok','for')
                and not re.search(r'\b(?:then|and|password|passcode|otp|credentials)\b|[;\n]', value, re.I)):
            return tik('search', 'Search TikTok', query=value)
        return None
    if (re.match(rf'(?:{OPEN}|use|set|set ?up|change|create|choose|pick|edit|update|customize|'
                 r'finish|make|fill|complete|add|get|on|in|i want you to|i need you to)\b', lower)
            and re.search(r'\b(?:profile|user ?name|bio|display name)\b', lower)
            and re.search(r'\b(?:set ?up|setup|set|change|create|choose|pick|edit|update|'
                          r'customize|finish|make|fill (?:in|out)|complete|add)\b', lower)
            and not re.search(r'\b(?:delete|erase|remove|report|block|search|find|lookup)\b', lower)):
        return tik('profile_setup', 'Set up TikTok profile')
    tab = re.fullmatch(NAV+r' (?:the |my |your )?(home|following|for you|friends|inbox|profile|search)'
                        r'(?: tab| page| feed| screen)?', cmd)
    if tab:
        name = tab[1].title()
        return tik('tab', 'Open TikTok '+name, tab=name)
    if re.fullmatch(r'(?:scroll|swipe)(?: up| down| through)?(?: tiktok| (?:the )?(?:feed|videos?))?'
                    r'|(?:(?:show(?: me)?|go to|watch|play) )?(?:the )?(?:next|previous) video', cmd):
        reverse = bool(re.search(r'previous|swipe down|scroll up', cmd))
        return tik('swipe', 'Previous TikTok video' if reverse else 'Next TikTok video', reverse=reverse)
    if re.fullmatch(r'(?:watch|browse|view|play|explore)(?: (?:some |the |a )?(?:tiktok|videos?|feed))?'
                    r'|(?:open|show(?: me)?) (?:the )?feed', cmd):
        return tik('feed', 'View the TikTok video feed')
    start = re.fullmatch(NAV+r' (?:the )?(create|upload|media picker|post composer|composer|camera)'
                         r'(?: tab| page| screen| button)?', cmd)
    if start:
        mode = 'upload' if start[1] in ('upload','media picker') else 'create'
        return tik(mode, 'Open TikTok '+mode, navigation=True)
    if explicit and re.fullmatch(r'(?:post|upload|create|make|record) (?:a |the |your |my |new |latest )*'
                                 r'(?:video|clip|photo|picture|selfie|post)', cmd):
        mode = 'upload' if cmd.startswith(('post','upload')) else 'create'
        return tik(mode, 'Prepare TikTok '+mode, navigation=False)
    if explicit and re.match(rf'^(?:{NAV}|use|watch|scroll|swipe|browse)\b', lower):
        return tik('use', 'Use TikTok')
    return None


def editing_profile(ui):
    """Hand off possible editors. The caller must still verify the actual field."""
    if not ui or ui.get('sensitive') or ui.get('package') not in TIKTOK:
        return False
    nodes = ui.get('nodes', [])
    labels = {_label(n) for n in nodes}
    details = labels & {'name','username','user name','bio','nickname','display name'}
    return bool(any(n.get('focused') and n.get('editable') for n in nodes) or
                ('edit profile' in labels and
                 (len(details)>=2 or any(n.get('editable') for n in nodes))) or
                (labels.intersection({'change photo','edit photo or avatar'}) and 'username' in labels) or
                {'name','username','bio'}<=labels or
                (details and any(n.get('editable') for n in nodes) and 'save' in labels))


def _action(verb, intent, **data):
    return dict(action='phone', target=verb, input=data, intent=intent, text='')


def _result(node, task):
    label = node and node.get('label')
    if task.get('attempts') and label and 1 <= len(label) <= 90 and label == label.strip():
        return dict(action='phone_result', target='complete', task={'evidence':label},
                    intent='Checked the Android screen', text='')


def _label(node):
    return re.sub(r'(?:,? (?:button|tab|selected|\d+ of \d+))+$', '',
                  node['label'].casefold().strip())


def choose(route, ui, task):
    """One grounded step, or defer to the resident when the screen is ambiguous."""
    if (not route or not ui or ui.get('sensitive') or ui.get('blocked') or task.get('proof')
            or task.get('checking') or task.get('status','active')!='active'):
        return None
    mode, package = route['mode'], route['package']
    active = ui['package']
    nodes = [n for n in ui.get('nodes',[]) if n.get('label')]
    history = task.get('history') or task.get('recent') or []
    step = task.get('step') or (history[-1] if history else '')
    last = step.partition(' · ')[0]
    changed = step == last+' · screen changed · '+active
    if mode in ('home','back'):
        if not task.get('attempts'):
            return _action(mode, route['goal'])
        if (changed and last==mode and active!=android.ROOM and
                (mode=='back' or active in LAUNCHERS)):
            return _result(next((n for n in nodes if not n.get('editable')), None), task)
        return None
    if not package or (task.get('package') and task['package']!=package):
        return None
    if active!=package:
        if not task.get('attempts') and package in ui.get('apps',()):
            return _action('open', 'Launch the installed app', package=package)
        return None
    if mode=='open' or package not in TIKTOK or not nodes:
        return None

    def find(*names):
        return next((n for n in nodes if _label(n) in names), None)

    def button(names, top=False):
        candidates = [n for n in nodes if not n.get('editable') and _label(n) in names
                      and (n['y'] < 280 if top else n['y'] > 690)]
        direct = [n for n in candidates if n.get('clickable')]
        candidates = direct or candidates
        return candidates[0] if len(candidates)==1 else None

    def tap(node):
        if node and not (last=='tap' and not changed):
            return _action('tap', route['goal'], x=node['x'], y=node['y'])

    fields = [n for n in nodes if n.get('editable')]
    if mode=='search':
        query = route['query']
        value = query.casefold()
        term = next((n for n in nodes if n['y']<280 and n['label'].casefold()==value), None)
        if term and (find('search results','no results found') or
                     (find('top') and find('videos') and find('users','accounts'))):
            return _result(term, task)
        search = button(('search','search tiktok'), top=True)
        if not fields:
            return tap(search) if last not in ('tap','enter','type') else None
        if len(fields)!=1 or fields[0]['y']>=280:
            return None
        field = fields[0]
        if _label(field) not in ('search','search tiktok','search videos','text field',value):
            return None
        # A generic text field can also be a comment or private message.
        # Only enter a query into a positively identified search interface.
        if not search and not _label(field).startswith('search'):
            if term is not field or last!='type':
                return None
        if not field.get('focused'):
            return tap(field) if last not in ('type','enter') else None
        if term is field:
            if last=='enter' or (last=='tap' and any(h.startswith('type · ') for h in history)):
                return None
            return tap(search) if search else _action('enter','Run the TikTok search')
        if not any(h.startswith('type · ') for h in history) and last not in ('type','enter'):
            return _action('type','Enter the requested search terms',text=query)
        return None

    if mode=='tab' and route['tab']=='Search' and fields and _label(fields[0]).startswith('search'):
        return _result(fields[0], task)
    if fields:
        return None
    if mode=='profile_setup':
        if editing_profile(ui):
            return None
        edit = [n for n in nodes if _label(n)=='edit profile']
        if edit:
            if len(edit)==1 and sum(h.startswith('tap · ') for h in history)<2:
                return tap(edit[0])
            return None
        profile = button(('profile',))
        if last!='tap' and profile and not profile.get('selected'):
            return tap(profile)
        return None
    feed = button(('for you','for you page'),top=True)
    home = button(('home',))
    if mode in ('feed','swipe'):
        if not feed:
            return tap(home) if last!='tap' and home and not home.get('selected') else None
        if mode=='feed':
            return _result(feed, task)
        if last=='swipe':
            return _result(feed, task) if changed else None
        if any(h.startswith('swipe · ') for h in history):
            return None
        start, end = (270,740) if route['reverse'] else (740,270)
        return _action('swipe', route['goal'], x=455, y=start, x2=455, y2=end)
    if mode=='tab':
        name = route['tab'].casefold()
        node = button((name,),top=name in ('for you','following','search'))
        if node and (node.get('selected') or re.search(r'\bselected\b',node['label'],re.I)):
            return _result(node,task)
        if name=='profile' and find('edit profile'):
            return _result(find('edit profile'),task)
        if name=='home' and feed and home:
            return _result(feed,task)
        if last!='tap':
            return tap(node)
    if mode in ('create','upload'):
        picker = find('all media','camera roll','recents','select multiple')
        if picker:
            return _result(picker,task) if route['navigation'] and mode=='upload' else None
        upload = button(('upload','gallery'))
        studio = find('add sound','record','flip','effects','sounds')
        if studio and upload:
            if mode=='create':
                return _result(studio,task) if route['navigation'] else None
            return tap(upload) if sum(h.startswith('tap · ') for h in history)<2 else None
        if last!='tap':
            return tap(button(('create','create video','create a video','create post','+')))
    return None
