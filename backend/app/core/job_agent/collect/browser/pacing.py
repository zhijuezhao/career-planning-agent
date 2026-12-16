"""采集节奏与风控冷却：把"像人"和"被拦就歇一会儿"写成一个可测试的小模块。

借鉴 BossHunter（`src/bosshunter/throttle.py`、`platform_safety.py`）的两条经验：
1. **高斯延迟 + 突发惩罚**：均匀随机的间隔本身也是"机器特征"——真人不会每隔 3.0~6.0 秒
   精确翻页一次；用正态分布抽样（多数落在中段、偶尔很短或很长），再对"短时间内连着来"
   额外加罚，比 `randint(a,b)` 更像人。
2. **持久化风控锁**：撞到验证码/频率限制/登录墙后，不只是"这次停"，而是写一个带到期时间的
   锁；锁还没到期时新的采集任务直接说"冷却中"，不去再撞一次。BossHunter 把它存 sqlite，
   我们用 JSON 文件（同机多进程共享，重启也还在）。

注意：这不是"绕过监管"，只是把请求频率压到接近真人的程度，并在平台表达不满时退让。
"""

from __future__ import annotations

import json
import os
import random
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


@dataclass
class HumanPacer:
    """两次页面动作之间的等待：正态分布 + 突发惩罚 + 偶尔长停顿。

    `recent` 只记本次任务内的动作时间戳（跨任务的"突发"已经被持久化风控锁挡住了，
    再记跨进程历史收益不大，反而让行为更难预测）。
    """

    delay_min: float
    delay_max: float
    sleep: Callable[[float], None] = time.sleep
    rand: Callable[[], float] = random.random
    gauss: Callable[[float, float], float] = random.gauss
    uniform: Callable[[float, float], float] = random.uniform
    _recent: list[float] | None = None

    def __post_init__(self) -> None:
        if self._recent is None:
            self._recent = []

    def interval(self) -> float:
        """算出这一次该等多久（不睡，方便单测）。

        上限就是区间上界：加罚和"犹豫"都算在里面，不会出现"一次等十几秒"，
        那样用户只会以为任务卡死了。所以这里的加罚是"更容易靠到上界"。
        """
        mean = (self.delay_min + self.delay_max) / 2
        std = max((self.delay_max - self.delay_min) / 4, 0.1)
        # 区间下界也要兑现：只截上界时，正态分布的尾巴会落出 band（真机出现过
        # 详情页 band 8~20 秒却只等 7.78 秒），调用方按 band 分类就错位了。
        delay = min(max(self.gauss(mean, std), self.delay_min), self.delay_max)
        if self.rand() < 0.05:  # 5% 概率"停下来看一会儿"（BossHunter 同款）
            delay += self.uniform(2.0, 5.0)
        return min(delay + self._burst_penalty(), self.delay_max)

    def wait(self) -> float:
        delay = self.interval()
        self.sleep(delay)
        self.mark()
        return delay

    def mark(self) -> None:
        now = time.monotonic()
        times = self._recent if self._recent is not None else []
        times.append(now)
        del times[:-12]

    def _burst_penalty(self) -> float:
        times = self._recent or []
        if not times:
            return 0.0
        now = time.monotonic()
        recent_45 = sum(1 for ts in times if now - ts <= 45)
        recent_15 = sum(1 for ts in times if now - ts <= 15)
        if recent_45 >= 6:
            return self.uniform(4.0, 7.0)
        if recent_15 >= 3:
            return self.uniform(1.2, 2.8)
        return 0.0


class RiskLock:
    """风控冷却锁：撞到风控后 X 分钟内不再采集（跨任务、跨进程都生效）。

    保底：同一自然日里撞的次数 `strike()` 会累加——第 1 次按随机冷却（10~25 分钟），
    第 2 次翻倍、第 3 次再翻倍，到 `collect_browser_risk_daily_limit`（默认 3）直接锁到次日。
    为什么要有升级和日上限：平台把"冷却完就再试"当成恶意刷接口，反复撞只会把账号
    从"要验证码"升级成"账号受限"——这个风险得由我们自己的闸门拦住。
    """

    #: 单次冷却的封顶（分钟）：冷却翻倍但别无限涨，锁一整天反而说不清楚。
    MAX_COOLDOWN_MIN = 240

    def __init__(self, path: Path | str, *, now: Callable[[], float] = time.time) -> None:
        self.path = Path(path)
        self._now = now

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write(self, payload: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f"{self.path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def remaining(self) -> float:
        """还剩多少秒解锁；0 表示没锁。"""
        data = self._read()
        try:
            until = float(data.get("until_ts") or 0)
        except (TypeError, ValueError):
            return 0.0
        return max(0.0, until - self._now())

    def reason(self) -> str:
        return str(self._read().get("reason") or "")

    def active(self) -> bool:
        return self.remaining() > 0

    def _today(self) -> str:
        return time.strftime("%Y-%m-%d", time.localtime(self._now()))

    def strikes(self) -> int:
        """今天已经撞了几次风控（跨天的旧记录不算）。"""
        data = self._read()
        if data.get("strike_date") != self._today():
            return 0
        try:
            return max(0, int(data.get("strikes") or 0))
        except (TypeError, ValueError):
            return 0

    def set(self, reason: str, minutes: int) -> float:
        """上锁；返回解锁还要多少秒（给调用方写进提示）。"""
        seconds = max(60.0, float(minutes) * 60)
        payload = {
            "reason": reason,
            "minutes": int(minutes),
            "until_ts": self._now() + seconds,
            "until_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self._now() + seconds)),
        }
        try:
            self._write(payload)
        except OSError:
            return seconds
        return seconds

    def strike(self, reason: str, minutes: int, *, daily_limit: int = 0) -> dict:
        """记一次风控并上锁；返回 `{strikes, minutes, daily_cap, until_ts}`。

        - `strikes`：今天第几次撞（1 起）。
        - `minutes`：实际冷却分钟数（第 n 次按 `2^(n-1)` 倍增，单次封顶 `MAX_COOLDOWN_MIN`）。
        - `daily_cap`：已达当日上限，锁到次日 00:05。
        """
        count = self.strikes() + 1
        now = self._now()
        if daily_limit and count >= daily_limit:
            lt = time.localtime(now)
            tomorrow = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday + 1, 0, 5, 0, 0, 0, -1))
            seconds = max(60.0, tomorrow - now)
            payload = {
                "reason": f"{reason}（今日第 {count} 次，已到当日上限）",
                "minutes": int(seconds // 60),
                "until_ts": now + seconds,
                "until_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now + seconds)),
                "strike_date": self._today(),
                "strikes": count,
                "daily_cap": True,
            }
            try:
                self._write(payload)
            except OSError:
                pass
            return {
                "strikes": count,
                "minutes": payload["minutes"],
                "daily_cap": True,
                "until_ts": payload["until_ts"],
            }
        factor = 2 ** (count - 1)
        actual = max(1, min(int(minutes) * factor, self.MAX_COOLDOWN_MIN))
        seconds = max(60.0, float(actual) * 60)
        payload = {
            "reason": reason,
            "minutes": actual,
            "until_ts": now + seconds,
            "until_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now + seconds)),
            "strike_date": self._today(),
            "strikes": count,
        }
        try:
            self._write(payload)
        except OSError:
            pass
        return {"strikes": count, "minutes": actual, "daily_cap": False, "until_ts": payload["until_ts"]}

    def reset_strikes(self) -> None:
        """采集顺利跑完一轮（没有撞风控）后清零"今天撞了几次"，冷却额度回到初始。"""
        data = self._read()
        if not data:
            return
        if not self.active():
            self.clear()
            return
        for key in ("strikes", "strike_date", "daily_cap"):
            data.pop(key, None)
        try:
            self._write(data)
        except OSError:
            pass

    def clear(self) -> None:
        try:
            self.path.unlink()
        except OSError:
            pass

    def describe(self) -> str:
        """一句给人看的话：冷却中还有多久、上次是什么原因。"""
        seconds = self.remaining()
        if seconds <= 0:
            return ""
        minutes = max(1, int(seconds // 60) + (1 if seconds % 60 else 0))
        reason = self.reason() or "BOSS 风控"
        return f"{reason}：冷却中，约 {minutes} 分钟后可再采集（不用一直重试，越试越久）"


__all__ = ["HumanPacer", "RiskLock"]
