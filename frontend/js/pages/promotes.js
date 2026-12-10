(function () {
  const api = "/api/promotes";
  const title = "升正放行";
  const inflight = new Set();

  function canWrite() {
    return !SM.meUser || SM.meUser.role === "mapper";
  }

  async function loadBoard() {
    try {
      return await SMLock.fetchBoard();
    } catch (e) {
      return null;
    }
  }

  async function refresh() {
    const [rows, board, sum, bundle, page] = await Promise.all([
      SM.get(api),
      loadBoard(),
      SM.get(api + "/summary"),
      SM.get(api + "/bundle"),
      SM.get(api + "/page")
    ]);
    SMLock.renderBanner(document.getElementById("lock-banner"), board, "升正放行列表");
    SMLock.renderPromoteTable(document.getElementById("data-table"), rows.items || [], board, canWrite());
    SMLock.renderLockCard(document.getElementById("lock-board"), board);
    document.getElementById("summary-box").textContent = JSON.stringify({
      summary: sum,
      page: page,
      lock_summary: board ? board.summary : null,
      bundle_head: (bundle.lines || []).slice(0, 2)
    }, null, 2);
  }

  async function release(id, btn) {
    const key = String(id);
    if (inflight.has(key)) return;
    inflight.add(key);
    if (btn) btn.disabled = true;
    try {
      await SM.post(api + "/" + id + "/status", { status: "已升正" });
      SM.flash("升正放行已落账", false);
      await refresh();
    } catch (ex) {
      SM.flash(ex.message || ex, true);
      // 拒因可能来自失败锁：立刻重拉三面同读的裁定，保持页态唯一。
      await refresh().catch(function () {});
    } finally {
      inflight.delete(key);
    }
  }

  function bind() {
    SM.wireChrome();
    document.getElementById("btn-refresh").onclick = function () {
      refresh().catch(function (e) { SM.flash(e, true); });
    };
    document.getElementById("action-form").onsubmit = async function (e) {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach(function (v, k) { body[k] = v; });
        await SM.post(api, body);
        SM.flash(title + "已写入", false);
        e.target.reset();
        await refresh();
      } catch (ex) { SM.flash(ex, true); }
    };
    document.getElementById("btn-cross").onclick = async function () {
      try {
        const ref = document.getElementById("cross-ref").value.trim();
        const out = await SM.get("/api/gate/snapshot?ref=" + encodeURIComponent(ref));
        document.getElementById("cross-out").textContent = JSON.stringify(out, null, 2);
        SM.renderReadiness(document.getElementById("readiness-box"), out.readiness);
      } catch (ex) { SM.flash(ex, true); }
    };
    // 事件委托：放行钮随表格重渲染，双点/连点在 in-flight 集合与 disabled 上双重排他。
    const table = document.getElementById("data-table");
    table.addEventListener("click", function (e) {
      const btn = e.target.closest ? e.target.closest("button.release-btn") : null;
      if (!btn || btn.disabled) return;
      const id = btn.getAttribute("data-release-id");
      if (!id) return;
      release(id, btn);
    });
  }

  function start() {
    bind();
    setTimeout(async function () {
      try { await SM.boot(title); await refresh(); }
      catch (e) { SM.flash(e, true); }
    }, 50);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
