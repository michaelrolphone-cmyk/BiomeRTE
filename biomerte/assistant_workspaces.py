"""Prepared integration with deployed workspace and Git contracts.

Every external effect uses the existing authorization/capability receipt path.
Workspace identity is owned by the independent episode run, never a short cycle.
"""
import base64, copy, hashlib, json, re
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit
from .store import Fault, digest
from .api import invoke, op

ROOT = Path(__file__).resolve().parent
with (ROOT / 'workspace-contracts.json').open(encoding='utf-8') as stream:
    SCHEMAS = json.load(stream)
with (ROOT / 'assistant_workspace_runner.py').open(encoding='utf-8') as stream:
    RUNNER = stream.read()
SOURCE_FILE = (ROOT / 'assistant_source_file.py').read_text(encoding='utf-8')

def owner_run(f):
    return f.get('workspace_run_id') or f['_runtime']['run_id']

def bind_owner(tx,ctx,f):
    current=ctx.workflow['run_id']; row=tx.get('runs',current)
    while row and row.get('parent') and not row['parent'].startswith('action:'):
        current=row['parent'];row=tx.need('runs',current)
    if f.get('workspace') and f.get('workspace_run_id') and f['workspace_run_id']!=current:
        raise Fault('Workspace owner is not the current root episode')
    f['workspace_run_id']=current
    return f

def decode(tx, ctx, raw):
    if raw.get('ok') is False: raise Fault('Provider business result failed')
    data = raw.get('result', raw)
    if 'artifact' in data:
        manifest = data['artifact']; parts = []
        for chunk in manifest['chunks']:
            value = invoke(tx, ctx, 'artifact.get', {'sha256': chunk['sha256']})
            part = base64.b64decode(value['data'], validate=True)
            if len(part) != chunk['size'] or hashlib.sha256(part).hexdigest() != chunk['sha256']: raise Fault('Artifact chunk mismatch')
            parts.append(part)
        encoded = b''.join(parts)
        if len(encoded) != manifest['size'] or hashlib.sha256(encoded).hexdigest() != manifest['sha256']: raise Fault('Artifact digest mismatch')
        data = json.loads(encoded.decode('utf-8'))
    return data

def compact_source(tx, ctx, evidence):
    encoded=evidence.pop('patch_base64',None)
    if encoded is None:return evidence
    patch=base64.b64decode(encoded,validate=True)
    chunks=[]
    for offset in range(0,len(patch),131072):
        chunk=base64.b64encode(patch[offset:offset+131072]).decode()
        chunks.append(invoke(tx,ctx,'artifact.put',{'data':chunk}))
    evidence['patch']={'base_commit':evidence['base_commit'],'tree':evidence['source_files']['git_tree'],
        'sha256':hashlib.sha256(patch).hexdigest(),'bytes':len(patch),'chunks':chunks,
        'preview':patch[:1800].decode(errors='replace')}
    return evidence


def descriptor(f):
    w = f.get('workspace', {})
    if not all(k in w for k in ('id','resource','run_id','generation','state')): raise Fault('Workspace receipt required')
    if w['run_id'] != owner_run(f): raise Fault('Workspace belongs to a different episode run')
    return w

def access(f):
    w = descriptor(f)
    if w['state'] != 'active' or not w.get('holder'): raise Fault('Acquire the workspace before use')
    return {k: w[v] for k,v in [('workspace_id','id'),('holder','holder'),('generation','generation')]}

def action(f, operation, arguments):
    from . import assistant_support as a
    a.validate_response(arguments, SCHEMAS[operation])
    return {'contract':'workspace.'+operation+':1','resource':descriptor(f)['resource'],'inputs':{'arguments':arguments}}

def guarded_edit(f, proposed):
    if proposed['contract'] not in ('workspace.exec:1','workspace.git:1','workspace.file.write:1'): raise Fault('Coding edits must use the run workspace')
    expected = access(f); given = proposed['inputs'].get('arguments', {})
    if proposed['resource'] != descriptor(f)['resource'] or any(given.get(k) != v for k,v in expected.items()): raise Fault('Stale workspace generation or holder')
    return proposed

def source_file_request(f):
    """Bind page offsets and expected source identity to the current proposal."""
    proposal = f['turn_action']
    path = PurePosixPath(proposal['path'])
    if (not path.parts or path.is_absolute() or '..' in path.parts
            or any(part.casefold() == '.git' for part in path.parts)):
        raise Fault('Expected a repository-relative source path')
    request = {'path': str(path), 'action': proposal['action']}
    page = f.get('recent_files', {}).get(str(path))
    if not isinstance(page, dict):
        page = {}  # Older persisted frames stored only the first page as text.
    if proposal['action'] == 'read':
        request['offset'] = proposal.get('offset', page.get('next_offset') or 0)
        if type(request['offset']) is not int or request['offset'] < 0:
            raise Fault('Read offset must be a nonnegative byte position')
    elif proposal['action'] == 'replace':
        if not page.get('sha256') or not proposal.get('old_text'):
            raise Fault('Read this file first and supply the exact old text')
        request.update(old_text=proposal['old_text'], content=proposal['content'], sha256=page['sha256'])
    else:
        raise Fault('Unsupported source helper action')
    return request


def source_file_action(f):
    request = source_file_request(f)
    return action(f, 'exec', dict(access(f), cwd='/workspace/source',
                   argv=['python3', '-c', SOURCE_FILE, json.dumps(request, separators=(',', ':'))]))


def runner_action(f, mode='test'):
    recipe = f.get('build_test_recipe', {})
    spec = {'root':'/workspace/source', 'mode':mode,'environment':{k:descriptor(f).get(k) for k in ('id','run_id','resource','generation','template','template_revision','image','platform')}}
    if f.get('source_request',{}).get('base_commit'):
        spec['base_commit']=f['source_request']['base_commit']
    if mode == 'test':
        if not recipe.get('commands'): raise Fault('Explicit build/test recipe required')
        spec['commands'] = recipe['commands']
    elif mode == 'commit':
        if not f.get('tests_passed') or f.get('review', {}).get('recommendation') != 'sign_off' or not (f.get('tested_revision') == f.get('candidate_revision') == f.get('review', {}).get('revision')): raise Fault('Exact tested/reviewed revision required')
        spec.update(expected_revision=f['tested_revision'],message=f['source_request'].get('commit_message','Biome workflow change'))
    return action(f,'exec',dict(access(f),argv=['python3','-c',RUNNER,json.dumps(spec,separators=(',',':'))],cwd='/workspace/source'))

def save_workspace(f, data, resource):
    if data.get('run_id') != owner_run(f): raise Fault('Workspace run mismatch')
    old = f.get('workspace')
    if old and old['id'] != data.get('id'): raise Fault('Workspace identity changed')
    f['workspace'] = dict(data,resource=resource)
    f['workspace_context'] = {k:f['workspace'].get(k) for k in ('id','run_id','resource','holder','generation','state','template','template_revision','platform','checkpoint')}

def review_request_arguments(f, request):
    """Attach the reviewed evidence to the draft PR produced for native work."""
    args = dict(request['arguments'], expected_head_sha=f['publication']['commit'])
    if f.get('backlog_binding'):
        commands = f['test_evidence']['commands']
        evidence = f['review']['criterion_evidence']
        lines = [args.get('body',''), '', '## Workflow verification', '',
                 'Native work item `' + f['backlog_binding']['task_id'] + '`',
                 'Tested source revision `' + f['tested_revision'] + '`',
                 'Published commit `' + args['expected_head_sha'] + '`', '', '### Tests', '']
        for command in commands:
            lines.append('- `' + json.dumps(command['argv'],ensure_ascii=False) + '` exited ' + str(command['exit_code']))
        lines.extend(['', '### ChatGPT criterion review', ''])
        for criterion, finding in evidence.items():
            lines.extend(['- ' + criterion, '  ' + finding])
        args['body'] = '\n'.join(lines)
    return args

def check_backlog_action(f, key, act, cfg, body):
    """Bound native work can use only its own workspace and its reviewed PR."""
    source = source_request(body, cfg)
    resource = cfg['resources']['workspace']
    args = act['inputs'].get('arguments', {})
    root = owner_run(f)
    episode_writer = 'episode-' + root
    delegate_writer = 'chatgpt-' + root
    if key == 'workspace_open.provision':
        request = body.get('workspace_request', {})
        expected = dict(run_id=root, name=request.get('name', 'source'), git_project=source['project'],
                        template=request.get('template', cfg['workspace_template']), auto_suspend=True,
                        resources=request.get('resources', {}))
        valid = act['contract'] == 'workspace.provision:1' and args == expected
    elif key in ('git_publish.catalog', 'git_publish.review_request'):
        resource = cfg['resources']['git']
        publication = f['publication']
        valid = publication.get('verified') and publication.get('source_revision') == f['tested_revision']
        if key == 'git_publish.catalog':
            valid = valid and act['contract'] == 'git.mcp.tools:1' and not args
        else:
            request = body['git_mcp_request']
            expected = review_request_arguments(f, request)
            valid = (valid and act['contract'] == 'git.mcp.call:1' and request['tool'] == 'create_pull_request'
                     and expected['project'] == source['project'] and expected['head'] == source['branch']
                     and expected.get('draft') is True and args == {'tool': 'create_pull_request', 'arguments': expected})
    else:
        w = descriptor(f)
        if w['resource'] != resource or args.get('workspace_id') != w['id']:
            raise Fault('Backlog action belongs to another workspace', 403)
        contract = act['contract']
        if contract == 'workspace.acquire:1':
            holders = {'workspace_open.acquire': episode_writer, 'workspace_resume.acquire': episode_writer,
                       'development.resume': episode_writer, 'development.grant': delegate_writer,
                       'development.reclaim': episode_writer, 'git_publish.acquire': episode_writer}
            valid = key in holders and args == {'workspace_id': w['id'], 'holder': holders[key]}
        else:
            fence = access(f)
            if any(args.get(k) != v for k,v in fence.items()):
                raise Fault('Backlog action uses a stale workspace writer', 403)
            valid = False
            if key in ('development.local_read', 'development.local_write'):
                verb = 'file.read' if key.endswith('_read') else 'file.write'
                path = PurePosixPath(args['path'])
                valid = (contract == 'workspace.' + verb + ':1' and fence['holder'] == episode_writer
                         and path.is_relative_to('/workspace/source') and path != PurePosixPath('/workspace/source')
                         and not {'.git', '..'}.intersection(path.parts))
            elif key in ('development.source_read', 'development.source_replace'):
                valid = (key == 'development.source_' + f['turn_action']['action']
                         and fence['holder'] == episode_writer and act == source_file_action(f))
            elif key in ('workspace_open.snapshot','development.test','git_publish.commit'):
                mode = {'workspace_open.snapshot':'snapshot','development.test':'test','git_publish.commit':'commit'}[key]
                valid = act == runner_action(f, mode)
            elif key in ('workspace_open.clone','workspace_open.pin','git_publish.push','git_publish.verify'):
                branch_ref = 'refs/heads/' + source['branch']
                commands = {
                    'workspace_open.clone': ['clone', '--', source['url'], '/workspace/source'],
                    'workspace_open.pin': ['checkout', '-b', source['branch'], source['base_commit']],
                    'git_publish.verify': ['ls-remote', 'origin', branch_ref],
                }
                if key == 'git_publish.push':
                    commit = f['publication']['commit']
                    if not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}',commit):
                        raise Fault('Expected a publication commit',403)
                    commands[key] = ['push','origin',commit + ':' + branch_ref]
                cwd = '/workspace' if key == 'workspace_open.clone' else '/workspace/source'
                valid = act == action(f,'git',dict(fence,argv=commands[key],cwd=cwd))
            elif key in ('workspace_park.suspend','development.review_park','development.park'):
                valid = act == action(f,'suspend',fence)
            elif key in ('development.grant','development.reclaim'):
                writer = delegate_writer if key == 'development.grant' else episode_writer
                previous = episode_writer if key == 'development.grant' else delegate_writer
                valid = (contract == 'workspace.handoff:1' and fence['holder'] == previous
                         and args.get('to_holder') == writer)
    if not valid or act['resource'] != resource:
        raise Fault('Effect outside the enrolled coding workflow: ' + key, 403)

def execute(tx,ctx,f,key,act):
    from . import assistant_support as a
    # Preserve the exact descriptor while a receipt or authorization is pending.
    previous = f.get('_operations',{}).get(key)
    if previous: act = previous['action']
    scope = {'backlog_effect': True} if f.get('backlog_binding') else {}
    result = a.capability(tx,ctx,f,key,act,'Perform '+key+' for this workflow workspace',**scope)
    if result['disposition'] != 'completed': return result, None
    data = decode(tx,ctx,result['data'])
    if data.get('exit_code',0) != 0: return a.outcome(f,'faulted','workspace_command_failed',data),None
    return result,data

def source_request(f,cfg):
    s = f.get('source_request',{})
    if not all(s.get(k) for k in ('url','project','base_commit','branch')): raise Fault('Pinned source URL/project/base_commit/branch required')
    url = urlsplit(s['url']); canonical=urlsplit(cfg['gitlab_url'])
    if url.scheme != 'https' or url.netloc.lower() != canonical.netloc.lower() or url.username or url.password or url.query or url.fragment: raise Fault('Use the canonical credential-free Git HTTPS URL')
    github = canonical.hostname == 'github.com'
    if github and (not re.fullmatch(r'[A-Za-z0-9-]+/[A-Za-z0-9_.-]+',s['project']) or s['project'].split('/')[1] in ('.','..')): raise Fault('Invalid GitHub owner/repository')
    if url.path.rstrip('/') != '/'+s['project']+'.git': raise Fault('Git project and URL differ')
    if not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}',s['base_commit']): raise Fault('Pin a full commit, not a moving branch')
    if not re.fullmatch(r'biome/[A-Za-z0-9_-]+',s['branch']): raise Fault('Use a dedicated biome/<name> output branch')
    return s

def hold_unresolved(result):
    """Keep recoverable episode state alive so the deployed monitor cannot delete it.

    A receipt recheck never creates a new operation. Explicit cancellation remains
    the native terminal path; it permits disposal. Operators reconcile provider
    receipts before resuming uncertain effects, not by clearing operation IDs.
    """
    f=result.get('frame',{})
    if f.get('workspace') and result.get('disposition') in ('unresolved','faulted','deferred'):
        f['workspace_blocked_outcome']={k:copy.deepcopy(v) for k,v in result.items() if k!='frame'}
        result['continuation']=dict(result.get('continuation',{}),kind='workspace_resolution',workspace_id=f['workspace']['id'],run_id=f['_runtime']['run_id'])
        result['disposition']='pending'
        result['result_code']='workspace_resolution_required'
    elif result.get('disposition')=='completed':f.pop('workspace_blocked_outcome',None)
    return result

def stage(tx,ctx,f,p,s):
    from . import assistant_support as a
    cfg=a.configuration(tx); key=p+'.'+s
    request=f.get('workspace_request',{})
    act=None; workspace_result=False
    if p == 'workspace_open':
        source=source_request(f,cfg)
        if s=='provision':
            resource=cfg['resources'].get('workspace')
            if not resource: raise Fault('Explicit Mac workspace provider binding required')
            if not any(o['resource']==resource and o['contract']=='workspace.provision:1' and o['state']=='ready' for o in tx.rows('offers')):
                return a.outcome(f,'pending','workspace_provider_unavailable',continuation={'resource':resource,'contract':'workspace.provision:1'})
            template=request.get('template',cfg['workspace_template'])
            if template not in cfg['workspace_templates']: raise Fault('Template is not qualified for this provider')
            args={'run_id':owner_run(f),'name':request.get('name','source'),'template':template,('git_project' if urlsplit(source['url']).hostname=='github.com' else 'gitlab_project'):source['project'],'auto_suspend':True,'resources':request.get('resources',{})}
            act={'contract':'workspace.provision:1','resource':resource,'inputs':{'arguments':args}};workspace_result=True
        elif s=='acquire':
            act=action(f,'acquire',{'workspace_id':descriptor(f)['id'],'holder':'episode-'+owner_run(f)});workspace_result=True
        elif s=='clone':act=action(f,'git',dict(access(f),argv=['clone','--',source['url'],'/workspace/source'],cwd='/workspace'))
        elif s=='pin':act=action(f,'git',dict(access(f),argv=['checkout','-b',source['branch'],source['base_commit']],cwd='/workspace/source'))
        elif s=='snapshot':act=runner_action(f,'snapshot')
    elif p=='workspace_transfer':
        w=descriptor(f)
        if s=='handoff':
            if not f.get('workspace_to_holder'): raise Fault('Named next holder required')
            notes={'source_request':f.get('source_request'),'tested_revision':f.get('tested_revision'),'test_evidence_refs':f.get('evidence_refs',[]),'next_action':f.get('workspace_next_action'),'continuation':f.get('continuation',{})}
            act=action(f,'handoff',dict(access(f),to_holder=f['workspace_to_holder'],context=notes));workspace_result=True
    elif p=='workspace_park' or (p=='development' and s in ('park','review_park')):
        w=descriptor(f)
        if w['state'] in ('suspended','stored'): return a.outcome(f,data=f['workspace_context'])
        act=action(f,'suspend',access(f));workspace_result=True
    elif p=='workspace_resume' or (p=='development' and s=='resume'):
        w=descriptor(f)
        act=action(f,'acquire',{'workspace_id':w['id'],'holder':f.get('workspace_to_holder') or 'episode-'+owner_run(f)});workspace_result=True
    elif p=='git_publish':
        source=source_request(f,cfg)
        if s=='acquire':
            act=action(f,'acquire',{'workspace_id':descriptor(f)['id'],'holder':'episode-'+owner_run(f)});workspace_result=True
        elif s=='commit':act=runner_action(f,'commit')
        elif s=='push':
            commit=f['publication']['commit'];act=action(f,'git',dict(access(f),argv=['push','origin',commit+':refs/heads/'+source['branch']],cwd='/workspace/source'))
        elif s=='verify':act=action(f,'git',dict(access(f),argv=['ls-remote','origin','refs/heads/'+source['branch']],cwd='/workspace/source'))
        elif s=='catalog':
            if not f.get('git_mcp_request'):return a.outcome(f)
            act={'contract':'git.mcp.tools:1','resource':cfg['resources']['git'],'inputs':{'arguments':{}}}
        elif s=='review_request':
            req=f.get('git_mcp_request')
            if not req:return a.outcome(f,data=f['publication'])
            tool=next((t for t in f['git_mcp_catalog'] if t['name']==req['tool']),None)
            if not tool or digest(tool['inputSchema'])!=req['schema_digest']:raise Fault('Git provider catalog/schema changed; reconcile the requested action')
            a.validate_response(req['arguments'],tool['inputSchema'])
            args=dict(req['arguments'])
            if urlsplit(source['url']).hostname=='github.com':
                pub=f['publication']
                if req['tool']!='create_pull_request' or not pub.get('verified') or args.get('project')!=source['project'] or args.get('head')!=source['branch'] or args.get('expected_head_sha',pub['commit'])!=pub['commit']:
                    raise Fault('Pull request must use the verified repository, branch and commit')
                args=review_request_arguments(f, req)
            act={'contract':'git.mcp.call:1','resource':cfg['resources']['git'],'inputs':{'arguments':{'tool':req['tool'],'arguments':args}}}
    if act is None: raise Fault('Unimplemented workspace stage '+key)
    result,data=execute(tx,ctx,f,key,act)
    if data is None:return result
    if workspace_result:save_workspace(f,data,act['resource'])
    elif p=='workspace_open' and s=='snapshot':
        f['source_snapshot']=compact_source(tx,ctx,json.loads(data['stdout']))
        f['last_result']=f['source_snapshot']
    elif p=='git_publish':
        if s=='commit':
            receipt=json.loads(data['stdout']);f['publication']={'commit':receipt['commit'],'source_revision':receipt['source_revision'],'branch':source['branch'],'url':source['url'],'verified':False}
        elif s=='verify':
            expected=f['publication']['commit']+'\trefs/heads/'+source['branch']
            if data.get('stdout','').strip()!=expected:raise Fault('Published branch does not match reviewed commit')
            f['publication']['verified']=True;f['publication']['evidence_refs']=list(f.get('evidence_refs',[]))
        elif s=='catalog':f['git_mcp_catalog']=data['tools']
        elif s=='review_request':
            if data.get('isError'):raise Fault('Git provider returned a tool error')
            if urlsplit(source['url']).hostname=='github.com' and data.get('structuredContent',{}).get('head_sha')!=f['publication']['commit']:raise Fault('GitHub pull request receipt has a different head')
            f['publication']['review_receipt']=data
    a.record_frame(tx,f)
    return a.outcome(f,data=data)


def takeover_stage(tx, ctx, f, task):
    """Move the same workspace between the delegate and the independent tester."""
    from . import assistant_support as a
    w = descriptor(f)
    task_id = f.get('assignment', {}).get('id')
    holder = ('chatgpt-' if task == 'grant' else 'episode-') + owner_run(f)
    if task == 'reclaim' and not f.get('implementation_receipt'):
        raise Fault('A verified implementation receipt is required')
    if w['state'] == 'active' and w['holder'] != holder:
        act = action(f, 'handoff', dict(access(f), to_holder=holder,
                     context={'task': task_id, 'next': task}))
    else:
        act = action(f, 'acquire', {'workspace_id': w['id'], 'holder': holder})
    result, data = execute(tx, ctx, f, 'development.' + task, act)
    if data is None:
        return result
    save_workspace(f, data, act['resource'])
    if access(f)['holder'] != holder:
        raise Fault('Provider returned a different writer')
    if task == 'grant':
        f['implementation_owner'] = 'chatgpt'
        f.pop('implementation_receipt', None)
        w = f['workspace_context']
        findings = f.get('review', {}).get('findings', [])
        f['takeover_context'] = {
            'role': 'implementation owner', 'native_task': task_id,
            'source': f['source_request'], 'goal': f['goal'],
            'workspace': {k:w[k] for k in ('id','resource','run_id','holder','generation')},
            'directory': '/workspace/source', 'recipe': f['build_test_recipe'],
            'last_tested_revision': f.get('tested_revision'),
            'review_findings': [str(x)[:550] for x in findings[:8]],
            'evidence_operations': f.get('evidence_refs', [])[-6:],
            'local_attempts': f['local_attempt'],
            'criteria': (tx.get('work', task_id) or {}).get('criteria', []),
            'feedback_round': f.get('feedback_round', 0) + 1,
        }
        if len(json.dumps(f['takeover_context']).encode())>32000:
            raise Fault('Takeover intent exceeds the native delegation limit')
        item = tx.get('work', task_id) if task_id else None
        if item and item['state']=='running' and owner_run(f) in item['attempts'] and item.get('assigned')!='chatgpt':
            item.update(assigned='chatgpt',revision=item['revision']+1)
            tx.put('work',task_id,item)
            tx.emit('work.updated',{'id':task_id,'assigned':'chatgpt','run':owner_run(f)})
    a.record_frame(tx,f)
    return a.outcome(f)



@op('assistant.takeover_receipt','frame:obj receipt:obj')
def takeover_receipt(tx,ctx,frame,receipt):
    """Require a successful editing operation under this exact writer generation."""
    from . import assistant_support as a
    f=a.wf_context(ctx,frame)
    w=access(f)
    if f.get('implementation_owner')!='chatgpt' or receipt.get('workspace_id')!=w['workspace_id'] or receipt.get('generation')!=w['generation']:
        raise Fault('Takeover reply does not match the workspace generation')
    operation=receipt.get('edit_operation','')
    record=tx.need('actions',operation)
    lease=tx.need('leases',record['lease'])
    args=record['inputs'].get('arguments',{})
    if (record['state']!='succeeded' or lease['resource']!=descriptor(f)['resource']
            or record['contract'] not in ('workspace.exec:1','workspace.file.write:1')
            or any(args.get(key)!=value for key,value in w.items())):
        raise Fault('Takeover edit operation does not belong to this writer')
    data=decode(tx,ctx,record.get('result',{}))
    if data.get('exit_code',0)!=0:raise Fault('Takeover edit operation failed')
    f['implementation_receipt']={'operation':operation,'workspace_id':w['workspace_id'],
                                 'generation':w['generation'],'summary':receipt['summary'][:1600]}
    f['evidence_refs']=list(dict.fromkeys(f.get('evidence_refs',[])+[operation]))
    a.record_frame(tx,f)
    return f


def settle_native_work(tx,ctx,episode,run):
    """Accept only this attempt's exact, independently reviewed coding delivery."""
    from . import work
    item=tx.get('work',episode.get('task_id',''))
    # Older pinned episodes did not register an attempt on the work item.
    if not item or run['id'] not in item['attempts'] or item['state']!='review':
        return
    result=run.get('result') or {}
    frame=result.get('frame',{})
    publication=frame.get('publication',{})
    commit=publication.get('commit')
    review=publication.get('review_receipt',{}).get('structuredContent',{})
    revision=frame.get('tested_revision')
    if (result.get('disposition')!='completed' or not frame.get('tests_passed')
            or not revision or revision!=frame.get('review',{}).get('revision')
            or frame.get('review',{}).get('recommendation')!='sign_off'
            or publication.get('source_revision')!=revision or not publication.get('verified')
            or not commit or review.get('head_sha')!=commit or not review.get('url')
            or not tx.get('assistant_acceptances',episode['id'])):
        return
    evidence='Reviewed '+review['url']+' at '+commit+'; tested source '+revision+'; run '+run['id']
    evidence_by_criterion = {k:evidence for k in item['criteria']} or {'delivery':evidence}
    if frame.get('coding_policy') == 'criterion_review':
        signed = tx.need('assistant_acceptances', episode['id'])
        details = signed.get('criterion_evidence', {})
        if (signed.get('revision') != revision or signed.get('commit') != commit
                or signed.get('task') != item['id'] or signed.get('pull_request') != review['url']
                or details != frame['review'].get('criterion_evidence')
                or set(details) != set(item['criteria'])
                or not all(isinstance(v, str) and v.strip() for v in details.values())):
            return
        evidence_by_criterion = {k:v+' — '+evidence for k,v in details.items()}
    work.accept(tx,ctx,item['id'],item['revision'],evidence_by_criterion)
