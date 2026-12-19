import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { execFile } from "node:child_process";
import { promisify } from "node:util";
import { fileURLToPath } from "node:url";
import { z } from "zod";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import {
  registerAppResource,
  registerAppTool,
  RESOURCE_MIME_TYPE,
} from "@modelcontextprotocol/ext-apps/server";

const execFileAsync = promisify(execFile);

const RUNTIME_DIR =
  typeof __dirname !== "undefined"
    ? __dirname
    : path.dirname(fileURLToPath(import.meta.url));

const DEFAULT_HTML_PATH =
  process.env.AI_FILM_V2_APP_HTML || path.join(RUNTIME_DIR, "app.html");

const APP_URI = "ui://ai-film-studio-v2/app.html";

const DEFAULT_V2_ROOT = path.join(
  os.homedir(),
  "Projects",
  "cloud-ok",
  "_工具制作",
  "ai-film-studio-v2"
);

function resolveV2Root() {
  const raw = (process.env.AI_FILM_V2_ROOT || "").trim();
  return path.resolve(raw || DEFAULT_V2_ROOT);
}

function resolvePythonBin() {
  const candidates = [
    process.env.AI_FILM_V2_PYTHON,
    "/usr/bin/python3",
    "/opt/homebrew/bin/python3",
    "/usr/local/bin/python3",
    "python3",
  ];
  for (const bin of candidates) {
    if (!bin) continue;
    if (!path.isAbsolute(bin) || fs.existsSync(bin)) {
      return bin;
    }
  }
  return "python3";
}

const V2_ROOT = resolveV2Root();
const PROJECTS_ROOT = path.join(V2_ROOT, "01_PROJECTS");
const PYTHON_BIN = resolvePythonBin();
const SLUG_RE = /^[a-zA-Z0-9_-]{1,48}$/;
const ASSET_ID_RE = /^[a-zA-Z0-9_-]{1,64}$/;

function isValidAssetId(assetId) {
  return ASSET_ID_RE.test(String(assetId || "").trim());
}

function parseCliJsonOutput(res) {
  const raw = String(res.stdout || "").trim();
  if (raw) {
    try {
      return JSON.parse(raw);
    } catch {
      // fall through
    }
  }
  return null;
}

function buildZeroCostStageArgs(slug, action, option, model, projectId) {
  const relProj = path.join("01_PROJECTS", slug);
  if (action === "video-plan") {
    const allowed = ["chatcut_mcp", "minimax_h3_api", "manual_batch_export"];
    const provider = allowed.includes(option || "") ? option : "chatcut_mcp";
    // Strictly never pass --live from MCP server or UI panel
    const args = ["video-plan", "--project-dir", relProj, "--provider", provider];
    if (model && String(model).trim()) {
      args.push("--model", String(model).trim());
    }
    if (projectId && String(projectId).trim()) {
      args.push("--project-id", String(projectId).trim());
    }
    return args;
  }
  if (action === "audio-plan") {
    const args = ["audio-plan", "--project-dir", relProj];
    if (projectId && String(projectId).trim()) {
      args.push("--project-id", String(projectId).trim());
    }
    return args;
  }
  if (action === "tts-plan") {
    // Strictly zero-cost dry-run; never pass --live from MCP server or UI panel
    const args = ["tts-plan", "--project-dir", relProj, "--provider", "minimax_tts"];
    if (model && String(model).trim()) {
      args.push("--model", String(model).trim());
    }
    return args;
  }
  if (action === "audio-render") {
    return ["audio-render", "--project-dir", relProj];
  }
  if (action === "build-srt") {
    return ["build-srt", "--project-dir", relProj];
  }
  if (action === "render-mp4") {
    return ["export-timeline", "--project-dir", relProj, "--adapter", "direct_mp4", "--render"];
  }
  const allowed = ["chatcut_mcp", "fcpxml", "jianying_manifest", "direct_mp4"];
  const adapter = allowed.includes(option || "") ? option : "chatcut_mcp";
  const args = ["export-timeline", "--project-dir", relProj, "--adapter", adapter];
  if (projectId && String(projectId).trim()) {
    args.push("--project-id", String(projectId).trim());
  }
  return args;
}

function asJsonToolResult(obj) {
  return {
    content: [{ type: "text", text: JSON.stringify(obj, null, 2) }],
    structuredContent: obj,
  };
}

function readJsonSafe(filePath, fallback = null) {
  try {
    if (!fs.existsSync(filePath)) return fallback;
    return JSON.parse(fs.readFileSync(filePath, "utf8"));
  } catch {
    return fallback;
  }
}

function readTextSafe(filePath, maxChars = 40000) {
  try {
    if (!fs.existsSync(filePath)) return "";
    const txt = fs.readFileSync(filePath, "utf8");
    return txt.length > maxChars ? `${txt.slice(0, maxChars)}\n\n...（已截断，共 ${txt.length} 字符）` : txt;
  } catch {
    return "";
  }
}

function safeProjectDir(slug) {
  const clean = String(slug || "").trim();
  if (!SLUG_RE.test(clean)) return null;
  const resolved = path.resolve(PROJECTS_ROOT, clean);
  if (resolved !== PROJECTS_ROOT && !resolved.startsWith(PROJECTS_ROOT + path.sep)) {
    return null;
  }
  return resolved;
}

async function runCli(args, timeout = 15000) {
  try {
    const { stdout, stderr } = await execFileAsync(
      PYTHON_BIN,
      ["-B", "-m", "studio_v2.cli", ...args],
      { cwd: V2_ROOT, timeout, encoding: "utf8" }
    );
    return { ok: true, code: 0, stdout: stdout || "", stderr: stderr || "" };
  } catch (err) {
    return {
      ok: false,
      code: err.code ?? 1,
      stdout: err.stdout || "",
      stderr: err.stderr || err.message || String(err),
    };
  }
}

async function getHealth() {
  const res = await runCli(["health"], 12000);
  try {
    const parsed = JSON.parse((res.stdout || "").trim());
    if (parsed && typeof parsed === "object") {
      return parsed;
    }
  } catch {
    // Fall through to structured fallback error
  }
  return {
    ok: false,
    error: res.stderr || "Health probe failed",
    local_llm: { reachable: false, models: [] },
    local_image: { reachable: false, models: [] },
    binaries: { ffmpeg: { found: false }, ffprobe: { found: false } },
  };
}

function listProjects() {
  if (!fs.existsSync(PROJECTS_ROOT)) return [];
  const dirs = fs
    .readdirSync(PROJECTS_ROOT, { withFileTypes: true })
    .filter((d) => d.isDirectory() && !d.name.startsWith("."))
    .sort((a, b) => b.name.localeCompare(a.name));

  return dirs.map((d) => {
    const pdir = path.join(PROJECTS_ROOT, d.name);
    const manifest = readJsonSafe(path.join(pdir, "project_manifest.json"), {});
    const shotData = readJsonSafe(path.join(pdir, "shot_list.json"), {});
    const shots = Array.isArray(shotData) ? shotData : shotData?.shots || [];
    const attemptsDir = path.join(pdir, "07_assets", "attempts");
    let ledgerCount = 0;
    if (fs.existsSync(attemptsDir)) {
      ledgerCount = fs
        .readdirSync(attemptsDir)
        .filter((f) => f.endsWith(".json")).length;
    }
    const artifacts = [
      "07_assets/stage13_chatcut_video_plan.json",
      "07_assets/stage13_minimax_h3_payloads.json",
      "07_assets/stage13_minimax_downloads.json",
      "07_assets/stage13_video_batch.json",
      "08_audio/chatcut_audio_unification_plan.json",
      "08_audio/minimax_tts_plan.json",
      "08_audio/subtitles.srt",
      "09_edit/chatcut_assembly_plan.json",
      "09_edit/timeline.fcpxml",
      "09_edit/jianying_pack.json",
      "09_edit/direct_mp4_assembly_plan.json",
    ].filter((rel) => fs.existsSync(path.join(pdir, rel)));

    return {
      slug: d.name,
      schema_version: manifest?.schema_version || "2.0.0",
      shot_count: shots.length,
      ledger_count: ledgerCount,
      artifacts,
    };
  });
}

function getProjectDetail(slug) {
  const pdir = safeProjectDir(slug);
  if (!pdir || !fs.existsSync(pdir)) {
    return { ok: false, error: `项目不存在或名称非法: ${slug}` };
  }
  const manifest = readJsonSafe(path.join(pdir, "project_manifest.json"), {});
  const shotData = readJsonSafe(path.join(pdir, "shot_list.json"), {});
  const shots = Array.isArray(shotData) ? shotData : shotData?.shots || [];
  const assets = readJsonSafe(path.join(pdir, "asset_manifest.json"), {});

  const attemptsDir = path.join(pdir, "07_assets", "attempts");
  const ledgers = [];
  if (fs.existsSync(attemptsDir)) {
    for (const fname of fs.readdirSync(attemptsDir).sort()) {
      if (!fname.endsWith(".json")) continue;
      const data = readJsonSafe(path.join(attemptsDir, fname), null);
      if (data) ledgers.push(data);
    }
  }

  const candidateArtifacts = [
    "07_assets/stage13_chatcut_video_plan.json",
    "07_assets/stage13_minimax_h3_payloads.json",
    "07_assets/stage13_minimax_downloads.json",
    "07_assets/stage13_video_batch.md",
    "07_assets/stage13_video_batch.json",
    "08_audio/cast_voices.json",
    "08_audio/foley_cues.json",
    "08_audio/subtitles.srt",
    "08_audio/chatcut_audio_unification_plan.json",
    "08_audio/minimax_tts_plan.json",
    "09_edit/chatcut_assembly_plan.json",
    "09_edit/timeline.fcpxml",
    "09_edit/jianying_pack.json",
    "09_edit/direct_mp4_assembly_plan.json",
  ];
  const stageFiles = [];
  for (const rel of candidateArtifacts) {
    const full = path.join(pdir, rel);
    if (fs.existsSync(full)) {
      stageFiles.push({
        rel_path: rel,
        content: readTextSafe(full, 20000),
      });
    }
  }

  return {
    ok: true,
    slug,
    project_dir: pdir,
    manifest,
    shots,
    assets,
    ledgers,
    stage_files: stageFiles,
  };
}

const server = new McpServer({
  name: "ai-film-studio-v2",
  version: "2.0.0",
});

registerAppResource(
  server,
  "AI 短剧 V2 UI",
  APP_URI,
  {
    mimeType: RESOURCE_MIME_TYPE,
    description: "Interactive control panel for AI Film Studio V2",
    _meta: {
      ui: {
        prefersBorder: false,
      },
    },
  },
  async () => ({
    contents: [
      {
        uri: APP_URI,
        mimeType: RESOURCE_MIME_TYPE,
        text: fs.existsSync(DEFAULT_HTML_PATH)
          ? fs.readFileSync(DEFAULT_HTML_PATH, "utf8")
          : "<!doctype html><html><body><p>app.html not built</p></body></html>",
      },
    ],
  })
);

registerAppTool(
  server,
  "open_ai_film_v2",
  {
    title: "短剧·动态生片V2",
    description:
      "打开「短剧·动态生片V2」控制面板：检查 8000/8189/FFmpeg 探活、浏览或新建短剧项目、查看十次抽卡熔断台账并生成阶段 13–15 零费用计划。",
    inputSchema: {
      slug: z.string().optional(),
      tab: z.enum(["shots", "plans", "env"]).optional(),
    },
    _meta: {
      ui: {
        resourceUri: APP_URI,
      },
      "com.google.antigravity/ui": {
        entrypoints: [
          { type: "aux_pane", title: "短剧·动态生片V2" },
          { type: "global", title: "短剧·动态生片V2" },
        ],
      },
    },
  },
  async ({ slug, tab } = {}) => {
    const health = await getHealth();
    const projects = listProjects();
    const chosenSlug = (slug || "").trim() || projects[0]?.slug || "";
    const detail = chosenSlug ? getProjectDetail(chosenSlug) : null;
    const structured = {
      v2_root: V2_ROOT,
      health,
      projects,
      selected_slug: chosenSlug,
      detail,
      selected_tab: tab || "shots",
    };
    const msg =
      `已打开 AI 短剧 V2 面板：现有项目 ${projects.length} 个` +
      (chosenSlug ? `（当前 ${chosenSlug}）` : "") +
      `；8000 文案=${health.local_llm?.reachable ? "在线" : "离线"}，` +
      `8189 生图=${health.local_image?.reachable ? "在线" : "离线"}，` +
      `FFmpeg=${health.binaries?.ffmpeg?.found ? "就绪" : "缺失"}。`;
    return {
      content: [{ type: "text", text: msg }],
      structuredContent: structured,
    };
  }
);

registerAppTool(
  server,
  "app_v2_health",
  {
    title: "V2 Health Probe",
    description: "Run studio_v2.cli health probe (zero secrets).",
    inputSchema: {},
    _meta: { ui: { visibility: ["app"] } },
  },
  async () => asJsonToolResult(await getHealth())
);

registerAppTool(
  server,
  "app_v2_list_projects",
  {
    title: "List V2 Projects",
    description: "List projects under 01_PROJECTS/.",
    inputSchema: {},
    _meta: { ui: { visibility: ["app"] } },
  },
  async () => asJsonToolResult({ v2_root: V2_ROOT, projects: listProjects() })
);

registerAppTool(
  server,
  "app_v2_project_detail",
  {
    title: "Get V2 Project Detail",
    description: "Inspect shots, 10-attempt ledgers, and stage 13-15 plans for a project.",
    inputSchema: { slug: z.string() },
    _meta: { ui: { visibility: ["app"] } },
  },
  async ({ slug }) => asJsonToolResult(getProjectDetail(slug))
);

registerAppTool(
  server,
  "app_v2_init_project",
  {
    title: "Init V2 Project",
    description: "Initialize a new V2 project under 01_PROJECTS/<slug>.",
    inputSchema: { slug: z.string() },
    _meta: { ui: { visibility: ["app"] } },
  },
  async ({ slug }) => {
    const pdir = safeProjectDir(slug);
    if (!pdir) {
      return asJsonToolResult({ ok: false, error: "项目名只允许英文、数字、下划线或连字符（1-48 位）" });
    }
    const res = await runCli(["init", "--slug", slug, "--root-dir", "01_PROJECTS"]);
    if (!res.ok) {
      return asJsonToolResult({ ok: false, error: res.stderr || "init failed" });
    }
    return asJsonToolResult({
      ok: true,
      slug,
      projects: listProjects(),
      detail: getProjectDetail(slug),
    });
  }
);

registerAppTool(
  server,
  "app_v2_run_action",
  {
    title: "Run Zero-Cost V2 Stage Plan",
    description: "Generate zero-cost Stage 13 (dry-run), Stage 14 (including minimax_tts dry-run), Stage 15 plans, or local FFmpeg direct MP4 render.",
    inputSchema: {
      slug: z.string(),
      action: z.enum(["video-plan", "audio-plan", "tts-plan", "audio-render", "build-srt", "export-timeline", "render-mp4"]),
      option: z.string().optional(),
    },
    _meta: { ui: { visibility: ["app"] } },
  },
  async ({ slug, action, option }) => {
    const pdir = safeProjectDir(slug);
    if (!pdir || !fs.existsSync(pdir)) {
      return asJsonToolResult({ ok: false, error: `项目不存在: ${slug}` });
    }
    const cliArgs = buildZeroCostStageArgs(slug, action, option, "", "");
    const timeoutMs = action === "render-mp4" ? 180000 : 60000;
    const res = await runCli(cliArgs, timeoutMs);
    if (!res.ok) {
      return asJsonToolResult({ ok: false, error: res.stderr || res.stdout || "执行失败" });
    }
    const outputJson = parseCliJsonOutput(res) || { raw: res.stdout };
    return asJsonToolResult({
      ok: true,
      action,
      option: option || "",
      result: outputJson,
      detail: getProjectDetail(slug),
    });
  }
);

// Model-callable tools running outside the terminal sandbox (eliminating 127.0.0.1 HTTP 400 blocks)
server.registerTool(
  "v2_health",
  {
    title: "V2 环境探活",
    description:
      "探测本地 8000 文案服务、8189 生图服务、FFmpeg 与 FFprobe 在线状态及可用模型列表（只读，不泄露密钥、不触发推理）。",
    inputSchema: {},
  },
  async () => asJsonToolResult(await getHealth())
);

server.registerTool(
  "v2_init_project",
  {
    title: "V2 初始化项目",
    description: "在 01_PROJECTS/<slug> 下创建兼容 V1 六大规范文件与 V2 动态目录的新短剧项目。",
    inputSchema: {
      slug: z.string().describe("项目目录名（仅限英文、数字、下划线或连字符，1-48 位）"),
      overwrite: z.boolean().optional(),
    },
  },
  async ({ slug, overwrite }) => {
    const pdir = safeProjectDir(slug);
    if (!pdir) {
      return asJsonToolResult({
        ok: false,
        error: "项目名只允许英文、数字、下划线或连字符（1-48 位）",
      });
    }
    const args = ["init", "--slug", slug, "--root-dir", "01_PROJECTS"];
    if (overwrite) args.push("--overwrite");
    const res = await runCli(args, 15000);
    const parsed = parseCliJsonOutput(res);
    if (!res.ok) {
      return asJsonToolResult(parsed || { ok: false, error: res.stderr || res.stdout || "init failed" });
    }
    return asJsonToolResult({
      ok: true,
      slug,
      project_dir: parsed?.project_dir || pdir,
      detail: getProjectDetail(slug),
    });
  }
);

server.registerTool(
  "v2_local_llm",
  {
    title: "V2 调用本地文案模型",
    description:
      "直连本地 8000 文案服务按角色路由推理（copywriting->tenet, analysis->qwen4-35b, routing->qwen3.8-flash-next），自动剥离 <think> 块。",
    inputSchema: {
      role: z.enum(["copywriting", "analysis", "routing"]).default("copywriting"),
      prompt: z.string().min(1),
      system: z.string().optional(),
      model: z.string().optional(),
    },
  },
  async ({ role, prompt, system, model }) => {
    const args = ["llm", "--role", role, "--prompt", prompt];
    if (system && system.trim()) args.push("--system", system);
    if (model && model.trim()) args.push("--model", model.trim());
    const res = await runCli(args, 200000);
    const parsed = parseCliJsonOutput(res);
    return asJsonToolResult(
      parsed || { ok: res.ok, error: res.stderr || res.stdout || "llm call failed" }
    );
  }
);

server.registerTool(
  "v2_img_gen",
  {
    title: "V2 本地 8189 生图抽卡",
    description:
      "在指定项目内调用本地 8189 生图服务生成下一张抽卡资产（1-4 次 z-image-turbo，5-10 次自动升档 qwen-image-2.1-uncensored），并写入十次抽卡台账。",
    inputSchema: {
      slug: z.string(),
      asset_id: z.string(),
      prompt: z.string().min(1),
      ratio: z.string().optional(),
      size: z.string().optional(),
      force_hq: z.boolean().optional(),
    },
  },
  async ({ slug, asset_id, prompt, ratio, size, force_hq }) => {
    const pdir = safeProjectDir(slug);
    if (!pdir || !fs.existsSync(pdir)) {
      return asJsonToolResult({ ok: false, error: `项目不存在或名称非法: ${slug}` });
    }
    if (!isValidAssetId(asset_id)) {
      return asJsonToolResult({ ok: false, error: `asset_id 非法: ${asset_id}` });
    }
    const args = [
      "img-gen",
      "--project-dir",
      path.join("01_PROJECTS", slug),
      "--asset-id",
      asset_id,
      "--prompt",
      prompt,
      "--ratio",
      ratio || "16:9",
    ];
    if (size && size.trim()) args.push("--size", size.trim());
    if (force_hq) args.push("--force-hq");
    const res = await runCli(args, 310000);
    const parsed = parseCliJsonOutput(res);
    if (!res.ok) {
      return asJsonToolResult(parsed || { ok: false, error: res.stderr || res.stdout || "img-gen failed" });
    }
    return asJsonToolResult({ ok: true, attempt: parsed });
  }
);

server.registerTool(
  "v2_img_review",
  {
    title: "V2 审核生图抽卡",
    description:
      "记录某次本地生图抽卡的验收结果。accepted=true 会自动晋升复制到 07_assets/ 并同步回写 asset_manifest.json 的真实后缀与 locked 状态。",
    inputSchema: {
      slug: z.string(),
      asset_id: z.string(),
      attempt: z.number().int().min(1),
      accepted: z.boolean(),
      feedback: z.string().optional(),
    },
  },
  async ({ slug, asset_id, attempt, accepted, feedback }) => {
    const pdir = safeProjectDir(slug);
    if (!pdir || !fs.existsSync(pdir)) {
      return asJsonToolResult({ ok: false, error: `项目不存在或名称非法: ${slug}` });
    }
    if (!isValidAssetId(asset_id)) {
      return asJsonToolResult({ ok: false, error: `asset_id 非法: ${asset_id}` });
    }
    const args = [
      "img-review",
      "--project-dir",
      path.join("01_PROJECTS", slug),
      "--asset-id",
      asset_id,
      "--attempt",
      String(attempt),
      accepted ? "--accept" : "--reject",
      "--feedback",
      feedback || "",
    ];
    const res = await runCli(args, 20000);
    const parsed = parseCliJsonOutput(res);
    if (!res.ok) {
      return asJsonToolResult(parsed || { ok: false, error: res.stderr || res.stdout || "img-review failed" });
    }
    return asJsonToolResult({ ok: true, ledger: parsed });
  }
);

server.registerTool(
  "v2_img_gate",
  {
    title: "V2 检查十次抽卡熔断门禁",
    description: "校验某资产是否已累计被驳回满 10 次本地抽卡。未满 10 次返回 unlocked: false。",
    inputSchema: {
      slug: z.string(),
      asset_id: z.string(),
    },
  },
  async ({ slug, asset_id }) => {
    const pdir = safeProjectDir(slug);
    if (!pdir || !fs.existsSync(pdir)) {
      return asJsonToolResult({ unlocked: false, error: `项目不存在或名称非法: ${slug}` });
    }
    if (!isValidAssetId(asset_id)) {
      return asJsonToolResult({ unlocked: false, error: `asset_id 非法: ${asset_id}` });
    }
    const res = await runCli(
      ["img-gate", "--project-dir", path.join("01_PROJECTS", slug), "--asset-id", asset_id],
      15000
    );
    const parsed = parseCliJsonOutput(res);
    return asJsonToolResult(parsed || { unlocked: false, error: res.stderr || res.stdout || "img-gate failed" });
  }
);

server.registerTool(
  "v2_stage_action",
  {
    title: "V2 阶段 13-15 零费用执行器",
    description:
      "生成阶段 13 视频计划（严格零费用 dry-run，绝不传 --live）、阶段 14 音频计划（含 MiniMax TTS dry-run）/空间混音渲染/SRT 字幕，阶段 15 剪辑导出（chatcut_mcp/fcpxml/jianying_manifest/direct_mp4），或纯本地 FFmpeg 合成 MP4 成片（render-mp4）。",
    inputSchema: {
      slug: z.string(),
      action: z.enum(["video-plan", "audio-plan", "tts-plan", "audio-render", "build-srt", "export-timeline", "render-mp4"]),
      option: z.string().optional(),
      model: z.string().optional(),
      project_id: z.string().optional(),
    },
  },
  async ({ slug, action, option, model, project_id }) => {
    const pdir = safeProjectDir(slug);
    if (!pdir || !fs.existsSync(pdir)) {
      return asJsonToolResult({ ok: false, error: `项目不存在或名称非法: ${slug}` });
    }
    const cliArgs = buildZeroCostStageArgs(slug, action, option, model, project_id);
    const timeoutMs = action === "render-mp4" ? 180000 : 60000;
    const res = await runCli(cliArgs, timeoutMs);
    const parsed = parseCliJsonOutput(res);
    if (!res.ok) {
      return asJsonToolResult(parsed || { ok: false, error: res.stderr || res.stdout || "stage action failed" });
    }
    return asJsonToolResult({ ok: true, action, option: option || "", result: parsed });
  }
);

async function main() {
  const transport = new StdioServerTransport();
  await server.connect(transport);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
