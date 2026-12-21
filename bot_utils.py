# Utility functions extracted from bot.py
# normalize_xui_url, build_subscription_url, get_card_payment_info,
# extract_inbound_list, get_local_server_port, call_local_api

import re
import os
import json
import threading
import requests
from requests.adapters import HTTPAdapter
from urllib.parse import urlparse

_local_api_session = None
_local_api_session_lock = threading.Lock()

def _get_local_api_session():
    global _local_api_session
    if _local_api_session is None:
        with _local_api_session_lock:
            if _local_api_session is None:
                s = requests.Session()
                adapter = HTTPAdapter(pool_connections=10, pool_maxsize=20, max_retries=0)
                s.mount("http://", adapter)
                s.mount("https://", adapter)
                s.trust_env = False
                _local_api_session = s
    return _local_api_session

def normalize_xui_url(url):
    if not url:
        return ""
    cleaned = str(url).strip().strip("'\"\"").strip()
    for marker in ["/sub/", "/client/", "/share/"]:
        if marker in cleaned:
            cleaned = cleaned.split(marker)[0]
    
    if re.match(r'^https?://', cleaned, re.IGNORECASE):
        proto_match = re.match(r'^(https?://)', cleaned, re.IGNORECASE)
        proto = proto_match.group(1).lower()
        rest = re.sub(r'^[\s./]+', '', cleaned[len(proto):])
        cleaned = proto + rest
    else:
        cleaned = re.sub(r'^[\s./]+', '', cleaned)
        if re.search(r':(8443|2096|2083|2087|2053|443)($|/|\?)', cleaned) or re.search(r'ssl|https', cleaned, re.IGNORECASE):
            cleaned = "https://" + cleaned
        else:
            cleaned = "http://" + cleaned

    cleaned = re.sub(r'(https?://)/+', r'\1', cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r'([^:]/)/+', r'\1', cleaned)
    cleaned = re.sub(r'/+$', '', cleaned)
    cleaned = re.sub(r'/(dashboard|panel)$', '', cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r'/+$', '', cleaned)
    return cleaned

def build_subscription_url(server_sub, base_url, token):
    if not token:
        token = ""
    token = token.strip()
    
    if not server_sub:
        b = base_url or ""
        b = b.strip()
        if not b.startswith("http://") and not b.startswith("https://"):
            b = "http://" + b
        if b.endswith("/"):
            b = b[:-1]
        return f"{b}/sub/{token}"
    
    cleaned_sub = server_sub.strip()
    if not cleaned_sub.startswith("http://") and not cleaned_sub.startswith("https://"):
        cleaned_sub = "http://" + cleaned_sub
    
    parsed = urlparse(cleaned_sub)
    path = parsed.path
    
    if not path or path == "/":
        domain_part = f"{parsed.scheme}://{parsed.netloc}"
        return f"{domain_part}/sub/{token}"
    else:
        if cleaned_sub.endswith("/"):
            return f"{cleaned_sub}{token}"
        else:
            return f"{cleaned_sub}/{token}"

def get_card_payment_info(cfg):
    card_numbers_list = cfg.get("CARD_NUMBERS")
    if card_numbers_list and isinstance(card_numbers_list, list) and len(card_numbers_list) > 0:
        lines = []
        for idx, c in enumerate(card_numbers_list):
            b_name = c.get("bankName") or c.get("bank") or "بانک"
            num = c.get("number") or c.get("cardNumber") or ""
            holder = c.get("holder") or c.get("cardHolder") or ""
            if num:
                lines.append(f"💳 {idx+1}. {b_name}:\n<code>{num}</code>\n👤 به نام: <b>{holder}</b>")
        return "📥 کارت‌های بانکی جهت واریز:\n\n" + "\n\n".join(lines)
    else:
        num = cfg.get('CARD_NUMBER', 'درج نشده')
        holder = cfg.get('CARD_HOLDER', 'درج نشده')
        return f"📥 شماره کارت ۱۶ رقمی بانک:\n<code>{num}</code>\n👤 به نام: <b>{holder}</b>"

def extract_inbound_list(rj):
    if not rj:
        return None
    if isinstance(rj, list):
        return rj
    if isinstance(rj, dict):
        keys = ["obj", "inbounds", "data", "result", "services", "groups", "list", "items", "body", "response", "value", "rows"]
        for key in keys:
            val = rj.get(key)
            if isinstance(val, list):
                return val
            if isinstance(val, dict):
                for k2 in keys:
                    v2 = val.get(k2)
                    if isinstance(v2, list):
                        return v2
        for k, v in rj.items():
            if isinstance(v, list) and len(v) > 0 and isinstance(v[0], dict):
                if any(x in v[0] for x in ["id", "remark", "port", "protocol", "name", "title", "tag"]):
                    return v
            elif isinstance(v, dict):
                for k2, v2 in v.items():
                    if isinstance(v2, list) and len(v2) > 0 and isinstance(v2[0], dict):
                        return v2
    return None

class ApiResponse(dict):
    def __init__(self, status_code=200, data=None, text="", error=None):
        if data is None:
            data = {}
        super().__init__(data)
        self.status_code = status_code
        self.ok = (200 <= status_code < 300)
        self.text = text or json.dumps(data)
        self._data = data
        if error and "error" not in self:
            self["error"] = error
            self["success"] = False

    def json(self):
        return self._data

def get_local_server_port():
    if os.environ.get("PORT") and os.environ.get("PORT").isdigit():
        return int(os.environ["PORT"])
    try:
        from bot_config import get_config
        cfg = get_config()
        if cfg.get("SERVER_PORT"):
            return int(cfg["SERVER_PORT"])
    except Exception:
        pass
    try:
        from bot_db import read_sqlite_db
        db = read_sqlite_db()
        settings = db.get("settings", {})
        if settings.get("serverPort"):
            return int(settings["serverPort"])
        if settings.get("panel_config"):
            pc = json.loads(settings["panel_config"])
            if pc.get("serverPort"):
                return int(pc["serverPort"])
    except Exception:
        pass
    return 3000

def call_local_api(endpoint_path, method="POST", json_payload=None, timeout=60):
    port = get_local_server_port()
    sess = _get_local_api_session()
    # Try 127.0.0.1 first to prevent localhost IPv6 resolution delays, fallback to localhost
    hosts = ("127.0.0.1", "localhost")
    last_err = None
    is_post = method.upper() == "POST"
    for host in hosts:
        url = f"http://{host}:{port}{endpoint_path}"
        try:
            if is_post:
                resp = sess.post(url, json=json_payload, timeout=timeout)
            else:
                resp = sess.get(url, timeout=timeout)
            try:
                data = resp.json()
            except Exception:
                data = {"success": resp.ok, "text": resp.text}
            return ApiResponse(status_code=resp.status_code, data=data, text=resp.text)
        except Exception as e:
            last_err = e
            continue
    err_str = str(last_err) if last_err else "Connection failed"
    return ApiResponse(status_code=500, data={"success": False, "error": err_str}, error=err_str)