"""Bind owner teaching to installed packages, independently of one-shot tasks."""
import re
import phone_control as android
import phone_navigation as nav

SETUP = re.compile(r'\b(?:install|reinstall|uninstall|download|play store|google play)\b', re.I)
TEACH = re.compile(
    r'\b(?:always|whenever|every time|from now on|normally|by default|remember|never|'
    r'i prefer|instead of|you should|you can)\b|'
    r'\b(?:instructions?|rules?|preferences?|tips?|workflow)\s*:|'
    r'\bwhen (?:you |using )|\bto [^,.]{1,75},? (?:tap|press|click|choose|select|swipe)\b', re.I)
APP_LESSON = re.compile(r'\b(?:tap|swipe|click|press|button|menu|tab|app|screen|scroll|select|settings)\b',re.I)
ACTION = re.compile(
    r'^(?:(?:please|now|then|next|ok|okay|can you|could you|i want you to)[, ]+)*'
    r'(?:use|open|launch|go to|set|make|create|find|look up|search|browse|watch|play|'
    r'read|check|change|edit|start|tap|press|select|click|swipe|scroll|log in|sign up|'
    r'fill|complete|configure|explore|try|write|add|save|post|upload|follow|like|comment)\b', re.I)
REFERENCE = re.compile(r'\b(?:it|there|that app|this app|the app|in the application|its)\b', re.I)


def resolve(text, ui, task, previous=''):
    apps = set(ui.get('apps', ())) - {android.ROOM, android.PLAY, *nav.LAUNCHERS}
    current = previous or ui.get('package')
    prior = task.get('package')
    if task.get('status') == 'cancelled' or task.get('viewer'):
        prior = None
    if not prior and task.get('kind') == 'install':
        added = set(task.get('newPackages', ())) & apps
        if len(added) == 1:
            prior = added.pop()
    # An explicit name wins. Do not guess among multiple matching apps.
    names = {alias: set(nav.APPS[name]) for alias, name in nav.ALIASES.items()}
    for pkg in apps:
        names[pkg.lower()] = {pkg}
        for token in pkg.lower().split('.'):
            if len(token) >= 4 and token not in ('android','google','mobile','apps','client','free','beta','release'):
                names.setdefault(token, set()).add(pkg)
    named = [choices for key, choices in names.items()
             if re.search(r'(?<!\w)' + re.escape(key) + r'(?!\w)', text, re.I)]
    if named:
        match = set.union(*named) & apps
        return (next(iter(match)) if len(match)==1 else ''), True
    if REFERENCE.search(text) and task.get('kind')=='install' and prior in apps:
        return prior, False
    for pkg in (current, prior):
        if pkg in apps:
            return pkg, False
    return '', False


def teach(book, text, package, now):
    # An explicit credential value is not reusable app guidance. This
    # applies only to automatic teaching, never the owner's note editor.
    if re.search(r'\b(?:password|passcode|PIN|verification code)\s*(?:is\s+|[:=]\s*)\S+',text,re.I):
        return False
    if re.match(r'^(?:please )?(?:search|look up|find|type|post|send|write)\b',text,re.I):
        return False
    if not package or not TEACH.search(text) or SETUP.search(text):
        return False
    if re.search(r'\b(?:just once|this time|right now|today only)\b',text,re.I):
        return False
    try:
        text = ' '.join(text.split())
        title = 'App guide · ' + package[:64]
        old = book.db.execute("""SELECT id FROM vault_notes JOIN app_guides ON note_id=id
            WHERE package=? AND body=? AND archived=0""",(package,text)).fetchone()
        if not old:
            note = book._write(title,text,'skill',now,links=[],owner=True)
            book.db.execute('INSERT INTO app_guides VALUES(?,?)',(note,package))
    except ValueError:
        # Private or oversized content cannot become a durable instruction.
        pass
    return True


def guidance(book, package):
    if not package:
        return []
    return [body for body, in book.db.execute("""SELECT body FROM vault_notes
        JOIN app_guides ON note_id=id WHERE package=? AND archived=0
        ORDER BY stamp DESC,id DESC LIMIT 6""",(package,))]


def focus(observation):
    task = observation['phoneTask']
    observation['conversation'] = [m for m in observation.get('conversation',[])
        if m.get('from')=='owner' and m.get('id')==task.get('request') and task.get('request')]
    observation['intent'] = task.get('goal','')
    observation['last'] = task.get('step','')
    observation['memories'] = [n for n in observation.get('memories',[])
        if not SETUP.search(str(n.get('note',''))+' '+str(n.get('title','')))][:4]
