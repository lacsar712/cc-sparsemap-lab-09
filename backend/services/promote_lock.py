# -*- coding: utf-8 -*-
"""稀疏映射台 · 失败锁唯一裁定口。

三面（校验扫描详情、升正放行列表、区段日志提交附页）与升正写口都只读本模块：

* 扫描裁定以 ``scrub_scan.status`` 为权威（校验不符 / 失败 / 阻断 即红），
  并用校验和重算做账实核对；
* 六项升正门（卷册 / 区段 / 打洞 / 日志 / 扫描 / 快照）仍由
  :func:`services.map_core.promote_gate` 汇总；
* 锁定时给出稳定拒因与统一文案 ``失败锁``，徽标与 ``可升正`` / ``已升正``
  严格互斥，任何一面都不得把失败升正涂成可回看假绿。

写口的排他落库在 :mod:`services.promotes_svc` 内用 ``BEGIN IMMEDIATE``
事务 + 进程内写锁完成；本模块只做只读裁定，可在事务连接上复用。
"""
from __future__ import annotations

from contextlib import nullcontext
from typing import Any

from db import connect, now_iso
from services.map_core import flags_from_rows, promote_gate, scrub_extent

LOCK_COPY = "失败锁"
OFFICIAL_STATUS = "已升正"
READY_BADGE = "可升正"
OFFICIAL_BADGE = "已升正"

#: 扫描裁定为红的落库状态（与 policy / map_gate.BAD_STATUS 口径一致）。
SCAN_FAIL_STATUSES = ("校验不符", "失败")
SCAN_BLOCK_STATUSES = ("阻断",)
SCAN_RED_STATUSES = SCAN_FAIL_STATUSES + SCAN_BLOCK_STATUSES


class PromotionLocked(ValueError):
    """升正写口撞上失败锁；``lock`` 携带完整裁定，便于 HTTP 层结构化回包。"""

    def __init__(self, message: str, lock: dict[str, Any] | None = None):
        super().__init__(message)
        self.lock_payload = lock or {}
        self.locked = True


def _fetch_context(snap_code: str, conn: Any) -> dict[str, Any] | None:
    snap = conn.execute(
        "SELECT * FROM snap_pin WHERE snap_code=?", (snap_code,)
    ).fetchone()
    if snap is None:
        return None
    snap_row = dict(snap)
    vol_code = str(snap_row.get("vol_code") or "")
    vol_row = conn.execute(
        "SELECT * FROM volume_book WHERE vol_code=?", (vol_code,)
    ).fetchone()
    vol = dict(vol_row) if vol_row is not None else None
    extents = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM extent_alloc WHERE vol_code=? ORDER BY id", (vol_code,)
        ).fetchall()
    ]
    ext_codes = [str(e.get("ext_code") or "") for e in extents]
    punches: list[dict[str, Any]] = []
    scrubs: list[dict[str, Any]] = []
    if ext_codes:
        marks = ",".join("?" for _ in ext_codes)
        punches = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM punch_hole WHERE ext_code IN (" + marks + ") ORDER BY id",
                ext_codes,
            ).fetchall()
        ]
        scrubs = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM scrub_scan WHERE ext_code IN (" + marks + ") ORDER BY id",
                ext_codes,
            ).fetchall()
        ]
    journals = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM extent_journal WHERE vol_code=? ORDER BY id", (vol_code,)
        ).fetchall()
    ]
    snaps = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM snap_pin WHERE vol_code=? ORDER BY id", (vol_code,)
        ).fetchall()
    ]
    promotes = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM promote_sign WHERE snap_code=? ORDER BY id", (snap_code,)
        ).fetchall()
    ]
    return {
        "snap": snap_row,
        "vol_code": vol_code,
        "vol": vol,
        "extents": extents,
        "punches": punches,
        "journals": journals,
        "scrubs": scrubs,
        "snaps": snaps,
        "promotes": promotes,
    }


def _scan_view(row: dict[str, Any], ext_by: dict[str, dict[str, Any]], cap: int) -> dict[str, Any]:
    """把一条扫描裁定翻成三面可读的 verdict，并与校验和重算对账。"""
    code = str(row.get("scrub_code") or "")
    ext_code = str(row.get("ext_code") or "")
    stored = str(row.get("status") or "")
    host = ext_by.get(ext_code)
    recompute: dict[str, Any] | None = None
    if host is not None:
        recompute = scrub_extent(
            host.get("start_lba"),
            host.get("length_sec"),
            row.get("expect_crc") or None,
            capacity=cap if cap and cap > 0 else None,
            require_align=False,
        )
    match = bool(recompute and recompute.get("match"))
    if stored in SCAN_FAIL_STATUSES:
        verdict = "失败"
        tone = "warn"
    elif stored in SCAN_BLOCK_STATUSES:
        verdict = "阻断"
        tone = "warn"
    elif stored == "校验通过":
        verdict = "通过" if match else "不符"
        tone = "ok" if match else "warn"
    elif stored in ("待扫描", "草稿"):
        verdict = "待裁"
        tone = "muted"
    else:
        verdict = stored or "未知"
        tone = "warn" if stored in SCAN_RED_STATUSES else "muted"
    expect = str(row.get("expect_crc") or "")
    got = str(row.get("got_crc") or (recompute or {}).get("got_crc") or "")
    detail = ""
    if verdict in ("失败", "不符", "阻断"):
        bits = []
        if stored:
            bits.append("裁定状态=" + stored)
        if expect:
            bits.append("期望校验=" + expect)
        if got:
            bits.append("实测校验=" + got)
        if recompute and not match and recompute.get("reason"):
            bits.append(str(recompute.get("reason")))
        detail = "，".join(bits)
    elif verdict == "通过":
        detail = "校验和相符" + (("（" + got + "）") if got else "")
    else:
        detail = stored or "尚未形成裁定"
    return {
        "scrub_code": code,
        "ext_code": ext_code,
        "status": stored,
        "verdict": verdict,
        "tone": tone,
        "match": match,
        "expect_crc": expect,
        "got_crc": got,
        "detail": detail,
        "reason": ("扫描裁定" + verdict + "：" + code + " " + detail).strip(),
    }


def _missing_snap(snap_code: str) -> dict[str, Any]:
    reason = "快照不存在：" + str(snap_code or "")
    return {
        "found": False,
        "snap_code": str(snap_code or ""),
        "vol_code": "",
        "locked": True,
        "state": "snap_missing",
        "badge": LOCK_COPY,
        "tone": "warn",
        "actionable": False,
        "reviewable": False,
        "progress_label": LOCK_COPY,
        "reason": reason,
        "rejection": "升正被挡住（" + LOCK_COPY + "）：" + reason + "；失败锁解除前升正写口整笔拒绝",
        "scan_verdicts": [],
        "gate": promote_gate(None),
        "flags": {},
        "official_count": 0,
        "official_rows": [],
        "server_time": now_iso(),
    }


def evaluate_snap_lock(snap_code: str, conn: Any | None = None) -> dict[str, Any]:
    """裁定某个快照所属卷能否升正，并给出三面共用的互斥徽标。

    传入 ``conn`` 时复用调用方事务连接（写口在 ``BEGIN IMMEDIATE`` 内复核）；
    不传则自开一只读连接。
    """
    scode = str(snap_code or "")
    own_cm = connect() if conn is None else nullcontext(conn)
    with own_cm as active_conn:
        ctx = _fetch_context(scode, active_conn)
        if ctx is None:
            return _missing_snap(scode)

        vol = ctx["vol"]
        extents = ctx["extents"]
        scrubs = ctx["scrubs"]
        flags = flags_from_rows(
            vol,
            extents,
            ctx["punches"],
            ctx["journals"],
            scrubs,
            ctx["snaps"],
        )
        gate = promote_gate(flags)
        cap = int(flags.get("capacity") or 0)
        ext_by = {str(e.get("ext_code") or ""): e for e in extents}
        scan_views = [_scan_view(row, ext_by, cap) for row in scrubs]

        hard_failed = [s for s in scan_views if s["verdict"] == "失败"]
        blocked_scans = [s for s in scan_views if s["verdict"] == "阻断"]
        mismatch_views = [s for s in scan_views if s["verdict"] == "不符"]
        recompute_bad = list(flags.get("scrub_bad") or [])

        state = "ready"
        reason = ""
        if hard_failed:
            state = "scan_failed"
            reason = hard_failed[0]["reason"]
        elif blocked_scans:
            state = "scan_blocked"
            reason = blocked_scans[0]["reason"]
        elif mismatch_views:
            state = "scan_mismatch"
            reason = mismatch_views[0]["reason"]
        elif recompute_bad:
            state = "scan_unverified"
            reason = "扫描账实不符：" + str(recompute_bad[0])
        elif not gate.get("ready"):
            state = "gate_blocked"
            details = [
                str(c.get("detail") or c.get("title") or "")
                for c in (gate.get("checks") or [])
                if not c.get("ok")
            ]
            reason = "升正六项未齐：" + "；".join(details) if details else str(gate.get("summary_zh") or "升正被挡住")

        locked = state != "ready"
        official_rows = [
            str(p.get("promo_code") or "")
            for p in ctx["promotes"]
            if str(p.get("status") or "") == OFFICIAL_STATUS
        ]

        if locked:
            badge = LOCK_COPY
            tone = "warn"
            actionable = False
            reviewable = False
            progress_label = LOCK_COPY
            rejection = (
                "升正被挡住（" + LOCK_COPY + "）：" + reason
                + "；裁定翻绿前升正写口整笔拒绝，升正列表与日志提交附页同亮失败锁"
            )
        elif official_rows:
            badge = OFFICIAL_BADGE
            tone = "ok"
            actionable = False
            reviewable = True
            progress_label = "已升正·可回看"
            rejection = ""
        else:
            badge = READY_BADGE
            tone = "ok"
            actionable = True
            reviewable = False
            progress_label = "可推进"
            rejection = ""

        return {
            "found": True,
            "snap_code": str(ctx["snap"].get("snap_code") or scode),
            "vol_code": ctx["vol_code"],
            "locked": locked,
            "state": state,
            "badge": badge,
            "tone": tone,
            "actionable": actionable,
            "reviewable": reviewable,
            "progress_label": progress_label,
            "reason": reason,
            "rejection": rejection,
            "scan_verdicts": scan_views,
            "gate": gate,
            "flags": {
                "found": flags.get("found"),
                "volume_ready": flags.get("volume_ready"),
                "extents_clean": flags.get("extents_clean"),
                "punches_aligned": flags.get("punches_aligned"),
                "journal_committed": flags.get("journal_committed"),
                "scrub_match": flags.get("scrub_match"),
                "snap_pinned": flags.get("snap_pinned"),
            },
            "official_count": len(official_rows),
            "official_rows": official_rows,
            "server_time": now_iso(),
        }


def ensure_snap_unlocked(snap_code: str, conn: Any | None = None) -> dict[str, Any]:
    """写口硬闸：锁定即抛 :class:`PromotionLocked`，否则返回裁定。"""
    lock = evaluate_snap_lock(snap_code, conn=conn)
    if lock.get("locked"):
        raise PromotionLocked(str(lock.get("rejection") or LOCK_COPY), lock)
    return lock


def project_row_display(lock: dict[str, Any], row_status: str) -> dict[str, Any]:
    """把快照级裁定投影到**单条**升正行，保证行级徽标严格互斥、页态唯一。

    同一快照可能挂多条升正边（例如一条已正式、另一条仍待放行）。快照评估在
    全绿且已有正式行时会给出快照级 ``已升正``，但那绝不能落到非官方兄弟行上：
    非官方行只可能显示 ``失败锁``（裁定红）或 ``可升正``（裁定绿、可推进）。
    """
    out = dict(lock)
    official = str(row_status or "") == OFFICIAL_STATUS
    out["row_official"] = official
    if official:
        out["display_badge"] = OFFICIAL_BADGE
        out["display_tone"] = "ok"
        out["display_progress"] = "已升正·可回看"
    elif lock.get("locked"):
        out["display_badge"] = LOCK_COPY
        out["display_tone"] = "warn"
        out["display_progress"] = LOCK_COPY
    else:
        out["display_badge"] = READY_BADGE
        out["display_tone"] = "ok"
        out["display_progress"] = "可推进"
    return out


def _all_scan_verdicts() -> list[dict[str, Any]]:
    with connect() as conn:
        scrubs = [dict(r) for r in conn.execute("SELECT * FROM scrub_scan ORDER BY id").fetchall()]
        extents = [dict(r) for r in conn.execute("SELECT * FROM extent_alloc ORDER BY id").fetchall()]
        vols = {
            str(r["vol_code"]): dict(r)
            for r in conn.execute("SELECT * FROM volume_book").fetchall()
        }
    ext_by = {str(e.get("ext_code") or ""): e for e in extents}
    cap_by: dict[str, int] = {}
    for e in extents:
        vol = vols.get(str(e.get("vol_code") or ""))
        try:
            cap_by[str(e.get("ext_code") or "")] = int(vol.get("capacity_lba") or 0) if vol else 0
        except (TypeError, ValueError):
            cap_by[str(e.get("ext_code") or "")] = 0
    views = []
    for row in scrubs:
        view = _scan_view(row, ext_by, cap_by.get(str(row.get("ext_code") or ""), 0))
        host = ext_by.get(str(row.get("ext_code") or ""))
        view["vol_code"] = str(host.get("vol_code") or "") if host else ""
        views.append(view)
    return views


def board_locks() -> dict[str, Any]:
    """三面共用的失败锁对账板：每条升正行一个互斥徽标 + 全部扫描裁定。"""
    from services.promotes_svc import list_items as list_promotes

    rows = list_promotes(500)
    cache: dict[str, dict[str, Any]] = {}
    locks: list[dict[str, Any]] = []
    for row in rows:
        snap_code = str(row.get("snap_code") or "")
        if snap_code not in cache:
            cache[snap_code] = evaluate_snap_lock(snap_code)
        lock = dict(cache[snap_code])
        row_status = str(row.get("status") or "")
        lock["promote_id"] = row.get("id")
        lock["promo_code"] = str(row.get("promo_code") or "")
        lock["promote_status"] = row_status
        lock["signer"] = str(row.get("signer") or "")
        lock["gate_note"] = str(row.get("gate_note") or "")
        lock["note"] = str(row.get("note") or "")
        # 行级展示徽标由本行状态 + 快照裁定共同投影；已正式行只挂“已升正”，
        # 其余行严格取裁定徽标，失败锁与可升正永不同写一行，也不继承兄弟行的正式态。
        lock = project_row_display(lock, row_status)
        locks.append(lock)

    scan_verdicts = _all_scan_verdicts()
    official_total = sum(1 for r in rows if str(r.get("status") or "") == OFFICIAL_STATUS)
    locked_rows = [l for l in locks if not l["row_official"] and l.get("locked")]
    return {
        "title": "失败锁对账板",
        "copy": LOCK_COPY,
        "rule": "扫描裁定未翻绿前，升正写口整笔拒绝；扫描详情、升正放行列表、日志提交附页同读此板。",
        "locks": locks,
        "scan_verdicts": scan_verdicts,
        "summary": {
            "promotes_total": len(rows),
            "locked": len(locked_rows),
            "ready": sum(1 for l in locks if not l["row_official"] and not l.get("locked")),
            "official": official_total,
            "official_count": official_total,
            "failed_scans": sum(1 for s in scan_verdicts if s.get("verdict") in ("失败", "不符", "阻断")),
        },
        "server_time": now_iso(),
    }
