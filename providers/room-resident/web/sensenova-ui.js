// Owner-initiated SenseNova tests, separate Room and Android receipt chains.
export function mountSenseNovaRoom(api){
  const $=id=>document.getElementById(id);
  const panel=$('sensenova'),session=$('sensenova-session'),command=$('sensenova-command'),lane=$('sensenova-lane');
  const send=$('sensenova-send'),advance=$('sensenova-continue'),refresh=$('sensenova-refresh');
  const status=$('sensenova-status'),operation=$('sensenova-operation'),effect=$('sensenova-effect'),changes=$('sensenova-changes');
  const lastInstruction=$('sensenova-last-instruction'),instructionStatus=$('sensenova-instruction-status');
  function renderInstruction(state){
    const goal=state?.residentMind?.novaGoal;
    const text=typeof goal?.goal==='string'&&goal.goal.trim()?goal.goal:'No instruction issued yet.';
    if(lastInstruction.textContent!==text)lastInstruction.textContent=text;
    const detail=goal?.state==='yielded'?'Yielded':'';
    if(instructionStatus.textContent!==detail)instructionStatus.textContent=detail;
  }
  let active=false,timer=null,busy=false,sessions=[],current=null,pending=null,checking=false,mode='room',androidReady=null;
  const terminal=new Set(['operation-complete','input-accepted','no-change-observed','effect-unverified','operation-failed','not-started','no-action-selected','goal-reported-complete','protected-observation','outcome-unknown','error']);
  const endpoint=()=>'/api/sensenova/'+(mode==='android'?'android/':'')+'command';
  const selectedReady=()=>sessions.some(s=>s.id===session.value&&s.status==='ready');
  function describeSession(){
    const row=sessions.find(s=>s.id===session.value);
    $('sensenova-session-status').textContent=row?
      [row.status==='ready'?'Ready for manual commands.':('Session '+row.status+'.'),row.gpu,row.reason,row.readiness?.mode].filter(Boolean).join(' · '):
      'No existing SenseNova session. No rental will be started here.';
  }
  const hex=()=>Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,'0')).join('');
  const store=()=>{try{sessionStorage.setItem('room-sensenova-manual'+(mode==='android'?'-android':''),JSON.stringify({current:current?.id,command:command.value,pending}))}catch{}};
  const saved=()=>{try{return JSON.parse(sessionStorage.getItem('room-sensenova-manual'+(mode==='android'?'-android':''))||'{}')}catch{return {}}};
  const initial=saved();if(typeof initial.command==='string')command.value=initial.command;
  if(initial.current)current={id:initial.current,status:'checking'};
  if(initial.pending)pending=initial.pending;
  if(lane)lane.value=mode;
  function buttons(){
    const waiting=current&&!terminal.has(current.status);
    const viewportOK=mode!=='android'||!!(androidReady?.canEvaluate??androidReady?.matched);
    if(lane)lane.disabled=busy||checking;
    send.disabled=busy||checking||!selectedReady()||!viewportOK||(!pending&&(waiting||!command.value.trim()));
    send.textContent=pending?'Retry same command':'Send manual command';
    advance.disabled=busy||checking||!!pending||!selectedReady()||!viewportOK||!current||!terminal.has(current.status);
  }
  function show(row){
    current=row;store();
    const labels={queued:'Queued',evaluating:'SenseNova is evaluating the '+(mode==='android'?'Android screen':'room'),dispatching:'Admitting native action',running:'Native movement is running',
      'operation-complete':'Native operation finished','operation-failed':'Native operation failed','not-started':'No operation started','no-action-selected':'SenseNova chose no physical action','goal-reported-complete':'Model reports goal complete (advisory)','protected-observation':'Protected next screen','outcome-unknown':'Input outcome unknown','pending-input':'Native Android bridge input pending','recovery-pending':'Recovering original Android input','awaiting-observation':'Waiting for correlated fresh screen',error:'Command failed'};
    const evidenceLabels={'input-accepted':'Android accepted input','no-change-observed':'No physical change measured','effect-unverified':'Physical effect unverified'};
    status.textContent=evidenceLabels[row.status]||labels[row.status]||row.status;
    if(row.selected)operation.textContent='Selected native operation: '+JSON.stringify(row.selected);
    else operation.textContent='Selected native operation: not yet available';
    const lines=[];if(row.actualResult)lines.push('Actual result: '+row.actualResult);
    if(row.outcome?.action){
      const o=row.outcome;
      const delivery=o.notExecuted||o.inputStarted===false?'Input did not start':
        o.uncertain?'Input outcome unknown':o.ok===false?'Native operation reported failure':
        o.ok!==true?'No confirmed receipt':o.action==='phone'?'Android accepted input':'Native receipt received';
      lines.push(delivery+' · '+o.action);
    }
    if(row.meaning)lines.push(row.meaning);
    if(row.remainingGoal)lines.push('Manual goal: '+row.remainingGoal);
    effect.textContent=lines.join('\n');
    changes.replaceChildren();
    if(row.changes&&Object.keys(row.changes).length){
      for(const [group,fields] of Object.entries(row.changes)){
        const block=document.createElement('section'),title=document.createElement('h4');title.textContent=group;block.append(title);
        for(const [field,value] of Object.entries(fields)){
          const item=document.createElement('p');item.textContent=field+': '+JSON.stringify(value.before)+' → '+JSON.stringify(value.after);block.append(item);
        } changes.append(block);
      }
    }else if(terminal.has(row.status)){changes.textContent='No measured state change was recorded.'}
    buttons();
  }
  async function loadSessions(){
    refresh.disabled=true;
    try{
      const result=await (await api('/api/sensenova/rented')).json(),prior=session.value;
      sessions=result.sessions||[];
      session.replaceChildren(...sessions.map(s=>new Option([s.gpu||'SenseNova',s.status,s.rate!=null?'$'+Number(s.rate).toFixed(4)+'/hr':''].filter(Boolean).join(' · '),s.id)));
      if(sessions.some(s=>s.id===prior&&s.status==='ready'))session.value=prior;
      else if(sessions.some(s=>s.status==='ready'))session.value=sessions.find(s=>s.status==='ready').id;
      if(!sessions.length)session.replaceChildren(new Option('No existing rental session',''));
      describeSession();
      if(mode==='android'){androidReady=await (await api('/api/sensenova/android')).json();$('sensenova-session-status').textContent+=' · '+(androidReady.phoneAccess&&!androidReady.phoneAccess.held?(androidReady.roomEyeReady?'Phone is not held; SenseNova can select a physical action':'Waiting for matching Room eye view'):androidReady.matched?'Authenticated Android screen ready; bodily actions remain available':('Android: '+(androidReady.protected?'protected screen':'waiting for matched screen')));}
    }catch{$('sensenova-session-status').textContent='Could not read session status.';sessions=[]}
    finally{refresh.disabled=false;buttons()}
  }
  function stopPoll(){clearTimeout(timer);timer=null}
  async function poll(){
    stopPoll();if(!active||!current?.id)return;
    checking=true;buttons();
    try{
      const row=await (await api(endpoint()+'/'+current.id)).json();
      if(pending?.commandId===row.id)pending=null;
      show(row);
      if(!terminal.has(row.status)&&active)timer=setTimeout(poll,1600);
      else if(mode==='android'&&active)void loadSessions();
    }catch{
      if(pending){status.textContent='Submission unconfirmed. Retry the same command ID to reconcile without duplicate movement.'}
      else{status.textContent='Could not retrieve the actual result. Refresh status to check.';if(active)timer=setTimeout(poll,3000)}
    }finally{checking=false;buttons();store()}
  }
  async function issue(continuation){
    if(busy||checking||!selectedReady())return;
    if(!pending){
      if(continuation){if(!current||!terminal.has(current.status))return;pending={sessionId:session.value,commandId:hex(),continueFrom:current.id}}
      else{const text=command.value;if(!text.trim())return;pending={sessionId:session.value,commandId:hex(),command:text}}
    }
    busy=true;buttons();store();
    try{
      const row=await (await api(endpoint(),{method:'POST',body:JSON.stringify(pending)})).json();
      pending=null;show(row);store();
    }catch{
      current={id:pending.commandId,status:'checking'};status.textContent='Submission unconfirmed; checking receipt…';store();
    }finally{busy=false;buttons();if(active)void poll()}
  }
  $('sensenova-form').onsubmit=e=>{e.preventDefault();void issue(false)};
  advance.onclick=()=>void issue(true);refresh.onclick=()=>{void loadSessions();if(current?.id)void poll()};
  session.onchange=()=>{describeSession();buttons()};
  command.oninput=()=>{buttons();store()};
  if(lane)lane.onchange=()=>{store();stopPoll();mode=lane.value;androidReady=null;const prior=saved();current=prior.current?{id:prior.current,status:'checking'}:null;pending=prior.pending||null;command.value=prior.command||'';status.textContent=current?'Checking prior receipt…':'No manual command submitted.';operation.textContent='';effect.textContent='';changes.replaceChildren();buttons();if(active){void loadSessions();if(current?.id)void poll()}};
  return {renderInstruction,setActive(value,state){active=value;stopPoll();if(active){if(state)renderInstruction(state);void loadSessions();if(current?.id)void poll()}},panel};
}
