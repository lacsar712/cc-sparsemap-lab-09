(function () {
  const api = "/api/scrubs";
  const title = "校验扫描";

  async function refreshVerdicts() {
    const board = await SMLock.fetchBoard();
    SMLock.renderBanner(document.getElementById("verdict-banner"), board, "校验扫描详情");
    SMLock.renderVerdicts(document.getElementById("verdict-board"), board);
    return board;
  }

  async function refresh() {
    const rows = await SM.get(api);
    SM.renderTable(document.getElementById("data-table"), rows.items || [], ["id", "status", "scrub_code"]);
    const [sum, bundle, page, board] = await Promise.all([
      SM.get(api + "/summary"),
      SM.get(api + "/bundle"),
      SM.get(api + "/page"),
      refreshVerdicts().catch(function (e) { SM.flash(e, true); return null; })
    ]);
    document.getElementById("summary-box").textContent = JSON.stringify({
      summary: sum,
      page: page,
      lock_summary: board ? board.summary : null,
      bundle_head: (bundle.lines || []).slice(0, 2)
    }, null, 2);
  }

  function bind() {
    SM.wireChrome();
    document.getElementById("btn-refresh").onclick = function () {
      refresh().catch(function (e) { SM.flash(e, true); });
    };
    const verdictBtn = document.getElementById("btn-verdict-refresh");
    if (verdictBtn) {
      verdictBtn.onclick = function () {
        refreshVerdicts().catch(function (e) { SM.flash(e, true); });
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
        const out = await SM.post("/api/map/scrub", {
          start: document.getElementById("scrub-start").value,
          length: document.getElementById("scrub-len").value,
          expect: document.getElementById("scrub-expect").value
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
