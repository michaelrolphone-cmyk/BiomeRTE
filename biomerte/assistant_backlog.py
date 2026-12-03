"""Owner enrollment and exact native work binding for unattended coding episodes."""
import copy
import re

from . import assistant_workspaces
from .api import op
from .decisions import operator
from .store import Fault, digest

CODING_FIELDS = ('goal', 'workspace_request', 'source_request', 'build_test_recipe', 'git_mcp_request')
OPTIONAL_FIELDS = {'verification_action', 'verification_probes'}


@op('assistant.enroll_backlog', 'id:str projects:list')
def enroll(tx, ctx, id, projects):
    """Run assigned, owner-pinned coding work for these GitHub repositories."""
    operator(ctx)
    tx.need('assistant_responsibilities', id)
    if not all(isinstance(p, str) and re.fullmatch(r'[A-Za-z0-9-]+/[A-Za-z0-9_.-]+', p)
               and p.split('/')[1] not in ('.', '..') for p in projects):
        raise Fault('Supply GitHub owner/repository identifiers')
    policy = {'id': id, 'projects': sorted(set(projects)), 'owner': ctx.actor,
              'authority': ctx.app.node}
    previous = tx.get('assistant_backlog_policies', id, {})
    if all(previous.get(k) == v for k, v in policy.items()):
        return previous
    policy['revision'] = digest([policy, previous.get('revision')])
    tx.put('assistant_backlog_policies', id, policy)
    tx.emit('assistant.backlog.enrolled', {'id': id, 'revision': policy['revision']})
    return policy


def input_revision(tx, policy, item):
    key = 'assistant.task.' + item['id']
    document = tx.need('documents', key)
    heads = document['heads']
    pins = [ref for ref in item['context'] if isinstance(ref, str) and ref.startswith(key+'@')]
    if len(heads) != 1 or pins != [key+'@'+heads[0]]:
        raise Fault('Assigned work must pin the single current task input revision', 409)
    revision = tx.need('revisions', heads[0])
    if (revision['key'] != key or revision['author'] != policy['owner']
            or not revision['writer'].startswith(policy['authority'] + ':site:')):
        raise Fault('The enrolled owner must supply the pinned task input', 403)
    return revision


def validate_input(tx, policy, item, body):
    from .assistant_support import configuration
    if not isinstance(body, dict) or not set(CODING_FIELDS) <= set(body) or set(body)-set(CODING_FIELDS)-OPTIONAL_FIELDS:
        raise Fault('Enrolled coding tasks require an explicit goal, workspace, source, test recipe and draft PR')
    cfg = configuration(tx)
    source = assistant_workspaces.source_request(body, cfg)
    template = body['workspace_request'].get('template', cfg['workspace_template'])
    if (not source['url'].startswith('https://github.com/')
            or source['project'] not in policy['projects'] or template not in cfg['workspace_templates']):
        raise Fault('Task repository or workspace template is outside the enrolled scope', 403)
    commands = body['build_test_recipe'].get('commands')
    if (not item['criteria'] or not body['goal'].get('description') or not commands
            or not isinstance(commands, list)
            or not all(isinstance(c, list) and c and all(isinstance(arg, str) for arg in c) for c in commands)):
        raise Fault('Coding tasks require acceptance criteria and executable test arguments')
    pr = body['git_mcp_request']
    args = pr.get('arguments', {})
    if (pr.get('tool') != 'create_pull_request' or args.get('draft') is not True
            or args.get('project') != source['project'] or args.get('head') != source['branch']
            or not args.get('base') or not pr.get('schema_digest')):
        raise Fault('Bind a draft PR to the enrolled project and dedicated output branch', 403)


def binding(policy, item, revision):
    return {'task_id': item['id'], 'input_revision': revision['rev'],
            'criteria_digest': digest(item['criteria']), 'policy_revision': policy['revision']}


@op('assistant.backlog_mode', 'frame:obj', False)
def mode(tx, ctx, frame):
    """Select the BPMN dispatch path from the actual responsibility enrollment."""
    from .assistant_support import wf_context
    f = wf_context(ctx, frame)
    return {'enrolled': bool(tx.get('assistant_backlog_policies', f.get('responsibility_id', '')))}


@op('assistant.backlog_start', 'frame:obj')
def start(tx, ctx, frame):
    """Admit only the durable dispatch reserved by this responsibility's cycle."""
    from .assistant_support import episode_start, outcome, wf_context
    f = wf_context(ctx, frame)
    role = f['responsibility_id']
    policy = tx.need('assistant_backlog_policies', role)
    task = f['assignment']['id']
    background_id = digest([f['cycle_id'], 'lifecycle.dispatch'])
    background = tx.need('assistant_background', background_id)
    if (ctx.workflow['name'] != 'assistant.dispatch' or background['run_id'] != ctx.workflow['run_id']
            or background['responsibility_id'] != role or background['state'] != 'running'):
        raise Fault('Coding admission requires the actual native backlog dispatch', 403)
    old = tx.get('assistant_episodes', f['episode_id'])
    if old:
        if old['task_id'] != task or old['responsibility_id'] != role or old['epoch'] != f['owner_epoch']:
            raise Fault('Episode already bound to another assignment', 409)
        return outcome(f, data=old)
    item = tx.need('work', task)
    if item['kind'] != 'task' or item['assigned'] != role or item['state'] != 'open':
        raise Fault('Coding work must be open and assigned to the enrolled responsibility', 409)
    if any(tx.need('work', dep)['state'] != 'accepted'
           for dep in item['dependencies'] + item.get('sequence_dependencies', [])):
        raise Fault('Assigned work has an unfinished prerequisite', 409)
    revision = input_revision(tx, policy, item)
    validate_input(tx, policy, item, revision['body'])
    # An episode receives only the task's own state. A previous cycle's operations,
    # estimates and business proposals must not become coding authority or context.
    episode_frame = {key: copy.deepcopy(f[key]) for key in
                     ('cycle_id', 'responsibility_id', 'owner_epoch', 'episode_id', 'goal')}
    episode_frame.update(assignment=copy.deepcopy(item), backlog_binding=binding(policy, item, revision))
    definition = {'id': f['episode_id'], 'responsibility_id': role, 'owner_epoch': f['owner_epoch'],
                  'task_id': item['id'], 'frame': episode_frame}
    row = episode_start(tx, ctx, definition, enrolled=True)
    return outcome(f, data=row)


def bound_input(tx, ctx, frame):
    """Return trusted inputs only inside the admitted episode's pinned call tree."""
    from .assistant_support import validate_owner
    role = frame['responsibility_id']
    responsibility = tx.need('assistant_responsibilities', role)
    validate_owner(responsibility, frame)
    if responsibility['desired'] != 'run':
        raise Fault('The coding responsibility is paused', 409)
    policy = tx.need('assistant_backlog_policies', role)
    episode = tx.need('assistant_episodes', frame['episode_id'])
    current = getattr(ctx, 'workflow', None)
    if not current:
        raise Fault('A native coding episode is required', 403)
    run = tx.need('runs', current['run_id'])
    if run['rev'] != current['revision'] or run['name'] != current['name'] or run['state'] != 'running':
        raise Fault('The native coding run has changed', 409)
    while run.get('parent'):
        run = tx.need('runs', run['parent'])
    if (run['id'] != episode['run_id'] or run['state'] != 'running' or run['task'] != episode['task_id']
            or episode['state'] != 'running' or episode['responsibility_id'] != role
            or episode['epoch'] != responsibility['epoch'] or frame.get('workspace_run_id') != run['id']):
        raise Fault('The executing workflow does not own this native coding episode', 403)
    item = tx.need('work', episode['task_id'])
    assigned = item['assigned'] == role or (item['assigned'] == 'chatgpt' and frame.get('implementation_owner') == 'chatgpt')
    if item['state'] != 'running' or not assigned or run['id'] not in item['attempts']:
        raise Fault('The executing episode no longer owns the native task', 409)
    revision = input_revision(tx, policy, item)
    expected = binding(policy, item, revision)
    if frame.get('backlog_binding') != expected or episode.get('backlog_binding') != expected:
        raise Fault('The assigned task input or its authorization has changed', 409)
    body = revision['body']
    if (any(frame.get(key) != body[key] for key in CODING_FIELDS)
            or frame.get('assignment', {}).get('id') != item['id']
            or frame['assignment'].get('criteria') != item['criteria']):
        raise Fault('Coding authority requires the exact pinned task context', 403)
    return body
