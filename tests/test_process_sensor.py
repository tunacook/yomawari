"""ゲームのプロセスの見張り（sensors/process.py）。"""

from __future__ import annotations

import asyncio
import subprocess
import sys
import threading

from yomawari.sensors.process import watch_process


def test_game_exit_is_seen_while_perf_stats_never_returns():
    # GPU 使用率などの測定（外のコマンドを子プロセスで起こす）が戻らなくなっても、ゲームの終了に気づく。
    # 子プロセスが起動の途中で止まって測定が戻らず、生存の確認まで止まって、閉じたゲームを起動し直さなかったことがある
    release = threading.Event()
    calls = []

    def stuck_perf(pid: int) -> dict:
        calls.append(pid)
        release.wait(30)
        return {}

    events = []
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(0.8)"])

    async def main() -> None:
        try:
            await asyncio.wait_for(
                watch_process(proc, events.append, 0, asyncio.Event(), 0.05, lambda: True,
                              perf_stats=stuck_perf, perf_timeout=0.2),
                timeout=10,
            )
        finally:
            release.set()  # 止まった測定を戻す（戻さないと、終わるときにスレッドを待ってしまう）

    try:
        asyncio.run(main())
    finally:
        proc.wait()
    kinds = [e.kind for e in events]
    assert kinds[-1] == "proc_exit"
    assert kinds.count("perf_stuck") == 1  # 戻らないことは 1 回だけ伝える
    assert len(calls) == 1  # 戻らないうちは、次の測定を始めない
    assert "proc_stats" in kinds  # 測定を諦めても、CPU などは記録を続ける


def test_perf_stats_that_return_are_recorded():
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(0.5)"])
    events = []

    async def main() -> None:
        await asyncio.wait_for(
            watch_process(proc, events.append, 0, asyncio.Event(), 0.05, lambda: True,
                          perf_stats=lambda pid: {"thermal": "nominal"}, perf_timeout=0.5),
            timeout=10,
        )

    asyncio.run(main())
    proc.wait()
    stats = [e for e in events if e.kind == "proc_stats"]
    assert stats and all(e.data["sys"].get("thermal") == "nominal" for e in stats)
    assert not [e for e in events if e.kind == "perf_stuck"]
