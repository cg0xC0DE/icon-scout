// ============================================================
// IconScout - 前端主逻辑
// ============================================================
const API_BASE = (window.APP_CONFIG && window.APP_CONFIG.apiBase) ? window.APP_CONFIG.apiBase : "http://localhost:55123";

// ============================================================
// 页面切换
// ============================================================
function showPage(pageId) {
    document.querySelectorAll(".page").forEach(p => p.classList.remove("active"));
    document.getElementById(pageId).classList.add("active");
}

function goHome() {
    showPage("search-page");
    loadExistingTasks();
}

// ============================================================
// 搜索入口
// ============================================================
function doSearch() {
    const input = document.getElementById("search-input");
    const vendor = input.value.trim();
    if (!vendor) return;
    executeSearch(vendor);
}

function doSearchFromTop() {
    const input = document.getElementById("top-search-input");
    const vendor = input.value.trim();
    if (!vendor) return;
    executeSearch(vendor);
}

function quickSearch(vendor) {
    document.getElementById("search-input").value = vendor;
    executeSearch(vendor);
}

function forceResearch() {
    const vendor = document.getElementById("vendor-name").textContent.trim()
        || document.getElementById("top-search-input").value.trim();
    if (!vendor) return;
    showPage("search-page");
    document.getElementById("search-input").value = vendor;
    executeSearch(vendor, true);
}

// Enter 键搜索
document.addEventListener("DOMContentLoaded", () => {
    document.getElementById("search-input").addEventListener("keydown", e => {
        if (e.key === "Enter") doSearch();
    });
    // 加载已有任务
    loadExistingTasks();
});

// ============================================================
// 执行搜索
// ============================================================
async function executeSearch(vendor, force) {
    try {
        let url = `${API_BASE}/api/icon/search?vendor=${encodeURIComponent(vendor)}`;
        if (force) url += "&force=1";
        const resp = await fetch(url);
        const data = await resp.json();

        if (data.status === "found") {
            showResultPage(data, vendor, true);
        } else if (data.status === "task_created") {
            // 异步任务，在首页创建任务卡片
            createTaskCard(data.task_id, vendor);
            connectSSE(data.task_id, vendor);
        }
    } catch (err) {
        console.error("搜索失败:", err);
    }
}

// ============================================================
// 任务卡片管理
// ============================================================
function createTaskCard(taskId, vendor) {
    const area = document.getElementById("task-cards-area");

    // 避免重复
    if (document.getElementById(`task-card-${taskId}`)) return;

    const card = document.createElement("div");
    card.className = "task-card";
    card.id = `task-card-${taskId}`;
    card.innerHTML = `
        <div class="task-card-header">
            <div class="task-card-vendor">${vendor}</div>
            <div class="task-card-status" id="task-status-${taskId}">正在初始化搜索...</div>
        </div>
        <div class="task-card-progress">
            <div class="progress-bar">
                <div class="progress-fill" id="task-fill-${taskId}" style="width:5%"></div>
            </div>
        </div>
        <div class="task-card-log" id="task-log-${taskId}"></div>
    `;
    area.prepend(card);
}

// ============================================================
// SSE 实时进度
// ============================================================
function connectSSE(taskId, vendor) {
    const es = new EventSource(`${API_BASE}/api/task/${taskId}/stream`);

    es.onmessage = (event) => {
        try {
            const step = JSON.parse(event.data);
            if (step.phase === "heartbeat") return;
            updateTaskCard(taskId, step);
        } catch (e) {
            console.warn("SSE 解析失败:", e);
        }
    };

    es.onerror = () => {
        es.close();
        // 尝试获取最终状态
        setTimeout(() => fetchTaskFinalStatus(taskId, vendor), 1000);
    };
}

function updateTaskCard(taskId, step) {
    const statusEl = document.getElementById(`task-status-${taskId}`);
    const fillEl = document.getElementById(`task-fill-${taskId}`);
    const logEl = document.getElementById(`task-log-${taskId}`);
    const card = document.getElementById(`task-card-${taskId}`);

    if (!statusEl) return;

    const phase = step.phase;
    const msg = step.message || "";

    // 已完成/失败的卡片不再被历史步骤覆盖状态文字
    if (card.classList.contains("task-done") || card.classList.contains("task-failed")) {
        if (phase !== "completed" && phase !== "end" && phase !== "error") return;
    }

    // 更新状态文字
    statusEl.textContent = msg;

    // 更新进度条
    if (step.index && step.total) {
        const pct = Math.round((step.index / step.total) * 80) + 10;
        fillEl.style.width = pct + "%";
    }

    // 追加日志行
    const logPhases = ["strategy_start", "strategy_done", "resolve", "resolve_done",
        "download", "saving", "filtering", "llm_ranking", "llm_colors"];
    if (logPhases.includes(phase)) {
        const line = document.createElement("div");
        line.className = "task-log-line";
        const icon = phase === "strategy_done"
            ? (step.count > 0 ? "✅" : "⬜")
            : phase === "resolve_done" ? "🌐"
            : phase === "saving" ? "💾"
            : phase === "filtering" ? "🔬"
            : phase === "llm_ranking" ? "🤖"
            : phase === "llm_colors" ? "🎨"
            : "🔍";
        line.innerHTML = `<span class="log-icon">${icon}</span><span class="log-text">${msg}</span>`;
        logEl.appendChild(line);
        logEl.scrollTop = logEl.scrollHeight;
    }

    // 完成
    if (phase === "completed" || phase === "end") {
        fillEl.style.width = "100%";
        fillEl.classList.add("done");
        statusEl.textContent = msg || "搜索完成";
        card.classList.add("task-done");

        // 添加查看结果按钮
        const vendor = card.querySelector(".task-card-vendor").textContent;
        if (!card.querySelector(".task-card-actions")) {
            const actions = document.createElement("div");
            actions.className = "task-card-actions";
            actions.innerHTML = `<button onclick="viewTaskResult('${taskId}', '${vendor}')">查看结果</button>`;
            card.appendChild(actions);
        }
    }

    // 失败
    if (phase === "error") {
        fillEl.style.width = "100%";
        fillEl.classList.add("error");
        statusEl.textContent = msg || "搜索失败";
        card.classList.add("task-failed");
    }
}

async function fetchTaskFinalStatus(taskId, vendor) {
    try {
        const resp = await fetch(`${API_BASE}/api/task/${taskId}`);
        const task = await resp.json();
        if (task.status === "completed") {
            updateTaskCard(taskId, { phase: "completed", message: "搜索完成" });
        } else if (task.status === "failed") {
            updateTaskCard(taskId, { phase: "error", message: task.error || "搜索失败" });
        }
    } catch (e) {
        console.warn("获取任务状态失败:", e);
    }
}

// ============================================================
// 查看任务结果
// ============================================================
async function viewTaskResult(taskId, vendor) {
    try {
        const resp = await fetch(`${API_BASE}/api/task/${taskId}`);
        const task = await resp.json();

        if (task.status === "completed" && task.data) {
            showResultPage(task.data, vendor);
        } else {
            // 尝试直接搜索
            const resp2 = await fetch(`${API_BASE}/api/icon/search?vendor=${encodeURIComponent(vendor)}`);
            const data = await resp2.json();
            if (data.status === "found") {
                showResultPage(data, vendor);
            }
        }
    } catch (e) {
        console.error("获取结果失败:", e);
    }
}

// ============================================================
// 加载已有任务（页面刷新/返回首页时）
// ============================================================
async function loadExistingTasks() {
    try {
        const resp = await fetch(`${API_BASE}/api/tasks`);
        const data = await resp.json();
        const area = document.getElementById("task-cards-area");

        for (const task of (data.tasks || []).reverse()) {
            const tid = task.task_id;
            const vendor = task.vendor;
            const status = task.status;

            // 避免重复
            if (document.getElementById(`task-card-${tid}`)) continue;

            const card = document.createElement("div");
            card.className = `task-card ${status === "completed" ? "task-done" : status === "failed" ? "task-failed" : ""}`;
            card.id = `task-card-${tid}`;

            const pct = status === "completed" || status === "failed" ? 100
                : task.progress && task.progress.length > 0 ? 50 : 5;

            card.innerHTML = `
                <div class="task-card-header">
                    <div class="task-card-vendor">${vendor}</div>
                    <div class="task-card-status" id="task-status-${tid}">
                        ${status === "completed" ? "搜索完成" : status === "failed" ? "搜索失败" : "搜索中..."}
                    </div>
                </div>
                <div class="task-card-progress">
                    <div class="progress-bar">
                        <div class="progress-fill ${status === "completed" ? "done" : status === "failed" ? "error" : ""}"
                             id="task-fill-${tid}" style="width:${pct}%"></div>
                    </div>
                </div>
                <div class="task-card-log" id="task-log-${tid}"></div>
            `;

            // 渲染已有日志
            const logEl = card.querySelector(".task-card-log");
            const logPhases2 = ["strategy_start", "strategy_done", "resolve", "resolve_done",
                "download", "saving", "filtering", "llm_ranking", "llm_colors"];
            for (const step of (task.progress || [])) {
                if (logPhases2.includes(step.phase)) {
                    const line = document.createElement("div");
                    line.className = "task-log-line";
                    const icon = step.phase === "strategy_done"
                        ? (step.count > 0 ? "✅" : "⬜")
                        : step.phase === "resolve_done" ? "🌐"
                        : step.phase === "saving" ? "💾"
                        : step.phase === "filtering" ? "🔬"
                        : step.phase === "llm_ranking" ? "🤖"
                        : step.phase === "llm_colors" ? "🎨" : "🔍";
                    line.innerHTML = `<span class="log-icon">${icon}</span><span class="log-text">${step.message}</span>`;
                    logEl.appendChild(line);
                }
            }

            // 添加操作按钮
            if (status === "completed") {
                const actions = document.createElement("div");
                actions.className = "task-card-actions";
                actions.innerHTML = `<button onclick="viewTaskResult('${tid}', '${vendor}')">查看结果</button>`;
                card.appendChild(actions);
            }

            area.appendChild(card);

            // 运行中的任务重连 SSE，并轮询最终状态
            if (status === "running") {
                connectSSE(tid, vendor);
                // 额外轮询，防止 SSE 漏掉完成事件
                setTimeout(() => fetchTaskFinalStatus(tid, vendor), 5000);
            }
        }
    } catch (e) {
        console.debug("加载任务列表失败:", e);
    }
}

// ============================================================
// Tab 切换
// ============================================================
function switchTab(tabId, btn) {
    document.querySelectorAll(".tab-btn").forEach(b => b.classList.remove("active"));
    document.querySelectorAll(".tab-panel").forEach(p => p.classList.remove("active"));
    btn.classList.add("active");
    document.getElementById(tabId).classList.add("active");
}

// ============================================================
// 展示结果页
// ============================================================
function showResultPage(data, vendorName, fromCache) {
    showPage("result-page");

    document.getElementById("top-search-input").value = vendorName;

    // 隐藏所有状态
    document.getElementById("notfound-state").style.display = "none";
    document.getElementById("result-state").style.display = "none";

    if (!data.icons || data.icons.length === 0) {
        document.getElementById("notfound-state").style.display = "";
        document.getElementById("notfound-msg").textContent = `未找到 ${vendorName} 的图标`;
        return;
    }

    document.getElementById("result-state").style.display = "";

    // 厂商信息
    document.getElementById("vendor-name").textContent = vendorName;
    document.getElementById("vendor-domain").textContent = data.domain || "";

    const colorCount = (data.color_review && data.color_review.final_palette && data.color_review.final_palette.length)
        || (data.brand_colors || []).length || (data.colors || []).length;
    let metaText = `${data.icons.length} 个图标 · ${colorCount} 种配色`;
    const metaEl = document.getElementById("vendor-meta");
    metaEl.textContent = metaText;
    if (fromCache && data.updated_at) {
        const badge = document.createElement("span");
        badge.className = "vendor-cache-badge";
        badge.textContent = "缓存";
        badge.title = `上次更新: ${data.updated_at}`;
        metaEl.appendChild(badge);
    }

    // Tab badges
    document.getElementById("tab-icons-count").textContent = data.icons.length;
    document.getElementById("tab-colors-count").textContent = colorCount || "";

    const primaryIconEl = document.getElementById("vendor-primary-icon");
    if (data.icons && data.icons.length > 0) {
        const best = data.icons[0];
        const url = best.download_url ? `${API_BASE}${best.download_url}` : best.url;
        primaryIconEl.innerHTML = `<img src="${url}" alt="${vendorName}" onerror="this.parentElement.innerHTML='📦'">`;
    } else {
        primaryIconEl.innerHTML = "📦";
    }

    // 默认显示图标 tab
    switchTab("tab-icons", document.querySelector('.tab-btn[data-tab="tab-icons"]'));

    renderIcons(data.icons || [], vendorName);
    renderColors(data.colors || [], data.brand_colors || [], data.color_review || {});
}

// ============================================================
// 渲染配色（Tab 内容）
// ============================================================
function renderColors(colors, brandColors, review) {
    const reviewBanner = document.getElementById("color-review-banner");
    const finalPalette = document.getElementById("color-final-palette");
    const brandSection = document.getElementById("color-brand-section");
    const extractedSection = document.getElementById("color-extracted-section");

    reviewBanner.innerHTML = "";
    finalPalette.innerHTML = "";
    brandSection.innerHTML = "";
    extractedSection.innerHTML = "";

    const hasReview = review && review.final_palette && review.final_palette.length > 0;
    const hasBrand = brandColors && brandColors.length > 0;
    const hasColors = colors && colors.length > 0;

    // 1) LLM 审查结果横幅
    if (hasReview) {
        const verdictMap = {
            "correct": { icon: "✅", cls: "review-correct", label: "配色准确" },
            "partial": { icon: "⚠️", cls: "review-partial", label: "部分准确" },
            "incorrect": { icon: "❌", cls: "review-incorrect", label: "配色不准确" },
        };
        const v = verdictMap[review.verdict] || { icon: "🤖", cls: "review-unknown", label: "AI 审查" };
        reviewBanner.innerHTML = `
            <div class="review-banner ${v.cls}">
                <span class="review-icon">${v.icon}</span>
                <div class="review-text">
                    <strong>${v.label}</strong>
                    <span>${review.reason || ''}</span>
                </div>
            </div>`;
    }

    // 2) 最终推荐配色（LLM 审查后的 final_palette，或 brand_colors fallback）
    const mainPalette = hasReview ? review.final_palette : (hasBrand ? brandColors : []);
    if (mainPalette.length > 0) {
        let html = `<h3 class="subsection-title">${hasReview ? '🎯 AI 推荐配色' : '🎨 品牌官方配色'}</h3>`;
        html += `<div class="final-palette-strip">`;
        html += mainPalette.map(c =>
            `<div class="final-color-chip" onclick="copyToClipboard('${c.hex}')" title="${c.name || ''} · ${c.role || c.usage || ''}">
                <div class="fcc-swatch" style="background:${c.hex}"></div>
                <div class="fcc-info">
                    <span class="fcc-hex">${c.hex}</span>
                    <span class="fcc-name">${c.name || ''}</span>
                    <span class="fcc-role">${c.role || c.usage || ''}</span>
                </div>
            </div>`
        ).join("");
        html += `</div>`;
        finalPalette.innerHTML = html;
    }

    // 3) 品牌官方色（如果有审查结果，品牌色作为参考折叠显示）
    if (hasBrand && hasReview) {
        let html = `<details class="color-details-section"><summary class="subsection-title clickable">🎨 品牌官方配色（参考）</summary>`;
        html += `<div class="brand-color-strip">`;
        html += brandColors.map(c =>
            `<div class="brand-color-chip" style="background:${c.hex}"
                  onclick="copyToClipboard('${c.hex}')" title="${c.name || ''} - ${c.usage || ''}">
                <span class="chip-hex">${c.hex}</span>
                <span class="chip-name">${c.name || ''}</span>
            </div>`
        ).join("");
        html += `</div></details>`;
        brandSection.innerHTML = html;
    }

    // 4) 图标提取配色（原始数据，折叠显示）
    if (hasColors) {
        let html = `<details class="color-details-section"><summary class="subsection-title clickable">🔬 图标提取配色（原始）</summary>`;
        html += `<div class="color-palette">`;
        html += colors.map(c =>
            `<div class="color-swatch" style="background:${c.hex}; flex:${c.percentage}"
                  onclick="copyToClipboard('${c.hex}')" title="${c.hex}">
                <span class="swatch-label">${c.hex}</span>
            </div>`
        ).join("");
        html += `</div>`;
        html += `<div class="color-details">`;
        html += colors.map(c => {
            const hsl = c.hsl || {};
            const hsv = c.hsv || {};
            const cmyk = c.cmyk || {};
            return `
            <div class="color-card">
                <div class="color-preview" style="background:${c.hex}"></div>
                <div class="color-info">
                    <div class="color-name">${c.name}</div>
                    <div class="color-pct">${c.percentage}% 占比 · #${c.rank} 主色</div>
                    <div class="color-values">
                        <span class="color-tag" onclick="copyToClipboard('${c.hex}')">${c.hex}</span>
                        <span class="color-tag" onclick="copyToClipboard('${c.css || ''}')">${c.css || ''}</span>
                        <span class="color-tag" onclick="copyToClipboard('hsl(${hsl.h}, ${hsl.s}%, ${hsl.l}%)')">hsl(${hsl.h}, ${hsl.s}%, ${hsl.l}%)</span>
                    </div>
                </div>
            </div>`;
        }).join("");
        html += `</div></details>`;
        extractedSection.innerHTML = html;
    }
}

// ============================================================
// 渲染图标集
// ============================================================
function renderIcons(icons, vendorName) {
    const grid = document.getElementById("icon-grid");

    if (!icons || icons.length === 0) {
        grid.innerHTML = '<p style="color:var(--text-muted)">暂无图标</p>';
        return;
    }

    grid.innerHTML = icons.map((icon, idx) => {
        const url = icon.download_url ? `${API_BASE}${icon.download_url}` : icon.url;
        const w = icon.width || 0;
        const h = icon.height || 0;
        const sizeText = w > 0 ? `${w} × ${h}` : (icon.format === "svg" ? "SVG 矢量" : icon.sizes || "未知");
        const fmt = (icon.format || "").toUpperCase();
        const fileSize = icon.file_size ? formatFileSize(icon.file_size) : "";
        const source = icon.source || "";
        const embedId = `embed-${idx}`;

        return `
        <div class="icon-card">
            <div class="icon-preview">
                <img src="${url}" alt="${vendorName}" loading="lazy"
                     onerror="this.parentElement.innerHTML='<div class=\\'icon-error\\'>⚠️</div>'">
            </div>
            <div class="icon-meta">
                <div class="icon-size">${sizeText}</div>
                <div class="icon-info">${fmt}${fileSize ? ' · ' + fileSize : ''}</div>
                <div class="icon-source">${source}</div>
            </div>
            <div class="icon-actions">
                <a href="${url}" download title="下载" onclick="event.stopPropagation()">下载</a>
                <a href="${url}" target="_blank" title="新窗口" onclick="event.stopPropagation()">新窗口</a>
                <a href="javascript:void(0)" onclick="event.stopPropagation(); toggleEmbed('${embedId}', '${vendorName}', '${icon.local_filename || ''}')">嵌入</a>
            </div>
            <div class="embed-panel" id="${embedId}" style="display:none;">
                <div class="embed-loading">加载中...</div>
            </div>
        </div>`;
    }).join("");
}

// ============================================================
// 嵌入面板
// ============================================================
function toggleEmbed(embedId, vendor, filename) {
    const panel = document.getElementById(embedId);
    if (!panel) return;

    if (panel.style.display !== "none") {
        panel.style.display = "none";
        return;
    }
    panel.style.display = "block";

    // 如果已加载过，不重复请求
    if (panel.dataset.loaded) return;

    if (!filename) {
        panel.innerHTML = '<div class="embed-empty">该图标无本地文件，无法生成嵌入代码</div>';
        return;
    }

    fetch(`${API_BASE}/api/icon/base64/${encodeURIComponent(vendor)}/${encodeURIComponent(filename)}`)
        .then(r => r.json())
        .then(data => {
            if (data.error) {
                panel.innerHTML = `<div class="embed-empty">${data.error}</div>`;
                return;
            }
            panel.dataset.loaded = "1";
            const uriShort = data.data_uri.length > 80
                ? data.data_uri.substring(0, 80) + `... (${formatFileSize(data.size)})`
                : data.data_uri;
            panel.innerHTML = `
                <div class="embed-row">
                    <span class="embed-label">Base64 Data URI</span>
                    <button class="embed-copy" onclick="copyToClipboard(embedCache['${embedId}_uri'])">复制</button>
                </div>
                <code class="embed-code">${escapeHtml(uriShort)}</code>
                <div class="embed-row">
                    <span class="embed-label">HTML &lt;img&gt;</span>
                    <button class="embed-copy" onclick="copyToClipboard(embedCache['${embedId}_html'])">复制</button>
                </div>
                <code class="embed-code">${escapeHtml(data.html.length > 100 ? data.html.substring(0, 100) + '...' : data.html)}</code>
                <div class="embed-row">
                    <span class="embed-label">Markdown</span>
                    <button class="embed-copy" onclick="copyToClipboard(embedCache['${embedId}_md'])">复制</button>
                </div>
                <code class="embed-code">${escapeHtml(data.markdown.length > 100 ? data.markdown.substring(0, 100) + '...' : data.markdown)}</code>
            `;
            // 缓存完整数据用于复制
            window.embedCache = window.embedCache || {};
            window.embedCache[`${embedId}_uri`] = data.data_uri;
            window.embedCache[`${embedId}_html`] = data.html;
            window.embedCache[`${embedId}_md`] = data.markdown;
        })
        .catch(e => {
            panel.innerHTML = `<div class="embed-empty">加载失败: ${e.message}</div>`;
        });
}

function escapeHtml(str) {
    return str.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

// ============================================================
// 工具函数
// ============================================================
function formatFileSize(bytes) {
    if (bytes < 1024) return bytes + " B";
    if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + " KB";
    return (bytes / (1024 * 1024)).toFixed(1) + " MB";
}

function copyToClipboard(text) {
    navigator.clipboard.writeText(text).then(() => {
        showToast(`已复制: ${text}`);
    }).catch(() => {
        // fallback
        const ta = document.createElement("textarea");
        ta.value = text;
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        document.body.removeChild(ta);
        showToast(`已复制: ${text}`);
    });
}

function showToast(msg) {
    let toast = document.getElementById("toast");
    if (!toast) {
        toast = document.createElement("div");
        toast.id = "toast";
        toast.style.cssText = `
            position: fixed; bottom: 2rem; left: 50%; transform: translateX(-50%);
            background: var(--primary); color: white; padding: 0.6rem 1.2rem;
            border-radius: 8px; font-size: 0.85rem; z-index: 9999;
            opacity: 0; transition: opacity 0.3s;
        `;
        document.body.appendChild(toast);
    }
    toast.textContent = msg;
    toast.style.opacity = "1";
    setTimeout(() => { toast.style.opacity = "0"; }, 2000);
}
