# Shared database utilities extracted from bot.py
import os, json, time, sqlite3, threading
from datetime import datetime

# DB_SQLITE_FILE must be set before using these functions
DB_SQLITE_FILE = None
_db_lock = threading.Lock()
_thread_local = threading.local()

# High-performance in-memory cache with global DB/WAL file-signature change detection
_cached_db_data = None
_cached_db_epoch = 0  # Incremented whenever cache reloads or writes happen
_cached_file_sig = None
_last_version_check = 0.0
_VERSION_CHECK_INTERVAL = 0.15  # Check DB/WAL stat at most every 150ms (ultra-cheap: ~0.003ms)

# Per-key serialized JSON cache so write_sqlite_db only writes changed keys
_last_written_json = {}

# O(1) in-memory lookup indexes rebuilt only when DB snapshot changes
_user_by_id = {}
_verified_id_set = set()
_plan_by_id = {}

def _get_db_file_sig():
    if not DB_SQLITE_FILE:
        return None
    try:
        st = os.stat(DB_SQLITE_FILE)
        db_sig = (st.st_mtime_ns, st.st_size)
    except OSError:
        db_sig = None
    try:
        wst = os.stat(DB_SQLITE_FILE + "-wal")
        wal_sig = (wst.st_mtime_ns, wst.st_size)
    except OSError:
        wal_sig = None
    return (db_sig, wal_sig)

def _close_thread_conn():
    conn = getattr(_thread_local, "conn", None)
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass
        _thread_local.conn = None

def _get_thread_conn():
    if not DB_SQLITE_FILE:
        raise RuntimeError("DB_SQLITE_FILE not set. Call set_db_path() first.")
    conn = getattr(_thread_local, "conn", None)
    db_path = getattr(_thread_local, "db_path", None)
    if conn is not None and db_path == DB_SQLITE_FILE:
        return conn
    if conn is not None:
        _close_thread_conn()
    conn = sqlite3.connect(DB_SQLITE_FILE, timeout=30.0)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA temp_store=MEMORY;")
    conn.execute("PRAGMA cache_size=-16000;")
    conn.execute("PRAGMA busy_timeout=15000;")
    _thread_local.conn = conn
    _thread_local.db_path = DB_SQLITE_FILE
    return conn

def _rebuild_indexes(data):
    global _user_by_id, _verified_id_set, _plan_by_id
    users_map = {}
    for u in data.get("users", []) or []:
        if isinstance(u, dict):
            uid = u.get("userId")
            if uid is None:
                uid = u.get("user_id")
            if uid is None:
                uid = u.get("telegram_id")
            if uid is None:
                uid = u.get("id")
            if uid is not None:
                key = str(uid).strip()
                if key:
                    users_map[key] = u
    _user_by_id = users_map

    verified_set = set()
    for v in data.get("verified_users", []) or []:
        if isinstance(v, dict):
            vid = v.get("userId")
            if vid is not None:
                key = str(vid).strip()
                if key:
                    verified_set.add(key)
        elif v is not None:
            key = str(v).strip()
            if key:
                verified_set.add(key)
    _verified_id_set = verified_set

    plans_map = {}
    for p in data.get("vpn_plans", []) or []:
        if isinstance(p, dict) and p.get("id") is not None:
            plans_map[str(p.get("id"))] = p
    _plan_by_id = plans_map

def get_db_version():
    """Return an integer epoch that changes whenever SQLite data is refreshed or written."""
    global _last_version_check
    if _cached_db_data is None:
        return _cached_db_epoch
    now = time.monotonic()
    if (now - _last_version_check) >= _VERSION_CHECK_INTERVAL:
        _last_version_check = now
        sig = _get_db_file_sig()
        if _cached_file_sig is not None and sig != _cached_file_sig:
            # External process (e.g. Node.js dashboard) updated the DB
            invalidate_db_cache()
    return _cached_db_epoch

def invalidate_db_cache():
    global _cached_db_data, _cached_file_sig, _cached_db_epoch, _last_version_check
    _cached_db_data = None
    _cached_file_sig = None
    _last_version_check = 0.0
    _cached_db_epoch += 1

def set_db_path(path):
    global DB_SQLITE_FILE, _last_written_json
    DB_SQLITE_FILE = path
    _last_written_json = {}
    invalidate_db_cache()

def get_sqlite_conn():
    if not DB_SQLITE_FILE:
        raise RuntimeError("DB_SQLITE_FILE not set. Call set_db_path() first.")
    conn = sqlite3.connect(DB_SQLITE_FILE, timeout=30.0)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA temp_store=MEMORY;")
    conn.execute("PRAGMA busy_timeout=15000;")
    return conn

def init_sqlite_db():
    try:
        conn = _get_thread_conn()
        conn.execute("CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);")
        conn.commit()
    except Exception as e:
        print(f"[SQLite Init Error] {e}")
        _close_thread_conn()

def read_sqlite_db(force_refresh=False):
    """Read core database structure from shared SQLite database with DB/WAL signature caching."""
    global _cached_db_data, _cached_db_epoch, _cached_file_sig, _last_version_check, _last_written_json
    now = time.monotonic()

    if not force_refresh and _cached_db_data is not None:
        if (now - _last_version_check) < _VERSION_CHECK_INTERVAL:
            return _cached_db_data
        sig = _get_db_file_sig()
        _last_version_check = now
        if _cached_file_sig is not None and sig == _cached_file_sig:
            return _cached_db_data

    default_db = {
        "users": [],
        "transactions": [],
        "subscription_keys": [],
        "vpn_plans": [],
        "colleague_packages": [],
        "colleague_accounts": [],
        "colleague_categories": [],
        "inbounds": [],
        "custom_buttons": [],
        "gift_codes": [],
        "promo_codes": [],
        "tickets": [],
        "plan_categories": [],
        "verified_users": [],
        "pending_purchases": {},
        "pending_charges": {},
        "user_pending_configs": {},
        "settings": {"panel_config": "{}"},
        "isNewInstall": False,
        "logs": []
    }

    with _db_lock:
        if not force_refresh and _cached_db_data is not None:
            now2 = time.monotonic()
            if (now2 - _last_version_check) < _VERSION_CHECK_INTERVAL:
                return _cached_db_data
            sig2 = _get_db_file_sig()
            if _cached_file_sig is not None and sig2 == _cached_file_sig:
                _last_version_check = now2
                return _cached_db_data

        try:
            conn = _get_thread_conn()
            cursor = conn.cursor()
            sig_before = _get_db_file_sig()
            cursor.execute("SELECT key, value FROM kv")
            rows = cursor.fetchall()

            if not rows:
                _cached_db_data = default_db
                _cached_file_sig = sig_before
                _last_version_check = time.monotonic()
                _last_written_json = {}
                _rebuild_indexes(default_db)
                _cached_db_epoch += 1
                return default_db

            data = {}
            new_json_cache = {}
            for key, raw_val in rows:
                new_json_cache[key] = raw_val
                try:
                    data[key] = json.loads(raw_val)
                except Exception as pe:
                    print(f"[SQLite Parse Error] for key {key}: {pe}")

            for key, val in default_db.items():
                if key not in data:
                    data[key] = val

            # Deduplicate subscription_keys only when needed
            sub_keys = data.get("subscription_keys", [])
            if sub_keys and isinstance(sub_keys, list):
                seen_ids = set()
                db_changed = False
                import random as _random
                for k in sub_keys:
                    if not isinstance(k, dict):
                        continue
                    k_id = str(k.get("id", "")).strip()
                    if not k_id or k_id in seen_ids:
                        new_id = f"SUB-{int(time.time() * 1000)}-{_random.randint(10000, 99999)}"
                        k["id"] = new_id
                        seen_ids.add(new_id)
                        db_changed = True
                    else:
                        seen_ids.add(k_id)
                if db_changed:
                    serialized_keys = json.dumps(sub_keys, ensure_ascii=False)
                    cursor.execute("INSERT OR REPLACE INTO kv (key, value) VALUES (?, ?)", ("subscription_keys", serialized_keys))
                    conn.commit()
                    new_json_cache["subscription_keys"] = serialized_keys
                    sig_before = _get_db_file_sig()

            # Calculate referral counts and normalize wallet fields in a single pass
            users_list = data.get("users", [])
            if isinstance(users_list, list):
                ref_counts = {}
                for u in users_list:
                    if isinstance(u, dict):
                        r_by = u.get("referredBy")
                        if r_by is not None:
                            str_r = str(r_by).strip()
                            if str_r and str_r not in ("", "undefined", "null", "None"):
                                ref_counts[str_r] = ref_counts.get(str_r, 0) + 1
                for u in users_list:
                    if isinstance(u, dict):
                        uid = u.get("userId")
                        if uid is None:
                            uid = u.get("user_id")
                        if uid is None:
                            uid = u.get("telegram_id")
                        if uid is None:
                            uid = u.get("id")
                        if uid is not None:
                            u["referralCount"] = ref_counts.get(str(uid).strip(), 0)
                        bals = (u.get("walletBalance"), u.get("wallet_balance"), u.get("balance"), u.get("credit"))
                        valid_bals = []
                        for b in bals:
                            if b is None:
                                continue
                            if isinstance(b, (int, float)):
                                valid_bals.append(float(b))
                            else:
                                sb = str(b).strip()
                                if sb and sb.replace('.', '', 1).replace('-', '', 1).isdigit():
                                    valid_bals.append(float(sb))
                        best_bal = max(valid_bals) if valid_bals else 0.0
                        u["walletBalance"] = best_bal
                        u["wallet_balance"] = best_bal
                        u["balance"] = best_bal
                        u["credit"] = best_bal

            _cached_db_data = data
            _cached_file_sig = sig_before
            _last_written_json = new_json_cache
            _last_version_check = time.monotonic()
            _rebuild_indexes(data)
            _cached_db_epoch += 1
            return data
        except Exception as e:
            print(f"[SQLite Database Read Error] {e}")
            _close_thread_conn()
            return _cached_db_data if _cached_db_data is not None else default_db

def get_user_by_id(tg_id):
    """O(1) cached user lookup by Telegram ID."""
    if _cached_db_data is None:
        read_sqlite_db()
    else:
        get_db_version()
        if _cached_db_data is None:
            read_sqlite_db()
    return _user_by_id.get(str(tg_id).strip())

def is_verified_in_db(tg_id):
    """O(1) cached captcha verification lookup."""
    if _cached_db_data is None:
        read_sqlite_db()
    else:
        get_db_version()
        if _cached_db_data is None:
            read_sqlite_db()
    return str(tg_id).strip() in _verified_id_set

def get_plan_by_id(plan_id):
    """O(1) cached VPN plan lookup."""
    if _cached_db_data is None:
        read_sqlite_db()
    else:
        get_db_version()
        if _cached_db_data is None:
            read_sqlite_db()
    return _plan_by_id.get(str(plan_id))

def write_sqlite_db(data):
    """Persist only changed keys to shared SQLite database with strict safeguards."""
    global _cached_db_data, _cached_file_sig, _cached_db_epoch, _last_version_check, _last_written_json
    if not data:
        return False

    has_users = isinstance(data.get("users"), list) and len(data.get("users", [])) > 0
    has_transactions = isinstance(data.get("transactions"), list) and len(data.get("transactions", [])) > 0
    has_plans = isinstance(data.get("vpn_plans"), list) and len(data.get("vpn_plans", [])) > 0

    settings = data.get("settings", {})
    panel_cfg = settings.get("panel_config", "{}")
    if isinstance(panel_cfg, str):
        try:
            panel_cfg = json.loads(panel_cfg)
        except Exception:
            panel_cfg = {}
    has_token = bool(panel_cfg.get("botToken") or settings.get("botToken") or settings.get("BOT_TOKEN"))

    with _db_lock:
        conn = None
        try:
            conn = _get_thread_conn()
            cursor = conn.cursor()

            if not _last_written_json:
                cursor.execute("SELECT COUNT(*) FROM kv")
                count = cursor.fetchone()[0]
            else:
                count = len(_last_written_json)

            if count > 0:
                if not has_users and not has_transactions and not has_plans and not has_token:
                    print("[SQLite Database Write CRITICAL] Refusing to overwrite populated database with empty/reset data structure.")
                    return False

            # Diff against last written JSON to avoid rewriting unchanged tables
            changed_items = []
            new_json_map = dict(_last_written_json)
            for key, val in data.items():
                serialized = json.dumps(val, ensure_ascii=False)
                if _last_written_json.get(key) != serialized:
                    changed_items.append((key, serialized))
                    new_json_map[key] = serialized

            if not changed_items:
                # Nothing actually changed on disk; keep hot cache intact
                _cached_db_data = data
                _rebuild_indexes(data)
                return True

            cursor.execute("BEGIN IMMEDIATE;")
            cursor.executemany("INSERT OR REPLACE INTO kv (key, value) VALUES (?, ?)", changed_items)
            conn.commit()

            _cached_file_sig = _get_db_file_sig()
            _last_written_json = new_json_map
            _cached_db_data = data
            _last_version_check = time.monotonic()
            _rebuild_indexes(data)
            _cached_db_epoch += 1

            try:
                def _notify_server_sync():
                    try:
                        from bot_utils import call_local_api
                        call_local_api("/api/sync/notify", method="POST", json_payload={"event": "db_write"}, timeout=2)
                    except Exception:
                        pass
                threading.Thread(target=_notify_server_sync, daemon=True).start()
            except Exception:
                pass
            return True
        except Exception as e:
            print(f"[SQLite Database Write Error] {e}")
            try:
                if conn is not None:
                    conn.rollback()
            except Exception:
                pass
            _close_thread_conn()
            return False

def is_client_matching_colleague(c_name, acc):
    if not c_name or not acc:
        return False
    val = str(c_name).strip().lower()
    prefix = str(acc.get("prefix", "")).strip().lower()
    username = str(acc.get("username", "")).strip().lower()
    if prefix and len(prefix) > 0:
        if val == prefix or val.startswith(prefix) or f"{prefix}-" in val or f"{prefix}_" in val or f"{prefix}." in val or prefix in val:
            return True
    if username and len(username) > 0:
        if val == username or val.startswith(username) or f"{username}-" in val or f"{username}_" in val or f"{username}." in val or username in val:
            return True
    return False

def is_sub_active(k):
    if not k or not isinstance(k, dict):
        return False
    st = str(k.get("status", "active")).lower().strip()
    if st in ("disabled", "suspended", "expired", "inactive"):
        return False
    limit_gb = float(k.get("trafficLimitGb", 0) or 0)
    used_gb = float(k.get("trafficUsedGb", 0) or 0)
    if limit_gb > 0 and used_gb >= limit_gb:
        return False
    exp_ts = float(k.get("expireTimestamp", 0) or 0)
    if exp_ts > 0 and time.time() > exp_ts:
        return False
    exp_date = str(k.get("expireDate", "")).strip()
    if exp_date and exp_date != "نامشخص":
        try:
            clean_date = exp_date.split("T")[0].split(" ")[0].strip()
            exp_dt = datetime.strptime(clean_date, "%Y-%m-%d")
            if time.time() > exp_dt.timestamp() + 86399:
                return False
        except Exception:
            pass
    return True

def get_sub_status_emoji(k):
    return "🟢" if is_sub_active(k) else "🔴"

def is_colleague_key(k, acc):
    if not k or not acc:
        return False
    acc_id = str(acc.get("id", "")).strip()
    k_col_id = str(k.get("colleagueAccountId", "")).strip() if k.get("colleagueAccountId") is not None else ""
    if acc_id and k_col_id and acc_id == k_col_id:
        return True
    acc_user = str(acc.get("username", "")).strip().lower()
    k_col_user = str(k.get("colleagueUsername", "")).strip().lower() if k.get("colleagueUsername") else ""
    if acc_user and k_col_user and acc_user == k_col_user:
        return True
    acc_tg_id = str(acc.get("userId", "")).strip()
    k_tg_id = str(k.get("userId", "")).strip()
    if acc_tg_id and k_tg_id and acc_tg_id != "" and acc_tg_id == k_tg_id:
        return True
    for field in ["clientName", "planName", "email", "remark"]:
        val = k.get(field)
        if val and is_client_matching_colleague(val, acc):
            return True
    return False