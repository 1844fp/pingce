import { Agent } from "@earendil-works/pi-agent-core";
import { createAssistantMessageEventStream } from "@earendil-works/pi-ai";
import { StateGraph, START, END, Annotation } from "@langchain/langgraph";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";

const evidence = readFileSync(new URL("../../reports/writing-validator-replay-aae9b9d522d10383.json", import.meta.url));
const versions = JSON.parse(evidence.toString()).versions;
const cases = Object.entries(versions).flatMap(([version, record]: [string, any]) => [
  {id: version + "/topic", reason: record.topic.rejections[0].reasons[0]},
  {id: version + "/plan", reason: record.plan.reason},
  {id: version + "/chapter", reason: record.controlled_inputs.after_quote_change.reason},
]);
const diagnoses = new Map([
  ["method_type_conflict", "方法类型冲突"],
  ["方案依据不能定位到输入原文", "引文定位失败"],
  ["章节引用未知证据", "章节证据编号错误"],
]);
const diagnose = (reason: string) => diagnoses.get(reason) ?? "待复核";
const state = Annotation.Root({reason: Annotation<string>(), finding: Annotation<string>()});
const graph = new StateGraph(state)
  .addNode("diagnose", input => ({finding: diagnose(input.reason)}))
  .addEdge(START, "diagnose").addEdge("diagnose", END).compile();

async function replayPi(reason: string, signal: AbortSignal, budget: number) {
  const events: string[] = [];
  let turn = 0;
  let finding = "";
  const agent = new Agent({
    initialState: {tools: [{
      name: "inspect_failure", label: "读取校验失败原因", description: "仅允许当前样本",
      parameters: {type: "object", properties: {}, additionalProperties: false} as any,
      async execute() {
        signal.throwIfAborted();
        finding = diagnose(reason);
        return {content: [{type: "text", text: finding}], details: {}};
      },
    }]},
    // This deterministic transport exercises Pi's actual tool loop without provider access.
    streamFn(model) {
      signal.throwIfAborted();
      if (++turn > budget) throw new Error("turn budget exceeded");
      const stream = createAssistantMessageEventStream();
      const stopReason = turn === 1 ? "toolUse" : "stop";
      const message = {
        role: "assistant" as const, api: model.api, provider: model.provider, model: model.id,
        timestamp: Date.now(), stopReason,
        content: turn === 1
          ? [{type: "toolCall", id: "inspect", name: "inspect_failure", arguments: {}}]
          : [{type: "text", text: finding}],
        usage: {input: 0, output: 0, cacheRead: 0, cacheWrite: 0, totalTokens: 0,
          cost: {input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0}},
      };
      stream.push({type: "done", reason: stopReason, message: message as any});
      stream.end();
      return stream;
    },
  });
  agent.subscribe(event => { events.push(event.type); });
  const cancel = () => agent.abort();
  signal.throwIfAborted();
  signal.addEventListener("abort", cancel, {once: true});
  try {
    await agent.prompt(reason);
    signal.throwIfAborted();
    if (turn > budget || agent.state.errorMessage || !finding || turn !== 2)
      throw new Error(agent.state.errorMessage || "incomplete tool loop");
    return {finding, events, turns: turn};
  } finally {
    signal.removeEventListener("abort", cancel);
  }
}

const rows = [];
const signal = AbortSignal.timeout(15000);
for (const sample of cases) {
  const start = performance.now();
  const rules = diagnose(sample.reason);
  const ruled = performance.now();
  const langgraph = await graph.invoke({reason: sample.reason}, {signal});
  const graphed = performance.now();
  const pi = await replayPi(sample.reason, signal, Number(process.argv[2] ?? 2));
  rows.push({...sample, rules, langgraph: langgraph.finding, pi: pi.finding, events: pi.events,
    elapsed_ms: {rules: ruled-start, langgraph: graphed-ruled, pi: performance.now()-graphed}});
}
console.log(JSON.stringify({rows, source_sha256: createHash("sha256").update(evidence).digest("hex")}));
