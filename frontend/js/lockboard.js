/* 稀疏映射台 · 失败锁三面同读渲染器。
 * 唯一数据口：GET /api/gate/failure-locks（services.promote_lock.board_locks）。
 * 徽标互斥：一条升正行在同一时刻只可能有 失败锁 / 可升正 / 已升正 之一，
 * 锁定行绝不渲染任何 ok/过关/可回看 绿色样式。 */
(function () {
  "use strict";
  const LOCK_TEXT = "失败锁";

  function esc(value) {
    return String(value === null || value === undefined ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  async function fetchBoard() {
    return await SM.get("/api/gate/failure-locks");
  }

  function entryByPromoteId(board) {
    const map = new Map();
    (board && board.locks || []).forEach(function (lock) {
      if (lock && lock.promote_id !== undefined && lock.promote_id !== null) {
        map.set(Number(lock.promote_id), lock);
      }
    });
    return map;
  }

  /* 行级互斥徽标：官方行只挂“已升正”；非官方行严格取裁定徽标。 */
  function rowBadge(lock) {
    if (!lock) {
      return "<span class='lock-badge is-muted' data-state='unknown'>未裁定</span>";
    }
    const state = lock.row_official ? "official" : (lock.locked ? "locked" : "ready");
    const label = lock.display_badge || lock.badge || LOCK_TEXT;
    const tone = lock.display_tone || lock.tone || (state === "locked" ? "warn" : "ok");
    return "<span class='lock-badge is-" + esc(tone) + "' data-state='" + state + "'"
      + " data-badge='" + esc(label) + "'>" + esc(label) + "</span>";
  }

  function reasonLine(lock, extraClass) {
    if (!lock) return "";
    if (lock.row_official) {
      return "<div class='lock-reason is-official " + (extraClass || "") + "'>正式升正已落账，可回看对账。</div>";
    }
    if (lock.locked) {
      return "<div class='lock-reason is-locked " + (extraClass || "") + "' data-lock-reason='1'>"
        + esc(lock.rejection || lock.reason || LOCK_TEXT) + "</div>";
    }
    const gate = lock.gate || {};
    return "<div class='lock-reason is-ready " + (extraClass || "") + "'>"
      + esc(gate.summary_zh || "六项齐，可推进放行") + "</div>";
  }

  function bannerHTML(board, surfaceName) {
    const summary = (board && board.summary) || {};
    const locked = Number(summary.locked || 0);
    const codes = (board.locks || []).filter(function (l) {
      return l.locked && !l.row_official;
    }).map(function (l) { return l.promo_code; }).slice(0, 6).join("、");
    if (locked > 0) {
      return "<div class='lock-banner is-locked' role='alert' data-lock='failure' data-surface='" + esc(surfaceName || "") + "'>"
        + "<span class='lock-banner-tag'>" + LOCK_TEXT + "</span>"
        + "<div class='lock-banner-body'><strong>裁定失败期间，升正写口整笔拒绝。</strong>"
        + "<span>当前 " + locked + " 条升正挂着失败锁" + (codes ? "（" + esc(codes) + "）" : "")
        + "；扫描详情、升正放行列表、日志提交附页同亮此锁与拒因，裁定翻绿前放行钮保持熄灭。</span></div></div>";
    }
    return "<div class='lock-banner is-clear' role='status' data-lock='clear' data-surface='" + esc(surfaceName || "") + "'>"
      + "<span class='lock-banner-tag is-clear'>无失败锁</span>"
      + "<div class='lock-banner-body'><strong>扫描裁定已翻绿，跨页六项齐备。</strong>"
      + "<span>升正列表与日志附页可切换到可推进状态；已升正记录只留正式徽标。</span></div></div>";
  }

  function renderBanner(el, board, surfaceName) {
    if (!el) return;
    el.innerHTML = bannerHTML(board, surfaceName);
  }

  /* 升正放行列表：富表格，每行一个互斥徽标 + 拒因 + 放行钮（锁定即 disabled）。 */
  function renderPromoteTable(el, rows, board, canWrite) {
    if (!el) return;
    rows = rows || [];
    const lockMap = entryByPromoteId(board);
    if (!rows.length) {
      el.innerHTML = "<p class='muted'>暂无数据</p>";
      return;
    }
    const head = ["ID", "放行编号", "快照编号", "当前状态", "失败锁 / 拒因", "操作"];
    let html = "<table class='promote-table'><thead><tr>"
      + head.map(function (h) { return "<th>" + h + "</th>"; }).join("") + "</tr></thead><tbody>";
    rows.forEach(function (row) {
      const lock = lockMap.get(Number(row.id)) || null;
      const isOfficial = String(row.status || "") === "已升正" || (lock && lock.row_official);
      const isLocked = !!lock && lock.locked && !isOfficial;
      const writable = canWrite !== false;
      let action;
      if (isOfficial) {
        action = "<button type='button' class='release-btn is-done' disabled>已放行</button>";
      } else if (isLocked) {
        action = "<button type='button' class='release-btn is-locked' disabled data-release-id='" + esc(row.id)
          + "' title='失败锁未解除，升正写口整笔拒绝'>放行</button>";
      } else if (!writable) {
        action = "<button type='button' class='release-btn' disabled data-release-id='" + esc(row.id)
          + "' title='只读账号不可写'>放行</button>";
      } else {
        action = "<button type='button' class='release-btn' data-release-id='" + esc(row.id) + "'>放行</button>";
      }
      html += "<tr class='promote-row" + (isLocked ? " is-locked-row" : (isOfficial ? " is-official-row" : " is-ready-row"))
        + "' data-promote-id='" + esc(row.id) + "' data-promo-code='" + esc(row.promo_code || "")
        + "' data-state='" + (isOfficial ? "official" : (isLocked ? "locked" : "ready")) + "'>"
        + "<td>" + esc(row.id) + "</td>"
        + "<td class='mono'>" + esc(row.promo_code) + "</td>"
        + "<td class='mono'>" + esc(row.snap_code) + "</td>"
        + "<td>" + SM.cell("status", row.status) + "</td>"
        + "<td class='lock-cell'>" + rowBadge(lock) + reasonLine(lock) + "</td>"
        + "<td class='action-cell'>" + action + "</td>"
        + "</tr>";
    });
    html += "</tbody></table>";
    el.innerHTML = html;
  }

  /* 升正页专用失败锁台账卡片：逐条列拒因，供当面核对。 */
  function renderLockCard(el, board) {
    if (!el) return;
    const locks = (board && board.locks) || [];
    const blocked = locks.filter(function (l) { return l.locked && !l.row_official; });
    if (!blocked.length) {
      el.innerHTML = "<div class='lock-empty'><span class='lock-badge is-ok'>无失败锁</span>"
        + "<span class='muted'>当前没有裁定失败的升正行；失败徽与可升徽不会同写。</span></div>";
      return;
    }
    el.innerHTML = "<ul class='lock-ledger'>" + blocked.map(function (l) {
      return "<li class='lock-ledger-item is-locked' data-promo-code='" + esc(l.promo_code) + "' data-state='locked'>"
        + "<div class='lock-ledger-head'>" + rowBadge(l)
        + "<span class='mono lock-ref'>" + esc(l.promo_code) + " · " + esc(l.snap_code) + "</span>"
        + "<span class='chip warn'>" + esc(l.promote_status || "") + "</span></div>"
        + "<div class='lock-reason is-locked'>" + esc(l.rejection || l.reason || LOCK_TEXT) + "</div>"
        + "</li>";
    }).join("") + "</ul>";
  }

  /* 日志提交附页：升正进度对账。锁定行红锁 + 拒因，绝无绿色“可回看”。 */
  function renderAppendix(el, board) {
    if (!el) return;
    const locks = (board && board.locks) || [];
    if (!locks.length) {
      el.innerHTML = "<p class='muted'>附页暂无升正进度。</p>";
      return;
    }
    el.innerHTML = "<div class='appendix-list'>" + locks.map(function (l) {
      const state = l.row_official ? "official" : (l.locked ? "locked" : "ready");
      const progress = l.row_official
        ? "已升正 · 可回看"
        : (l.locked ? LOCK_TEXT + " · 不可推进" : "可推进");
      const green = state === "official" || state === "ready";
      return "<div class='appendix-row is-" + state + "' data-state='" + state
        + "' data-promo-code='" + esc(l.promo_code) + "'>"
        + "<div class='appendix-main'>"
        + "<span class='mono appendix-code'>" + esc(l.promo_code) + "</span>"
        + "<span class='mono appendix-snap'>" + esc(l.snap_code) + "</span>"
        + SM.cell("status", l.promote_status)
        + "</div>"
        + "<div class='appendix-progress'>"
        + rowBadge(l)
        + "<span class='appendix-label " + (green ? "is-green" : "is-red") + "' data-progress='" + esc(progress) + "'>" + esc(progress) + "</span>"
        + "</div>"
        + "<div class='appendix-reason'>"
        + (l.locked && !l.row_official
          ? "<span class='lock-reason is-locked'>" + esc(l.reason || LOCK_TEXT) + "</span>"
          : (l.row_official
            ? "<span class='muted'>正式边已落账，附页仅提供回看。</span>"
            : "<span class='muted'>裁定与六项已齐，可在升正列表点放行。</span>"))
        + "</div></div>";
    }).join("") + "</div>";
  }

  /* 校验扫描详情：裁定条，红/绿/待裁三态，失败条带失败锁联动文案。 */
  function renderVerdicts(el, board) {
    if (!el) return;
    const verdicts = (board && board.scan_verdicts) || [];
    if (!verdicts.length) {
      el.innerHTML = "<p class='muted'>暂无扫描裁定。</p>";
      return;
    }
    el.innerHTML = "<div class='verdict-list'>" + verdicts.map(function (s) {
      const fail = s.verdict === "失败" || s.verdict === "不符" || s.verdict === "阻断";
      const pass = s.verdict === "通过";
      const cls = fail ? "is-fail" : (pass ? "is-pass" : "is-pending");
      const barText = fail ? "裁定" + s.verdict + " · " + LOCK_TEXT : (pass ? "裁定通过" : "待裁定");
      return "<div class='verdict-bar " + cls + "' data-scrub-code='" + esc(s.scrub_code) + "' data-verdict='" + esc(s.verdict) + "'>"
        + "<div class='verdict-bar-head'>"
        + "<span class='verdict-tag'>" + esc(barText) + "</span>"
        + "<span class='mono'>" + esc(s.scrub_code) + " · " + esc(s.ext_code) + "</span>"
        + SM.cell("status", s.status)
        + "</div>"
        + "<div class='verdict-detail'>" + esc(s.detail || "") + "</div>"
        + (fail ? "<div class='verdict-lock-link'>联动 " + LOCK_TEXT + "：升正放行列表放行钮熄灭，日志提交附页同步红锁。</div>" : "")
        + "</div>";
    }).join("") + "</div>";
  }

  window.SMLock = {
    LOCK_TEXT: LOCK_TEXT,
    esc: esc,
    fetchBoard: fetchBoard,
    entryByPromoteId: entryByPromoteId,
    rowBadge: rowBadge,
    bannerHTML: bannerHTML,
    renderBanner: renderBanner,
    renderPromoteTable: renderPromoteTable,
    renderLockCard: renderLockCard,
    renderAppendix: renderAppendix,
    renderVerdicts: renderVerdicts
  };
})();
