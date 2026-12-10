# -*- coding: utf-8 -*-
"""sparsemap-09 · 失败锁三面互斥 / 写口硬拒 / 并发排他 / 吞吐零增 回归。

覆盖任务书点名的三类失败测与交叉加厚：
甲 升正库行已出现而扫描裁定仍失败（影子升正不得当正式）；
乙 日志附页不得把失败升正误涂成可回看假绿；
争用 两岗并发抢同一失败裁定去升正，正式计数钉死零增量且有预算。
另含 HTTP 分派层并发、翻绿切换、账实对账与三页静态契约。
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


# ---------------------------------------------------------------------------
# 夹具与助手
# ---------------------------------------------------------------------------

def _set_data(tmp_path, monkeypatch) -> Path:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("SPARSEMAP_DATA", str(data_dir))
    return data_dir


def _seed(tmp_path, monkeypatch):
    _set_data(tmp_path, monkeypatch)
    from seed import seed_data
    seed_data()
    return {}


def _official_count() -> int:
    from db import connect
    with connect() as conn:
        return int(conn.execute(
            "SELECT COUNT(*) AS c FROM promote_sign WHERE status='已升正'"
        ).fetchone()["c"])


def _promote_status(pid: int) -> str:
    from db import connect
    with connect() as conn:
        return str(conn.execute(
            "SELECT status FROM promote_sign WHERE id=?", (pid,)
        ).fetchone()["status"])


def _transition_audit_count(pid: int) -> int:
    from db import connect
    with connect() as conn:
        return int(conn.execute(
            "SELECT COUNT(*) AS c FROM audit_log "
            "WHERE table_name='promote_sign' AND row_id=? AND detail LIKE '%-> 已升正%'",
            (pid,),
        ).fetchone()["c"])


def _add_failed_promote():
    """在种子 VOL-C（SCR-C1 校验不符、SNP-C 未钉）上登记一条待放行升正行。"""
    from services.promotes_svc import create_item
    return create_item(
        {
            "promo_code": "PRM-FAIL09",
            "snap_code": "SNP-C",
            "signer": "值班甲",
            "gate_note": "失败闭包场景",
            "status": "待放行",
            "note": "",
        },
        "admin",
    )


def _login_token() -> str:
    from auth import login
    token = login("admin", "admin123")
    assert token
    return token


def _http_post_status(token: str, pid: int, status: str = "已升正"):
    from http_core import handle
    return handle(
        "POST",
        f"/api/promotes/{pid}/status",
        {"status": status},
        {"sparsemap_session": token},
        {},
    )


# ---------------------------------------------------------------------------
# 失败测甲：升正库行已出现，扫描裁定仍红，写口整笔拒绝
# ---------------------------------------------------------------------------

def test_failure_a_existing_promote_row_still_red_is_rejected(tmp_path, monkeypatch):
    _seed(tmp_path, monkeypatch)
    row = _add_failed_promote()
    pid = int(row["id"])

    from services.promote_lock import board_locks, evaluate_snap_lock

    lock = evaluate_snap_lock("SNP-C")
    assert lock["locked"] is True
    assert lock["state"] == "scan_failed"
    assert lock["badge"] == "失败锁"
    assert "SCR-C1" in lock["reason"] and "校验不符" in lock["reason"]
    assert "失败锁" in lock["rejection"] and "挡住" in lock["rejection"]

    board = board_locks()
    entry = next(l for l in board["locks"] if l["promo_code"] == "PRM-FAIL09")
    assert entry["locked"] is True
    assert entry["display_badge"] == "失败锁"
    assert entry["display_tone"] == "warn"
    assert entry["actionable"] is False
    assert entry["reviewable"] is False
    assert entry["display_progress"] == "失败锁"

    before = _official_count()
    assert before == 0  # 种子里没有任何正式升正

    from services.promotes_svc import update_status
    with pytest.raises(ValueError) as exc:
        update_status(pid, "已升正", "值班甲")
    msg = str(exc.value)
    assert "失败锁" in msg and "挡住" in msg and "校验不符" in msg

    # 整笔拒绝：行状态未动、正式计数零增量、没有成功升正审计边。
    assert _promote_status(pid) == "待放行"
    assert _official_count() == before
    assert _transition_audit_count(pid) == 0

    # 种子自带的 PRM-C（阻断）同样被硬口挡住。
    from db import connect
    with connect() as conn:
        prm_c = conn.execute("SELECT id FROM promote_sign WHERE promo_code='PRM-C'").fetchone()["id"]
    with pytest.raises(ValueError):
        update_status(int(prm_c), "已升正", "值班乙")
    assert _promote_status(int(prm_c)) == "阻断"
    assert _official_count() == 0


def test_create_official_under_failure_is_also_rejected(tmp_path, monkeypatch):
    _seed(tmp_path, monkeypatch)
    from services.promotes_svc import create_item
    with pytest.raises(ValueError) as exc:
        create_item(
            {
                "promo_code": "PRM-SHADOW",
                "snap_code": "SNP-C",
                "signer": "影子",
                "gate_note": "试图直接登记正式",
                "status": "已升正",
            },
            "admin",
        )
    assert "失败锁" in str(exc.value)
    assert _official_count() == 0
    from db import connect
    with connect() as conn:
        n = conn.execute(
            "SELECT COUNT(*) AS c FROM promote_sign WHERE promo_code='PRM-SHADOW'"
        ).fetchone()["c"]
    assert n == 0  # 整笔拒绝，影子行也不得落库


# ---------------------------------------------------------------------------
# 失败测乙：日志附页载荷不得含假绿 / 可回看
# ---------------------------------------------------------------------------

def test_failure_b_journal_appendix_has_no_fake_green(tmp_path, monkeypatch):
    _seed(tmp_path, monkeypatch)
    _add_failed_promote()

    from services.journals_svc import page_bundle as journal_page
    bundle = journal_page()
    appendix = bundle["appendix"]
    assert appendix["copy"] == "失败锁"
    assert appendix["summary"]["locked"] >= 2  # PRM-C + PRM-FAIL09

    raw = json.dumps(appendix, ensure_ascii=False)
    assert "失败锁" in raw

    for entry in appendix["locks"]:
        if entry["locked"] and not entry["row_official"]:
            # 互斥：红锁行只能是 warn 红徽，不得带 ok/绿/可回看。
            assert entry["display_badge"] == "失败锁"
            assert entry["display_tone"] == "warn"
            assert entry["reviewable"] is False
            assert "可回看" not in entry["display_progress"]
            assert entry["display_progress"] == "失败锁"
            assert entry["rejection"]


def test_promotes_and_scrubs_bundles_share_same_lock_board(tmp_path, monkeypatch):
    _seed(tmp_path, monkeypatch)
    _add_failed_promote()
    from services.promotes_svc import page_bundle as promo_page
    from services.scrubs_svc import page_bundle as scrub_page

    pb = promo_page()["lock_board"]
    sb = scrub_page()["lock_board"]
    assert pb["summary"] == sb["summary"]
    assert {l["promo_code"]: l["display_badge"] for l in pb["locks"]} == {
        l["promo_code"]: l["display_badge"] for l in sb["locks"]
    }
    failed_scans = [s for s in sb["scan_verdicts"] if s["verdict"] in ("失败", "不符", "阻断")]
    assert any(s["scrub_code"] == "SCR-C1" for s in failed_scans)


# ---------------------------------------------------------------------------
# 争用失败测：多岗并发抢同一失败裁定 -> 全部拒绝 + 正式计数零增 + 预算
# ---------------------------------------------------------------------------

def test_contention_failure_zero_increment_within_budget(tmp_path, monkeypatch):
    _seed(tmp_path, monkeypatch)
    row = _add_failed_promote()
    pid = int(row["id"])
    before = _official_count()

    attempts = 200
    workers = 24
    outcomes: list[bool] = []
    lock = threading.Lock()

    def hit(i: int):
        from services.promotes_svc import update_status
        try:
            update_status(pid, "已升正", f"岗-{i % workers}")
            with lock:
                outcomes.append(True)
        except ValueError:
            with lock:
                outcomes.append(False)

    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(hit, range(attempts)))
    elapsed = time.perf_counter() - t0

    assert len(outcomes) == attempts
    assert all(ok is False for ok in outcomes), "失败闭包下不得有任何一次升正成功"
    assert _promote_status(pid) == "待放行"
    assert _official_count() == before == 0
    assert _transition_audit_count(pid) == 0
    # 吞吐预算：200 次并发拒绝必须在 10 秒内完成（破线等同没做完）。
    assert elapsed < 10.0, f"失败闭包压测超时: {elapsed:.2f}s"
    print(f"\n[contention-service] {attempts} rejected in {elapsed:.3f}s")


def test_contention_via_http_dispatch_all_400_and_zero_delta(tmp_path, monkeypatch):
    _seed(tmp_path, monkeypatch)
    row = _add_failed_promote()
    pid = int(row["id"])
    token = _login_token()
    before = _official_count()

    attempts = 64
    outcomes = []
    olock = threading.Lock()

    def hit(i: int):
        st, raw, _ct = _http_post_status(token, pid)[:3]
        payload = json.loads(raw.decode("utf-8"))
        with olock:
            outcomes.append((st, payload.get("code"), payload.get("locked")))

    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=16) as pool:
        list(pool.map(hit, range(attempts)))
    elapsed = time.perf_counter() - t0

    assert all(st == 400 for st, _code, _locked in outcomes)
    assert all(code == "failure_lock" and locked is True for _st, code, locked in outcomes)
    assert _official_count() == before == 0
    assert _transition_audit_count(pid) == 0
    assert elapsed < 10.0, f"HTTP 争用压测超时: {elapsed:.2f}s"
    print(f"\n[contention-http] {attempts} rejected via handle() in {elapsed:.3f}s")


# ---------------------------------------------------------------------------
# 翻绿通道：全绿链可升正；重复点击幂等不重复记账
# ---------------------------------------------------------------------------

def _build_green_chain(tmp_path, monkeypatch, code: str = "G") -> int:
    """走各页写口搭一条六项齐备的绿链，返回升正行 id。"""
    from services.map_core import scrub_checksum
    from services.volumes_svc import create_item as create_volume
    from services.extents_svc import create_item as create_extent
    from services.punches_svc import create_item as create_punch
    from services.journals_svc import create_item as create_journal
    from services.scrubs_svc import create_item as create_scrub
    from services.snaps_svc import create_item as create_snap
    from services.promotes_svc import create_item as create_promote

    vol = f"VOL-{code}"
    ext = f"EXT-{code}1"
    snap = f"SNP-{code}"
    create_volume(
        {"vol_code": vol, "label": "绿链卷", "sector_bytes": 512,
         "capacity_lba": 8192, "status": "已登记", "note": ""},
        "admin",
    )
    create_extent(
        {"ext_code": ext, "vol_code": vol, "start_lba": 0, "length_sec": 1024,
         "status": "已分配", "note": ""},
        "admin",
    )
    create_punch(
        {"punch_code": f"PUN-{code}1", "ext_code": ext, "hole_lba": 256,
         "hole_len": 64, "status": "已打洞", "note": ""},
        "admin",
    )
    create_journal(
        {"jrn_code": f"JRN-{code}1", "vol_code": vol, "op_kind": "alloc",
         "payload_line": "alloc 0 1024", "status": "已提交", "note": ""},
        "admin",
    )
    crc = scrub_checksum(0, 1024)
    create_scrub(
        {"scrub_code": f"SCR-{code}1", "ext_code": ext, "expect_crc": crc,
         "got_crc": "", "status": "待扫描", "note": ""},
        "admin",
    )
    create_snap(
        {"snap_code": snap, "vol_code": vol, "pin_lba": "", "extent_count": "",
         "status": "已钉住", "note": ""},
        "admin",
    )
    promo = create_promote(
        {"promo_code": f"PRM-{code}1", "snap_code": snap, "signer": "放行员",
         "gate_note": "六项齐", "status": "待放行", "note": ""},
        "admin",
    )
    return int(promo["id"])


def test_green_chain_promotes_and_double_click_is_idempotent(tmp_path, monkeypatch):
    _seed(tmp_path, monkeypatch)
    pid = _build_green_chain(tmp_path, monkeypatch, code="G")

    from services.promote_lock import evaluate_snap_lock, board_locks
    lock = evaluate_snap_lock("SNP-G")
    assert lock["locked"] is False
    assert lock["badge"] == "可升正" and lock["actionable"] is True

    from services.promotes_svc import update_status
    r1 = update_status(pid, "已升正", "放行员")
    assert r1["status"] == "已升正"
    assert _official_count() == 1  # 种子 PRM-A 仍待放行，绿链新增一条正式

    # 并发双点同一绿行：串行后只有一次状态迁移与一条审计，正式行数不重复涨。
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda _i: update_status(pid, "已升正", "放行员"), range(16)))
    assert _promote_status(pid) == "已升正"
    assert _official_count() == 1
    assert _transition_audit_count(pid) == 1

    board = board_locks()
    entry = next(l for l in board["locks"] if l["promo_code"] == "PRM-G1")
    assert entry["row_official"] is True
    assert entry["display_badge"] == "已升正"
    assert entry["display_tone"] == "ok"
    assert entry["reviewable"] is True
    assert entry["display_progress"] == "已升正·可回看"


def test_red_chain_flips_green_and_then_allows_promote(tmp_path, monkeypatch):
    """同一裁定翻绿（修正扫描账实）后，三面才允许切可推进/放行。"""
    _seed(tmp_path, monkeypatch)
    # 先搭一条扫描对不上的红链。
    pid = _build_green_chain(tmp_path, monkeypatch, code="R")
    from db import connect
    with connect() as conn:
        conn.execute(
            "UPDATE scrub_scan SET expect_crc='deadbeef', status='校验不符' "
            "WHERE scrub_code='SCR-R1'"
        )
        scrub_id = conn.execute(
            "SELECT id FROM scrub_scan WHERE scrub_code='SCR-R1'"
        ).fetchone()["id"]
    from services.promote_lock import evaluate_snap_lock
    lock = evaluate_snap_lock("SNP-R")
    assert lock["locked"] is True and lock["state"] == "scan_failed"
    from services.promotes_svc import update_status
    with pytest.raises(ValueError):
        update_status(pid, "已升正", "放行员")

    # 裁定翻绿：以正确校验和重裁同一扫描行。
    from services.map_core import scrub_checksum
    crc = scrub_checksum(0, 1024)
    with connect() as conn:
        conn.execute(
            "UPDATE scrub_scan SET expect_crc=?, got_crc=?, status='校验通过' WHERE id=?",
            (crc, crc, scrub_id),
        )
    lock2 = evaluate_snap_lock("SNP-R")
    assert lock2["locked"] is False
    assert lock2["badge"] == "可升正"
    ok = update_status(pid, "已升正", "放行员")
    assert ok["status"] == "已升正"
    assert _official_count() == 1


def test_sibling_official_does_not_leak_badge_to_pending_row(tmp_path, monkeypatch):
    """同一快照挂两条升正边：一条已正式、另一条仍待放行且裁定全绿。

    快照级评估在已有正式行时会给出快照徽标“已升正”，但行级投影绝不能把它
    继承给非官方兄弟行——否则同一行出现 ready 页态 + 已升正徽标 + 可点放行，
    违反徽标互斥与“现行页态只能留一副”。
    """
    _seed(tmp_path, monkeypatch)
    pid = _build_green_chain(tmp_path, monkeypatch, code="SIB")
    from services.promotes_svc import create_item, update_status
    from services.promote_lock import board_locks

    assert update_status(pid, "已升正", "admin")["status"] == "已升正"
    second = create_item(
        {"promo_code": "PRM-SIB2", "snap_code": "SNP-SIB", "signer": "岗乙",
         "gate_note": "同快照挂靠的第二条边", "status": "待放行", "note": ""},
        "admin",
    )
    assert int(second["id"]) != pid

    board = board_locks()
    official_entry = next(l for l in board["locks"] if l["promo_code"] == "PRM-SIB1")
    pending_entry = next(l for l in board["locks"] if l["promo_code"] == "PRM-SIB2")
    assert official_entry["row_official"] is True
    assert official_entry["display_badge"] == "已升正"
    assert official_entry["display_tone"] == "ok"

    assert pending_entry["row_official"] is False
    assert pending_entry["locked"] is False
    assert pending_entry["display_badge"] == "可升正"
    assert pending_entry["display_tone"] == "ok"
    assert pending_entry["display_progress"] == "可推进"

    # 全板不变量：每行只有一个互斥徽标，且徽标与本行状态/裁定一致。
    for entry in board["locks"]:
        assert entry["display_badge"] in {"失败锁", "可升正", "已升正"}
        if entry["row_official"]:
            assert entry["display_badge"] == "已升正" and entry["display_tone"] == "ok"
        elif entry["locked"]:
            assert entry["display_badge"] == "失败锁" and entry["display_tone"] == "warn"
        else:
            assert entry["display_badge"] == "可升正" and entry["display_tone"] == "ok"

    # 写口对同快照的待放行兄弟行仍放行（裁定绿），且不会重复增加正式计数。
    again = update_status(int(second["id"]), "已升正", "admin")
    assert again["status"] == "已升正"
    assert _official_count() == 2  # PRM-SIB1 + PRM-SIB2；种子 PRM-A/PRM-C 均非正式


# ---------------------------------------------------------------------------
# 账实一致：对账板计数 == 数据库正式计数；HTTP 锁板可登录读取
# ---------------------------------------------------------------------------

def test_board_reconciles_with_database_and_http(tmp_path, monkeypatch):
    _seed(tmp_path, monkeypatch)
    _add_failed_promote()
    token = _login_token()

    from http_core import handle
    st, raw, ct = handle(
        "GET", "/api/gate/failure-locks", None,
        {"sparsemap_session": token}, {},
    )[:3]
    assert st == 200 and "application/json" in ct
    board = json.loads(raw.decode("utf-8"))
    assert board["summary"]["official_count"] == _official_count()
    from db import connect
    with connect() as conn:
        db_map = {
            r["promo_code"]: r["status"]
            for r in conn.execute("SELECT promo_code, status FROM promote_sign").fetchall()
        }
    for entry in board["locks"]:
        assert db_map[entry["promo_code"]] == entry["promote_status"]
    assert board["summary"]["locked"] == sum(
        1 for e in board["locks"] if e["locked"] and not e["row_official"]
    )

    # 未登录不得读锁板。
    st2, _raw2, _ct2 = handle("GET", "/api/gate/failure-locks", None, {}, {})[:3]
    assert st2 == 401

    # 别名口与正口同账（敲定一口、别名兼容）。
    for alias in ("/api/promotes/locks", "/api/journals/appendix"):
        st3, raw3, _ct3 = handle(
            "GET", alias, None, {"sparsemap_session": token}, {},
        )[:3]
        assert st3 == 200
        assert json.loads(raw3.decode("utf-8"))["summary"] == board["summary"]


# ---------------------------------------------------------------------------
# 三页静态契约：容器、文案、脚本都在；JS 语法可过 node --check（若有 node）
# ---------------------------------------------------------------------------

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"


@pytest.mark.parametrize("page,containers", [
    ("promotes.html", ["lock-banner", "lock-board", "data-table"]),
    ("journals.html", ["appendix-banner", "journal-appendix"]),
    ("scrubs.html", ["verdict-banner", "verdict-board"]),
])
def test_three_surface_pages_carry_lock_contract(page, containers):
    html = (FRONTEND / page).read_text(encoding="utf-8")
    assert "失败锁" in html  # 静态文案保底，JS 未跑也能被当面读到
    assert "/static/js/lockboard.js" in html
    for cid in containers:
        assert f'id="{cid}"' in html


def test_lockboard_js_never_marks_locked_green():
    src = (FRONTEND / "js" / "lockboard.js").read_text(encoding="utf-8")
    assert "失败锁" in src
    assert "is-locked" in src and "disabled" in src
    # 互斥渲染分支必须存在：锁定行走 warn/red，不得输出 ok 绿徽。
    assert "lock.locked" in src or "l.locked" in src
    node = shutil.which("node")
    if node:
        proc = subprocess.run(
            [node, "--check", str(FRONTEND / "js" / "lockboard.js")],
            capture_output=True, text=True, timeout=30,
        )
        assert proc.returncode == 0, proc.stderr
        for rel in ("js/common.js", "js/pages/promotes.js",
                    "js/pages/journals.js", "js/pages/scrubs.js"):
            proc2 = subprocess.run(
                [node, "--check", str(FRONTEND / rel)],
                capture_output=True, text=True, timeout=30,
            )
            assert proc2.returncode == 0, proc2.stderr
