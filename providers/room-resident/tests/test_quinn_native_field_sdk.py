import json, os, shutil, subprocess, tempfile, unittest
from pathlib import Path
import quinn_config
from resident_field_author import schema

# This test exercises the actual Node adapter without connecting to a model.
# The SDK double checks the exact documented options and emits a receipt.
SDK = """
export class LMStudioClient {
  constructor() {
    this.llm={listLoaded:async()=>[{
      identifier:process.env.FIXTURE_MODEL,
      getContextLength:async()=>32768,
      countTokens:async()=>5,
      respond(_chat,o) {
        const total=JSON.parse(process.env.FIXTURE_MAX);
        const required=JSON.parse(process.env.FIXTURE_SCHEMA);
        if(o.maxTokens!==total || o.reasoningBudget!==4096 ||
           o.enableThinking!==true || o.temperature!==1 || o.topKSampling!==20 ||
           o.topPSampling!==.95 || o.minPSampling!==0 || o.presencePenalty!==1.5 ||
           o.repeatPenalty!==1 || o.contextOverflowPolicy!=='stopAtLimit' ||
           JSON.stringify(o.structured.jsonSchema)!==JSON.stringify(required))
          throw Error('SDK fixture mismatch');
        const fields=[
          {key:'llm.prediction.reasoning.budgetTokens',value:{checked:true,value:o.reasoningBudget}},
          {key:'llm.prediction.maxPredictedTokens',value:{checked:total!==false,value:total===false?1:total}},
          {key:'llm.prediction.temperature',value:o.temperature},
          {key:'llm.prediction.reasoning.enableThinking',value:o.enableThinking}];
        return Promise.resolve({predictionConfig:{fields}, stats:{stopReason:'eosFound',
          promptTokensCount:20,predictedTokensCount:10,totalTokensCount:30},
          modelInfo:{identifier:process.env.FIXTURE_MODEL},reasoningContent:'fixture',
          nonReasoningContent:'{"operationId":"neutral","status":"authored","text":"tea","reason":""}'});
      }
    }]};
  }
  async [Symbol.asyncDispose]() {}
}
export const Chat={from(){return {append(){}}}};
"""

class NativeFieldSDK(unittest.TestCase):
    def test_actual_adapter_passes_optional_output_and_exact_schema(self):
        node=shutil.which("node") or "/opt/homebrew/bin/node"
        if not Path(node).is_file():self.skipTest("Node not installed")
        helper=Path(__file__).resolve().parents[1]/"quinn_native_decision.mjs"
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);pkg=root/"node_modules"/"@lmstudio"/"sdk"
            pkg.mkdir(parents=True);(root/"package.json").write_text("{}")
            (pkg/"package.json").write_text('{"type":"module","main":"index.mjs"}')
            (pkg/"index.mjs").write_text(SDK)
            token=root/".local/share/biome-lmstudio/api-token";token.parent.mkdir(parents=True);token.write_text("fixture")
            for total in (None,7000):
                spec=schema("neutral")
                b=dict(model=quinn_config.MODEL_ALIAS,thinking_budget_tokens=4096,reasoning_effort="high",
                       temperature=1.0,top_k=20,top_p=.95,min_p=0.0,presence_penalty=1.5,repeat_penalty=1.0,
                       messages=[dict(role="user",content="Neutral fixture")],
                       response_format=dict(type="json_schema",json_schema=dict(name="field_author",schema=spec)))
                if total is not None:b["max_tokens"]=total
                env=dict(os.environ,HOME=str(root),ROOM_LMSTUDIO_SDK_ROOT=str(root),
                         FIXTURE_MODEL=b["model"],FIXTURE_MAX=json.dumps(total if total is not None else False),
                         FIXTURE_SCHEMA=json.dumps(spec))
                r=subprocess.run([node,str(helper)],input=json.dumps(b),text=True,capture_output=True,
                                 env=env,timeout=20)
                self.assertEqual(r.returncode,0,r.stderr)
                result=json.loads(r.stdout)["nativePrediction"]
                self.assertEqual(result["appliedReasoningBudget"],4096)
                self.assertEqual(result["appliedOutputLimit"],total)
                self.assertEqual(result["stopReason"],"eosFound")
                self.assertEqual(result["sampling"]["temperature"],1)
