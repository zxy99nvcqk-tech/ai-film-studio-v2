import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { z } from "zod";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import {
  registerAppResource,
  registerAppTool,
  RESOURCE_MIME_TYPE,
} from "@modelcontextprotocol/ext-apps/server";

const RUNTIME_DIR =
  typeof __dirname !== "undefined"
    ? __dirname
    : path.dirname(fileURLToPath(import.meta.url));

const DEFAULT_HTML_PATH =
  process.env.AI_FILM_V1_APP_HTML || path.join(RUNTIME_DIR, "app.html");

const APP_URI = "ui://ai-film-studio-v1/app.html";

const DEFAULT_V1_ROOT = path.join(
  os.homedir(),
  "Projects",
  "cloud-ok",
  "_内容生产",
  "_视频制作",
  "ai-film-studio"
);

function resolveV1Root() {
  const raw = (process.env.AI_FILM_V1_ROOT || "").trim();
  return path.resolve(raw || DEFAULT_V1_ROOT);
}

const V1_ROOT = resolveV1Root();
const VIDEO_PROD_ROOT = path.resolve(V1_ROOT, "..");
const EXTRA_ALLOWED_BASES = [
  V1_ROOT,
  path.join(VIDEO_PROD_ROOT, ".agents", "skills", "anatomy"),
  path.join(VIDEO_PROD_ROOT, "00_voice_profile"),
  path.join(VIDEO_PROD_ROOT, "tools", "VoiceStudio"),
  path.join(VIDEO_PROD_ROOT, "tools"),
];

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

function safeRelPath(relPath) {
  const rel = String(relPath || "").trim();
  if (!rel) return null;
  if (rel.startsWith("prod:")) {
    const sub = rel.slice(5);
    if (!sub || path.isAbsolute(sub)) return null;
    const resolved = path.resolve(VIDEO_PROD_ROOT, sub);
    const allowed = EXTRA_ALLOWED_BASES.slice(1).some(
      (base) => resolved === base || resolved.startsWith(base + path.sep)
    );
    return allowed ? resolved : null;
  }
  if (path.isAbsolute(rel)) return null;
  const resolved = path.resolve(V1_ROOT, rel);
  if (resolved !== V1_ROOT && !resolved.startsWith(V1_ROOT + path.sep)) {
    return null;
  }
  return resolved;
}

function listDirSafe(dirPath) {
  try {
    if (!fs.existsSync(dirPath)) return [];
    return fs.readdirSync(dirPath, { withFileTypes: true }).sort((a, b) => a.name.localeCompare(b.name));
  } catch {
    return [];
  }
}

function collectV1Overview() {
  const exists = fs.existsSync(V1_ROOT);
  const versionInfo = exists ? readJsonSafe(path.join(V1_ROOT, "VERSION.json"), {}) : {};

  // 1. 14 位电影大师
  const mastersDir = path.join(V1_ROOT, "14位电影大师");
  const masters = listDirSafe(mastersDir)
    .filter((ent) => ent.isFile() && !ent.name.startsWith("."))
    .map((ent) => {
      const ext = path.extname(ent.name).toLowerCase();
      return {
        name: ent.name,
        rel_path: path.join("14位电影大师", ent.name),
        kind: ext === ".md" ? "markdown" : "archive",
        readable: ext === ".md",
      };
    });

  // 2. 工作流与模板
  const workflows = [];
  const wfRoot = path.join(V1_ROOT, ".agents", "skills", "ai-film-director", "workflows");
  for (const ent of listDirSafe(wfRoot)) {
    if (ent.isFile() && ent.name.endsWith(".md")) {
      workflows.push({
        name: ent.name,
        rel_path: path.join(".agents", "skills", "ai-film-director", "workflows", ent.name),
        group: "workflow",
        readable: true,
      });
    } else if (ent.isDirectory()) {
      const subDir = path.join(wfRoot, ent.name);
      for (const sub of listDirSafe(subDir)) {
        if (sub.isFile() && sub.name.endsWith(".md")) {
          workflows.push({
            name: `${ent.name}/${sub.name}`,
            rel_path: path.join(".agents", "skills", "ai-film-director", "workflows", ent.name, sub.name),
            group: "workflow",
            readable: true,
          });
        }
      }
    }
  }

  const templatesDir = path.join(V1_ROOT, "02_PROJECT_TEMPLATES");
  const templates = listDirSafe(templatesDir)
    .filter((ent) => ent.isDirectory())
    .map((ent) => ({
      name: ent.name,
      rel_path: path.join("02_PROJECT_TEMPLATES", ent.name),
      files: listDirSafe(path.join(templatesDir, ent.name))
        .filter((f) => f.isFile() && !f.name.startsWith("."))
        .map((f) => ({
          name: f.name,
          rel_path: path.join("02_PROJECT_TEMPLATES", ent.name, f.name),
          readable: /\.(md|json|txt|yaml|yml)$/i.test(f.name),
        })),
    }));

  // 3. V1 核心文档 & 项目目录
  const coreDocs = [
    ".agents/skills/ai-film-director/SKILL.md",
    "README.md",
    "PRODUCTION_START_PROMPT.md",
    "CHATGPT_STARTER_PACK.md",
    "SYSTEM_STATUS.md",
    "VERSION.json",
  ]
    .filter((rel) => fs.existsSync(path.join(V1_ROOT, rel)))
    .map((rel) => ({
      name: path.basename(rel),
      rel_path: rel,
      readable: true,
    }));

  const projectsDir = path.join(V1_ROOT, "01_PROJECTS");
  const projects = listDirSafe(projectsDir)
    .filter((ent) => ent.isDirectory() && !ent.name.startsWith("."))
    .map((ent) => ({
      slug: ent.name,
      rel_path: path.join("01_PROJECTS", ent.name),
      files: listDirSafe(path.join(projectsDir, ent.name))
        .filter((f) => f.isFile() && /\.(md|json|txt)$/i.test(f.name))
        .map((f) => ({
          name: f.name,
          rel_path: path.join("01_PROJECTS", ent.name, f.name),
          readable: true,
        })),
    }));

  // 4. 机械解剖 (Anatomy) & 声纹工具 (VoiceStudio / 00_voice_profile)
  const extraTools = [];
  const anatomySkill = path.join(VIDEO_PROD_ROOT, ".agents", "skills", "anatomy", "SKILL.md");
  if (fs.existsSync(anatomySkill)) {
    extraTools.push({
      name: "机械解剖可视化引擎 · anatomy/SKILL.md",
      rel_path: "prod:.agents/skills/anatomy/SKILL.md",
      kind: "anatomy",
      readable: true,
    });
  }
  const anatomyReadme = path.join(VIDEO_PROD_ROOT, ".agents", "skills", "anatomy", "README.md");
  if (fs.existsSync(anatomyReadme)) {
    extraTools.push({
      name: "anatomy/README.md",
      rel_path: "prod:.agents/skills/anatomy/README.md",
      kind: "anatomy",
      readable: true,
    });
  }
  const voiceScripts = path.join(VIDEO_PROD_ROOT, "00_voice_profile", "RECORDING_SCRIPTS.md");
  if (fs.existsSync(voiceScripts)) {
    extraTools.push({
      name: "声纹参考录音稿 · RECORDING_SCRIPTS.md",
      rel_path: "prod:00_voice_profile/RECORDING_SCRIPTS.md",
      kind: "voice",
      readable: true,
    });
  }
  const voiceSamples = listDirSafe(path.join(VIDEO_PROD_ROOT, "00_voice_profile"))
    .filter((f) => f.isFile() && /\.(wav|mp3)$/i.test(f.name))
    .map((f) => ({
      name: `声纹样本 · ${f.name}`,
      rel_path: `prod:00_voice_profile/${f.name}`,
      kind: "audio",
      readable: false,
    }));
  const voiceStudioReadme = path.join(VIDEO_PROD_ROOT, "tools", "VoiceStudio", "README.md");
  if (fs.existsSync(voiceStudioReadme)) {
    extraTools.push({
      name: "VoiceStudio 本地声纹工具 · README.md",
      rel_path: "prod:tools/VoiceStudio/README.md",
      kind: "voice",
      readable: true,
    });
  }
  const minimaxVoicePy = path.join(VIDEO_PROD_ROOT, "tools", "minimax_voice.py");
  if (fs.existsSync(minimaxVoicePy)) {
    extraTools.push({
      name: "MiniMax 配音脚本 · minimax_voice.py",
      rel_path: "prod:tools/minimax_voice.py",
      kind: "voice",
      readable: true,
    });
  }

  return {
    v1_root: V1_ROOT,
    exists,
    read_only: true,
    version: versionInfo || {},
    masters,
    workflows,
    templates,
    core_docs: coreDocs,
    projects,
    extra_tools: [...extraTools, ...voiceSamples],
  };
}

const server = new McpServer({
  name: "ai-film-studio-v1",
  version: "1.0.0",
});

registerAppResource(
  server,
  "AI 短剧 V1 UI",
  APP_URI,
  {
    mimeType: RESOURCE_MIME_TYPE,
    description: "Read-only control panel for AI Film Studio V1",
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
  "open_ai_film_v1",
  {
    title: "短剧·大师静态V1",
    description:
      "打开「短剧·大师静态V1」只读面板：浏览原版 14 位电影大师方法论、工作流模板、机械解剖与声纹工具及 V1 项目文件（对原 V1 仓库零改动）。",
    inputSchema: {
      tab: z.enum(["masters", "workflows", "projects", "tools"]).optional(),
    },
    _meta: {
      ui: {
        resourceUri: APP_URI,
      },
      "com.google.antigravity/ui": {
        entrypoints: [
          { type: "aux_pane", title: "短剧·大师静态V1" },
          { type: "global", title: "短剧·大师静态V1" },
        ],
      },
    },
  },
  async ({ tab } = {}) => {
    const overview = collectV1Overview();
    const structured = {
      overview,
      selected_tab: tab || "masters",
    };
    const msg = overview.exists
      ? `已打开 AI 短剧 V1 只读面板（v${overview.version?.version || "0.2.0"}）：14 位大师素材 ${overview.masters.length} 份、工作流文档 ${overview.workflows.length} 份、模板目录 ${overview.templates.length} 个。`
      : `已打开 AI 短剧 V1 面板，但未找到目录 ${V1_ROOT}。`;
    return {
      content: [{ type: "text", text: msg }],
      structuredContent: structured,
    };
  }
);

registerAppTool(
  server,
  "app_v1_overview",
  {
    title: "Scan V1 Overview",
    description: "Read-only scan of V1 masters, workflows, templates, and projects.",
    inputSchema: {},
    _meta: {
      ui: {
        visibility: ["app"],
      },
    },
  },
  async () => asJsonToolResult(collectV1Overview())
);

registerAppTool(
  server,
  "app_v1_read_doc",
  {
    title: "Read V1 Document",
    description: "Read a text/markdown/json document strictly inside V1_ROOT (read-only).",
    inputSchema: {
      rel_path: z.string(),
    },
    _meta: {
      ui: {
        visibility: ["app"],
      },
    },
  },
  async ({ rel_path }) => {
    const target = safeRelPath(rel_path);
    if (!target) {
      return asJsonToolResult({ ok: false, error: "非法路径：只允许读取 V1 仓库内部文件" });
    }
    if (!fs.existsSync(target) || !fs.statSync(target).isFile()) {
      return asJsonToolResult({ ok: false, error: `文件不存在: ${rel_path}` });
    }
    if (!/\.(md|json|txt|yaml|yml|py)$/i.test(target)) {
      return asJsonToolResult({
        ok: false,
        error: `该文件为打包压缩包/非纯文本格式（${path.basename(target)}），请在 Finder 中按需查阅或改选 .md/.json 文档。`,
      });
    }
    return asJsonToolResult({
      ok: true,
      rel_path,
      content: readTextSafe(target),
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
