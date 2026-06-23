"""后台运行管理:生成任务在独立线程执行并落库,SSE 只负责转播。

之前流水线是在 HTTP 请求的 SSE 流里同步跑的:刷新页面 = 断开连接 = 整条
流水线被掐死,且第一阶段(图谱生成)没有落库,进度全丢。现在:

- start_run 把工作函数放进守护线程,事件写入内存缓冲并通知订阅者;
- 线程内的 DB 写入与客户端连接完全解耦,刷新/断线不影响生成;
- subscribe 可从任意 seq 重放事件,前端刷新后 re-attach 续看进度;
- 订阅者空闲超时发 heartbeat:既给前端"仍在生成中"的反馈,也让服务端
  在客户端断开后及时回收订阅生成器(下次写出失败 → GeneratorExit)。
"""
from __future__ import annotations

import threading
import time

from app.ir import new_id
from app.storage import db


class RunCancelled(RuntimeError):
    """用户主动终止生成时抛出,用于干净地中断工作线程(经由 emit 检查点)。"""


class Run:
    def __init__(self, conv_id: str):
        self.id = new_id("run")
        self.conv_id = conv_id
        self.started_at = time.time()
        self.events: list[dict] = []
        self.done = False
        self.cancelled = False
        self.cond = threading.Condition()

    def cancel(self) -> None:
        """标记终止;下一次 emit 会抛 RunCancelled,让生成器/流式调用尽快收尾。"""
        with self.cond:
            self.cancelled = True
            self.cond.notify_all()

    def emit(self, ev: dict) -> None:
        # 终止检查点:模型每产出一个片段都会 emit,因此能在秒级内停下。
        if self.cancelled:
            raise RunCancelled()
        with self.cond:
            self.events.append({**ev, "seq": len(self.events)})
            self.cond.notify_all()

    def finish(self) -> None:
        with self.cond:
            self.done = True
            self.cond.notify_all()

    def subscribe(self, from_seq: int = 0, heartbeat: float = 10.0):
        """生成器:重放 from_seq 起的缓冲事件,然后实时跟踪到 run 结束。

        注意所有 yield 都在锁外:订阅者被客户端断开(GeneratorExit)时
        不会把 Condition 锁带进坟墓。
        """
        i = max(0, from_seq)
        while True:
            with self.cond:
                if i >= len(self.events) and not self.done:
                    self.cond.wait(timeout=heartbeat)
                batch = self.events[i:]
                done = self.done
            if batch:
                for ev in batch:
                    yield ev
                i += len(batch)
            elif done:
                return
            else:
                yield {"type": "heartbeat",
                       "elapsed": round(time.time() - self.started_at, 1)}


_runs: dict[str, Run] = {}
_lock = threading.Lock()


def active_run(conv_id: str) -> Run | None:
    """该会话当前进行中的 run;已结束的返回 None(结果都在 DB 里)。"""
    with _lock:
        run = _runs.get(conv_id)
    return run if run and not run.done else None


def start_run(conv_id: str, work) -> Run:
    """work(emit) 在守护线程中执行;意外异常兜底落库,结束时发 stream_end。"""
    run = Run(conv_id)
    with _lock:
        _runs[conv_id] = run

    def _go():
        try:
            work(run.emit)
        except RunCancelled:
            from app.core.config import lang
            db.add_message(conv_id, "assistant",
                           "_(generation stopped by user)_" if lang() == "en"
                           else "_(生成已被用户终止)_")
            # 终止后 emit 会继续抛 RunCancelled,这里直接落库 + 收尾,不再走 emit。
        except Exception as e:  # noqa: BLE001 —— 任何意外都要让用户在历史里看到
            db.add_message(conv_id, "assistant", f"生成过程中发生意外错误:{e}")
            try:
                run.emit({"type": "pipeline_error", "stage": "run", "message": str(e)})
            except RunCancelled:
                pass
        finally:
            with run.cond:
                run.events.append({"type": "stream_end", "cancelled": run.cancelled,
                                   "seq": len(run.events)})
                run.cond.notify_all()
            run.finish()

    threading.Thread(target=_go, daemon=True, name=f"mw_{run.id}").start()
    return run
