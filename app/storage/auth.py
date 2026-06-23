"""用户 / 会话 / AI 用量存储。

- 鉴权采用不透明 Bearer Token(存 sessions 表),不引入 JWT 依赖;
- 密码用 werkzeug.security 的 PBKDF2 哈希(Flask 已自带 werkzeug);
- 角色:student(默认) | teacher(可编辑教案) | admin(后台管理);
- 用量:每次 AI 调用写 usage_events 明细,并在 users 上累计计数器;
- 首次启动若无 admin,自动按环境变量(或默认 admin/admin123)引导一个。
"""
from __future__ import annotations

import os
import re
import secrets
import sqlite3
import time

from werkzeug.security import check_password_hash, generate_password_hash

from app.core.config import VAR_DIR
from app.ir import new_id

DB_PATH = VAR_DIR / "mathweaver.db"

ROLES = ("student", "teacher", "admin")
SESSION_TTL = float(os.environ.get("MW_SESSION_TTL", 60 * 60 * 24 * 30))  # 30 天

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY,
  username TEXT UNIQUE,
  email TEXT UNIQUE,
  password_hash TEXT,
  role TEXT DEFAULT 'student',
  active INTEGER DEFAULT 1,
  created_at REAL,
  last_login_at REAL,
  ai_requests INTEGER DEFAULT 0,
  tokens_in INTEGER DEFAULT 0,
  tokens_out INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS sessions (
  token TEXT PRIMARY KEY,
  user_id TEXT,
  created_at REAL,
  last_seen_at REAL
);
CREATE TABLE IF NOT EXISTS usage_events (
  id TEXT PRIMARY KEY,
  user_id TEXT,
  kind TEXT,
  tokens_in INTEGER DEFAULT 0,
  tokens_out INTEGER DEFAULT 0,
  conv_id TEXT,
  created_at REAL
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_usage_user ON usage_events(user_id, created_at);
"""

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.\-]{3,32}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _conn() -> sqlite3.Connection:
    VAR_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def init_auth() -> None:
    with _conn() as c:
        c.executescript(SCHEMA)
    _bootstrap_admin()


def _bootstrap_admin() -> None:
    """无任何 admin 时创建一个,便于首次登录后台。"""
    with _conn() as c:
        row = c.execute("SELECT COUNT(*) n FROM users WHERE role='admin'").fetchone()
    if row and row["n"]:
        return
    username = os.environ.get("MW_ADMIN_USERNAME", "admin")
    email = os.environ.get("MW_ADMIN_EMAIL", "admin@mathweaver.local")
    password = os.environ.get("MW_ADMIN_PASSWORD", "admin123")
    res = create_user(username, email, password, role="admin")
    if res.get("ok"):
        print("=" * 64)
        print("[MathWeaver] 已创建初始管理员账号(请尽快在后台修改密码):")
        print(f"    用户名: {username}")
        print(f"    密码:   {password}")
        print("    可用环境变量 MW_ADMIN_USERNAME / MW_ADMIN_EMAIL / "
              "MW_ADMIN_PASSWORD 覆盖。")
        print("=" * 64)


# ----------------------------------------------------------------- 用户

def _public(row: sqlite3.Row | dict) -> dict:
    d = dict(row)
    d.pop("password_hash", None)
    d["active"] = bool(d.get("active", 1))
    return d


def create_user(username: str, email: str, password: str,
                role: str = "student", locale: str | None = None) -> dict:
    from app.core.config import lang as ui_lang
    en = locale == "en" if locale in ("en", "zh") else ui_lang() == "en"
    username = (username or "").strip()
    email = (email or "").strip().lower()
    if not USERNAME_RE.match(username):
        return {"ok": False, "error": ("Username must be 3–32 letters, digits, or . _ -"
                                        if en else "用户名需为 3-32 位字母/数字/._- 组合")}
    if not EMAIL_RE.match(email):
        return {"ok": False, "error": "Invalid email address" if en else "邮箱格式不正确"}
    if len(password or "") < 6:
        return {"ok": False, "error": "Password must be at least 6 characters" if en else "密码至少 6 位"}
    if role not in ROLES:
        role = "student"
    uid, now = new_id("usr"), time.time()
    try:
        with _conn() as c:
            c.execute(
                "INSERT INTO users (id, username, email, password_hash, role, "
                "active, created_at, last_login_at, ai_requests, tokens_in, tokens_out) "
                "VALUES (?,?,?,?,?,1,?,?,0,0,0)",
                (uid, username, email, generate_password_hash(password), role, now, now))
    except sqlite3.IntegrityError as e:
        msg = str(e).lower()
        if "username" in msg:
            return {"ok": False, "error": "Username already taken" if en else "该用户名已被注册"}
        if "email" in msg:
            return {"ok": False, "error": "Email already registered" if en else "该邮箱已被注册"}
        return {"ok": False, "error": ("Username or email already exists"
                                       if en else "用户名或邮箱已存在")}
    return {"ok": True, "user": get_user(uid)}


def get_user(uid: str) -> dict | None:
    with _conn() as c:
        row = c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    return _public(row) if row else None


def _row_by_login(identifier: str) -> sqlite3.Row | None:
    identifier = (identifier or "").strip()
    with _conn() as c:
        return c.execute(
            "SELECT * FROM users WHERE username=? OR email=?",
            (identifier, identifier.lower())).fetchone()


def verify_login(identifier: str, password: str) -> dict | None:
    row = _row_by_login(identifier)
    if not row or not check_password_hash(row["password_hash"], password or ""):
        return None
    if not row["active"]:
        return {"_disabled": True}
    with _conn() as c:
        c.execute("UPDATE users SET last_login_at=? WHERE id=?",
                  (time.time(), row["id"]))
    return _public(row)


def list_users() -> list[dict]:
    with _conn() as c:
        rows = c.execute("SELECT * FROM users ORDER BY created_at").fetchall()
    return [_public(r) for r in rows]


def set_role(uid: str, role: str) -> bool:
    if role not in ROLES:
        return False
    with _conn() as c:
        cur = c.execute("UPDATE users SET role=? WHERE id=?", (role, uid))
    return cur.rowcount > 0


def set_active(uid: str, active: bool) -> bool:
    with _conn() as c:
        cur = c.execute("UPDATE users SET active=? WHERE id=?",
                        (1 if active else 0, uid))
        if not active:
            c.execute("DELETE FROM sessions WHERE user_id=?", (uid,))  # 禁用即下线
    return cur.rowcount > 0


def delete_user(uid: str) -> None:
    with _conn() as c:
        c.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
        c.execute("DELETE FROM users WHERE id=?", (uid,))


def count_admins() -> int:
    with _conn() as c:
        return c.execute("SELECT COUNT(*) n FROM users WHERE role='admin'").fetchone()["n"]


def update_profile(uid: str, current_password: str, *,
                   username: str | None = None,
                   email: str | None = None,
                   new_password: str | None = None) -> dict:
    """更新当前用户资料;修改用户名/邮箱/密码前须验证当前密码。"""
    with _conn() as c:
        row = c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if not row:
        return {"ok": False, "error": "用户不存在"}
    if not check_password_hash(row["password_hash"], current_password or ""):
        return {"ok": False, "error": "当前密码不正确"}

    fields: dict[str, str] = {}
    if username is not None:
        username = username.strip()
        if username != row["username"]:
            if not USERNAME_RE.match(username):
                return {"ok": False, "error": "用户名需为 3-32 位字母/数字/._- 组合"}
            fields["username"] = username
    if email is not None:
        email = email.strip().lower()
        if email != row["email"]:
            if not EMAIL_RE.match(email):
                return {"ok": False, "error": "邮箱格式不正确"}
            fields["email"] = email
    if new_password:
        if len(new_password) < 6:
            return {"ok": False, "error": "新密码至少 6 位"}
        fields["password_hash"] = generate_password_hash(new_password)

    if not fields:
        return {"ok": True, "user": get_user(uid), "unchanged": True}

    try:
        sets = ", ".join(f"{k}=?" for k in fields)
        with _conn() as c:
            c.execute(f"UPDATE users SET {sets} WHERE id=?",
                      (*fields.values(), uid))
    except sqlite3.IntegrityError as e:
        msg = str(e).lower()
        if "username" in msg:
            return {"ok": False, "error": "该用户名已被占用"}
        if "email" in msg:
            return {"ok": False, "error": "该邮箱已被注册"}
        return {"ok": False, "error": "用户名或邮箱已存在"}
    return {"ok": True, "user": get_user(uid)}


# ----------------------------------------------------------------- 会话 token

def create_session(user_id: str) -> str:
    token, now = secrets.token_urlsafe(36), time.time()
    with _conn() as c:
        c.execute("INSERT INTO sessions VALUES (?,?,?,?)", (token, user_id, now, now))
    return token


def session_user(token: str) -> dict | None:
    if not token:
        return None
    with _conn() as c:
        row = c.execute("SELECT * FROM sessions WHERE token=?", (token,)).fetchone()
        if not row:
            return None
        if SESSION_TTL and time.time() - row["created_at"] > SESSION_TTL:
            c.execute("DELETE FROM sessions WHERE token=?", (token,))
            return None
        c.execute("UPDATE sessions SET last_seen_at=? WHERE token=?",
                  (time.time(), token))
        urow = c.execute("SELECT * FROM users WHERE id=?", (row["user_id"],)).fetchone()
    if not urow or not urow["active"]:
        return None
    return _public(urow)


def delete_session(token: str) -> None:
    if not token:
        return
    with _conn() as c:
        c.execute("DELETE FROM sessions WHERE token=?", (token,))


# ----------------------------------------------------------------- 用量

def record_usage(user_id: str, kind: str, tokens_in: int = 0,
                 tokens_out: int = 0, conv_id: str | None = None) -> None:
    if not user_id:
        return
    tokens_in = max(0, int(tokens_in or 0))
    tokens_out = max(0, int(tokens_out or 0))
    with _conn() as c:
        c.execute("INSERT INTO usage_events VALUES (?,?,?,?,?,?,?)",
                  (new_id("use"), user_id, kind, tokens_in, tokens_out,
                   conv_id or "", time.time()))
        c.execute(
            "UPDATE users SET ai_requests=ai_requests+1, tokens_in=tokens_in+?, "
            "tokens_out=tokens_out+? WHERE id=?",
            (tokens_in, tokens_out, user_id))


def stats() -> dict:
    with _conn() as c:
        u = c.execute(
            "SELECT COUNT(*) total, "
            "SUM(role='admin') admins, SUM(role='teacher') teachers, "
            "SUM(role='student') students, "
            "COALESCE(SUM(ai_requests),0) requests, "
            "COALESCE(SUM(tokens_in),0) tokens_in, "
            "COALESCE(SUM(tokens_out),0) tokens_out FROM users").fetchone()
        active_sessions = c.execute(
            "SELECT COUNT(DISTINCT user_id) n FROM sessions").fetchone()["n"]
    out = {k: (v or 0) for k, v in dict(u).items()}
    out["active_sessions"] = active_sessions
    return out


def usage_by_day(days: int = 14) -> list[dict]:
    since = time.time() - days * 86400
    with _conn() as c:
        rows = c.execute(
            "SELECT CAST(created_at/86400 AS INT) d, "
            "COUNT(*) requests, COALESCE(SUM(tokens_in+tokens_out),0) tokens "
            "FROM usage_events WHERE created_at>=? GROUP BY d ORDER BY d",
            (since,)).fetchall()
    by = {r["d"]: r for r in rows}
    today = int(time.time() // 86400)
    series = []
    for d in range(today - days + 1, today + 1):
        r = by.get(d)
        label = time.strftime("%m-%d", time.localtime(d * 86400))
        series.append({"date": label,
                       "requests": r["requests"] if r else 0,
                       "tokens": r["tokens"] if r else 0})
    return series
