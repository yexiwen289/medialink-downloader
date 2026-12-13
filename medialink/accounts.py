"""多账号管理 + 认证加密备份。

账号数据独立存 ~/.medialink/accounts.json（不进 config.yaml，避免混凭证）：
  [{"id": "...", "platform": "quark", "alias": "主号", "cookie": "...",
    "token": "", "is_primary": true, "note": ""}, ...]

- get_credential(platform)：主账号优先，返回 {cookie, token}
- 兼容：没账号时由 resolve_all 用 config.yaml 的 cookies/tokens（旧方式）
- 加密备份：密码 → PBKDF2HMAC(200k) → Fernet，导出 .bak 文件换机恢复
"""
from __future__ import annotations

import base64
import json
import os
import uuid
from pathlib import Path

DEFAULT_PATH = Path.home() / ".medialink" / "accounts.json"


def _load(path: Path = DEFAULT_PATH) -> list[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save(accounts: list[dict], path: Path = DEFAULT_PATH):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(accounts, ensure_ascii=False, indent=2), encoding="utf-8")


def list_accounts(path: Path = DEFAULT_PATH) -> list[dict]:
    return _load(path)


def add_account(platform: str, cookie: str = "", token: str = "", alias: str = "",
                is_primary: bool = False, note: str = "", path: Path = DEFAULT_PATH) -> dict:
    accounts = _load(path)
    if is_primary or not any(a.get("platform") == platform for a in accounts):
        for a in accounts:
            if a.get("platform") == platform:
                a["is_primary"] = False
    acc = {
        "id": uuid.uuid4().hex[:12],
        "platform": platform,
        "alias": alias or f"{platform}-{len([a for a in accounts if a.get('platform') == platform]) + 1}",
        "cookie": cookie,
        "token": token,
        "is_primary": bool(is_primary or not any(a.get("platform") == platform for a in _load(path))),
        "note": note,
    }
    accounts.append(acc)
    _save(accounts, path)
    return acc


def update_account(acc_id: str, path: Path = DEFAULT_PATH, **fields) -> bool:
    accounts = _load(path)
    for a in accounts:
        if a.get("id") == acc_id:
            if fields.get("is_primary"):
                for x in accounts:
                    if x.get("platform") == a.get("platform"):
                        x["is_primary"] = False
            a.update({k: v for k, v in fields.items() if k in ("alias", "cookie", "token", "is_primary", "note")})
            _save(accounts, path)
            return True
    return False


def remove_account(acc_id: str, path: Path = DEFAULT_PATH) -> bool:
    accounts = _load(path)
    new = [a for a in accounts if a.get("id") != acc_id]
    if len(new) == len(accounts):
        return False
    _save(new, path)
    return True


def set_primary(acc_id: str, path: Path = DEFAULT_PATH) -> bool:
    accounts = _load(path)
    target = next((a for a in accounts if a.get("id") == acc_id), None)
    if not target:
        return False
    for a in accounts:
        a["is_primary"] = (a.get("id") == acc_id and a.get("platform") == target.get("platform"))
    _save(accounts, path)
    return True


def get_credential(platform: str, path: Path = DEFAULT_PATH) -> dict:
    """返回该平台主账号凭证 {"cookie": ..., "token": ...}；无账号返回空。"""
    accounts = _load(path)
    primary = next((a for a in accounts if a.get("platform") == platform and a.get("is_primary")), None)
    if not primary:
        primary = next((a for a in accounts if a.get("platform") == platform), None)
    if not primary:
        return {}
    return {"cookie": primary.get("cookie", ""), "token": primary.get("token", "")}


def merged_accounts(config: dict, path: Path = DEFAULT_PATH) -> list[dict]:
    """合并视图：accounts.json 账号 + config.yaml 里的凭证。

    config 来源的账号带 source='config' 和虚拟 id='cfg:<platform>'，
    平台若两边都有，以 accounts.json 为主（避免重复）。
    """
    accs = [dict(a, source="file") for a in _load(path)]
    have = {a.get("platform") for a in accs}
    cfg_cookies = (config or {}).get("cookies", {}) or {}
    cfg_tokens = (config or {}).get("tokens", {}) or {}
    for plat in dict.fromkeys(list(cfg_cookies) + list(cfg_tokens)):
        if plat == "cookie_file" or plat in have:
            continue
        cookie, token = cfg_cookies.get(plat, ""), cfg_tokens.get(plat, "")
        if not (cookie or token):
            continue
        accs.append({
            "id": f"cfg:{plat}", "platform": plat, "alias": "配置凭证",
            "cookie": cookie, "token": token, "is_primary": True,
            "note": "来自 config.yaml（编辑/设主会自动迁入账号库）",
            "source": "config",
        })
    return accs


def remove_config_credential(platform: str, config: dict, cfg_path: Path) -> bool:
    """从 config.yaml 移除某平台的 cookie/token（用于删除配置来源账号）。"""
    import yaml
    p = Path(cfg_path)
    if not p.exists():
        return False
    cfg = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    changed = False
    for section in ("cookies", "tokens"):
        if platform in (cfg.get(section) or {}):
            del cfg[section][platform]
            changed = True
    if changed:
        p.write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return changed


def all_credentials(path: Path = DEFAULT_PATH) -> tuple[dict, dict]:
    """汇总每个平台的主账号凭证 → (cookies_dict, tokens_dict)，用于注入 config。"""
    cookies, tokens = {}, {}
    for acc in _load(path):
        p = acc.get("platform")
        if not p:
            continue
        # 主账号优先覆盖；非主账号仅在该平台还没有时填
        if acc.get("is_primary") or p not in cookies:
            if acc.get("cookie"):
                cookies[p] = acc["cookie"]
            if acc.get("token"):
                tokens[p] = acc["token"]
    return cookies, tokens


# ---------------- 加密备份 ----------------
def _derive_key(password: str, salt: bytes) -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=200_000)
    return base64.urlsafe_b64encode(kdf.derive(password.encode("utf-8")))


def export_backup(password: str, out_path: str | Path, path: Path = DEFAULT_PATH) -> str:
    """导出加密备份文件。返回输出路径。"""
    from cryptography.fernet import Fernet
    salt = os.urandom(16)
    key = _derive_key(password, salt)
    token = Fernet(key).encrypt(json.dumps(_load(path), ensure_ascii=False).encode("utf-8"))
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(b"MLBK1" + salt + token)
    return str(out)


def import_backup(password: str, backup_path: str | Path, path: Path = DEFAULT_PATH) -> int:
    """导入加密备份，返回账号数。密码错误抛 ValueError。"""
    from cryptography.fernet import Fernet, InvalidToken
    raw = Path(backup_path).read_bytes()
    if not raw.startswith(b"MLBK1") or len(raw) < 21:
        raise ValueError("不是有效的 medialink 备份文件")
    salt, token = raw[5:21], raw[21:]
    key = _derive_key(password, salt)
    try:
        data = json.loads(Fernet(key).decrypt(token).decode("utf-8"))
    except InvalidToken as exc:
        raise ValueError("密码错误或备份文件损坏") from exc
    if not isinstance(data, list):
        raise ValueError("备份内容格式错误")
    _save(data, path)
    return len(data)
