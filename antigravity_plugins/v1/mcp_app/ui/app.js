import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
} from "@modelcontextprotocol/ext-apps";

const state = {
  overview: null,
  activeTab: "masters",
  selectedRelPath: "",
  docContent: "",
  docError: "",
  canMessage: false,
};

const app = new App({ name: "ai-film-studio-v1", version: "1.0.0" }, {});

function showToast(msg) {
  const el = document.getElementById("toast");
  if (!el) return;
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => el.classList.add("hidden"), 2600);
}

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function unwrapToolJson(result) {
  if (!result) return null;
  if (result.structuredContent) return result.structuredContent;
  const textBlock = (result.content || []).find((c) => c.type === "text" && c.text);
  if (textBlock) {
    try {
      return JSON.parse(textBlock.text);
    } catch {
      return { text: textBlock.text };
    }
  }
  return null;
}

function applyHostTheme(ctx) {
  if (!ctx) return;
  if (ctx.theme) applyDocumentTheme(ctx.theme);
  if (ctx.styles && ctx.styles.variables) {
    applyHostStyleVariables(ctx.styles.variables);
  }
}

async function copyText(text, label = "已复制指令") {
  try {
    await navigator.clipboard.writeText(text);
    showToast(label);
  } catch {
    const ta = document.createElement("textarea");
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    ta.remove();
    showToast(label);
  }
}

function buildPromptText() {
  const topic = (document.getElementById("v1-topic")?.value || "").trim() || "古风志怪短片";
  return `/ai-film-v1 请严格按 V1 原版 14 位电影大师流程筹备「${topic}」（不修改原 V1 系统源码）。`;
}

function renderHeader() {
  const pillsEl = document.getElementById("v1-pills");
  if (!pillsEl) return;
  const ov = state.overview;
  if (!ov) {
    pillsEl.innerHTML = '<span class="pill">扫描 V1 仓库中...</span>';
    return;
  }
  const v = ov.version || {};
  const list = [
    { text: ov.exists ? `V1 v${v.version || "0.2.0"} · 只读挂载` : "未找到 V1 目录", ok: ov.exists },
    { text: `${(ov.masters || []).length} 份大师资料`, ok: (ov.masters || []).length > 0 },
    { text: `${(ov.workflows || []).length} 份工作流`, ok: (ov.workflows || []).length > 0 },
    { text: `${(ov.templates || []).length} 个目录模板`, ok: (ov.templates || []).length > 0 },
  ];
  pillsEl.innerHTML = list
    .map((p) => `<span class="pill ${p.ok ? "ok" : ""}">${escapeHtml(p.text)}</span>`)
    .join("");
}

function renderPromptBar() {
  const sendBtn = document.getElementById("btn-v1-send");
  if (sendBtn) {
    sendBtn.classList.toggle("hidden", !state.canMessage);
  }
}

async function openDoc(relPath) {
  state.selectedRelPath = relPath;
  state.docContent = "读取中...";
  state.docError = "";
  renderListAndPreview();

  const res = await app.callServerTool({
    name: "app_v1_read_doc",
    arguments: { rel_path: relPath },
  });
  const data = unwrapToolJson(res) || {};
  if (data.ok) {
    state.docContent = data.content || "";
    state.docError = "";
  } else {
    state.docContent = "";
    state.docError = data.error || "无法读取文件";
  }
  renderListAndPreview();
}

function renderItemButtons(items, emptyText) {
  if (!items || !items.length) {
    return `<div class="muted">${escapeHtml(emptyText)}</div>`;
  }
  return items
    .map((item) => {
      const sel = state.selectedRelPath === item.rel_path ? "selected" : "";
      const tag = item.readable ? "文本/代码" : (item.kind === "audio" ? "音频样本" : "ZIP 包");
      return `<button type="button" class="item-btn ${sel}" data-rel="${escapeHtml(item.rel_path)}">
        <span>${escapeHtml(item.name)}</span>
        <span class="item-tag">${escapeHtml(tag)}</span>
      </button>`;
    })
    .join("");
}

function renderListAndPreview() {
  document.querySelectorAll(".tab-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === state.activeTab);
  });

  const listEl = document.getElementById("v1-list");
  const prevEl = document.getElementById("v1-preview");
  if (!listEl || !prevEl) return;

  const ov = state.overview;
  if (!ov) {
    listEl.innerHTML = '<div class="muted">加载中...</div>';
    return;
  }

  let listHtml = "";
  if (state.activeTab === "masters") {
    listHtml += '<div class="group-title">14 位电影大师方法论</div>';
    listHtml += renderItemButtons(ov.masters, "暂无大师文件");
    listHtml += '<div class="group-title">V1 核心协议</div>';
    listHtml += renderItemButtons(ov.core_docs, "暂无核心文档");
  } else if (state.activeTab === "workflows") {
    listHtml += '<div class="group-title">V1 题材工作流</div>';
    listHtml += renderItemButtons(ov.workflows, "暂无工作流");
    listHtml += '<div class="group-title">标准 12 级目录模板</div>';
    const tplFiles = [];
    for (const dir of ov.templates || []) {
      tplFiles.push({ name: `📁 ${dir.name} (${(dir.files || []).length})`, rel_path: "", readable: false });
      for (const f of dir.files || []) {
        tplFiles.push({ name: `  └ ${f.name}`, rel_path: f.rel_path, readable: f.readable });
      }
    }
    listHtml += tplFiles.length
      ? tplFiles
          .map((item) => {
            if (!item.rel_path) {
              return `<div class="muted" style="margin:6px 0 3px;">${escapeHtml(item.name)}</div>`;
            }
            const sel = state.selectedRelPath === item.rel_path ? "selected" : "";
            return `<button type="button" class="item-btn ${sel}" data-rel="${escapeHtml(item.rel_path)}">
              <span>${escapeHtml(item.name)}</span>
              <span class="item-tag">${item.readable ? "预览" : "文件"}</span>
            </button>`;
          })
          .join("")
      : '<div class="muted">暂无模板</div>';
  } else if (state.activeTab === "tools") {
    listHtml += '<div class="group-title">机械解剖 (Anatomy) &amp; 声纹工具 (VoiceStudio)</div>';
    listHtml += renderItemButtons(ov.extra_tools, "未检测到 Anatomy 或 VoiceStudio 文件");
  } else {
    listHtml += '<div class="group-title">V1 已有项目（01_PROJECTS）</div>';
    const projItems = [];
    for (const proj of ov.projects || []) {
      projItems.push({ header: `🎬 ${proj.slug}` });
      for (const f of proj.files || []) {
        projItems.push(f);
      }
    }
    listHtml += projItems.length
      ? projItems
          .map((item) => {
            if (item.header) {
              return `<div class="group-title">${escapeHtml(item.header)}</div>`;
            }
            const sel = state.selectedRelPath === item.rel_path ? "selected" : "";
            return `<button type="button" class="item-btn ${sel}" data-rel="${escapeHtml(item.rel_path)}">
              <span>${escapeHtml(item.name)}</span>
              <span class="item-tag">预览</span>
            </button>`;
          })
          .join("")
      : '<div class="muted">01_PROJECTS 暂无项目（可通过上方指令启动 V1 新建项目）</div>';
  }

  listEl.innerHTML = listHtml;
  listEl.querySelectorAll("button[data-rel]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const rel = btn.dataset.rel;
      if (rel) openDoc(rel);
    });
  });

  if (state.docError) {
    prevEl.innerHTML = `<div class="muted" style="color:var(--danger);">${escapeHtml(state.docError)}</div>`;
  } else if (state.selectedRelPath) {
    prevEl.innerHTML = `<div class="group-title">${escapeHtml(state.selectedRelPath)}（只读）</div><pre class="doc-view">${escapeHtml(state.docContent)}</pre>`;
  } else {
    prevEl.innerHTML = '<div class="muted">点击左侧任意 .md / .json 文档即可只读预览，不会修改原 V1 仓库。</div>';
  }
}

async function refreshOverview() {
  const res = await app.callServerTool({ name: "app_v1_overview", arguments: {} });
  const data = unwrapToolJson(res);
  if (data) {
    state.overview = data;
    renderHeader();
    renderListAndPreview();
  }
}

function setupHandlers() {
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.activeTab = btn.dataset.tab;
      renderListAndPreview();
    });
  });

  document.getElementById("btn-v1-refresh")?.addEventListener("click", async () => {
    await refreshOverview();
    showToast("已重新扫描 V1 只读目录");
  });

  document.getElementById("btn-v1-copy")?.addEventListener("click", async () => {
    await copyText(buildPromptText());
  });

  document.getElementById("btn-v1-send")?.addEventListener("click", async () => {
    const text = buildPromptText();
    await app.sendMessage({ role: "user", content: [{ type: "text", text }] });
    showToast("已发送 /ai-film-v1 指令到对话");
  });
}

app.ontoolresult = async (result) => {
  const data = unwrapToolJson(result);
  if (!data) return;
  if (data.overview) state.overview = data.overview;
  if (data.selected_tab) state.activeTab = data.selected_tab;
  renderHeader();
  renderListAndPreview();
};

app.onhostcontextchanged = (ctx) => applyHostTheme(ctx);
app.ontoolcancelled = () => showToast("操作已取消");

async function init() {
  setupHandlers();
  await app.connect();
  applyHostTheme(app.getHostContext());
  const caps = app.getHostCapabilities() || {};
  state.canMessage = Boolean(caps.message);
  renderPromptBar();
  if (!state.overview) {
    await refreshOverview();
  }
}

init().catch((err) => {
  const prevEl = document.getElementById("v1-preview");
  if (prevEl) prevEl.innerHTML = `<div class="muted">初始化失败：${escapeHtml(err?.message || String(err))}</div>`;
});
