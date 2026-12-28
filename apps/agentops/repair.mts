import {createOpencodeClient} from "@opencode-ai/sdk";
import {spawn} from "node:child_process";
import {createServer} from "node:http";
import {once} from "node:events";
import {fileURLToPath} from "node:url";
import {randomBytes} from "node:crypto";
import {readFileSync} from "node:fs";

// The optional adapter receives only the caller's frozen prompt, never arbitrary HTTP input.
export async function requestPatch(prompt: string, provide?: (prompt:string)=>Promise<string>) {
const token = randomBytes(24).toString("hex");
let used = false;
let failure:unknown;
const replay = createServer(async (req, res) => {
  if (req.url !== "/v1/chat/completions") return res.writeHead(404).end();
  if (req.headers.authorization !== "Bearer "+token || used) return res.writeHead(403).end();
  let content = '{"require_known_evidence":true}';
  try {
    let body = "";
    req.setEncoding("utf8");
    for await (const part of req) body += part;
    if (!JSON.stringify(JSON.parse(body).messages).includes(JSON.stringify(prompt).slice(1,-1)))
      return res.writeHead(400).end();
    used = true;
    if (provide) content = await provide(prompt);
  } catch (error) {
    failure = error;
    return res.writeHead(400).end();
  }
  res.writeHead(200, {"Content-Type": "text/event-stream"});
  for (const [delta, finish_reason] of [
    [{role: "assistant", content}, null], [{}, "stop"],
  ]) {
    const chunk = {id:"offline", object:"chat.completion.chunk", created:1, model:"replay",
      choices:[{index:0, delta, finish_reason}]};
    res.write("data: " + JSON.stringify(chunk) + "\n\n");
  }
  res.end("data: [DONE]\n\n");
});
replay.listen(0, "127.0.0.1");
await once(replay, "listening");
const address = replay.address();
if (!address || typeof address === "string") throw Error("no replay port");
const config = {
  enabled_providers:["offline"], model:"offline/replay", small_model:"offline/replay",
  permission:{"*":"deny"}, share:"disabled", autoupdate:false,
  provider:{offline:{npm:"@ai-sdk/openai-compatible", name:"Offline",
    options:{baseURL:"http://127.0.0.1:"+address.port+"/v1", apiKey:token},
    models:{replay:{name:"replay"}}}},
};
const password = randomBytes(24).toString("hex");
const cwd = process.cwd();
const exe = fileURLToPath(new URL("./node_modules/opencode-windows-x64/bin/opencode.exe", import.meta.url));
const server = spawn(exe, ["serve","--hostname","127.0.0.1","--port","0"], {
  windowsHide:true, stdio:["ignore","pipe","ignore"],
  env:{SystemRoot:process.env.SystemRoot, PATH:process.env.PATH,
    HOME:cwd, USERPROFILE:cwd, TEMP:cwd, TMP:cwd, APPDATA:cwd, LOCALAPPDATA:cwd,
    XDG_DATA_HOME:cwd, XDG_CONFIG_HOME:cwd, XDG_STATE_HOME:cwd, XDG_CACHE_HOME:cwd,
    OPENCODE_CONFIG_CONTENT:JSON.stringify(config), OPENCODE_SERVER_PASSWORD:password,
    OPENCODE_DISABLE_PROJECT_CONFIG:"1", OPENCODE_DISABLE_MODELS_FETCH:"1",
    OPENCODE_DISABLE_DEFAULT_PLUGINS:"1", OPENCODE_DISABLE_AUTOUPDATE:"1",
    OPENCODE_DISABLE_LSP_DOWNLOAD:"1", OPENCODE_DISABLE_EXTERNAL_SKILLS:"1"},
});
const timeout = setTimeout(() => server.kill(), provide ? 680000 : 30000);
try {
  let logs = "";
  for await (const chunk of server.stdout) {
    logs += chunk.toString();
    const url = logs.match(/http:\/\/127\.0\.0\.1:\d+/)?.[0];
    if (!url) continue;
    const client = createOpencodeClient({baseUrl:url, throwOnError:true,
      headers:{Authorization:"Basic "+Buffer.from("opencode:"+password).toString("base64")},
      fetch: request => fetch(request,{redirect:"error", signal:AbortSignal.timeout(provide ? 660000 : 20000)})});
    const session = await client.session.create({body:{title:"Isolated policy review"}});
    const result = await client.session.prompt({path:{id:session.data!.id},body:{
      model:{providerID:"offline",modelID:"replay"}, parts:[{type:"text",text:prompt}]}});
    const reply = result.data?.parts.find(part => part.type === "text");
    if (failure) throw failure;
    if (!reply || !used) throw Error("no patch: "+result.data?.info.error?.name);
    return JSON.parse(reply.text);
  }
  throw Error("server unavailable");
} finally {
  clearTimeout(timeout);
  server.kill();
  replay.closeAllConnections();
  replay.close();
}
}

if (import.meta.main) {
  const prompt = "Return only a JSON merge patch to reject unknown evidence. Policy: "+
    readFileSync("baseline.json","utf8");
  console.log(JSON.stringify({patch:await requestPatch(prompt), transport:"opencode-loopback-replay"}));
}
