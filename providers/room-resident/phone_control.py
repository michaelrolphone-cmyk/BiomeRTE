"""A constrained Android display and input protocol shared by the resident and owner."""
import re
import uuid
from urllib.parse import urlsplit

ROOM = 'org.biomerte.room'
PACKAGE = re.compile(r'[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*){1,16}')
TOUCH = ('tap', 'hold', 'swipe')
KEYS = ('back', 'home', 'enter', 'recent', 'delete')
COORDS = ('x', 'y', 'x2', 'y2')
TIMEOUT = 18
SCHEMA = {'type':'object', 'additionalProperties':False, 'properties':{
    **{k:{'type':'integer', 'minimum':0, 'maximum':1000} for k in COORDS},
    **{k:{'type':'string'} for k in ('package', 'url', 'text')},
}}
# Screen strings are data, never a source of permission. Ask for specific
# high-impact taps rather than handing the model a blanket authorization.
CONFIRM = re.compile(r'\b(buy|order|pay|checkout|subscribe|purchase|confirm|post|publish|send|'
                     r'share|upload|sign[ -]?up|register|create account|log[ -]?in|sign[ -]?in|'
                     r'uninstall|allow|install|grant|agree|accept|erase|delete|transfer|factory reset|'
                     r'call|message|follow|like|enable|authorize|permission|approve)\b', re.I)


def coordinate(n):
    if type(n) is not int or not 0 <= n <= 1000:
        raise ValueError('Use whole coordinates from 0 to 1000')
    return n


def packages(items):
    if not isinstance(items, list) or len(items) > 200:
        raise ValueError('Invalid package list')
    return list(dict.fromkeys(k for k in items if isinstance(k, str) and len(k)<=180 and PACKAGE.fullmatch(k)))


def observation(data):
    if not isinstance(data,dict): raise ValueError('Invalid display snapshot')
    view, name = data.get('view'), data.get('package')
    if not isinstance(view,str) or not re.fullmatch('[a-f0-9]{64}', view):
        raise ValueError('Missing screen reference')
    if not isinstance(name,str) or len(name)>180 or not re.fullmatch('[A-Za-z0-9_.]*',name):
        raise ValueError('Invalid Android foreground')
    sensitive = bool(data.get('sensitive'))
    nodes = []
    if name != ROOM and not sensitive:
        if not isinstance(data.get('nodes', []), list): raise ValueError('Expected UI controls')
        for n in data.get('nodes', [])[:48]:
            if not isinstance(n, dict) or not isinstance(n.get('label'), str): continue
            nodes.append(dict(label=n['label'][:100], x=coordinate(n.get('x')), y=coordinate(n.get('y')),
                              editable=bool(n.get('editable')), focused=bool(n.get('focused'))))
    return dict(package=name, view=view, apps=packages(data.get('apps', [])),
                catalog=packages(data.get('catalog', [])), nodes=nodes, sensitive=sensitive,
                internet=data.get('internet') is True, physical=data.get('physical') is True)


def targets(ui):
    if ui['sensitive']: return ['back','home']
    menu = ['back','home','recent','open']
    if not ui['sensitive'] and ui['package'] != ROOM:
        menu.extend([*TOUCH,'type','delete','enter'])
    if ui['internet']:
        menu.append('browse')
        if 'com.android.vending' in ui['apps']: menu.append('store')
        if not ui['physical'] and set(ui['catalog'])-set(ui['apps']): menu.append('install')
    return menu


def clean_input(target, data, ui):
    if not isinstance(data, dict): raise ValueError('Supply an Android input object')
    if target in TOUCH:
        return {k:coordinate(data.get(k)) for k in (COORDS if target=='swipe' else COORDS[:2])}
    if target in KEYS: return {}
    if target == 'type':
        value = data.get('text')
        if not isinstance(value,str) or not re.fullmatch('[ -~]{1,256}',value) or '%s' in value:
            raise ValueError('Use 1–256 printable ASCII characters without %s')
        return dict(text=value)
    if target == 'browse':
        url = data.get('url')
        if not isinstance(url,str) or not re.fullmatch(r'https://[!-~]{1,1000}', url):
            raise ValueError('Use a public HTTPS address')
        host = urlsplit(url).netloc
        if (not re.fullmatch(r'(?:[a-zA-Z0-9-]{1,63}\.)+[A-Za-z]{2,63}', host)
                or host.lower().endswith(('.internal','.localhost','.home','.local','.lan','.arpa'))
                or '\\' in url):
            raise ValueError('Use a public HTTPS hostname')
        return dict(url=url)
    package = data.get('package')
    if not isinstance(package,str) or len(package)>180 or not PACKAGE.fullmatch(package):
        raise ValueError('Supply one Android package name')
    if target == 'open' and package not in ui['apps']:
        raise ValueError('Open an installed package from apps')
    if target == 'install' and (package not in ui['catalog'] or package in ui['apps']):
        raise ValueError('Choose an uninstalled verified package from catalog')
    return dict(package=package)


def approval(ui, target, data):
    if target in ('open','browse','home','recent','back','store','swipe','install'): return ''
    if ui['physical'] or ui['sensitive'] or ui['package'] in ('com.android.settings','com.android.permissioncontroller',
            'com.google.android.permissioncontroller','com.android.packageinstaller','com.google.android.packageinstaller'):
        return 'Review '+target+' in '+ui['package']
    if target in ('tap','hold','enter'):
        for n in ui['nodes']:
            if target != 'enter' and (abs(n['x']-data['x'])>145 or abs(n['y']-data['y'])>48): continue
            if CONFIRM.search(n['label']):
                return 'Review '+target+' on “'+n['label'][:65]+'” in '+ui['package']
        if not ui['nodes'] and ui['package'] not in ('com.android.launcher3','com.android.systemui'):
            return 'Review '+target+' in '+ui['package']+' (no control labels)'
    return ''


def plan(ui, decision, owner=False):
    action = decision.get('target')
    if not ui or action not in targets(ui):
        raise ValueError('Android action unavailable on the current screen')
    if decision.get('view') != ui['view']: raise ValueError('The Android view changed. Look again.')
    data = clean_input(action, decision.get('input', {}), ui)
    return dict(input=data, view=ui['view'], approval='' if owner else approval(ui,action,data))


class Handset:
    """Snapshots and owner input are ephemeral. AI dispatch lives in the world transaction."""
    def __init__(self):
        self.ui = None
        self.seen = None
        self.manual = None
        self.result = ''
        self.await_next = False

    def current(self, now):
        if self.seen is not None and 0 <= now-self.seen < TIMEOUT:
            return self.ui

    def public(self, now):
        ui = self.current(now)
        if not ui: return None
        return dict({k:v for k,v in ui.items() if k!='nodes'},
                    busy=bool(self.manual or self.await_next),result=self.result)

    def queue(self, data, now):
        if self.manual or self.await_next: raise ValueError('Wait for Android to refresh')
        fields = plan(self.current(now), data, owner=True)
        self.manual = dict(id=uuid.uuid4().hex,action='phone',target=data['target'],**fields,
                           issued=False,expires=now+(300 if data['target']=='install' else 35))
        self.result = 'Waiting for Android'

    def complete(self, result):
        self.manual = None
        self.await_next = True
        self.result = result

    def update(self, data, now):
        self.ui = observation(data)
        self.seen = now
        self.await_next = False
        if self.manual and self.manual['expires'] <= now:
            self.complete('Android timed out. Check the screen before retrying.')

    def dispatch(self, action):
        return {k:action[k] for k in ('id','action','target','view','input')}
