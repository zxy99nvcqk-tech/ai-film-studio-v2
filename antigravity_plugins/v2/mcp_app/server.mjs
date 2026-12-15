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
      "07_assets/stage13_video_batch.json",
      "08_audio/chatcut_audio_unification_plan.json",
      "09_edit/chatcut_assembly_plan.json",
      "09_edit/timeline.fcpxml",
      "09_edit/jianying_pack.json",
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
    "07_assets/stage13_video_batch.md",
    "07_assets/stage13_video_batch.json",
    "08_audio/cast_voices.json",
    "08_audio/foley_cues.json",
    "08_audio/chatcut_audio_unification_plan.json",
    "09_edit/chatcut_assembly_plan.json",
    "09_edit/timeline.fcpxml",
    "09_edit/jianying_pack.json",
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
    description: "Generate zero-cost Stage 13 (dry-run), Stage 14, or Stage 15 plans.",
    inputSchema: {
      slug: z.string(),
      action: z.enum(["video-plan", "audio-plan", "export-timeline"]),
      option: z.string().optional(),
    },
    _meta: { ui: { visibility: ["app"] } },
  },
  async ({ slug, action, option }) => {
    const pdir = safeProjectDir(slug);
    if (!pdir || !fs.existsSync(pdir)) {
      return asJsonToolResult({ ok: false, error: `项目不存在: ${slug}` });
    }
    const relProj = path.join("01_PROJECTS", slug);
    let cliArgs = [];
    if (action === "video-plan") {
      const allowed = ["chatcut_mcp", "minimax_h3_api", "manual_batch_export"];
      const provider = allowed.includes(option || "") ? option : "chatcut_mcp";
      // Strictly never pass --live from UI panel
      cliArgs = ["video-plan", "--project-dir", relProj, "--provider", provider];
    } else if (action === "audio-plan") {
      cliArgs = ["audio-plan", "--project-dir", relProj];
    } else {
      const allowed = ["chatcut_mcp", "fcpxml", "jianying_manifest"];
      const adapter = allowed.includes(option || "") ? option : "chatcut_mcp";
      cliArgs = ["export-timeline", "--project-dir", relProj, "--adapter", adapter];
    }

    const res = await runCli(cliArgs, 20000);
    if (!res.ok) {
      return asJsonToolResult({ ok: false, error: res.stderr || res.stdout || "执行失败" });
    }
    let outputJson = null;
    try {
      outputJson = JSON.parse((res.stdout || "").trim());
    } catch {
      outputJson = { raw: res.stdout };
    }
    return asJsonToolResult({
      ok: true,
      action,
      option: option || "",
      result: outputJson,
      detail: getProjectDetail(slug),
    });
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
