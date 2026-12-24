#!/usr/bin/env python3
"""
Safe SQLite Backup, Integrity Verification & Automatic Corruption Recovery Tool
for Daltoon Bot / Dashboard.

Subcommands:
  verify <db_path>
      Exit 0 iff db_path opens cleanly, passes PRAGMA quick_check, and has a kv table.

  backup <src_db> <dst_db>
      Safely backs up src_db to dst_db using SQLite's online .backup() API (WAL-safe).
      Refuses to overwrite an existing healthy dst_db with a corrupt or empty src_db.

  recover <target_db> [extra_backup_dir ...]
      Checks target_db health. If target_db is corrupt, malformed, unreadable, or missing:
        1. Archives corrupt .db / -wal / -shm safely to corrupt_archive_<timestamp>/
        2. Rescues valid keys + salvages truncated/cross-linked JSON keys from the corrupt
           DB (+ WAL) using a pure-Python SQLite B-tree leaf/overflow scanner.
        3. Scans all healthy backup .db / .json files in target dir and extra_backup_dirs.
        4. Smartly merges backups + salvaged live data (deduplicating users by userId,
           transactions/logs/notifications by id, link_tokens dict union, preserving latest
           valid settings/subscriptions/servers/inbounds/plans/colleagues/tickets).
        5. Writes a clean, VACUUMed SQLite DB atomically and verifies integrity_check == ok.
      If target_db is already healthy and populated, leaves live data untouched (pass
      --force-merge only when explicitly merging older backups into a healthy DB).
      Optional flag: --snapshot <dst_db> saves a clean online backup after verifying health.
"""

import json
import os
import re
import shutil
import sqlite3
import struct
import sys
import time
from typing import Any, Dict, List, Optional, Tuple


# ---------------------------------------------------------------------------
# Verification & Safe Online Backup
# ---------------------------------------------------------------------------

def is_db_healthy(db_path: str, require_kv: bool = True, full_check: bool = False) -> Tuple[bool, int, str]:
    """Return (healthy, kv_row_count, reason)."""
    if not db_path or not os.path.exists(db_path):
        return False, 0, "missing"
    if os.path.getsize(db_path) < 100:
        return False, 0, "empty_file"
    con = None
    try:
        con = sqlite3.connect(db_path, timeout=10.0)
        pragma = "integrity_check" if full_check else "quick_check"
        rows = con.execute(f"PRAGMA {pragma};").fetchall()
        if rows != [("ok",)]:
            return False, 0, f"{pragma}_failed:{rows[:3]}"
        has_kv = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='kv' LIMIT 1"
        ).fetchone() is not None
        if not has_kv:
            return (not require_kv), 0, "missing_kv_table"
        cnt = con.execute("SELECT COUNT(*) FROM kv").fetchone()[0]
        return True, int(cnt), "ok"
    except Exception as e:
        return False, 0, str(e)
    finally:
        if con is not None:
            try:
                con.close()
            except Exception:
                pass


def is_db_populated(db_path: str) -> Tuple[bool, int]:
    """Return (populated_with_real_data, user_count)."""
    ok, cnt, _ = is_db_healthy(db_path, require_kv=True, full_check=False)
    if not ok or cnt == 0:
        return False, 0
    con = None
    try:
        con = sqlite3.connect(db_path, timeout=10.0)
        users_cnt = 0
        subs_cnt = 0
        has_tok = False
        r = con.execute("SELECT value FROM kv WHERE key='users'").fetchone()
        if r and r[0]:
            u = json.loads(r[0])
            if isinstance(u, list):
                users_cnt = len(u)
        r = con.execute("SELECT value FROM kv WHERE key='subscription_keys'").fetchone()
        if r and r[0]:
            s = json.loads(r[0])
            if isinstance(s, list):
                subs_cnt = len(s)
        r = con.execute("SELECT value FROM kv WHERE key='settings'").fetchone()
        if r and r[0]:
            st = json.loads(r[0])
            if isinstance(st, dict):
                pc = st.get("panel_config")
                if isinstance(pc, str):
                    try:
                        pc = json.loads(pc)
                    except Exception:
                        pc = {}
                pc = pc if isinstance(pc, dict) else {}
                tok = str(st.get("botToken") or st.get("BOT_TOKEN") or pc.get("botToken") or "").strip()
                has_tok = bool(tok and tok != "DUMMY_TOKEN")
        return (users_cnt > 0 or subs_cnt > 0 or has_tok or cnt >= 5), users_cnt
    except Exception:
        return False, 0
    finally:
        if con is not None:
            try:
                con.close()
            except Exception:
                pass


def safe_online_backup(src_db: str, dst_db: str) -> bool:
    """Create a WAL-safe atomic SQLite backup using sqlite3.Connection.backup()."""
    if not src_db or not os.path.exists(src_db):
        print(f"[safe_db_ops] Backup skipped: source missing ({src_db})")
        return False
    ok, cnt, reason = is_db_healthy(src_db, require_kv=True, full_check=False)
    if not ok:
        print(f"[safe_db_ops] REFUSING to backup corrupt DB ({src_db}): {reason}")
        return False
    dst_healthy, dst_cnt, _ = is_db_healthy(dst_db, require_kv=True, full_check=False)
    if cnt == 0 and dst_healthy and dst_cnt > 0:
        print(f"[safe_db_ops] REFUSING to overwrite populated backup ({dst_db}) with empty DB.")
        return False

    os.makedirs(os.path.dirname(os.path.abspath(dst_db)), exist_ok=True)
    tmp_dst = f"{dst_db}.tmp_{os.getpid()}_{int(time.time())}"
    src = None
    dst = None
    try:
        src = sqlite3.connect(src_db, timeout=15.0)
        dst = sqlite3.connect(tmp_dst, timeout=15.0)
        src.backup(dst)
        dst.commit()
        chk = dst.execute("PRAGMA quick_check;").fetchall()
        if chk != [("ok",)]:
            raise RuntimeError(f"backup quick_check failed: {chk}")
        dst.close()
        dst = None
        src.close()
        src = None
        for ext in ("-wal", "-shm"):
            stale = dst_db + ext
            if os.path.exists(stale):
                try:
                    os.remove(stale)
                except OSError:
                    pass
        os.replace(tmp_dst, dst_db)
        print(f"[safe_db_ops] Safe online backup complete: {dst_db} (kv rows={cnt})")
        return True
    except Exception as e:
        print(f"[safe_db_ops] Safe backup failed: {e}")
        return False
    finally:
        for c in (dst, src):
            if c is not None:
                try:
                    c.close()
                except Exception:
                    pass
        if os.path.exists(tmp_dst):
            try:
                os.remove(tmp_dst)
            except OSError:
                pass


# ---------------------------------------------------------------------------
# Pure-Python SQLite B-Tree + WAL + Truncated JSON Salvage Scanner
# ---------------------------------------------------------------------------

def _read_varint(buf: bytes, pos: int) -> Tuple[int, int]:
    val = 0
    for _ in range(8):
        if pos >= len(buf):
            return val, pos
        b = buf[pos]
        pos += 1
        val = (val << 7) | (b & 0x7F)
        if not (b & 0x80):
            return val, pos
    if pos < len(buf):
        b = buf[pos]
        pos += 1
        val = (val << 8) | b
    return val, pos


def salvage_corrupt_sqlite(db_path: str) -> Dict[str, Any]:
    """
    Rescue valid rows + truncated/cross-linked JSON objects directly from raw
    SQLite main DB + WAL pages without relying on a healthy B-tree index.
    Returns dict: {"valid_kv": {k: obj}, "raw_salvaged": {...}}.
    """
    result: Dict[str, Any] = {
        "valid_kv": {},
        "users": [],
        "verified_users": [],
        "transactions": [],
        "logs": [],
        "user_notifications": [],
        "link_tokens": {},
    }
    if not os.path.exists(db_path) or os.path.getsize(db_path) < 100:
        return result

    with open(db_path, "rb") as f:
        raw = f.read()
    if len(raw) < 100 or not raw.startswith(b"SQLite format 3\x00"):
        return result

    page_size = struct.unpack(">H", raw[16:18])[0]
    if page_size == 1:
        page_size = 65536
    if page_size < 512 or page_size > 65536:
        return result

    db_pages = len(raw) // page_size
    wal_pages: Dict[int, bytes] = {}
    wal_raw_pages: List[bytes] = []
    wal_path = db_path + "-wal"
    if os.path.exists(wal_path) and os.path.getsize(wal_path) >= 32:
        try:
            with open(wal_path, "rb") as f:
                w = f.read()
            magic = struct.unpack(">I", w[0:4])[0]
            if magic in (0x377F0682, 0x377F0683):
                wps = struct.unpack(">I", w[8:12])[0]
                if wps == page_size:
                    pos = 32
                    pending: Dict[int, bytes] = {}
                    while pos + 24 + wps <= len(w):
                        pno, dbsize = struct.unpack(">II", w[pos : pos + 8])
                        pdata = w[pos + 24 : pos + 24 + wps]
                        wal_raw_pages.append(pdata)
                        pending[pno] = pdata
                        if dbsize != 0:
                            wal_pages.update(pending)
                            pending = {}
                        pos += 24 + wps
        except Exception:
            pass

    def read_page(pno: int, use_wal: bool = True) -> Optional[bytes]:
        if pno < 1:
            return None
        if use_wal and pno in wal_pages:
            return wal_pages[pno]
        off = (pno - 1) * page_size
        if off + page_size <= len(raw):
            return raw[off : off + page_size]
        return None

    max_p = max(db_pages, max(wal_pages.keys(), default=0))
    U = page_size
    X = U - 35
    M = ((U - 12) * 32 // 255) - 23

    def parse_leaf_page(pno: int, data: bytes, use_wal: bool) -> List[Tuple]:
        rows: List[Tuple] = []
        if not data or len(data) < 8:
            return rows
        hdr = 100 if pno == 1 else 0
        if hdr + 5 > len(data) or data[hdr] != 0x0D:
            return rows
        ncells = struct.unpack(">H", data[hdr + 3 : hdr + 5])[0]
        if ncells > page_size // 4:
            return rows
        for ci in range(ncells):
            cptr_off = hdr + 8 + ci * 2
            if cptr_off + 2 > len(data):
                break
            cptr = struct.unpack(">H", data[cptr_off : cptr_off + 2])[0]
            if cptr >= len(data):
                continue
            try:
                psize, pos = _read_varint(data, cptr)
                rowid, pos = _read_varint(data, pos)
                if psize <= 0 or psize > 50_000_000:
                    continue
                if psize <= X:
                    payload = bytearray(data[pos : pos + psize])
                    complete = len(payload) == psize
                else:
                    K = M + ((psize - M) % (U - 4))
                    lsz = K if K <= X else M
                    if pos + lsz + 4 > len(data):
                        payload = bytearray(data[pos:])
                        complete = False
                    else:
                        payload = bytearray(data[pos : pos + lsz])
                        ovf = struct.unpack(">I", data[pos + lsz : pos + lsz + 4])[0]
                        vis = set()
                        complete = True
                        while ovf and len(payload) < psize:
                            if ovf in vis or ovf > max_p:
                                complete = False
                                break
                            vis.add(ovf)
                            op = read_page(ovf, use_wal=use_wal)
                            if not op:
                                complete = False
                                break
                            payload.extend(op[4 : 4 + min(psize - len(payload), U - 4)])
                            ovf = struct.unpack(">I", op[0:4])[0]
                        if len(payload) < psize:
                            complete = False
                rh, rpos = _read_varint(payload, 0)
                if rh <= 0 or rh > len(payload):
                    continue
                sts: List[int] = []
                while rpos < rh:
                    st, rpos = _read_varint(payload, rpos)
                    sts.append(st)
                if len(sts) < 2 or sts[0] < 13 or sts[0] % 2 == 0:
                    continue
                if sts[1] < 13 or sts[1] % 2 == 0:
                    continue
                kl = (sts[0] - 13) // 2
                vl = (sts[1] - 13) // 2
                if kl <= 0 or kl >= 100 or rh + kl > len(payload):
                    continue
                k = payload[rh : rh + kl].decode("utf-8", errors="ignore")
                if not all(32 <= ord(ch) < 127 for ch in k):
                    continue
                v = payload[rh + kl : rh + kl + vl].decode("utf-8", errors="replace")
                if v.startswith(("{", "[", '"')) or v in ("true", "false", "null") or v.isdigit():
                    rows.append((rowid, k, v, psize, len(payload), complete, use_wal and (pno in wal_pages)))
            except Exception:
                continue
        return rows

    all_rows: List[Tuple] = []
    for pno in range(1, max_p + 1):
        pd = read_page(pno, use_wal=True)
        if pd and pd[100 if pno == 1 else 0] == 0x0D:
            all_rows.extend(parse_leaf_page(pno, pd, True))
    for pno in sorted(wal_pages.keys()):
        pd = read_page(pno, use_wal=False)
        if pd and pd[100 if pno == 1 else 0] == 0x0D:
            all_rows.extend(parse_leaf_page(pno, pd, False))

    by_key: Dict[str, List[Tuple]] = {}
    for row in all_rows:
        by_key.setdefault(row[1], []).append(row)

    # 1) Pick best valid JSON value for each key (prefer WAL, complete, highest rowid)
    for k, rows in by_key.items():
        scored = []
        for rowid, _, v, _, got, complete, in_wal in rows:
            try:
                obj = json.loads(v)
                scored.append((1 if in_wal else 0, 1 if complete else 0, rowid, got, obj))
            except Exception:
                pass
        if scored:
            scored.sort(key=lambda x: (x[0], x[1], x[2], x[3]), reverse=True)
            result["valid_kv"][k] = scored[0][4]

    # 2) Raw page-stripped byte scan to salvage truncated/cross-linked JSON objects
    dec = json.JSONDecoder()
    chunks: List[bytes] = []
    for pno in range(1, db_pages + 1):
        pg = raw[(pno - 1) * page_size : pno * page_size]
        nxt = struct.unpack(">I", pg[0:4])[0]
        if pg[0] not in (0x0D, 0x05, 0x0A, 0x02) and nxt <= db_pages + 100:
            chunks.append(pg[4:])
        else:
            chunks.append(pg)
    for pg in wal_raw_pages:
        nxt = struct.unpack(">I", pg[0:4])[0]
        if pg[0] not in (0x0D, 0x05, 0x0A, 0x02) and nxt <= db_pages + 100:
            chunks.append(pg[4:])
        else:
            chunks.append(pg)
    full_bytes = b"".join(chunks)

    def scan_bytes(pat_bytes: bytes, validator) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        idx = 0
        blen = len(full_bytes)
        while True:
            pos = full_bytes.find(pat_bytes, idx)
            if pos == -1:
                break
            idx = pos + 1
            sl = full_bytes[pos : min(blen, pos + 8192)]
            z = sl.find(b"\x00")
            if z != -1:
                sl = sl[:z]
            try:
                txt = sl.decode("utf-8", errors="ignore")
                obj, _ = dec.raw_decode(txt, 0)
                if isinstance(obj, dict) and validator(obj):
                    out.append(obj)
            except Exception:
                continue
        return out

    result["users"] = (
        scan_bytes(b'{"userId":', lambda o: "walletBalance" in o or "joinDate" in o)
        + scan_bytes(b'{"userId": ', lambda o: "walletBalance" in o or "joinDate" in o)
    )
    result["verified_users"] = (
        scan_bytes(b'{"userId":', lambda o: "verifiedAt" in o)
        + scan_bytes(b'{"userId": ', lambda o: "verifiedAt" in o)
    )
    result["transactions"] = (
        scan_bytes(b'{"id":"TX-', lambda o: "amount" in o and "userId" in o)
        + scan_bytes(b'{"id": "TX-', lambda o: "amount" in o and "userId" in o)
    )
    result["logs"] = (
        scan_bytes(b'{"id":"', lambda o: "action" in o and "date" in o)
        + scan_bytes(b'{"id": "', lambda o: "action" in o and "date" in o)
    )
    result["user_notifications"] = (
        scan_bytes(b'{"id":"notif_', lambda o: "userId" in o and "title" in o)
        + scan_bytes(b'{"id": "notif_', lambda o: "userId" in o and "title" in o)
    )

    tokens: Dict[str, str] = {}
    for m in re.finditer(rb'"([a-z0-9]{8})"\s*:\s*"(https?://[^"]+)"', full_bytes):
        try:
            tokens[m.group(1).decode("ascii")] = m.group(2).decode("utf-8")
        except Exception:
            pass
    result["link_tokens"] = tokens

    # Also salvage inside reassembled payload strings for any multi-page valid boundaries
    payload_texts = [
        r[2]
        for r in all_rows
        if r[1] in ("users", "logs", "verified_users", "user_notifications", "link_tokens", "transactions")
    ]
    for txt in payload_texts:
        for marker, bucket in (
            ('{"userId":', None),
            ('{"userId": ', None),
            ('{"id":"TX-', "transactions"),
            ('{"id": "TX-', "transactions"),
            ('{"id":"notif_', "user_notifications"),
            ('{"id": "notif_', "user_notifications"),
            ('{"id":"', "logs"),
            ('{"id": "', "logs"),
        ):
            idx = 0
            while True:
                pos = txt.find(marker, idx)
                if pos == -1:
                    break
                idx = pos + len(marker)
                try:
                    obj, _ = dec.raw_decode(txt, pos)
                    if not isinstance(obj, dict):
                        continue
                    if bucket is None:
                        if "walletBalance" in obj or "joinDate" in obj:
                            result["users"].append(obj)
                        elif "verifiedAt" in obj:
                            result["verified_users"].append(obj)
                    elif bucket == "transactions" and "amount" in obj and "userId" in obj:
                        result["transactions"].append(obj)
                    elif bucket == "user_notifications" and "userId" in obj and "title" in obj:
                        result["user_notifications"].append(obj)
                    elif bucket == "logs" and "action" in obj and "date" in obj:
                        result["logs"].append(obj)
                except Exception:
                    continue

    return result


# ---------------------------------------------------------------------------
# Backup Discovery & Smart Merge
# ---------------------------------------------------------------------------

def _load_kv_from_sqlite(path: str) -> Optional[Dict[str, Any]]:
    ok, cnt, _ = is_db_healthy(path, require_kv=True, full_check=True)
    if not ok or cnt == 0:
        return None
    con = None
    try:
        con = sqlite3.connect(path, timeout=10.0)
        data: Dict[str, Any] = {}
        for k, v in con.execute("SELECT key, value FROM kv").fetchall():
            try:
                data[k] = json.loads(v)
            except Exception:
                pass
        return data if data else None
    except Exception:
        return None
    finally:
        if con is not None:
            try:
                con.close()
            except Exception:
                pass


def _load_kv_from_json(path: str) -> Optional[Dict[str, Any]]:
    try:
        if not os.path.exists(path) or os.path.getsize(path) < 10:
            return None
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) and data else None
    except Exception:
        return None


def _has_real_bot_token(settings: Any) -> bool:
    if not isinstance(settings, dict):
        return False
    pc = settings.get("panel_config")
    if isinstance(pc, str):
        try:
            pc = json.loads(pc)
        except Exception:
            pc = {}
    pc = pc if isinstance(pc, dict) else {}
    tok = str(settings.get("botToken") or settings.get("BOT_TOKEN") or pc.get("botToken") or "").strip()
    return bool(tok and tok != "DUMMY_TOKEN" and len(tok) >= 20)


def _discover_backup_sources(target_db: str, extra_dirs: List[str]) -> List[Tuple[float, str, str]]:
    """Return sorted (mtime, kind, path) oldest-first for all candidate backup files."""
    target_abs = os.path.abspath(target_db)
    target_dir = os.path.dirname(target_abs)
    dirs = [target_dir] + [os.path.abspath(d) for d in extra_dirs if d and os.path.isdir(d)]
    seen_paths = set()
    sources: List[Tuple[float, str, str]] = []

    for d in dirs:
        try:
            for name in os.listdir(d):
                full = os.path.abspath(os.path.join(d, name))
                if full == target_abs or full in seen_paths or not os.path.isfile(full):
                    continue
                low = name.lower()
                if low.endswith(".db") and ("daltoon" in low or low == "data.db"):
                    seen_paths.add(full)
                    sources.append((os.path.getmtime(full), "sqlite", full))
                elif low in ("daltoon_bot.json", "database.json", "db.json", "bot_database.json") or (
                    low.endswith(".json") and low.startswith("daltoon_bot")
                ):
                    seen_paths.add(full)
                    sources.append((os.path.getmtime(full), "json", full))
        except Exception:
            continue

    sources.sort(key=lambda x: x[0])  # oldest -> newest so newer overrides older
    return sources


def _merge_collection_by_id(existing: Dict[str, Dict[str, Any]], items: Any, id_keys: Tuple[str, ...]) -> None:
    if not isinstance(items, list):
        return
    for item in items:
        if not isinstance(item, dict):
            continue
        ident = None
        for ik in id_keys:
            if item.get(ik) is not None and str(item.get(ik)).strip() != "":
                ident = str(item.get(ik)).strip()
                break
        if ident is not None:
            existing[ident] = item


def recover_and_merge(
    target_db: str,
    extra_dirs: List[str],
    force_merge: bool = False,
    snapshot_dst: Optional[str] = None,
) -> int:
    target_abs = os.path.abspath(target_db)
    target_dir = os.path.dirname(target_abs)
    os.makedirs(target_dir, exist_ok=True)

    healthy, kv_cnt, reason = is_db_healthy(target_abs, require_kv=True, full_check=False)
    populated, user_cnt = is_db_populated(target_abs) if healthy else (False, 0)

    if healthy and populated and not force_merge:
        # Also verify full check only isn't broken? quick_check passed and populated.
        print(f"[safe_db_ops] DB healthy & populated ({target_abs}, kv={kv_cnt}, users={user_cnt}). No recovery needed.")
        if snapshot_dst:
            safe_online_backup(target_abs, snapshot_dst)
        return 0

    print(f"[safe_db_ops] Starting automatic recovery for {target_abs} (healthy={healthy}, populated={populated}, reason={reason})...")

    # 1) Archive existing corrupt/empty files safely (never lose raw evidence/data)
    ts = time.strftime("%Y%m%d_%H%M%S")
    archived_db = None
    if os.path.exists(target_abs) and os.path.getsize(target_abs) > 0:
        arch_dir = os.path.join(target_dir, f"corrupt_archive_{ts}")
        os.makedirs(arch_dir, exist_ok=True)
        for ext in ("", "-wal", "-shm"):
            src = target_abs + ext
            if os.path.exists(src):
                dst = os.path.join(arch_dir, os.path.basename(src))
                shutil.copy2(src, dst)
                if ext == "":
                    archived_db = dst
        print(f"[safe_db_ops] Archived original DB files to {arch_dir}")

    # 2) Load all healthy backup sources (oldest -> newest)
    sources = _discover_backup_sources(target_abs, extra_dirs)
    merged_kv: Dict[str, Any] = {}
    users_map: Dict[str, Dict[str, Any]] = {}
    verified_map: Dict[str, Dict[str, Any]] = {}
    tx_map: Dict[str, Dict[str, Any]] = {}
    logs_map: Dict[str, Dict[str, Any]] = {}
    notifs_map: Dict[str, Dict[str, Any]] = {}
    tokens_map: Dict[str, str] = {}
    best_settings: Optional[Dict[str, Any]] = None
    used_sources: List[str] = []

    def absorb_kv(kv: Dict[str, Any], label: str) -> None:
        nonlocal best_settings
        used_sources.append(label)
        for k, v in kv.items():
            if k == "users":
                _merge_collection_by_id(users_map, v, ("userId", "user_id", "telegram_id", "id"))
            elif k == "verified_users":
                _merge_collection_by_id(verified_map, v, ("userId", "user_id", "id"))
            elif k == "transactions":
                _merge_collection_by_id(tx_map, v, ("id",))
            elif k == "logs":
                _merge_collection_by_id(logs_map, v, ("id",))
            elif k == "user_notifications":
                _merge_collection_by_id(notifs_map, v, ("id",))
            elif k == "link_tokens" and isinstance(v, dict):
                tokens_map.update(v)
            elif k == "settings" and isinstance(v, dict):
                # Prefer settings with a real bot token or more configured keys
                if best_settings is None:
                    best_settings = v
                elif _has_real_bot_token(v) and not _has_real_bot_token(best_settings):
                    best_settings = v
                elif _has_real_bot_token(v) == _has_real_bot_token(best_settings) and len(v) >= len(best_settings):
                    best_settings = v
            else:
                # For arrays like subscription_keys, servers, inbounds, vpn_plans, colleague_*, tickets:
                # don't overwrite populated array with empty array from an older/empty source
                if isinstance(v, list) and len(v) == 0 and isinstance(merged_kv.get(k), list) and len(merged_kv[k]) > 0:
                    continue
                merged_kv[k] = v

    for _, kind, path in sources:
        kv = _load_kv_from_sqlite(path) if kind == "sqlite" else _load_kv_from_json(path)
        if kv:
            absorb_kv(kv, os.path.basename(path))

    # 3) If target DB was corrupt (or force_merge on existing DB), salvage it LAST so newest live data wins!
    salv_source = archived_db if archived_db else (target_abs if os.path.exists(target_abs) else None)
    if salv_source:
        if healthy and populated:
            live_kv = _load_kv_from_sqlite(target_abs)
            if live_kv:
                absorb_kv(live_kv, "live_healthy_db")
        else:
            salv = salvage_corrupt_sqlite(salv_source)
            if salv["valid_kv"]:
                absorb_kv(salv["valid_kv"], "salvaged_valid_keys")
            _merge_collection_by_id(users_map, salv["users"], ("userId", "user_id", "telegram_id", "id"))
            _merge_collection_by_id(verified_map, salv["verified_users"], ("userId", "user_id", "id"))
            _merge_collection_by_id(tx_map, salv["transactions"], ("id",))
            _merge_collection_by_id(logs_map, salv["logs"], ("id",))
            _merge_collection_by_id(notifs_map, salv["user_notifications"], ("id",))
            tokens_map.update(salv["link_tokens"])

    # If we found literally zero data anywhere, do not fabricate an empty overwrite over an existing DB
    has_any_data = bool(merged_kv or users_map or tx_map or best_settings)
    if not has_any_data:
        print("[safe_db_ops] No existing backups or salvageable records found; keeping fresh install state.")
        return 0

    # 4) Backfill any missing user referenced in subscription_keys
    sub_keys = merged_kv.get("subscription_keys", [])
    if isinstance(sub_keys, list):
        for sk in sub_keys:
            if isinstance(sk, dict) and sk.get("userId") is not None:
                uid_s = str(sk["userId"]).strip()
                if uid_s.isdigit() and uid_s not in users_map:
                    users_map[uid_s] = {
                        "userId": int(uid_s),
                        "username": sk.get("username") or sk.get("colleagueUsername") or f"user_{uid_s}",
                        "walletBalance": 0,
                        "activePlansCount": 1 if sk.get("status") == "active" else 0,
                        "joinDate": str(sk.get("createdAt") or time.strftime("%Y-%m-%d"))[:10],
                        "status": "active",
                        "hasReceivedFreeTest": False,
                        "referralCount": 0,
                    }

    merged_kv["users"] = list(users_map.values())
    merged_kv["verified_users"] = list(verified_map.values())
    merged_kv["transactions"] = sorted(tx_map.values(), key=lambda x: str(x.get("date") or ""), reverse=True)
    merged_kv["logs"] = sorted(logs_map.values(), key=lambda x: str(x.get("date") or ""), reverse=True)[:1500]
    merged_kv["user_notifications"] = list(notifs_map.values())
    merged_kv["link_tokens"] = tokens_map
    if best_settings is not None:
        merged_kv["settings"] = best_settings

    # 5) Write clean, VACUUMed SQLite DB atomically
    tmp_db = f"{target_abs}.recovering_{os.getpid()}"
    for ext in ("", "-wal", "-shm"):
        if os.path.exists(tmp_db + ext):
            try:
                os.remove(tmp_db + ext)
            except OSError:
                pass

    out = sqlite3.connect(tmp_db, timeout=15.0)
    try:
        out.execute("PRAGMA journal_mode=WAL;")
        out.execute("PRAGMA synchronous=NORMAL;")
        out.execute("CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT)")
        for k, v in merged_kv.items():
            out.execute(
                "INSERT OR REPLACE INTO kv (key, value) VALUES (?, ?)",
                (k, json.dumps(v, ensure_ascii=False)),
            )
        out.commit()
        out.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        out.execute("PRAGMA journal_mode=DELETE;")
        out.execute("VACUUM;")
        out.execute("PRAGMA journal_mode=WAL;")
        chk = out.execute("PRAGMA integrity_check;").fetchall()
        if chk != [("ok",)]:
            raise RuntimeError(f"Recovered DB failed integrity_check: {chk}")
        out.close()
    except Exception as e:
        try:
            out.close()
        except Exception:
            pass
        if os.path.exists(tmp_db):
            os.remove(tmp_db)
        print(f"[safe_db_ops] Recovery failed: {e}")
        return 2

    # Remove stale -wal / -shm before atomic swap
    for ext in ("-wal", "-shm"):
        stale = target_abs + ext
        if os.path.exists(stale):
            try:
                os.remove(stale)
            except OSError:
                pass
    os.replace(tmp_db, target_abs)
    try:
        os.chmod(target_abs, 0o644)
    except OSError:
        pass

    print(
        f"[safe_db_ops] RECOVERY SUCCESS: {target_abs} | sources={used_sources} | "
        f"keys={len(merged_kv)} users={len(merged_kv['users'])} "
        f"subs={len(merged_kv.get('subscription_keys', []))} "
        f"tx={len(merged_kv['transactions'])} logs={len(merged_kv['logs'])}"
    )

    if snapshot_dst:
        safe_online_backup(target_abs, snapshot_dst)
    return 0


def main() -> int:
    if len(sys.argv) < 3:
        print("Usage: safe_db_ops.py <verify|backup|recover> <args...>")
        return 1
    cmd = sys.argv[1]
    if cmd == "verify":
        ok, cnt, reason = is_db_healthy(sys.argv[2], require_kv=True, full_check=True)
        print(f"[safe_db_ops] verify {sys.argv[2]}: ok={ok} kv_rows={cnt} reason={reason}")
        return 0 if ok else 2
    if cmd == "backup":
        if len(sys.argv) < 4:
            print("Usage: safe_db_ops.py backup <src_db> <dst_db>")
            return 1
        return 0 if safe_online_backup(sys.argv[2], sys.argv[3]) else 2
    if cmd == "recover":
        args = sys.argv[2:]
        force_merge = False
        snapshot_dst = None
        positional: List[str] = []
        i = 0
        while i < len(args):
            if args[i] == "--force-merge":
                force_merge = True
            elif args[i] == "--snapshot" and i + 1 < len(args):
                snapshot_dst = args[i + 1]
                i += 1
            else:
                positional.append(args[i])
            i += 1
        if not positional:
            print("Usage: safe_db_ops.py recover <target_db> [extra_backup_dir ...] [--force-merge] [--snapshot <dst>]")
            return 1
        return recover_and_merge(positional[0], positional[1:], force_merge=force_merge, snapshot_dst=snapshot_dst)
    print(f"Unknown command: {cmd}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
