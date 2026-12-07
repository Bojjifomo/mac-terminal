(() => {
  const params = new URLSearchParams(location.search);
  let token = params.get("token") || localStorage.getItem("mac_remote_token") || "";
  if (token) localStorage.setItem("mac_remote_token", token);

  const qTok = () => `token=${encodeURIComponent(token)}`;
  document.getElementById("linkRemote").href = `/?${qTok()}`;
  document.getElementById("linkMonitor").href = `/monitor?${qTok()}`;

  let currentAiBundle = "";
  let toastTimer = null;

  function showToast(msg) {
    const el = document.getElementById("toast");
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove("show"), 3200);
  }

  function esc(s) {
    return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  async function apiGet(path) {
    const sep = path.includes("?") ? "&" : "?";
    const res = await fetch(`${path}${sep}${qTok()}`);
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  }

  async function apiPost(path, body = {}) {
    const res = await fetch(`${path}?${qTok()}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  }

  async function copyText(txt, label = "Disalin ke clipboard") {
    try {
      await navigator.clipboard.writeText(txt);
      showToast(`✓ ${label}`);
    } catch {
      window.prompt("Salin teks ini:", txt);
    }
  }

  function badgeClass(state) {
    if (state === "online") return "b-online";
    if (state === "stopped") return "b-stopped";
    if (state === "cli") return "b-cli";
    return "b-missing";
  }

  function renderStatus(data) {
    const h = data.host || {};
    const sum = data.summary || {};
    document.getElementById("hostMeta").textContent = `${h.hostname || "Mac mini"} · ${h.time_iso || ""}`;
    document.getElementById("statOnline").textContent = `${sum.online ?? 0}`;
    document.getElementById("statInstalled").textContent = `${sum.installed ?? 0}/${sum.total ?? 0}`;
    document.getElementById("statDisk").textContent = h.disk_free_gb != null ? `${h.disk_free_gb} GB` : "–";
    document.getElementById("statLoad").textContent = h.load_avg?.length ? h.load_avg[0].toFixed(2) : "–";

    const grid = document.getElementById("svcGrid");
    grid.innerHTML = (data.services || []).map((s) => {
      const g = s.git || {};
      const pills = [];
      pills.push(`<span class="pill">${esc(s.domain)}</span>`);
      if (s.port) pills.push(`<span class="pill">:${s.port} ${s.port_open ? "OPEN" : "CLOSED"}</span>`);
      if (g.is_git) pills.push(`<span class="pill ${g.dirty ? "dirty" : ""}">${esc(g.branch)}@${esc(g.sha)}${g.dirty ? ` · ${g.dirty_files} dirty` : ""}</span>`);
      if (s.launchd_label) pills.push(`<span class="pill">launchd: ${esc(s.launchd_label)}</span>`);
      return `
        <article class="card" data-svc="${esc(s.id)}">
          <div class="card-head">
            <div>
              <div class="svc-name">${esc(s.name)}</div>
              <div class="svc-meta">${esc(s.path || "Belum ditemukan di ~/Projects/src")}</div>
            </div>
            <span class="badge ${badgeClass(s.state)}">${esc(s.state)}</span>
          </div>
          <div class="kv-row">${pills.join("")}</div>
          <div class="card-actions">
            <button class="btn btn-sm" data-act="pull" ${!s.installed ? "disabled" : ""}>⬇ Pull</button>
            <button class="btn btn-sm" data-act="restart" ${!s.launchd_label ? "disabled" : ""}>⟳ Restart</button>
            <button class="btn btn-sm" data-act="logs">📄 Logs</button>
            <button class="btn btn-sm btn-primary" data-act="copy-ai">🤖 AI Log</button>
          </div>
        </article>`;
    }).join("");
  }

  async function refresh() {
    try {
      const data = await apiGet("/api/ops/status");
      renderStatus(data);
    } catch (err) {
      document.getElementById("svcGrid").innerHTML = `<div class="empty">⚠️ ${esc(err.message)}</div>`;
    }
  }

  function openLogModal(title, text) {
    currentAiBundle = text;
    document.getElementById("logTitle").textContent = title;
    document.getElementById("logContent").textContent = text;
    document.getElementById("logModal").classList.add("open");
  }

  document.getElementById("btnCloseModal").addEventListener("click", () => {
    document.getElementById("logModal").classList.remove("open");
  });
  document.getElementById("btnCopyAiModal").addEventListener("click", () => {
    copyText(currentAiBundle, "Diagnostic bundle siap paste ke AI");
  });

  document.getElementById("btnRefresh").addEventListener("click", () => {
    showToast("Memeriksa status…");
    refresh();
  });

  document.getElementById("btnUpdateAll").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    showToast("Menjalankan git pull + restart semua repo…");
    try {
      const res = await apiPost("/api/ops/update-all", { restart: true });
      const lines = (res.results || []).map((r) => {
        const p = r.pull || {};
        const tag = p.ok ? (p.updated ? "UPDATED" : "UP-TO-DATE") : `ERR: ${p.error || p.output}`;
        const rst = r.restart ? ` | restart: ${r.restart.ok ? "OK" : r.restart.error}` : "";
        return `• ${r.service}: ${tag}${rst}`;
      });
      openLogModal(`Update All (${res.pull_ok}/${res.processed} OK)`, lines.join("\n") || "Tidak ada repo terpasang.");
      refresh();
    } catch (err) {
      showToast(`Gagal: ${err.message}`);
    } finally {
      btn.disabled = false;
    }
  });

  document.getElementById("btnBackup").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    showToast("Menjalankan WAL-safe SQLite backup…");
    try {
      const res = await apiPost("/api/ops/backup");
      const lines = (res.backed_up || []).map((b) => `✓ ${b.service}: ${b.backup} (${Math.round(b.bytes / 1024)} KB)`);
      if (res.errors?.length) lines.push(...res.errors.map((x) => `✗ ${x.service}: ${x.error}`));
      openLogModal(`SQLite Backup (${res.count} DB)`, lines.join("\n") || "Belum ada file DB ditemukan.");
    } catch (err) {
      showToast(`Backup gagal: ${err.message}`);
    } finally {
      btn.disabled = false;
    }
  });

  document.getElementById("svcGrid").addEventListener("click", async (e) => {
    const btn = e.target.closest("button[data-act]");
    if (!btn) return;
    const card = btn.closest("article[data-svc]");
    const svc = card?.dataset.svc;
    const act = btn.dataset.act;
    if (!svc) return;

    btn.disabled = true;
    try {
      if (act === "pull") {
        const res = await apiPost("/api/ops/pull", { service: svc });
        showToast(res.ok ? `✓ ${svc}: ${res.updated ? `${res.before_sha}→${res.after_sha}` : "sudah terbaru"}` : `✗ ${res.error || "gagal"}`);
        if (!res.ok) openLogModal(`Pull ${svc}`, res.error || res.output || "");
        refresh();
      } else if (act === "restart") {
        const res = await apiPost("/api/ops/restart", { service: svc });
        showToast(res.ok ? `✓ ${svc} direstart` : `⚠️ ${res.error || "gagal restart"}`);
        refresh();
      } else if (act === "logs") {
        const res = await apiGet(`/api/ops/logs?service=${encodeURIComponent(svc)}&lines=60`);
        openLogModal(`Logs · ${svc}`, res.ai_bundle || "(kosong)");
      } else if (act === "copy-ai") {
        const res = await apiGet(`/api/ops/logs?service=${encodeURIComponent(svc)}&lines=50`);
        await copyText(res.ai_bundle || "", `AI Log ${svc} disalin`);
      }
    } catch (err) {
      showToast(`Error: ${err.message}`);
    } finally {
      btn.disabled = false;
    }
  });

  refresh();
})();
