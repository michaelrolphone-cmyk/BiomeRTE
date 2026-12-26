// Owner-initiated room-only SenseNova test. No normal chat or rental controls.
export function mountSenseNovaRoom(api){
  const $=id=>document.getElementById(id);
  const panel=$('sensenova'),session=$('sensenova-session'),command=$('sensenova-command');
  const send=$('sensenova-send'),advance=$('sensenova-continue'),refresh=$('sensenova-refresh');
  const status=$('sensenova-status'),operation=$('sensenova-operation'),effect=$('sensenova-effect'),changes=$('sensenova-changes');
  let active=false,timer=null,busy=false,sessions=[],current=null,pending=null,checking=false;
  const terminal=new Set(['operation-complete','operation-failed','not-started','no-action-selected','error']);
  const selectedReady=()=>sessions.some(s=>s.id===session.value&&s.status==='ready');
  function describeSession(){
    const row=sessions.find(s=>s.id===session.value);
    $('sensenova-session-status').textContent=row?
      [row.status==='ready'?'Ready for manual commands.':('Session '+row.status+'.'),row.gpu,row.reason,row.readiness?.mode].filter(Boolean).join(' · '):
      'No existing SenseNova session. No rental will be started here.';
  }
  const hex=()=>Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,'0')).join('');
  const store=()=>{try{sessionStorage.setItem('room-sensenova-manual',JSON.stringify({current:current?.id,command:command.value,pending}))}catch{}};
  const saved=()=>{try{return JSON.parse(sessionStorage.getItem('room-sensenova-manual')||'{}')}catch{return {}}};
  const initial=saved();if(typeof initial.command==='string')command.value=initial.command;
  if(initial.current)current={id:initial.current,status:'checking'};
  if(initial.pending)pending=initial.pending;
  function buttons(){
    const waiting=current&&!terminal.has(current.status);
    send.disabled=busy||checking||!selectedReady()||(!pending&&(waiting||!command.value.trim()));
    send.textContent=pending?'Retry same command':'Send manual command';
    advance.disabled=busy||checking||!!pending||!selectedReady()||!current||!terminal.has(current.status);
  }
  function show(row){
    current=row;store();
    const labels={queued:'Queued',evaluating:'SenseNova is evaluating the room',dispatching:'Admitting native action',running:'Native movement is running',
      'operation-complete':'Native operation finished','operation-failed':'Native operation failed','not-started':'No operation started','no-action-selected':'SenseNova chose no physical action',error:'Command failed'};
    status.textContent=labels[row.status]||row.status;
    if(row.selected)operation.textContent='Selected native operation: '+JSON.stringify(row.selected);
    else operation.textContent='Selected native operation: not yet available';
    const lines=[];if(row.actualResult)lines.push('Actual result: '+row.actualResult);
    if(row.outcome)lines.push('Native outcome: '+(row.outcome.ok?'succeeded':'failed')+' · '+row.outcome.action);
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
    }catch{$('sensenova-session-status').textContent='Could not read session status.';sessions=[]}
    finally{refresh.disabled=false;buttons()}
  }
  function stopPoll(){clearTimeout(timer);timer=null}
  async function poll(){
    stopPoll();if(!active||!current?.id)return;
    checking=true;buttons();
    try{
      const row=await (await api('/api/sensenova/command/'+current.id)).json();
      if(pending?.commandId===row.id)pending=null;
      show(row);
      if(!terminal.has(row.status)&&active)timer=setTimeout(poll,1600);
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
      const row=await (await api('/api/sensenova/command',{method:'POST',body:JSON.stringify(pending)})).json();
      pending=null;show(row);store();
    }catch{
      current={id:pending.commandId,status:'checking'};status.textContent='Submission unconfirmed; checking receipt…';store();
    }finally{busy=false;buttons();if(active)void poll()}
  }
  $('sensenova-form').onsubmit=e=>{e.preventDefault();void issue(false)};
  advance.onclick=()=>void issue(true);refresh.onclick=()=>{void loadSessions();if(current?.id)void poll()};
  session.onchange=()=>{describeSession();buttons()};
  command.oninput=()=>{buttons();store()};
  return {setActive(value){active=value;stopPoll();if(active){void loadSessions();if(current?.id)void poll()}},panel};
}