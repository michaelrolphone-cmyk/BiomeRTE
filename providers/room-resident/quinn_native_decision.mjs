import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { createRequire } from 'node:module';

// The same installed SDK already used by thought_budget for native token
// accounting. Accept only local image data and the existing loaded instance.
const own=path.dirname(fileURLToPath(import.meta.url));
let sdk;
for(const root of [process.env.ROOM_LMSTUDIO_SDK_ROOT,own,path.join(os.homedir(),'.lmstudio/extensions/plugins/lmstudio/rag-v1')].filter(Boolean)){
  try{sdk=await import(pathToFileURL(createRequire(path.join(root,'package.json')).resolve('@lmstudio/sdk')).href);break;}catch{}
}
if(!sdk)throw Error('Local LM Studio native SDK unavailable');
const body=JSON.parse(fs.readFileSync(0,'utf8'));
const apiToken=fs.readFileSync(path.join(os.homedir(),'.local/share/biome-lmstudio/api-token'),'utf8').trim();
const client=new sdk.LMStudioClient({baseUrl:'ws://127.0.0.1:1234',apiToken});
let prediction=null,cancelled=false;
async function cancel(){cancelled=true;if(prediction)await prediction.cancel();}
process.on('SIGTERM',()=>{void cancel().catch(()=>{});});
process.on('SIGINT',()=>{void cancel().catch(()=>{});});
function check(){if(cancelled)throw Error('Native Quinn decision cancelled');}
try{
  const model=(await client.llm.listLoaded()).find(m=>m.identifier===body.model);
  if(!model)throw Error('Admitted Quinn instance is no longer loaded');
  check();
  const context=await model.getContextLength();
  const chat=sdk.Chat.from([]);
  let imageCount=0;
  for(const message of body.messages){
    if(typeof message.content==='string'){chat.append(message.role,message.content);continue;}
    // Keep labels, each original image and intervening text in exact wire
    // order rather than hoisting all file handles after the text.
    const msg=sdk.ChatMessage.create(message.role,'');
    for(const part of message.content){
      if(part.type==='text')msg.appendText(part.text);
      else if(part.type==='image_url'){
        const match=/^data:image\/(jpeg|png|webp);base64,([A-Za-z0-9+/=]+)$/.exec(part.image_url.url);
        if(!match)throw Error('Expected private local inline image');
        const image=await client.files.prepareImageBase64('room-observation-'+(++imageCount)+'.'+(match[1]==='jpeg'?'jpg':match[1]),match[2]);
        check();msg.appendFile(image);
      }else throw Error('Unsupported native decision message part');
    }
    chat.append(msg);
  }
  check();
  // A missing total limit means the lane has no configured output cap.
  // LM Studio SDK documents false as the disabled maxPredictedTokens
  // checkbox. The independent reasoning budget remains checked.
  const outputLimit=body.max_tokens===undefined?false:body.max_tokens;
  const opts={enableThinking:!['none','off'].includes(body.reasoning_effort),
    reasoningBudget:body.thinking_budget_tokens,maxTokens:outputLimit,
    contextOverflowPolicy:'stopAtLimit'};
  for(const [wire,native] of Object.entries({temperature:'temperature',top_k:'topKSampling',top_p:'topPSampling',min_p:'minPSampling',presence_penalty:'presencePenalty',repeat_penalty:'repeatPenalty'}))
    if(body[wire]!==undefined)opts[native]=body[wire];
  if(body.response_format?.type==='json_schema')
    opts.structured={type:'json',jsonSchema:body.response_format.json_schema.schema};
  else if(body.response_format && body.response_format.type!=='text')throw Error('Unsupported native decision response format');
  prediction=model.respond(chat,opts);
  if(cancelled)await prediction.cancel();
  const result=await prediction;
  const cfg=new Map(result.predictionConfig.fields.map(x=>[x.key,x.value]));
  const budget=cfg.get('llm.prediction.reasoning.budgetTokens');
  const cap=cfg.get('llm.prediction.maxPredictedTokens');
  const totalApplied=outputLimit===false?cap?.checked===false:
    cap?.checked===true&&cap.value===outputLimit;
  if(!budget?.checked||budget.value!==opts.reasoningBudget||!totalApplied)
    throw Error('Native independent budget was not applied');
  const stop=result.stats.stopReason;
  const finish=['maxPredictedTokensReached','contextLengthReached'].includes(stop)?'length':
    ['eosFound','stopStringFound'].includes(stop)?'stop':'error';
  const reason=result.reasoningContent||'';
  // SDK counts prompt and total output natively. A separately retokenized
  // reasoning field is a measured estimate, not a provider usage split.
  const reasoningTokens=reason?await model.countTokens(reason):0;
  const usage={prompt_tokens:result.stats.promptTokensCount,completion_tokens:result.stats.predictedTokensCount,total_tokens:result.stats.totalTokensCount};
  console.log(JSON.stringify({model:result.modelInfo.identifier,
    choices:[{finish_reason:finish,message:{role:'assistant',content:result.nonReasoningContent||'',reasoning_content:reason}}],
    usage,nativePrediction:{transport:'lmstudio-sdk',stopReason:stop,contextLength:context,imageCount,
      appliedReasoningBudget:budget.value,appliedOutputLimit:cap.checked?cap.value:null,reasoningTokens,reasoningSource:'tokenized returned field',
      sampling:Object.fromEntries(['temperature','topKSampling','topPSampling','minPSampling','llama.presencePenalty','repeatPenalty','reasoning.enableThinking'].map(k=>[k,cfg.get('llm.prediction.'+k)]))}}));
}finally{await client[Symbol.asyncDispose]();}
