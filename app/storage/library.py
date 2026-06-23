"""教材题解库存储层(对应 textbook_qa_prd:学科-教材-章节-练习题-题解)。

与 mathweaver.db 同库不同表。题解状态机:pending(待审核) → published(已发布)
→ verified(已验证);AI 生成的解答以 kind='ai'、status='pending' 回填,
符合 PRD"题解必须经过审核后发布"的要求(前台标记为"AI 生成 · 待复核")。
"""
from __future__ import annotations

import json
import re
import time

from app.ir import new_id
from app.storage.db import _conn

SCHEMA = """
CREATE TABLE IF NOT EXISTS lib_subjects (
  id TEXT PRIMARY KEY, name TEXT, sort INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS lib_textbooks (
  id TEXT PRIMARY KEY, subject_id TEXT, title TEXT, isbn TEXT, edition TEXT,
  authors TEXT, publisher TEXT, intro TEXT, cover_hue INTEGER DEFAULT 250,
  created_at REAL, updated_at REAL
);
CREATE TABLE IF NOT EXISTS lib_chapters (
  id TEXT PRIMARY KEY, textbook_id TEXT, chapter_no TEXT, title TEXT,
  page_start INTEGER, page_end INTEGER, sort INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS lib_exercises (
  id TEXT PRIMARY KEY, textbook_id TEXT, chapter_id TEXT, exercise_no TEXT,
  page_no INTEGER, question TEXT, tags TEXT, difficulty INTEGER DEFAULT 2,
  ai_conv_id TEXT, created_at REAL, ai_graph_id TEXT
);
CREATE TABLE IF NOT EXISTS lib_solutions (
  id TEXT PRIMARY KEY, exercise_id TEXT, kind TEXT, content TEXT,
  author TEXT, status TEXT DEFAULT 'published', verified INTEGER DEFAULT 0,
  score REAL DEFAULT 0, votes INTEGER DEFAULT 0, created_at REAL
);
CREATE INDEX IF NOT EXISTS idx_lib_tb_subject ON lib_textbooks(subject_id);
CREATE INDEX IF NOT EXISTS idx_lib_ch_tb ON lib_chapters(textbook_id, sort);
CREATE INDEX IF NOT EXISTS idx_lib_ex_ch ON lib_exercises(chapter_id, page_no);
CREATE INDEX IF NOT EXISTS idx_lib_sol_ex ON lib_solutions(exercise_id, created_at);
"""


def init_library() -> None:
    with _conn() as c:
        c.executescript(SCHEMA)
        # 迁移:旧库补 ai_graph_id 列(题目内联图谱)
        cols = [r[1] for r in c.execute("PRAGMA table_info(lib_exercises)").fetchall()]
        if "ai_graph_id" not in cols:
            c.execute("ALTER TABLE lib_exercises ADD COLUMN ai_graph_id TEXT")
        if not c.execute("SELECT 1 FROM lib_subjects LIMIT 1").fetchone():
            _seed(c)


# ----------------------------------------------------------------- 查询

def list_subjects() -> list[dict]:
    with _conn() as c:
        rows = c.execute(
            "SELECT s.*, COUNT(t.id) AS textbook_count FROM lib_subjects s "
            "LEFT JOIN lib_textbooks t ON t.subject_id = s.id "
            "GROUP BY s.id ORDER BY s.sort").fetchall()
    return [dict(r) for r in rows]


def _norm_isbn(s: str) -> str:
    return re.sub(r"[-\s]", "", s or "")


def list_textbooks(keyword: str = "", subject: str = "", isbn: str = "",
                   sort: str = "answers") -> list[dict]:
    """keyword 同时模糊匹配 教材名/作者/ISBN;isbn 参数走去横线精确优先。"""
    with _conn() as c:
        rows = c.execute(
            "SELECT t.*, s.name AS subject_name, "
            " (SELECT COUNT(*) FROM lib_exercises e WHERE e.textbook_id=t.id) AS exercise_count, "
            " (SELECT COUNT(*) FROM lib_solutions so JOIN lib_exercises e ON so.exercise_id=e.id "
            "   WHERE e.textbook_id=t.id AND so.status IN ('published','verified')) AS answer_count, "
            " (SELECT COUNT(*) FROM lib_solutions so JOIN lib_exercises e ON so.exercise_id=e.id "
            "   WHERE e.textbook_id=t.id AND so.verified=1) AS verified_count "
            "FROM lib_textbooks t LEFT JOIN lib_subjects s ON s.id=t.subject_id").fetchall()
    out = [dict(r) for r in rows]
    if subject:
        out = [t for t in out if t["subject_id"] == subject]
    if isbn:
        key = _norm_isbn(isbn)
        exact = [t for t in out if _norm_isbn(t["isbn"]) == key]
        out = exact or [t for t in out if key in _norm_isbn(t["isbn"])]
    if keyword:
        low = keyword.lower()
        nk = _norm_isbn(keyword)
        out = [t for t in out
               if low in (t["title"] or "").lower()
               or low in (t["authors"] or "").lower()
               or low in (t["edition"] or "").lower()
               or (nk and nk in _norm_isbn(t["isbn"]))]
    keyf = {"answers": lambda t: -t["answer_count"],
            "exercises": lambda t: -t["exercise_count"],
            "recent": lambda t: -(t["updated_at"] or 0)}.get(sort)
    if keyf:
        out.sort(key=keyf)
    return out


def get_textbook(tb_id: str) -> dict | None:
    books = [t for t in list_textbooks() if t["id"] == tb_id]
    if not books:
        return None
    book = books[0]
    with _conn() as c:
        chs = c.execute(
            "SELECT ch.*, "
            " (SELECT COUNT(*) FROM lib_exercises e WHERE e.chapter_id=ch.id) AS exercise_count, "
            " (SELECT COUNT(DISTINCT e.id) FROM lib_exercises e JOIN lib_solutions so "
            "   ON so.exercise_id=e.id WHERE e.chapter_id=ch.id "
            "   AND so.status IN ('published','verified')) AS solved_count, "
            " (SELECT COUNT(DISTINCT e.id) FROM lib_exercises e JOIN lib_solutions so "
            "   ON so.exercise_id=e.id WHERE e.chapter_id=ch.id AND so.verified=1) AS verified_count "
            "FROM lib_chapters ch WHERE ch.textbook_id=? ORDER BY ch.sort", (tb_id,)).fetchall()
    book["chapters"] = [dict(r) for r in chs]
    return book


def _ex_status(c, ex_id: str) -> dict:
    rows = c.execute("SELECT status, verified FROM lib_solutions WHERE exercise_id=?",
                     (ex_id,)).fetchall()
    pub = [r for r in rows if r["status"] in ("published", "verified")]
    if any(r["verified"] for r in pub):
        st = "verified"
    elif pub:
        st = "published"
    elif rows:
        st = "pending"
    else:
        st = "none"
    return {"status": st, "solution_count": len(pub), "pending_count": len(rows) - len(pub)}


def list_exercises(textbook_id: str = "", chapter_id: str = "", page_no: int | None = None,
                   keyword: str = "", verified_only: bool = False) -> list[dict]:
    sql = ("SELECT e.* FROM lib_exercises e WHERE 1=1")
    args: list = []
    if textbook_id:
        sql += " AND e.textbook_id=?"
        args.append(textbook_id)
    if chapter_id:
        sql += " AND e.chapter_id=?"
        args.append(chapter_id)
    if page_no is not None:
        sql += " AND e.page_no=?"
        args.append(page_no)
    sql += " ORDER BY e.page_no, e.exercise_no"
    with _conn() as c:
        rows = c.execute(sql, args).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d.update(_ex_status(c, d["id"]))
            d["tags"] = json.loads(d.get("tags") or "[]")
            out.append(d)
    if keyword:
        low = keyword.lower()
        out = [e for e in out if low in (e["question"] or "").lower()
               or low in (e["exercise_no"] or "").lower()
               or any(low in t.lower() for t in e["tags"])]
    if verified_only:
        out = [e for e in out if e["status"] == "verified"]
    return out


def get_exercise(ex_id: str) -> dict | None:
    with _conn() as c:
        row = c.execute("SELECT * FROM lib_exercises WHERE id=?", (ex_id,)).fetchone()
        if not row:
            return None
        ex = dict(row)
        ex["tags"] = json.loads(ex.get("tags") or "[]")
        ex.update(_ex_status(c, ex_id))
        sols = c.execute(
            "SELECT * FROM lib_solutions WHERE exercise_id=? "
            "ORDER BY verified DESC, score DESC, created_at", (ex_id,)).fetchall()
        ex["solutions"] = [dict(s) for s in sols]
        ch = c.execute("SELECT * FROM lib_chapters WHERE id=?", (ex["chapter_id"],)).fetchone()
        tb = c.execute("SELECT t.*, s.name AS subject_name FROM lib_textbooks t "
                       "LEFT JOIN lib_subjects s ON s.id=t.subject_id WHERE t.id=?",
                       (ex["textbook_id"],)).fetchone()
        ex["chapter"] = dict(ch) if ch else None
        ex["textbook"] = dict(tb) if tb else None
    return ex


# ----------------------------------------------------------------- 写入 / 管理(教师)

def create_subject(name: str) -> dict | None:
    name = (name or "").strip()
    if not name:
        return None
    with _conn() as c:
        row = c.execute("SELECT * FROM lib_subjects WHERE name=?", (name,)).fetchone()
        if row:
            return dict(row)
        sid = new_id("sub")
        nxt = c.execute("SELECT COALESCE(MAX(sort),0)+1 AS s FROM lib_subjects").fetchone()["s"]
        c.execute("INSERT INTO lib_subjects VALUES (?,?,?)", (sid, name, nxt))
    return {"id": sid, "name": name, "sort": nxt}


def create_textbook(meta: dict) -> dict:
    tid, now = new_id("tb"), time.time()
    with _conn() as c:
        c.execute(
            "INSERT INTO lib_textbooks (id, subject_id, title, isbn, edition, authors, "
            "publisher, intro, cover_hue, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (tid, meta.get("subject_id") or "", (meta.get("title") or "未命名教材").strip(),
             (meta.get("isbn") or "").strip(), (meta.get("edition") or "").strip(),
             (meta.get("authors") or "").strip(), (meta.get("publisher") or "").strip(),
             (meta.get("intro") or "").strip(),
             int(meta.get("cover_hue") or 250), now, now))
    return get_textbook(tid)


def update_textbook(tb_id: str, meta: dict) -> dict | None:
    fields = ("subject_id", "title", "isbn", "edition", "authors", "publisher", "intro", "cover_hue")
    sets, args = [], []
    for k in fields:
        if k in meta and meta[k] is not None:
            sets.append(f"{k}=?")
            args.append(int(meta[k]) if k == "cover_hue" else str(meta[k]).strip())
    if not sets:
        return get_textbook(tb_id)
    with _conn() as c:
        if not c.execute("SELECT 1 FROM lib_textbooks WHERE id=?", (tb_id,)).fetchone():
            return None
        c.execute(f"UPDATE lib_textbooks SET {', '.join(sets)}, updated_at=? WHERE id=?",
                  (*args, time.time(), tb_id))
    return get_textbook(tb_id)


def delete_textbook(tb_id: str) -> None:
    with _conn() as c:
        ex_ids = [r["id"] for r in c.execute(
            "SELECT id FROM lib_exercises WHERE textbook_id=?", (tb_id,)).fetchall()]
        for eid in ex_ids:
            c.execute("DELETE FROM lib_solutions WHERE exercise_id=?", (eid,))
        c.execute("DELETE FROM lib_exercises WHERE textbook_id=?", (tb_id,))
        c.execute("DELETE FROM lib_chapters WHERE textbook_id=?", (tb_id,))
        c.execute("DELETE FROM lib_textbooks WHERE id=?", (tb_id,))


def create_chapter(tb_id: str, meta: dict) -> dict | None:
    with _conn() as c:
        if not c.execute("SELECT 1 FROM lib_textbooks WHERE id=?", (tb_id,)).fetchone():
            return None
        cid = new_id("ch")
        nxt = c.execute("SELECT COALESCE(MAX(sort),0)+1 AS s FROM lib_chapters "
                        "WHERE textbook_id=?", (tb_id,)).fetchone()["s"]
        c.execute("INSERT INTO lib_chapters VALUES (?,?,?,?,?,?,?)",
                  (cid, tb_id, (meta.get("chapter_no") or "").strip(),
                   (meta.get("title") or "未命名章节").strip(),
                   _int_or_none(meta.get("page_start")), _int_or_none(meta.get("page_end")),
                   meta.get("sort") if meta.get("sort") is not None else nxt))
        c.execute("UPDATE lib_textbooks SET updated_at=? WHERE id=?", (time.time(), tb_id))
    return {"id": cid, "textbook_id": tb_id}


def update_chapter(ch_id: str, meta: dict) -> bool:
    fields = ("chapter_no", "title", "page_start", "page_end", "sort")
    sets, args = [], []
    for k in fields:
        if k in meta and meta[k] is not None:
            v = _int_or_none(meta[k]) if k in ("page_start", "page_end", "sort") else str(meta[k]).strip()
            sets.append(f"{k}=?")
            args.append(v)
    if not sets:
        return False
    with _conn() as c:
        cur = c.execute(f"UPDATE lib_chapters SET {', '.join(sets)} WHERE id=?", (*args, ch_id))
    return cur.rowcount > 0


def delete_chapter(ch_id: str) -> None:
    with _conn() as c:
        ex_ids = [r["id"] for r in c.execute(
            "SELECT id FROM lib_exercises WHERE chapter_id=?", (ch_id,)).fetchall()]
        for eid in ex_ids:
            c.execute("DELETE FROM lib_solutions WHERE exercise_id=?", (eid,))
        c.execute("DELETE FROM lib_exercises WHERE chapter_id=?", (ch_id,))
        c.execute("DELETE FROM lib_chapters WHERE id=?", (ch_id,))


def create_exercise(meta: dict) -> dict | None:
    tb_id = meta.get("textbook_id")
    with _conn() as c:
        if not c.execute("SELECT 1 FROM lib_textbooks WHERE id=?", (tb_id,)).fetchone():
            return None
        eid = new_id("ex")
        c.execute(
            "INSERT INTO lib_exercises (id, textbook_id, chapter_id, exercise_no, page_no, "
            "question, tags, difficulty, ai_conv_id, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (eid, tb_id, meta.get("chapter_id") or "",
             (meta.get("exercise_no") or "未编号").strip(), _int_or_none(meta.get("page_no")),
             (meta.get("question") or "").strip(),
             json.dumps(meta.get("tags") or [], ensure_ascii=False),
             int(meta.get("difficulty") or 2), None, time.time()))
    return get_exercise(eid)


def update_exercise(ex_id: str, meta: dict) -> dict | None:
    sets, args = [], []
    for k in ("chapter_id", "exercise_no", "page_no", "question", "difficulty"):
        if k in meta and meta[k] is not None:
            if k == "page_no":
                v = _int_or_none(meta[k])
            elif k == "difficulty":
                v = int(meta[k])
            else:
                v = str(meta[k]).strip()
            sets.append(f"{k}=?")
            args.append(v)
    if "tags" in meta:
        sets.append("tags=?")
        args.append(json.dumps(meta["tags"] or [], ensure_ascii=False))
    if not sets:
        return get_exercise(ex_id)
    with _conn() as c:
        if not c.execute("SELECT 1 FROM lib_exercises WHERE id=?", (ex_id,)).fetchone():
            return None
        c.execute(f"UPDATE lib_exercises SET {', '.join(sets)} WHERE id=?", (*args, ex_id))
    return get_exercise(ex_id)


def delete_exercise(ex_id: str) -> None:
    with _conn() as c:
        c.execute("DELETE FROM lib_solutions WHERE exercise_id=?", (ex_id,))
        c.execute("DELETE FROM lib_exercises WHERE id=?", (ex_id,))


SOLUTION_KINDS = ("standard", "teacher", "user", "ai")
SOLUTION_STATUS = ("pending", "published", "verified")


def add_solution(ex_id: str, content: str, kind: str = "teacher", author: str = "",
                 status: str = "published", verified: bool = False) -> dict | None:
    if kind not in SOLUTION_KINDS:
        kind = "teacher"
    if status not in SOLUTION_STATUS:
        status = "published"
    if not (content or "").strip():
        return None
    with _conn() as c:
        if not c.execute("SELECT 1 FROM lib_exercises WHERE id=?", (ex_id,)).fetchone():
            return None
        sid = new_id("sol")
        c.execute("INSERT INTO lib_solutions VALUES (?,?,?,?,?,?,?,?,?,?)",
                  (sid, ex_id, kind, content.strip(), author or "教师",
                   "verified" if verified else status, 1 if verified else 0, 0, 0, time.time()))
        row = c.execute("SELECT * FROM lib_solutions WHERE id=?", (sid,)).fetchone()
    return dict(row)


def set_solution_status(sol_id: str, status: str | None = None,
                        verified: bool | None = None) -> dict | None:
    sets, args = [], []
    if status is not None:
        if status not in SOLUTION_STATUS:
            return None
        sets.append("status=?")
        args.append(status)
    if verified is not None:
        sets.append("verified=?")
        args.append(1 if verified else 0)
        if verified:  # 验证即视为已发布
            sets.append("status=?")
            args.append("verified")
    if not sets:
        return None
    with _conn() as c:
        cur = c.execute(f"UPDATE lib_solutions SET {', '.join(sets)} WHERE id=?", (*args, sol_id))
        if cur.rowcount == 0:
            return None
        row = c.execute("SELECT * FROM lib_solutions WHERE id=?", (sol_id,)).fetchone()
    return dict(row)


def delete_solution(sol_id: str) -> None:
    with _conn() as c:
        c.execute("DELETE FROM lib_solutions WHERE id=?", (sol_id,))


def _int_or_none(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


# ----------------------------------------------------------------- 问 AI 联动

def link_conversation(ex_id: str, conv_id: str) -> None:
    with _conn() as c:
        c.execute("UPDATE lib_exercises SET ai_conv_id=? WHERE id=?", (conv_id, ex_id))


def exercise_for_conv(conv_id: str) -> str | None:
    with _conn() as c:
        row = c.execute("SELECT id FROM lib_exercises WHERE ai_conv_id=?",
                        (conv_id,)).fetchone()
    return row["id"] if row else None


def attach_ai_solution(conv_id: str, content: str) -> str | None:
    """AI 解答完成后回填题库:同一会话重复生成则覆盖之前的 AI 题解。"""
    ex_id = exercise_for_conv(conv_id)
    if not ex_id or not content.strip():
        return None
    with _conn() as c:
        c.execute("DELETE FROM lib_solutions WHERE exercise_id=? AND kind='ai'", (ex_id,))
        sid = new_id("sol")
        c.execute("INSERT INTO lib_solutions VALUES (?,?,?,?,?,?,?,?,?,?)",
                  (sid, ex_id, "ai", content, "MathWeaver AI", "pending", 0, 0, 0, time.time()))
    return ex_id


def attach_ai_graph(conv_id: str, graph_id: str) -> str | None:
    """流水线完成后,把生成的证明图谱挂到题目上(题库共享,供所有用户内联查看)。"""
    ex_id = exercise_for_conv(conv_id)
    if not ex_id or not graph_id:
        return None
    with _conn() as c:
        c.execute("UPDATE lib_exercises SET ai_graph_id=? WHERE id=?", (graph_id, ex_id))
    return ex_id


def exercise_graph_id(ex_id: str) -> str | None:
    with _conn() as c:
        row = c.execute("SELECT ai_graph_id FROM lib_exercises WHERE id=?", (ex_id,)).fetchone()
    return row["ai_graph_id"] if row else None


def vote_solution(sol_id: str, delta: int) -> dict | None:
    with _conn() as c:
        c.execute("UPDATE lib_solutions SET votes=votes+? WHERE id=?", (delta, sol_id))
        row = c.execute("SELECT votes FROM lib_solutions WHERE id=?", (sol_id,)).fetchone()
    return {"votes": row["votes"]} if row else None


# 题面 Markdown 图片语法:![alt](url)
_IMG_MD_RE = re.compile(r"!\[[^\]]*\]\(([^)]+)\)")


def extract_image_urls(text: str) -> list[str]:
    """从题面 Markdown 中抽取图片 URL(去重、保序)。"""
    out: list[str] = []
    seen: set[str] = set()
    for m in _IMG_MD_RE.finditer(text or ""):
        u = m.group(1).strip()
        if u and u not in seen:
            seen.add(u)
            out.append(u)
    return out


def ask_prompt(ex_id: str) -> tuple[str, str, list[str]] | None:
    """返回 (会话标题, 发给 AI 的题目文本, 题面图片 URL 列表)。

    题面内嵌的图片单独抽出交由多模态识图;文本里剥掉图片 Markdown,
    避免把图片 URL 当作题目正文喂给纯文本流水线导致解答出错。
    """
    ex = get_exercise(ex_id)
    if not ex:
        return None
    tb, ch = ex["textbook"] or {}, ex["chapter"] or {}
    title = f"《{tb.get('title', '')}》{ex['exercise_no']}"
    images = extract_image_urls(ex["question"])
    question_text = _IMG_MD_RE.sub("", ex["question"]).strip()
    if images and not question_text:
        question_text = "(题目内容见所附图片)"
    prompt = (
        f"{question_text}\n\n"
        f"(出处:《{tb.get('title', '')}》{tb.get('edition', '')} "
        f"{ch.get('chapter_no', '')} {ch.get('title', '')},"
        f"第 {ex['page_no']} 页 {ex['exercise_no']})"
    )
    return title, prompt, images


# ----------------------------------------------------------------- 种子数据

def _seed(c) -> None:
    now = time.time()

    def sub(sid, name, sort):
        c.execute("INSERT INTO lib_subjects VALUES (?,?,?)", (sid, name, sort))

    def tb(tid, sid, title, isbn, edition, authors, publisher, intro, hue):
        c.execute("INSERT INTO lib_textbooks VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                  (tid, sid, title, isbn, edition, authors, publisher, intro, hue, now, now))

    def ch(cid, tid, no, title, p1, p2, sort):
        c.execute("INSERT INTO lib_chapters VALUES (?,?,?,?,?,?,?)",
                  (cid, tid, no, title, p1, p2, sort))

    def ex(eid, tid, cid, no, page, q, tags, diff):
        c.execute("INSERT INTO lib_exercises (id, textbook_id, chapter_id, exercise_no, "
                  "page_no, question, tags, difficulty, ai_conv_id, created_at) "
                  "VALUES (?,?,?,?,?,?,?,?,?,?)",
                  (eid, tid, cid, no, page, q, json.dumps(tags, ensure_ascii=False),
                   diff, None, now))

    def sol(eid, kind, content, author, status, verified, score, votes):
        c.execute("INSERT INTO lib_solutions VALUES (?,?,?,?,?,?,?,?,?,?)",
                  (new_id("sol"), eid, kind, content, author, status, verified,
                   score, votes, now))

    sub("s_geo", "几何", 1)
    sub("s_ana", "数学分析", 2)
    sub("s_la", "线性代数", 3)
    sub("s_fa", "泛函分析", 4)
    sub("s_phy", "物理", 5)

    # ---- 几何:含可在 demo 模式直接出黄金图谱的勾股定理面积法 ----
    tb("tb_geo1", "s_geo", "平面几何基础(第2版)", "978-7-301-21035-1", "第2版",
       "周建华", "北京大学出版社", "面向初学者的欧氏平面几何教材,覆盖全等、相似、面积法与圆。", 152)
    ch("ch_geo1_1", "tb_geo1", "第1章", "三角形与全等", 1, 28, 1)
    ch("ch_geo1_2", "tb_geo1", "第2章", "面积法与勾股定理", 29, 52, 2)
    ch("ch_geo1_3", "tb_geo1", "第3章", "相似与圆", 53, 90, 3)
    ex("ex_pyth", "tb_geo1", "ch_geo1_2", "习题2.3 第1题", 41,
       "用面积法证明勾股定理:设直角三角形两直角边为 $a,b$,斜边为 $c$,证明 $a^2+b^2=c^2$。",
       ["勾股定理", "面积法", "经典证明"], 2)
    sol("ex_pyth", "standard",
        "**标准解(弦图)**:取边长为 $a+b$ 的正方形,内接四个全等的直角三角形,中间剩下边长为 $c$ "
        "的正方形。整体面积两算:$(a+b)^2 = 4\\cdot\\frac{1}{2}ab + c^2$,展开得 "
        "$a^2+2ab+b^2 = 2ab + c^2$,消去 $2ab$ 即 $a^2+b^2=c^2$。",
        "教研组", "verified", 1, 4.9, 128)
    ex("ex_geo_mid", "tb_geo1", "ch_geo1_1", "习题1.2 第4题", 17,
       "证明:三角形两边中点的连线平行于第三边,且等于第三边的一半(中位线定理)。",
       ["中位线", "相似"], 2)
    ex("ex_geo_circle", "tb_geo1", "ch_geo1_3", "习题3.1 第2题", 60,
       "证明:圆内接四边形对角互补,即 $\\angle A + \\angle C = 180^\\circ$。",
       ["圆", "圆周角"], 3)

    # ---- 数学分析 ----
    tb("tb_ana1", "s_ana", "数学分析(上册)", "978-7-04-029566-5", "第四版",
       "华东师范大学数学系", "高等教育出版社", "经典数学分析教材上册:实数、极限、连续与一元微分学。", 222)
    ch("ch_ana1_1", "tb_ana1", "第1章", "实数集与函数", 1, 30, 1)
    ch("ch_ana1_2", "tb_ana1", "第2章", "数列极限", 31, 66, 2)
    ch("ch_ana1_3", "tb_ana1", "第3章", "函数极限与连续", 67, 110, 3)
    ex("ex_sqrt2", "tb_ana1", "ch_ana1_1", "习题1.1 第3题", 9,
       "证明 $\\sqrt{2}$ 是无理数。", ["反证法", "整除", "经典证明"], 2)
    sol("ex_sqrt2", "teacher",
        "**反证法**:设 $\\sqrt2 = p/q$,$p,q$ 互素。两边平方得 $p^2 = 2q^2$,故 $p$ 为偶数,"
        "记 $p=2k$,代入得 $q^2 = 2k^2$,于是 $q$ 也为偶数,与 $p,q$ 互素矛盾。故 $\\sqrt2$ 无理。",
        "李老师", "verified", 1, 4.8, 96)
    sol("ex_sqrt2", "user",
        "也可以用算术基本定理:$p^2=2q^2$ 左边素因子 2 的次数为偶数,右边为奇数,矛盾。",
        "用户 @阿星", "published", 0, 4.2, 31)
    ex("ex_mono", "tb_ana1", "ch_ana1_2", "习题2.4 第6题", 52,
       "证明:单调有界数列必收敛(单调收敛定理),并说明确界原理在证明中的作用。",
       ["单调收敛", "确界原理", "完备性"], 3)
    sol("ex_mono", "user",
        "以单调递增为例:有上界则由确界原理存在上确界 $a=\\sup\\{a_n\\}$。对任意 $\\varepsilon>0$,"
        "存在 $N$ 使 $a_N > a-\\varepsilon$,由单调性 $n>N$ 时 $a-\\varepsilon < a_n \\le a$,"
        "即 $|a_n - a|<\\varepsilon$,故收敛于 $a$。",
        "用户 @minus_one", "pending", 0, 0, 0)
    ex("ex_cauchy", "tb_ana1", "ch_ana1_2", "习题2.5 第2题", 58,
       "证明:数列 $a_n = \\sum_{k=1}^{n} \\frac{1}{k^2}$ 是柯西列,从而收敛。",
       ["柯西列", "级数"], 3)
    ex("ex_cont", "tb_ana1", "ch_ana1_3", "习题3.4 第8题", 95,
       "设 $f$ 在 $[a,b]$ 上连续且 $f(a)f(b)<0$,证明存在 $\\xi\\in(a,b)$ 使 $f(\\xi)=0$(零点定理)。",
       ["连续", "介值定理", "区间套"], 3)

    # ---- 线性代数 ----
    tb("tb_la1", "s_la", "线性代数及其应用", "978-7-111-63631-5", "原书第5版",
       "David C. Lay", "机械工业出版社", "以应用为导向的线性代数教材,矩阵、向量空间与特征值。", 28)
    ch("ch_la1_1", "tb_la1", "第1章", "线性方程组", 1, 60, 1)
    ch("ch_la1_5", "tb_la1", "第5章", "特征值与特征向量", 267, 324, 2)
    ex("ex_eig", "tb_la1", "ch_la1_5", "习题5.1 第21题", 277,
       "证明:若 $\\lambda$ 是可逆矩阵 $A$ 的特征值,则 $\\lambda \\ne 0$,且 $\\lambda^{-1}$ "
       "是 $A^{-1}$ 的特征值。", ["特征值", "可逆矩阵"], 2)
    ex("ex_rank", "tb_la1", "ch_la1_1", "习题1.7 第35题", 45,
       "设 $A$ 为 $m\\times n$ 矩阵,证明齐次方程组 $Ax=0$ 有非零解当且仅当 $A$ 的列向量组线性相关。",
       ["线性相关", "齐次方程组"], 2)

    # ---- 泛函分析:含 demo 黄金图谱的对角算子谱分类 ----
    tb("tb_fa1", "s_fa", "泛函分析讲义(上册)", "978-7-301-05357-6", "第二版",
       "张恭庆 / 林源渠", "北京大学出版社", "度量空间、Banach 空间、Hilbert 空间与有界线性算子谱理论。", 262)
    ch("ch_fa1_2", "tb_fa1", "第2章", "Hilbert 空间", 45, 98, 1)
    ch("ch_fa1_4", "tb_fa1", "第4章", "有界线性算子的谱", 152, 210, 2)
    ex("ex_diag", "tb_fa1", "ch_fa1_4", "习题4.2 第5题", 178,
       "设 $(\\lambda_n)$ 为有界复数列,$T:\\ell^2\\to\\ell^2$,$(Tx)_n = \\lambda_n x_n$ "
       "为对角(乘法)算子。求 $T$ 的谱 $\\sigma(T)$,并对点谱、连续谱给出完整分类。",
       ["谱理论", "乘法算子", "ℓ²"], 4)
    ex("ex_proj", "tb_fa1", "ch_fa1_2", "习题2.3 第7题", 71,
       "设 $M$ 是 Hilbert 空间 $H$ 的闭子空间,证明正交投影 $P_M$ 是有界线性算子且 $\\|P_M\\|\\le 1$。",
       ["Hilbert 空间", "正交投影"], 3)

    # ---- 物理 ----
    tb("tb_phy1", "s_phy", "普通物理学(力学)", "978-7-04-039712-3", "第七版",
       "程守洙 / 江之永", "高等教育出版社", "大学物理力学分册:质点运动学、牛顿定律、功能与动量。", 18)
    ch("ch_phy1_2", "tb_phy1", "第2章", "牛顿运动定律", 35, 72, 1)
    ex("ex_phy_atwood", "tb_phy1", "ch_phy1_2", "习题2-14", 68,
       "阿特伍德机:轻绳跨过无摩擦定滑轮,两端挂质量 $m_1 > m_2$ 的物体。求系统加速度 $a$ "
       "与绳中张力 $T$(用 $m_1, m_2, g$ 表示)。", ["牛顿第二定律", "连接体"], 2)
