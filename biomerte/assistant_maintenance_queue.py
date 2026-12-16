"""Translate an authenticated maintenance review into enrolled native work."""
import re

from . import assistant_backlog, knowledge, work
from .api import op
from .decisions import operator
from .delegation_evidence import principal
from .store import Fault, digest, text

REGRESSION = '{regression}'
# The same immutable create_pull_request contract used by enrolled coding tasks.
PR_SCHEMA_DIGEST = '3353f20b6d72b4687cb2d88a7f2412fb0c7d7ae5b7acef5f5fc10f26959729b4'


def safe_components(path):
    return (isinstance(path, str) and 0 < len(path) <= 240
            and all(re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', part) for part in path.split('/')))


def validate_profile(tx, project, profile):
    if not isinstance(profile, dict) or set(profile) != {'base_branch', 'test_dir', 'parent', 'recipe'}:
        raise Fault('Each enrolled project requires a base branch, test directory, parent and test recipe')
    branch = profile['base_branch']
    if (not safe_components(branch) or '..' in branch or branch.endswith('.')
            or any(part.endswith('.lock') for part in branch.split('/'))):
        raise Fault('Invalid base branch for ' + project)
    if not safe_components(profile['test_dir']):
        raise Fault('Use a relative repository test directory')
    parent = profile['parent']
    if not isinstance(parent, str):
        raise Fault('Invalid parent workflow')
    if parent:
        workflow = tx.need('work', parent)
        if workflow['kind'] != 'workflow' or workflow['state'] == 'accepted':
            raise Fault('Enroll an unfinished native parent workflow')
    recipe = profile['recipe']
    if not isinstance(recipe, dict) or set(recipe) != {'commands'}:
        raise Fault('Supply a test recipe containing command argument arrays')
    commands = recipe['commands']
    if not isinstance(commands, list) or not 1 <= len(commands) <= 32:
        raise Fault('Supply between one and 32 validation commands')
    for argv in commands:
        if not isinstance(argv, list) or not 1 <= len(argv) <= 64:
            raise Fault('Each validation command requires an argument array')
        for arg in argv:
            if not isinstance(arg, str) or not arg or len(arg) > 2048 or '\0' in arg:
                raise Fault('Invalid validation command argument')
            if ('{' in arg or '}' in arg) and arg != REGRESSION:
                raise Fault('Only a whole {regression} argument can vary per finding')
        if REGRESSION in argv and argv != ['python3', REGRESSION]:
            raise Fault('Use python3 with one repository regression path')


def owner_gateway(tx, ctx, actor, owner):
    if not ctx.app.controller_runtime and actor == owner:
        return True
    return (actor in ctx.app.controller_operator_actors
            and ctx.app.controller_actor_aliases.get(actor, actor) == owner
            and tx.get('peers', actor, {}).get('enabled') is True)


@op('assistant.enroll_quality', 'id:str projects:obj reviewer_principal?:str')
def enroll(tx, ctx, id, projects, reviewer_principal=''):
    """Authorize code-quality discovery and issue-specific validation on enrolled repositories."""
    operator(ctx)
    backlog = tx.need('assistant_backlog_policies', id)
    if backlog['owner'] != ctx.actor or backlog['authority'] != ctx.app.node:
        raise Fault('Quality enrollment requires the current backlog owner', 403)
    if not set(projects) <= set(backlog['projects']):
        raise Fault('Discovery projects must already be enrolled for coding', 403)
    for project, profile in projects.items():
        validate_profile(tx, project, profile)
    reviewer = reviewer_principal or principal(ctx)
    if projects and not owner_gateway(tx, ctx, reviewer, backlog['owner']):
        raise Fault('Supply the enabled, owner-bound ChatGPT gateway principal', 403)
    policy = {'id': id, 'owner': ctx.actor, 'authority': ctx.app.node, 'reviewer_principal': reviewer,
              'backlog_revision': backlog['revision'], 'projects': projects}
    previous = tx.get('assistant_quality_policies', id, {})
    if all(previous.get(k) == v for k, v in policy.items()):
        return previous
    policy['revision'] = digest([policy, previous.get('revision')])
    tx.put('assistant_quality_policies', id, policy)
    tx.emit('assistant.quality.enrolled', {'id': id, 'revision': policy['revision']})
    return policy


def quality_projects(tx, responsibility_id):
    policy = tx.get('assistant_quality_policies', responsibility_id)
    backlog = tx.get('assistant_backlog_policies', responsibility_id)
    if (not policy or not backlog or policy['backlog_revision'] != backlog['revision']
            or policy['owner'] != backlog['owner'] or policy['authority'] != backlog['authority']):
        return {}
    return policy['projects']


def fingerprint(finding):
    """Identify the same source issue across runs, model summaries and relocated lines."""
    anchor = text(finding.get('anchor'), 'source anchor', 8192).strip()
    neighborhood = finding.get('anchor_context') or [anchor]
    return digest([finding[key] for key in ('responsibility_id', 'project', 'base_branch', 'category', 'path')]
                  + [anchor, [line.strip() for line in neighborhood]])


def revision_key(finding):
    return digest([fingerprint(finding), finding['commit'], finding['policy_revision']])


def review_history(tx, finding):
    """Queued work survives new commits. Dismissals expire on source or enrollment change."""
    categories = [finding['category']]
    if finding.get('verification_mode') == 'local_proof':
        categories.extend(('correctness', 'documentation', 'performance', 'unclassified'))
    for category in dict.fromkeys(categories):
        keyed = dict(finding, category=category)
        previous = (tx.get('assistant_quality_queue', fingerprint(keyed))
                    or tx.get('assistant_quality_decisions', revision_key(keyed)))
        if previous:
            return previous


def commands_for(profile, path):
    commands = profile['recipe']['commands']
    if any(REGRESSION in argv for argv in commands):
        if (not safe_components(path) or not path.startswith(profile['test_dir'] + '/')
                or not path.endswith('.py')):
            raise Fault('The reviewer must identify a Python check inside the enrolled test directory')
    elif path:
        raise Fault('This enrolled recipe has no variable test path')
    return [[path if arg == REGRESSION else arg for arg in cmd] for cmd in commands]


def coding_task(tx, finding, review, profile, task_id):
    from .assistant_support import configuration
    title = text(review.get('title'), 'remediation task title', 250)
    criteria = review.get('criteria')
    if not isinstance(criteria, list) or not 1 <= len(criteria) <= 12:
        raise Fault('Supply one to twelve observable acceptance criteria')
    for criterion in criteria:
        text(criterion, 'acceptance criterion', 2000)
    project, commit = finding['project'], finding['commit']
    location = f"{finding['path']}:{finding['line']}"
    citations = finding.get('citations', []) + finding.get('proof_citations', [])
    references = list(dict.fromkeys(f"{c['path']}:{c['line']}" for c in citations))
    reviewer = ('Local verification' if finding.get('review_basis') == 'verified by selected local model'
                else 'Independent verification')
    description = (f"{title}\n\n{project}@{commit} ({location})\n"
                   f"Observed: {finding['observation']}\nImpact: {finding['impact']}\n"
                   f"Context: {finding['analysis']}\n{reviewer}: {review['evidence']}")
    # Native backlog admission supplies the full criteria separately on every coding turn.
    if references:
        description += '\nSource references: ' + ', '.join(references)
    branch = 'biome/' + task_id
    return {'goal': {'description': description},
            'workspace_request': {'template': configuration(tx)['workspace_template'], 'name': 'source'},
            'source_request': {'url': f'https://github.com/{project}.git', 'project': project,
                               'base_commit': commit, 'branch': branch},
            'build_test_recipe': {'commands': commands_for(profile, review['test_path'])},
            'git_mcp_request': {'tool': 'create_pull_request', 'schema_digest': PR_SCHEMA_DIGEST,
                                'arguments': {'project': project, 'head': branch, 'base': profile['base_branch'],
                                              'title': title, 'draft': True,
                                              'body': f"Resolves {task_id}, identified in {location} at {commit}."}}}


def queue_work(tx, ctx, finding, review, profile, backlog, provenance):
    key = fingerprint(finding)
    task_id = 'quality-' + key[:32]
    task_doc = 'assistant.task.' + task_id
    evidence_doc = 'assistant.finding.' + task_id
    if (tx.get('work', task_id) or tx.get('documents', task_doc)
            or tx.get('documents', evidence_doc)):
        raise Fault('A native work or document ID already exists without a matching queue receipt', 409)
    body = coding_task(tx, finding, review, profile, task_id)
    assistant_backlog.validate_input(tx, backlog, {'criteria': review['criteria']}, body)
    evidence = knowledge.put(tx, ctx, evidence_doc, {'finding': finding, 'decision': review,
                                                     **provenance}, type='context')
    evidence_pin = evidence_doc + '@' + evidence['rev']
    revision = knowledge.put(tx, ctx, task_doc, body, links=[evidence_pin])
    item = work.create(tx, ctx, 'task', review['title'], id=task_id, parent=profile['parent'],
                       criteria=review['criteria'], context=[task_doc + '@' + revision['rev'], evidence_pin])
    item = work.update(tx, ctx, task_id, item['revision'], {'assigned': finding['responsibility_id']})
    assistant_backlog.input_revision(tx, backlog, item)
    receipt = {'state': 'queued', 'task_id': task_id, 'input_revision': revision['rev'],
               'finding_id': finding['id'], **{k: provenance[k] for k in
               ('delegation_id', 'proof_operation') if k in provenance}}
    tx.put('assistant_quality_queue', key, receipt)
    tx.emit('assistant.quality.queued', receipt)
    return receipt


def reviewer_authorized(tx, ctx, wait, policy):
    actor = wait.get('claim_actor')
    if not actor:
        return False
    if actor == policy.get('reviewer_principal') and owner_gateway(tx, ctx, actor, policy['owner']):
        return True
    peer = tx.get('peers', actor, {})
    return (wait.get('worker_actor') == actor and peer.get('enabled')
            and 'delegation.target:chatgpt' in peer.get('scopes', []))


def authorized_finding(tx, ctx, frame, role):
    backlog = tx.need('assistant_backlog_policies', role)
    policy = tx.need('assistant_quality_policies', role)
    finding = tx.need('assistant_quality_findings', frame['finding_id'])
    profile = quality_projects(tx, role).get(finding['project'])
    if (not profile or ctx.actor != policy['owner'] or ctx.app.node != policy['authority']
            or ctx.scope != 'site' or finding['responsibility_id'] != role
            or finding['cycle_id'] != frame['cycle_id'] or finding['run_id'] != ctx.workflow['run_id']
            or finding['id'] != frame['finding_id'] or finding != frame.get('review_context')
            or finding['base_branch'] != profile['base_branch']
            or finding['backlog_revision'] != backlog['revision'] or finding['policy_revision'] != policy['revision']):
        raise Fault('Quality finding, live coding enrollment or execution owner changed', 409)
    return finding, profile, backlog, policy


def record_decision(tx, ctx, frame, review, role):
    finding, profile, backlog, policy = authorized_finding(tx, ctx, frame, role)
    wait = tx.need('waits', text(review.get('delegation_id'), 'delegation ID'))
    if (wait['kind'] != 'delegate' or wait.get('to') != 'chatgpt' or wait.get('state') != 'answered'
            or wait.get('run') != finding['run_id'] or wait.get('activity') != 'verify_finding'
            or wait.get('workflow') != 'assistant.quality_scan' or not wait.get('claimant')
            or not reviewer_authorized(tx, ctx, wait, policy)
            or wait.get('answer') != review or wait.get('context') != finding):
        raise Fault('The original, claimed ChatGPT verification is required to disposition a finding', 403)
    if review.get('candidate_id') != finding['id'] or review.get('revision') != finding['commit']:
        raise Fault('The review must verify the exact source finding', 409)
    if finding.get('verification_mode') == 'local_proof' and review.get('category'):
        finding = dict(finding, category=review['category'])
    if finding['category'] not in ('correctness', 'performance', 'documentation') and not (
            finding.get('verification_mode') == 'local_proof' and review.get('decision') != 'queue'):
        raise Fault('The review must classify the source finding', 409)
    text(review.get('evidence'), 'independent verification evidence', 8000)
    decision = review.get('decision')
    if decision not in ('queue', 'dismiss', 'insufficient'):
        raise Fault('Unknown ChatGPT discovery verdict')
    old = tx.get('assistant_quality_reviews', wait['id'])
    if old:
        return old['receipt']
    prior = review_history(tx, finding)
    receipt = {'state': decision, 'task_id': '', 'finding_id': finding['id'], 'delegation_id': wait['id']}
    if prior and prior.get('task_id'):
        receipt.update(state='duplicate', task_id=prior['task_id'])
    elif prior and finding.get('verification_mode') == 'local_proof':
        receipt.update(state='already_reviewed')
    elif decision == 'queue':
        receipt = queue_work(tx, ctx, finding, review, profile, backlog,
                             {'delegation_id': wait['id'], 'claimant': wait['claimant'], 'claim_actor': wait['claim_actor']})
    else:
        tx.put('assistant_quality_decisions', revision_key(finding), receipt)
    tx.put('assistant_quality_reviews', wait['id'], {'receipt': receipt, 'decision': review,
                              'claimant': wait['claimant'], 'claim_actor': wait['claim_actor']})
    return receipt


@op('assistant.maintenance_queue', 'frame:obj review:obj')
def maintenance_queue(tx, ctx, frame, review):
    """Record one authenticated ChatGPT verdict and its atomic native backlog effect."""
    from .assistant_maintenance import owned_scan
    role = owned_scan(tx, ctx, frame)
    return record_decision(tx, ctx, frame, review, role['id'])
