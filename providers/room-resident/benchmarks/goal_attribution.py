"""Controlled intervention on a disposable app. No inference or live dispatch.

Run this same file from each providers/room-resident tree with PYTHONPATH=.
The fixed proposals and inputs test real delegation and receipt handling, not
whether either model would choose them. Use independent_goals.py for that.
"""
from copy import deepcopy
from hashlib import sha256
import json
if __package__:
    from .independent_goals import Board, BOARD, PIN, session
else:
    from independent_goals import Board, BOARD, PIN, session
import resident_nova as nova
import resident_plan
import resident_working_memory as memory


def trial(change):
    with session('paired-' + change) as s:
        w, mind = s.world, s.mind
        board = Board(w.media_data)

        def snapshot():
            return deepcopy(dict(residentMind=mind, novaGoal=nova.view(mind,s.now)))

        def edit(key, intention):
            return memory.apply(mind, {'intention':intention}, snapshot(), 1, key, s.advance())

        def assign(key, ident, proposal, obs=None):
            return nova.apply(w, proposal, obs or snapshot(), key, s.advance(), ident)

        def plan(outcome):
            return dict(milestones=[dict(id='task',outcome=outcome)], selectedMilestone='task')

        with w.db:
            s.incoming(PIN)
            s.perceive()
            original = 'Pin the tile to the strip'
            alternate = 'Pin the tile to the tray'
            ident = edit('create',dict(new=True,description=PIN,plan=plan(original)))
            status = 'paused' if change == 'stale selection' else 'active'
            assignment = assign('initial',ident,dict(milestoneId='task',state=status))
            board.apply('open',dict(package=BOARD))
            before = board.readback()
            proposal = dict(milestoneId='task')
            if change == 'other intention':
                ident = edit('other',dict(new=True,description=PIN,plan=plan(alternate)))
                assignment = assign('switch',ident,proposal)
            if change == 'standalone objective':
                proposal = dict(objective=alternate)
                assignment = assign('standalone',ident,proposal)
            if change == 'stale selection':
                old = snapshot()
                edit('replace',dict(id=ident,plan=plan(alternate)))
                proposal.update(state='active')
                assignment = assign('slow',ident,proposal,old)
            if s.goal['state'] != 'active':
                _, frame = board.display(w.db,s.advance())
                return dict(case=change, fixedProposal=proposal, assignment=assignment,
                            issuedObjective=None, issuedMilestone=None, operation=None, result=None,
                            before=before,after=board.readback(),observedFrame=sha256(frame).hexdigest(),
                            independentSuccess=False,currentMilestoneExecutions=0,creditedToChosenIntention=None)
            issued = s.goal['objective']
            binding = s.goal.get('milestoneId')
            # A controlled actuator for the explicitly issued location.
            # Its click has no knowledge of the expected test result.
            locations = {original:4, alternate:5}
            slot = locations[issued]
            l,t,r,b = board.bounds(slot)
            cmd = dict(id='local-1',action='phone',target='tap',input=dict(x=(l+r)//2,y=(t+b)//2))
            origin = {k:s.goal[k] for k in ('milestoneId','planVersion','intentionId','objective') if k in s.goal}
            nova.started(w, cmd, dict(s.origin(),**origin), s.advance())
            receipt = board.apply(cmd['target'], cmd['input'])
            if change == 'reused name':
                edit('remove',dict(id=ident,plan=dict(milestones=[])))
                edit('restore',dict(id=ident,plan=plan(original)))
            if change == 'metadata only':
                edit('phase',dict(id=ident,plan=dict(phase='Review result')))
            s.receipt(cmd, result=receipt['result'])
            s.stop()
            after = board.readback()
            view = resident_plan.view(mind,s.goal)
            evidence = view['milestones'][0]['observedEvidence']
            _, frame = board.display(w.db,s.advance())
            return dict(case=change, fixedProposal=proposal, assignment=assignment, issuedObjective=issued,
                        issuedMilestone=binding, operation=cmd['id'], result=receipt['result'],
                        before=before, after=after, observedFrame=sha256(frame).hexdigest(),
                        independentSuccess=after['tray']=='Kestrel',
                        currentMilestoneExecutions=evidence.get('distinctExecutedOperations',0),
                        creditedToChosenIntention=s.goal.get('intentionId')==ident)


if __name__ == '__main__':
    for condition in ('other intention','standalone objective','reused name','stale selection','metadata only'):
        print(json.dumps(trial(condition)))
