(function () {
  const api = "/api/journals";
  const title = "区段日志提交";

  async function refreshAppendix() {
    const board = await SMLock.fetchBoard();
    SMLock.renderBanner(document.getElementById("appendix-banner"), board, "日志提交附页");
    SMLock.renderAppendix(document.getElementById("journal-appendix"), board);
    return board;
  }

  async function refresh() {
    const rows = await SM.get(api);
    SM.renderTable(document.getElementById("data-table"), rows.items || [], ["id", "status", "jrn_code"]);
    const [sum, bundle, page, board] = await Promise.all([
      SM.get(api + "/summary"),
      SM.get(api + "/bundle"),
      SM.get(api + "/page"),
      refreshAppendix().catch(function (e) { SM.flash(e, true); return null; })
    ]);
    document.getElementById("summary-box").textContent = JSON.stringify({
      summary: sum,
      page: page,
      appendix_lock_summary: board ? board.summary : null,
      bundle_head: (bundle.lines || []).slice(0, 2)
    }, null, 2);
  }

  function bind() {
    SM.wireChrome();
    document.getElementById("btn-refresh").onclick = function () {
      refresh().catch(function (e) { SM.flash(e, true); });
    };
    const appendixBtn = document.getElementById("btn-appendix-refresh");
    if (appendixBtn) {
      appendixBtn.onclick = function () {
        refreshAppendix().catch(function (e) { SM.flash(e, true); });
      };
    }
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

    const bp = document.getElementById("btn-probe");
    if (bp) bp.onclick = async function () {
      try {
        const out = await SM.post("/api/map/apply", {
          capacity: document.getElementById("apply-cap").value,
          ops: document.getElementById("apply-ops").value
        });
        document.getElementById("probe-out").textContent = JSON.stringify(out, null, 2);
      } catch (ex) { SM.flash(ex, true); }
    };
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
