"""创建【测试预设】教材 + 绑定教案(固定 ID,可重复运行,已存在则跳过)。"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.storage import db, library, lessons  # noqa: E402

TB_ID = "tb_test_preset"
CH_ID = "ch_test_preset_1"
EX_ID = "ex_test_preset_1"
LP_ID = "lp_test_preset"

LESSON_MD = """# 【测试预设】勾股定理 · 面积法教学设计

> 本教案与教材《【测试预设】平面几何 · 勾股定理》绑定，用于联调教材题解库 ↔ 教案库。

## 一、教学目标

1. 理解【知识点:勾股定理】的几何含义：直角三角形两直角边平方和等于斜边平方。
2. 掌握【知识点:面积法】：同一图形面积用两种方式计算，建立等式。
3. 能独立完成弦图证明，并在题库中完成配套练习。

## 二、新课讲解

取边长为 $a+b$ 的大正方形，沿四边摆放四个全等直角三角形（直角边 $a,b$，斜边 $c$），
中间留出边长为 $c$ 的小正方形。

整体面积两算：

$$(a+b)^2 = 4\\cdot\\tfrac{1}{2}ab + c^2$$

展开得 $a^2+b^2=c^2$。

## 三、课堂练习

请学生完成本节核心题：【题目:ex_test_preset_1】

## 四、小结

- 复述弦图证明三步：摆图 → 两算 → 消项。
- 作业：用内弦图重做同一道题，比较两种证法。
"""


def _exists(table: str, col: str, val: str) -> bool:
    with db._conn() as c:
        return bool(c.execute(f"SELECT 1 FROM {table} WHERE {col}=?", (val,)).fetchone())


def seed_textbook() -> None:
    now = time.time()
    with db._conn() as c:
        if not _exists("lib_textbooks", "id", TB_ID):
            c.execute(
                "INSERT INTO lib_textbooks (id, subject_id, title, isbn, edition, authors, "
                "publisher, intro, cover_hue, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (TB_ID, "s_geo", "【测试预设】平面几何 · 勾股定理",
                 "978-TEST-0001", "测试版", "MathWeaver 教研组", "测试出版社",
                 "用于测试教材题解库与教案库联动的预设教材。含 1 章 1 题，并绑定配套教案。",
                 168, now, now))
            print(f"  + 教材 {TB_ID}")
        else:
            print(f"  · 教材 {TB_ID} 已存在，跳过")

        if not _exists("lib_chapters", "id", CH_ID):
            c.execute(
                "INSERT INTO lib_chapters VALUES (?,?,?,?,?,?,?)",
                (CH_ID, TB_ID, "第2章", "面积法与勾股定理", 29, 52, 99))
            print(f"  + 章节 {CH_ID}")
        else:
            print(f"  · 章节 {CH_ID} 已存在，跳过")

        if not _exists("lib_exercises", "id", EX_ID):
            c.execute(
                "INSERT INTO lib_exercises (id, textbook_id, chapter_id, exercise_no, page_no, "
                "question, tags, difficulty, ai_conv_id, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (EX_ID, TB_ID, CH_ID, "测试题 2.1", 41,
                 "用面积法证明勾股定理：设直角三角形两直角边为 $a,b$，斜边为 $c$，证明 $a^2+b^2=c^2$。",
                 json.dumps(["勾股定理", "面积法", "测试"], ensure_ascii=False),
                 2, None, now))
            print(f"  + 题目 {EX_ID}")
        else:
            print(f"  · 题目 {EX_ID} 已存在，跳过")

        sol = c.execute(
            "SELECT 1 FROM lib_solutions WHERE exercise_id=? LIMIT 1", (EX_ID,)).fetchone()
        if not sol:
            from app.ir import new_id
            c.execute(
                "INSERT INTO lib_solutions VALUES (?,?,?,?,?,?,?,?,?,?)",
                (new_id("sol"), EX_ID, "standard",
                 "**标准解（弦图）**：取边长为 $a+b$ 的正方形，内接四个全等直角三角形，"
                 "中间剩下边长为 $c$ 的正方形。整体面积两算：$(a+b)^2 = 4\\cdot\\frac{1}{2}ab + c^2$，"
                 "展开得 $a^2+b^2=c^2$。",
                 "测试教研组", "verified", 1, 4.9, 0, now))
            print("  + 标准解答")


def seed_lesson() -> None:
    now = time.time()
    with db._conn() as c:
        if _exists("lp_plans", "id", LP_ID):
            print(f"  · 教案 {LP_ID} 已存在，跳过")
            return
        c.execute(
            "INSERT INTO lp_plans VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (LP_ID, "【测试预设】勾股定理 · 配套教案", "s_geo", TB_ID, CH_ID, "初二",
             json.dumps(["测试", "勾股定理", "面积法"], ensure_ascii=False),
             "MathWeaver 测试账号", "published", 1, now, now))
        outline = lessons.extract_outline(LESSON_MD)
        c.execute(
            "INSERT INTO lp_contents VALUES (?,?,?,?,?,?,?,?)",
            (f"lpc_{LP_ID}", LP_ID, 1, "markdown", LESSON_MD,
             json.dumps(outline, ensure_ascii=False), "测试预设", now))
        lessons._save_refs(c, LP_ID, LESSON_MD)
        print(f"  + 教案 {LP_ID}（已发布，绑定 {TB_ID}）")


def main() -> None:
    db.init_db()
    library.init_library()
    lessons.init_lessons()
    print("创建测试预设 …")
    seed_textbook()
    seed_lesson()
    print("\n完成！访问方式：")
    print(f"  教材题解库 → 搜索「测试预设」或直接打开 /library#/tb/{TB_ID}")
    print(f"  教案库       → /lessons#/read/{LP_ID}")


if __name__ == "__main__":
    main()
