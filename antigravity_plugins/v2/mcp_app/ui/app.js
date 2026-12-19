import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
} from "@modelcontextprotocol/ext-apps";

const state = {
  v2Root: "",
  health: null,
  projects: [],
  selectedSlug: "",
  detail: null,
  activeTab: "shots",
  selectedArtifact: "",
  canMessage: false,
};

const app = new App({ name: "ai-film-studio-v2", version: "2.0.0" }, {});

function showToast(msg) {
  const el = document.getElementById("toast");
  if (!el) return;
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => el.classList.add("hidden"), 2800);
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
  const preset = document.getElementById("v2-preset")?.value || "test5s";
  const idea = (document.getElementById("v2-idea")?.value || "").trim();
  const slug = state.selectedSlug;
  if (preset === "test5s") {
    const scene = idea || "唐代书生深夜提灯推开古宅木门";
    return `/ai-film-v2 测一个 1 镜头（5 秒）样片：${scene}。先跑本地 8000 扩写 + 本地 8189 出分镜锚点图 + ChatCut 估价，先不要扣费提交。`;
  }
  if (preset === "gate") {
    const target = slug || idea || "test_clip_01";
    return `/ai-film-v2 检查项目 ${target} 的本地 10 次抽卡台账、img-gate 门禁状态并生成阶段 13–15 零费用计划。`;
  }
  const theme = idea || "古风志怪动态短剧";
  return `/ai-film-v2 新建并筹备「${theme}」，严格走路线 A 2.0：云端导演 + 本地 8000 文案 + 本地 8189 十次抽卡门禁 + ChatCut 估价确认。`;
}

function renderHealth() {
  const host = document.getElementById("v2-pills");
  if (!host) return;
  const h = state.health;
  if (!h) {
    host.innerHTML = '<span class="pill">探活中...</span>';
    return;
  }
  const llmOk = Boolean(h.local_llm?.reachable);
  const imgOk = Boolean(h.local_image?.reachable);
  const ffOk = Boolean(h.binaries?.ffmpeg?.found);
  const pills = [
    { text: `8000 文案 ${llmOk ? "在线" : "离线"}`, ok: llmOk },
    { text: `8189 生图 ${imgOk ? "在线" : "离线"}`, ok: imgOk },
    { text: `FFmpeg ${ffOk ? "就绪" : "缺失"}`, ok: ffOk },
  ];
  host.innerHTML = pills
    .map((p) => `<span class="pill ${p.ok ? "ok" : "warn"}">${escapeHtml(p.text)}</span>`)
    .join("");
}

function renderPromptBar() {
  const sendBtn = document.getElementById("btn-v2-send");
  if (sendBtn) {
    sendBtn.classList.toggle("hidden", !state.canMessage);
  }
}

function renderSidebar() {
  const host = document.getElementById("v2-projects");
  if (!host) return;
  if (!state.projects.length) {
    host.innerHTML = '<div class="muted">01_PROJECTS 暂无项目，可在上方新建或直接发指令测试。</div>';
    return;
  }
  host.innerHTML = state.projects
    .map((p) => {
      const act = p.slug === state.selectedSlug ? "active" : "";
      return `<button type="button" class="proj-btn ${act}" data-slug="${escapeHtml(p.slug)}">
        <strong>${escapeHtml(p.slug)}</strong>
        <span class="muted">镜头 ${p.shot_count} · 抽卡台账 ${p.ledger_count} · 计划 ${(p.artifacts || []).length}</span>
      </button>`;
    })
    .join("");

  host.querySelectorAll("button[data-slug]").forEach((btn) => {
    btn.addEventListener("click", () => selectProject(btn.dataset.slug));
  });
}

function renderWorkspace() {
  document.querySelectorAll(".tab-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === state.activeTab);
  });

  const body = document.getElementById("v2-tab-content");
  if (!body) return;

  if (state.activeTab === "env") {
    const h = state.health || {};
    const mm = h.config?.minimax || {};
    body.innerHTML = `
      <div class="card">
        <strong>本地 8000 文案服务</strong>
        <div class="muted">状态: ${h.local_llm?.reachable ? "在线" : "离线"} · 模型: ${escapeHtml((h.local_llm?.models || []).join(", ") || "未检测到")}</div>
      </div>
      <div class="card">
        <strong>本地 8189 生图服务</strong>
        <div class="muted">状态: ${h.local_image?.reachable ? "在线" : "离线"} · 模型: ${escapeHtml((h.local_image?.models || []).join(", ") || "未检测到")}</div>
      </div>
      <div class="card">
        <strong>FFmpeg / FFprobe</strong>
        <div class="muted">ffmpeg: ${escapeHtml(h.binaries?.ffmpeg?.path || "缺失")}</div>
        <div class="muted">ffprobe: ${escapeHtml(h.binaries?.ffprobe?.path || "缺失")}</div>
      </div>
      <div class="card">
        <strong>MiniMax 云端 API（可选并行管线）</strong>
        <div class="muted">密钥状态: ${mm.api_key_set ? "已配置（.env）" : "未配置"} · 地址: ${escapeHtml(mm.base_url || "https://api.minimax.chat/v1")}</div>
        <div class="muted">视频模型: ${escapeHtml(mm.default_model || "MiniMax-Hailuo-2.3")} · 配音模型: ${escapeHtml(mm.tts_model || "speech-02-hd")}</div>
      </div>
    `;
    return;
  }

  const d = state.detail;
  if (!d || !d.ok) {
    body.innerHTML = '<div class="card muted">请选择或新建一个 V2 项目（如 <code>test_clip_01</code>），即可在此查看分镜、十次抽卡熔断台账，并零费用生成阶段 13–15 计划。</div>';
    return;
  }

  if (state.activeTab === "shots") {
    const shotsHtml = (d.shots || []).length
      ? d.shots
          .map(
            (s) => `<div class="card">
              <strong>${escapeHtml(s.shot_id)}</strong> <span class="pill">${escapeHtml(s.duration_sec ?? s.duration ?? 4)}s</span>
              <div class="muted" style="margin-top:4px;">锚点: ${escapeHtml((s.asset_refs || []).join(", "))}</div>
              <div style="margin-top:4px;">${escapeHtml(s.prompt || "")}</div>
            </div>`
          )
          .join("")
      : '<div class="muted">暂无分镜</div>';

    const ledgersHtml = (d.ledgers || []).length
      ? d.ledgers
          .map(
            (l) => `<div class="card">
              <strong>资产 ${escapeHtml(l.asset_id)}</strong>
              <span class="pill ${l.builtin_fallback_unlocked ? "warn" : "ok"}">
                已抽 ${(l.attempts || []).length}/10 · 驳回 ${l.rejected_count || 0}/10 · ${l.builtin_fallback_unlocked ? "云端回退已解锁" : "门禁锁定中"}
              </span>
              ${l.canonical_path ? `<div class="muted" style="margin-top:4px;">正式锚点: ${escapeHtml(l.canonical_path)}</div>` : ""}
            </div>`
          )
          .join("")
      : '<div class="muted">暂无生图抽卡台账（可用 CLI <code>img-gen</code> 或对话指令触发本地 8189 生图）</div>';

    body.innerHTML = `<div><strong>分镜列表 (${(d.shots || []).length})</strong></div>${shotsHtml}<div style="margin-top:10px;"><strong>十次抽卡熔断台账</strong></div>${ledgersHtml}`;
    return;
  }

  // plans tab
  const stageFiles = d.stage_files || [];
  if (!state.selectedArtifact && stageFiles.length) {
    state.selectedArtifact = stageFiles[0].rel_path;
  }
  const activeFile = stageFiles.find((f) => f.rel_path === state.selectedArtifact) || stageFiles[0];

  body.innerHTML = `
    <div class="card">
      <div style="margin-bottom:6px;"><strong>阶段 13–15 一键生成计划（0 费用，绝不触发扣费出片）</strong></div>
      <div class="btn-grid">
        <button type="button" class="action-btn primary" data-action="video-plan" data-option="chatcut_mcp">13. ChatCut 估价/提交计划</button>
        <button type="button" class="action-btn" data-action="video-plan" data-option="minimax_h3_api">13. MiniMax H3 Dry-Run</button>
        <button type="button" class="action-btn" data-action="video-plan" data-option="manual_batch_export">13. 网页端外发清单</button>
        <button type="button" class="action-btn" data-action="audio-plan" data-option="">14. 空间声场 &amp; Foley 计划</button>
        <button type="button" class="action-btn" data-action="tts-plan" data-option="minimax_tts">14. MiniMax 配音 Dry-Run</button>
        <button type="button" class="action-btn" data-action="build-srt" data-option="">14. 生成 SRT 字幕</button>
        <button type="button" class="action-btn" data-action="audio-render" data-option="">14. 执行 FFmpeg 空间混音</button>
        <button type="button" class="action-btn" data-action="export-timeline" data-option="chatcut_mcp">15. ChatCut 时间线计划</button>
        <button type="button" class="action-btn" data-action="export-timeline" data-option="fcpxml">15. 导出 FCPXML 1.10</button>
        <button type="button" class="action-btn" data-action="export-timeline" data-option="jianying_manifest">15. 导出剪映清单</button>
        <button type="button" class="action-btn" data-action="export-timeline" data-option="direct_mp4">15. 直出 MP4 合成计划</button>
        <button type="button" class="action-btn amber" data-action="render-mp4" data-option="direct_mp4">15. 一键合成 MP4 成片</button>
      </div>
    </div>
    <div class="btn-grid">
      ${stageFiles
        .map(
          (f) => `<button type="button" class="artifact-btn ${activeFile?.rel_path === f.rel_path ? "primary" : ""}" data-rel="${escapeHtml(f.rel_path)}">${escapeHtml(f.rel_path)}</button>`
        )
        .join("")}
    </div>
    ${
      activeFile
        ? `<div class="card"><div class="muted" style="margin-bottom:6px;">${escapeHtml(activeFile.rel_path)}</div><pre class="code">${escapeHtml(activeFile.content)}</pre></div>`
        : '<div class="muted">点击上方任意阶段按钮即可立刻生成并预览计划文件。</div>'
    }
  `;

  body.querySelectorAll(".action-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const action = btn.dataset.action;
      const option = btn.dataset.option;
      showToast(`正在生成 ${action} (${option || "default"})...`);
      const res = await app.callServerTool({
        name: "app_v2_run_action",
        arguments: { slug: state.selectedSlug, action, option },
      });
      const out = unwrapToolJson(res);
      if (out?.ok) {
        state.detail = out.detail;
        state.selectedArtifact = "";
        await refreshProjectsOnly();
        renderWorkspace();
        showToast("计划已生成并保存");
      } else {
        showToast(`失败：${out?.error || "未知错误"}`);
      }
    });
  });

  body.querySelectorAll(".artifact-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.selectedArtifact = btn.dataset.rel;
      renderWorkspace();
    });
  });
}

async function selectProject(slug) {
  if (!slug) {
    state.selectedSlug = "";
    state.detail = null;
    renderSidebar();
    renderWorkspace();
    return;
  }
  state.selectedSlug = slug;
  state.selectedArtifact = "";
  const res = await app.callServerTool({
    name: "app_v2_project_detail",
    arguments: { slug },
  });
  state.detail = unwrapToolJson(res);
  renderSidebar();
  renderWorkspace();
}

async function refreshProjectsOnly() {
  const res = await app.callServerTool({ name: "app_v2_list_projects", arguments: {} });
  const data = unwrapToolJson(res);
  if (data && Array.isArray(data.projects)) {
    state.projects = data.projects;
    renderSidebar();
  }
}

async function refreshAll() {
  const [hRes, pRes] = await Promise.all([
    app.callServerTool({ name: "app_v2_health", arguments: {} }),
    app.callServerTool({ name: "app_v2_list_projects", arguments: {} }),
  ]);
  const hData = unwrapToolJson(hRes);
  const pData = unwrapToolJson(pRes);
  if (hData) state.health = hData;
  if (pData && Array.isArray(pData.projects)) state.projects = pData.projects;
  renderHealth();
  const target = state.selectedSlug || state.projects[0]?.slug || "";
  await selectProject(target);
}

function setupHandlers() {
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.activeTab = btn.dataset.tab;
      renderWorkspace();
    });
  });

  document.getElementById("btn-v2-refresh")?.addEventListener("click", async () => {
    await refreshAll();
    showToast("已刷新探活与项目列表");
  });

  document.getElementById("btn-v2-copy")?.addEventListener("click", async () => {
    await copyText(buildPromptText());
  });

  document.getElementById("btn-v2-send")?.addEventListener("click", async () => {
    const text = buildPromptText();
    await app.sendMessage({ role: "user", content: [{ type: "text", text }] });
    showToast("已发送 /ai-film-v2 指令到对话");
  });

  document.getElementById("btn-v2-init")?.addEventListener("click", async () => {
    const input = document.getElementById("v2-new-slug");
    const slug = (input?.value || "").trim() || `clip_${Date.now().toString().slice(-6)}`;
    const res = await app.callServerTool({
      name: "app_v2_init_project",
      arguments: { slug },
    });
    const data = unwrapToolJson(res);
    if (data?.ok) {
      if (input) input.value = "";
      state.projects = data.projects || [];
      state.selectedSlug = data.slug;
      state.detail = data.detail;
      renderSidebar();
      renderWorkspace();
      showToast(`已创建 V2 项目 ${data.slug}`);
    } else {
      showToast(`创建失败：${data?.error || "未知错误"}`);
    }
  });
}

app.ontoolresult = async (result) => {
  const data = unwrapToolJson(result);
  if (!data) return;
  if (data.v2_root) state.v2Root = data.v2_root;
  if (data.health) state.health = data.health;
  if (Array.isArray(data.projects)) state.projects = data.projects;
  if (data.selected_slug) state.selectedSlug = data.selected_slug;
  if (data.detail) state.detail = data.detail;
  if (data.selected_tab) state.activeTab = data.selected_tab;
  renderHealth();
  renderSidebar();
  renderWorkspace();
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
  if (!state.health) {
    await refreshAll();
  }
}

init().catch((err) => {
  const body = document.getElementById("v2-tab-content");
  if (body) body.innerHTML = `<div class="card">初始化失败：${escapeHtml(err?.message || String(err))}</div>`;
});
