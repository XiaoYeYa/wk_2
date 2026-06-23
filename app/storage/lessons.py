"""教案模块存储层(教案导入与在线阅读 PRD,V1 无登录简化版)。

教案状态机:draft(草稿) → published(已发布) → archived(已下架)。
内容按版本存 lp_contents,每次内容变更 version+1,可回看历史版本。
引用不存普通文本链接,而是保存时从 Markdown 中提取标记并落 lp_references:
  【题目:ex_id】       → reference_type='question',  reference_id=题目 ID
  【知识点:标签名】     → reference_type='knowledge_point', reference_id=标签名
知识点采用"标签式"轻量方案:不建独立知识点表,reference_id 即题库 tags 中的
标签名;升级为正式知识点库时引用关系无需迁移。
"""
from __future__ import annotations

import json
import re
import time

from app.ir import new_id
from app.storage.db import _conn

SCHEMA = """
CREATE TABLE IF NOT EXISTS lp_plans (
  id TEXT PRIMARY KEY, title TEXT, subject_id TEXT, textbook_id TEXT,
  chapter_id TEXT, grade TEXT, tags TEXT, author TEXT,
  status TEXT DEFAULT 'draft', version INTEGER DEFAULT 1,
  created_at REAL, updated_at REAL
);
CREATE TABLE IF NOT EXISTS lp_contents (
  id TEXT PRIMARY KEY, plan_id TEXT, version INTEGER, content_type TEXT,
  raw_content TEXT, outline_json TEXT, note TEXT, created_at REAL
);
CREATE TABLE IF NOT EXISTS lp_references (
  id TEXT PRIMARY KEY, plan_id TEXT, reference_type TEXT, reference_id TEXT,
  anchor_text TEXT, position INTEGER, created_at REAL
);
CREATE INDEX IF NOT EXISTS idx_lp_contents ON lp_contents(plan_id, version);
CREATE INDEX IF NOT EXISTS idx_lp_refs_plan ON lp_references(plan_id);
CREATE INDEX IF NOT EXISTS idx_lp_refs_target ON lp_references(reference_type, reference_id);
CREATE TABLE IF NOT EXISTS kp_points (
  id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, content TEXT DEFAULT '',
  created_at REAL, updated_at REAL
);
CREATE INDEX IF NOT EXISTS idx_kp_name ON kp_points(name);
"""

REF_QUESTION = re.compile(r"【题目[:：]\s*([A-Za-z0-9_\-]+)\s*】")
REF_KNOWLEDGE = re.compile(r"【知识点[:：]\s*([^】\n]{1,40}?)\s*】")
HEADING = re.compile(r"^(#{1,4})\s+(.+?)\s*#*\s*$", re.M)


def init_lessons() -> None:
    with _conn() as c:
        c.executescript(SCHEMA)
        if not c.execute("SELECT 1 FROM kp_points LIMIT 1").fetchone():
            _seed_knowledge()
        if not c.execute("SELECT 1 FROM lp_plans LIMIT 1").fetchone():
            _seed()


# ----------------------------------------------------------------- 解析

def extract_outline(markdown: str) -> list[dict]:
    """提取标题层级作目录;anchor 与前端渲染按出现顺序对齐(h-0, h-1, …)。"""
    out = []
    for i, m in enumerate(HEADING.finditer(markdown or "")):
        out.append({"level": len(m.group(1)), "title": m.group(2).strip(),
                    "anchor": f"h-{i}"})
    return out


def extract_references(markdown: str) -> list[dict]:
    refs = []
    for m in REF_QUESTION.finditer(markdown or ""):
        refs.append({"reference_type": "question", "reference_id": m.group(1),
                     "anchor_text": m.group(0), "position": m.start()})
    for m in REF_KNOWLEDGE.finditer(markdown or ""):
        refs.append({"reference_type": "knowledge_point", "reference_id": m.group(1),
                     "anchor_text": m.group(0), "position": m.start()})
    refs.sort(key=lambda r: r["position"])
    return refs


def check_references(markdown: str) -> list[dict]:
    """引用关系检查:题目引用必须指向存在的题目;知识点提示是否能匹配到题。"""
    problems = []
    with _conn() as c:
        for ref in extract_references(markdown):
            if ref["reference_type"] == "question":
                row = c.execute("SELECT 1 FROM lib_exercises WHERE id=?",
                                (ref["reference_id"],)).fetchone()
                if not row:
                    problems.append({"anchor_text": ref["anchor_text"],
                                     "message": f"题目 {ref['reference_id']} 不存在于题库"})
            else:
                kp = c.execute("SELECT 1 FROM kp_points WHERE name=?",
                               (ref["reference_id"],)).fetchone()
                hit = c.execute("SELECT 1 FROM lib_exercises WHERE tags LIKE ? LIMIT 1",
                                (f"%{ref['reference_id']}%",)).fetchone()
                if not kp and not hit:
                    problems.append({"anchor_text": ref["anchor_text"],
                                     "message": f"知识点「{ref['reference_id']}」尚未创建且无匹配题目(仍可发布)"})
    return problems


def _save_refs(c, plan_id: str, markdown: str) -> None:
    c.execute("DELETE FROM lp_references WHERE plan_id=?", (plan_id,))
    now = time.time()
    for ref in extract_references(markdown):
        c.execute("INSERT INTO lp_references VALUES (?,?,?,?,?,?,?)",
                  (new_id("ref"), plan_id, ref["reference_type"], ref["reference_id"],
                   ref["anchor_text"], ref["position"], now))


# ----------------------------------------------------------------- CRUD

META_KEYS = ("title", "subject_id", "textbook_id", "chapter_id", "grade", "tags", "author")


def create_plan(meta: dict, raw_content: str = "", content_type: str = "markdown",
                note: str = "新建") -> dict:
    pid, now = new_id("lp"), time.time()
    with _conn() as c:
        c.execute("INSERT INTO lp_plans VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                  (pid, meta.get("title") or "未命名教案", meta.get("subject_id"),
                   meta.get("textbook_id"), meta.get("chapter_id"), meta.get("grade"),
                   json.dumps(meta.get("tags") or [], ensure_ascii=False),
                   meta.get("author") or "匿名教师", "draft", 1, now, now))
        c.execute("INSERT INTO lp_contents VALUES (?,?,?,?,?,?,?,?)",
                  (new_id("lpc"), pid, 1, content_type, raw_content,
                   json.dumps(extract_outline(raw_content), ensure_ascii=False), note, now))
        _save_refs(c, pid, raw_content)
    return get_plan(pid)


def update_plan(plan_id: str, meta: dict | None = None, raw_content: str | None = None,
                content_type: str = "markdown", note: str = "编辑保存") -> dict | None:
    with _conn() as c:
        row = c.execute("SELECT * FROM lp_plans WHERE id=?", (plan_id,)).fetchone()
        if not row:
            return None
        plan = dict(row)
        now = time.time()
        if meta:
            sets, args = [], []
            for k in META_KEYS:
                if k in meta:
                    v = meta[k]
                    if k == "tags":
                        v = json.dumps(v or [], ensure_ascii=False)
                    sets.append(f"{k}=?")
                    args.append(v)
            if sets:
                c.execute(f"UPDATE lp_plans SET {', '.join(sets)}, updated_at=? WHERE id=?",
                          (*args, now, plan_id))
        if raw_content is not None:
            cur = c.execute(
                "SELECT raw_content FROM lp_contents WHERE plan_id=? AND version=?",
                (plan_id, plan["version"])).fetchone()
            if cur is None or cur["raw_content"] != raw_content:
                new_ver = plan["version"] + 1
                c.execute("INSERT INTO lp_contents VALUES (?,?,?,?,?,?,?,?)",
                          (new_id("lpc"), plan_id, new_ver, content_type, raw_content,
                           json.dumps(extract_outline(raw_content), ensure_ascii=False),
                           note, now))
                c.execute("UPDATE lp_plans SET version=?, updated_at=? WHERE id=?",
                          (new_ver, now, plan_id))
            _save_refs(c, plan_id, raw_content)
    return get_plan(plan_id)


def set_status(plan_id: str, status: str) -> bool:
    if status not in ("draft", "published", "archived"):
        return False
    with _conn() as c:
        c.execute("UPDATE lp_plans SET status=?, updated_at=? WHERE id=?",
                  (status, time.time(), plan_id))
        return c.execute("SELECT 1 FROM lp_plans WHERE id=?", (plan_id,)).fetchone() is not None


def delete_plan(plan_id: str) -> None:
    with _conn() as c:
        for table in ("lp_contents", "lp_references", "lp_plans"):
            c.execute(f"DELETE FROM {table} WHERE "
                      + ("id=?" if table == "lp_plans" else "plan_id=?"), (plan_id,))


def _decorate(c, plan: dict) -> dict:
    plan["tags"] = json.loads(plan.get("tags") or "[]")
    for fid, table, key in (("subject_id", "lib_subjects", "subject_name"),
                            ("textbook_id", "lib_textbooks", "textbook_title"),
                            ("chapter_id", "lib_chapters", "chapter_title")):
        plan[key] = None
        if plan.get(fid):
            row = c.execute(f"SELECT * FROM {table} WHERE id=?", (plan[fid],)).fetchone()
            if row:
                d = dict(row)
                plan[key] = d.get("name") or d.get("title")
                if table == "lib_chapters":
                    plan[key] = f"{d.get('chapter_no', '')} {d.get('title', '')}".strip()
    nref = c.execute("SELECT COUNT(*) AS n FROM lp_references WHERE plan_id=?",
                     (plan["id"],)).fetchone()
    plan["reference_count"] = nref["n"]
    return plan


def list_plans(status: str = "", keyword: str = "", textbook_id: str = "") -> list[dict]:
    with _conn() as c:
        rows = c.execute("SELECT * FROM lp_plans ORDER BY updated_at DESC").fetchall()
        out = [_decorate(c, dict(r)) for r in rows]
    if status:
        out = [p for p in out if p["status"] == status]
    if textbook_id:
        out = [p for p in out if p["textbook_id"] == textbook_id]
    if keyword:
        low = keyword.lower()
        out = [p for p in out if low in (p["title"] or "").lower()
               or low in (p["author"] or "").lower()
               or any(low in t.lower() for t in p["tags"])]
    return out


def get_plan(plan_id: str, version: int | None = None) -> dict | None:
    with _conn() as c:
        row = c.execute("SELECT * FROM lp_plans WHERE id=?", (plan_id,)).fetchone()
        if not row:
            return None
        plan = _decorate(c, dict(row))
        ver = version or plan["version"]
        content = c.execute(
            "SELECT * FROM lp_contents WHERE plan_id=? AND version=?",
            (plan_id, ver)).fetchone()
        if content:
            d = dict(content)
            plan["raw_content"] = d["raw_content"]
            plan["content_type"] = d["content_type"]
            plan["outline"] = json.loads(d.get("outline_json") or "[]")
            plan["content_version"] = ver
        else:
            plan["raw_content"], plan["outline"], plan["content_version"] = "", [], ver
        refs = c.execute(
            "SELECT reference_type, reference_id, anchor_text, position "
            "FROM lp_references WHERE plan_id=? ORDER BY position", (plan_id,)).fetchall()
        plan["references"] = [dict(r) for r in refs]
        # 题目引用补充题目摘要,供阅读器/编辑器直接展示
        for ref in plan["references"]:
            if ref["reference_type"] == "question":
                ex = c.execute("SELECT exercise_no, question FROM lib_exercises WHERE id=?",
                               (ref["reference_id"],)).fetchone()
                ref["exists"] = ex is not None
                if ex:
                    ref["exercise_no"] = ex["exercise_no"]
                    ref["summary"] = (ex["question"] or "")[:60]
    return plan


def list_versions(plan_id: str) -> list[dict]:
    with _conn() as c:
        rows = c.execute(
            "SELECT version, content_type, note, created_at, LENGTH(raw_content) AS size "
            "FROM lp_contents WHERE plan_id=? ORDER BY version DESC", (plan_id,)).fetchall()
    return [dict(r) for r in rows]


# ----------------------------------------------------------------- 反向引用 / 知识点

def plans_referencing(reference_type: str, reference_id: str,
                      published_only: bool = False) -> list[dict]:
    with _conn() as c:
        rows = c.execute(
            "SELECT DISTINCT p.id, p.title, p.status, p.author, p.updated_at "
            "FROM lp_references r JOIN lp_plans p ON p.id=r.plan_id "
            "WHERE r.reference_type=? AND r.reference_id=? ORDER BY p.updated_at DESC",
            (reference_type, reference_id)).fetchall()
    out = [dict(r) for r in rows]
    if published_only:
        out = [p for p in out if p["status"] == "published"]
    return out


def knowledge_point(tag: str) -> dict:
    """知识点详情:库内讲解 + 相关题目 + 引用教案。"""
    tag = (tag or "").strip()
    kp = get_kp_by_name(tag)
    with _conn() as c:
        rows = c.execute(
            "SELECT e.id, e.exercise_no, e.page_no, e.question, e.tags, e.textbook_id "
            "FROM lib_exercises e WHERE e.tags LIKE ? ORDER BY e.page_no",
            (f"%{tag}%",)).fetchall()
        exercises = []
        for r in rows:
            d = dict(r)
            if tag not in json.loads(d.get("tags") or "[]"):
                continue
            tb = c.execute("SELECT title FROM lib_textbooks WHERE id=?",
                           (d["textbook_id"],)).fetchone()
            d["textbook_title"] = tb["title"] if tb else ""
            d["tags"] = json.loads(d.pop("tags") or "[]")
            exercises.append(d)
    return {"tag": tag, "content": (kp or {}).get("content") or "",
            "has_entry": kp is not None, "exercises": exercises,
            "lessons": plans_referencing("knowledge_point", tag, published_only=True)}


# ----------------------------------------------------------------- 知识点库

def list_knowledge_points(keyword: str = "") -> list[dict]:
    kw = (keyword or "").strip()
    with _conn() as c:
        if kw:
            rows = c.execute(
                "SELECT id, name, content, created_at, updated_at FROM kp_points "
                "WHERE name LIKE ? ORDER BY updated_at DESC", (f"%{kw}%",)).fetchall()
        else:
            rows = c.execute(
                "SELECT id, name, content, created_at, updated_at FROM kp_points "
                "ORDER BY updated_at DESC").fetchall()
    out = []
    for r in rows:
        d = dict(r)
        body = (d.get("content") or "").strip()
        d["has_content"] = bool(body)
        d["preview"] = body[:100]
        out.append(d)
    return out


def get_kp_by_name(name: str) -> dict | None:
    name = (name or "").strip()
    if not name:
        return None
    with _conn() as c:
        row = c.execute("SELECT * FROM kp_points WHERE name=?", (name,)).fetchone()
    return dict(row) if row else None


def upsert_knowledge_point(name: str, content: str = "") -> dict:
    name = (name or "").strip()
    if not name:
        raise ValueError("知识点名称不能为空")
    now = time.time()
    with _conn() as c:
        row = c.execute("SELECT id FROM kp_points WHERE name=?", (name,)).fetchone()
        if row:
            c.execute("UPDATE kp_points SET content=?, updated_at=? WHERE id=?",
                      (content or "", now, row["id"]))
        else:
            c.execute("INSERT INTO kp_points VALUES (?,?,?,?,?)",
                      (new_id("kp"), name, content or "", now, now))
    kp = get_kp_by_name(name)
    assert kp is not None
    return kp


def _seed_knowledge() -> None:
    seeds = [
        ("勾股定理", "直角三角形两直角边的平方和等于斜边的平方：$a^2+b^2=c^2$。\n\n**几何意义**：以三边为边作正方形，两直角边上的正方形面积之和等于斜边上的正方形面积。"),
        ("面积法", "同一平面图形的面积，用不同方式分割或拼补后分别计算，应得到相等的结果。常用于证明勾股定理等几何命题。"),
        ("单调收敛", "单调有界数列必收敛。是分析学中建立极限理论的重要工具之一。"),
        ("确界原理", "任何非空有上界的实数集必有上确界；等价于完备性公理，与单调收敛定理等命题等价。"),
    ]
    for name, content in seeds:
        upsert_knowledge_point(name, content)


# ----------------------------------------------------------------- 种子教案

SEED_PYTH = """# 勾股定理与面积法 · 教学设计

> 适用:初二几何 · 课时:2 · 重点:用"面积两算"思想完成勾股定理的证明

## 一、教学目标

1. 理解【知识点:勾股定理】的几何含义:直角三角形两直角边平方和等于斜边平方,即 $a^2+b^2=c^2$。
2. 掌握【知识点:面积法】:同一图形面积用两种方式计算,建立等式。
3. 能独立完成弦图证明,并迁移到相似题目。

## 二、课前回顾

回顾三角形面积公式 $S=\\frac{1}{2}ah$ 与正方形面积 $S=a^2$。
作为热身,可先完成中位线性质的复习:【题目:ex_geo_mid】。

## 三、新课讲解:弦图证明

取边长为 $a+b$ 的大正方形,沿四边摆放四个全等的直角三角形(直角边 $a,b$,斜边 $c$),
中间恰好留出一个边长为 $c$ 的小正方形。

整体面积两算:

$$(a+b)^2 = 4\\cdot\\tfrac{1}{2}ab + c^2$$

展开左边得 $a^2+2ab+b^2$,两边消去 $2ab$,即得 **$a^2+b^2=c^2$**。

==关键提示==:面积法的本质是"同一对象,两种计量",这一思想在后续圆与相似中反复出现。

## 四、课堂练习

完成本节核心练习:【题目:ex_pyth】,要求写出完整的"面积两算"过程。
学有余力的同学可挑战圆内接四边形对角互补:【题目:ex_geo_circle】。

## 五、小结与作业

- 复述弦图证明的三个步骤:摆图、两算、消项。
- 作业:用另一种摆法(内弦图)重做【题目:ex_pyth】,比较两种证明。
"""

SEED_LIMIT = """# 数列极限入门 · 教案草稿

## 教学目标

理解【知识点:单调收敛】与【知识点:确界原理】的关系,会用定义证明简单极限。

## 核心例题

课堂讲解:【题目:ex_mono】。
课后练习:【题目:ex_cauchy】。

## 备注

本教案尚在编写中,待补充 ε-N 语言的图示讲解。
"""


def _seed() -> None:
    p1 = create_plan(
        {"title": "勾股定理与面积法 · 教学设计", "subject_id": "s_geo",
         "textbook_id": "tb_geo1", "chapter_id": "ch_geo1_2", "grade": "初二",
         "tags": ["勾股定理", "面积法", "教学设计"], "author": "示例教研组"},
        SEED_PYTH, note="种子教案")
    set_status(p1["id"], "published")
    create_plan(
        {"title": "数列极限入门(草稿)", "subject_id": "s_ana",
         "textbook_id": "tb_ana1", "chapter_id": "ch_ana1_2", "grade": "大一",
         "tags": ["数列极限"], "author": "示例教研组"},
        SEED_LIMIT, note="种子教案")
