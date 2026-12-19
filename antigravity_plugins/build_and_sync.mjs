import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const sharedNodeModules = path.resolve(
  __dirname,
  "..",
  "..",
  "content-factory",
  "mcp_app",
  "node_modules"
);

const nodePaths = [sharedNodeModules].filter((p) => fs.existsSync(p));
const require = createRequire(import.meta.url);
let esbuild;
for (const np of nodePaths) {
  const cand = path.join(np, "esbuild", "lib", "main.js");
  if (fs.existsSync(cand)) {
    esbuild = require(cand);
    break;
  }
}
if (!esbuild) {
  throw new Error("未找到 esbuild，请确认 content-factory/mcp_app/node_modules 存在。");
}

function copyRecursive(src, dst) {
  if (!fs.existsSync(src)) {
    throw new Error(`源路径不存在: ${src}`);
  }
  const stat = fs.statSync(src);
  if (stat.isDirectory()) {
    fs.mkdirSync(dst, { recursive: true });
    for (const ent of fs.readdirSync(src)) {
      if (ent === "__pycache__" || ent === ".DS_Store") continue;
      copyRecursive(path.join(src, ent), path.join(dst, ent));
    }
  } else {
    fs.mkdirSync(path.dirname(dst), { recursive: true });
    fs.copyFileSync(src, dst);
  }
}

const TARGETS = [
  {
    key: "v1",
    installName: "ai-film-studio-v1",
    title: "AI 短剧 V1 · 只读工作台",
    bodyHtml: `
<div class="app-shell">
  <header class="topbar">
    <div class="brand">
      <span class="badge">AI 短剧 V1</span>
      <div id="v1-pills" class="brand"></div>
    </div>
    <button id="btn-v1-refresh" type="button">刷新目录</button>
  </header>

  <section class="prompt-bar">
    <div class="prompt-row">
      <input id="v1-topic" type="text" placeholder="输入短剧题材，例如：唐代古风志怪短片《画壁》" />
      <button id="btn-v1-copy" type="button">📋 复制 /ai-film-v1 指令</button>
      <button id="btn-v1-send" class="primary hidden" type="button">⚡ 发送给 AI 启动 V1</button>
    </div>
    <div class="muted">左侧栏全局视图支持只读查阅 14 位电影大师方法论、题材工作流与模板；如需让 AI 执导，点击复制指令粘贴到任意对话即可。</div>
  </section>

  <div class="tabs">
    <button type="button" class="tab-btn active" data-tab="masters">14 位电影大师</button>
    <button type="button" class="tab-btn" data-tab="workflows">工作流与模板</button>
    <button type="button" class="tab-btn" data-tab="projects">V1 项目文件</button>
    <button type="button" class="tab-btn" data-tab="tools">机械解剖 &amp; 声纹工具</button>
  </div>

  <div class="split">
    <aside id="v1-list" class="list-pane"></aside>
    <main id="v1-preview" class="preview-pane"></main>
  </div>
</div>
<div id="toast" class="toast hidden"></div>`,
  },
  {
    key: "v2",
    installName: "ai-film-studio-v2",
    title: "AI 短剧 V2 · 路线 A 2.0",
    bodyHtml: `
<div class="app-shell">
  <header class="topbar">
    <div class="brand">
      <span class="badge">AI 短剧 V2</span>
      <div id="v2-pills" class="brand"></div>
    </div>
    <button id="btn-v2-refresh" type="button">刷新探活</button>
  </header>

  <section class="prompt-bar">
    <div class="row">
      <select id="v2-preset" aria-label="快捷指令模板">
        <option value="test5s">5 秒单镜头试水（本地生图 + ChatCut 估价）</option>
        <option value="new">全流程动态短剧筹备（路线 A 2.0）</option>
        <option value="gate">检查十次抽卡门禁 &amp; 生成阶段 13-15 计划</option>
      </select>
      <input id="v2-idea" class="grow" type="text" placeholder="题材或场景描述，例如：唐代书生深夜提灯推开古宅木门" />
      <button id="btn-v2-copy" type="button">📋 复制 /ai-film-v2 指令</button>
      <button id="btn-v2-send" class="amber hidden" type="button">⚡ 发送给 AI 开跑</button>
    </div>
  </section>

  <div class="main-layout">
    <aside class="sidebar">
      <div class="row" style="margin-bottom:10px;">
        <input id="v2-new-slug" style="width:100%;" type="text" placeholder="新项目 slug，如 test_clip_01" />
        <button id="btn-v2-init" class="primary" style="width:100%;" type="button">＋ 新建 V2 项目</button>
      </div>
      <div id="v2-projects"></div>
    </aside>

    <main class="workspace">
      <div class="tabs">
        <button type="button" class="tab-btn active" data-tab="shots">分镜与十次抽卡台账</button>
        <button type="button" class="tab-btn" data-tab="plans">阶段 13–15 计划</button>
        <button type="button" class="tab-btn" data-tab="env">本地模型与环境</button>
      </div>
      <div id="v2-tab-content"></div>
    </main>
  </div>
</div>
<div id="toast" class="toast hidden"></div>`,
  },
];

async function buildOne(target) {
  const baseDir = path.join(__dirname, target.key);
  const mcpDir = path.join(baseDir, "mcp_app");
  const distDir = path.join(mcpDir, "dist");
  fs.mkdirSync(distDir, { recursive: true });

  const css = fs.readFileSync(path.join(mcpDir, "ui", "styles.css"), "utf8");
  const uiBundled = await esbuild.build({
    entryPoints: [path.join(mcpDir, "ui", "app.js")],
    bundle: true,
    minify: true,
    format: "iife",
    write: false,
    platform: "browser",
    target: ["es2022"],
    nodePaths,
  });

  const html = `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>${target.title}</title>
<style>${css}</style>
</head>
<body>
${target.bodyHtml}
<script>${uiBundled.outputFiles[0].text}</script>
</body>
</html>`;

  const outHtml = path.join(distDir, "app.html");
  fs.writeFileSync(outHtml, html, "utf8");
  const htmlBytes = Buffer.byteLength(html, "utf8");
  if (htmlBytes >= 1024 * 1024) {
    throw new Error(`${target.key} app.html too large: ${htmlBytes}`);
  }

  const outServer = path.join(distDir, "server.cjs");
  await esbuild.build({
    entryPoints: [path.join(mcpDir, "server.mjs")],
    bundle: true,
    minify: false,
    format: "cjs",
    platform: "node",
    target: ["node18"],
    outfile: outServer,
    nodePaths,
    define: {
      "import.meta.url": "import_meta_url_placeholder",
    },
    banner: {
      js: "const import_meta_url_placeholder = require('node:url').pathToFileURL(__filename).href;",
    },
  });
  const serverBytes = fs.statSync(outServer).size;
  console.log(`[OK] Built ${target.installName}: app.html (${htmlBytes} B), server.cjs (${serverBytes} B)`);
  return { pluginSrcDir: path.join(baseDir, "plugin"), distDir };
}

const doSync = process.argv.includes("--sync");
const onlyArg = process.argv.find((a) => a.startsWith("--only="));
const onlyKey = onlyArg ? onlyArg.slice("--only=".length).trim() : "";
const selectedTargets = onlyKey
  ? TARGETS.filter((t) => t.key === onlyKey)
  : TARGETS;
if (!selectedTargets.length) {
  throw new Error(`未找到目标插件: ${onlyKey}（可选 v1 / v2）`);
}
const pluginsRoot = path.join(os.homedir(), ".gemini", "config", "plugins");

for (const target of selectedTargets) {
  const { pluginSrcDir, distDir } = await buildOne(target);
  if (doSync) {
    const installDir = path.join(pluginsRoot, target.installName);
    if (fs.existsSync(installDir)) {
      fs.rmSync(installDir, { recursive: true, force: true });
    }
    copyRecursive(pluginSrcDir, installDir);
    copyRecursive(distDir, path.join(installDir, "mcp_app", "dist"));
    console.log(`[OK] Synced ${target.installName} -> ${installDir}`);
  }
}
