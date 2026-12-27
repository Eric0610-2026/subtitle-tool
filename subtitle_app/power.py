"""Windows 功率采样和单轮任务的用电估算。"""

import ctypes
import logging
import math
import os
import subprocess
import time
from pathlib import Path

logger = logging.getLogger(__name__)


class _Battery(ctypes.Structure):
    # SYSTEM_BATTERY_STATE，放电时 Rate 是有符号的负毫瓦数。
    _fields_ = [
        ("online", ctypes.c_ubyte), ("present", ctypes.c_ubyte),
        ("charging", ctypes.c_ubyte), ("discharging", ctypes.c_ubyte),
        ("reserved", ctypes.c_uint32), ("capacity", ctypes.c_uint32),
        ("remaining", ctypes.c_uint32), ("rate", ctypes.c_int32),
        ("estimates", ctypes.c_uint32 * 3),
    ]


class _CounterValue(ctypes.Structure):
    _fields_ = [("status", ctypes.c_uint32), ("value", ctypes.c_double)]


def _battery_watts() -> float | None:
    state = _Battery()
    if ctypes.windll.powrprof.CallNtPowerInformation(
            5, None, 0, ctypes.byref(state), ctypes.sizeof(state)):
        return None
    if (state.present and not state.online and not state.charging and state.discharging
            and -2**31 < state.rate < -1):
        return -state.rate / 1000
    return None


def _gpus() -> list[dict]:
    tool = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "nvidia-smi.exe"
    try:
        result = subprocess.run(
            [str(tool), "--query-gpu=name,utilization.gpu,memory.used,memory.total,power.draw",
             "--format=csv,noheader,nounits"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            encoding="utf-8", errors="replace", timeout=4, check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return []
    devices = []
    for line in result.stdout.splitlines():
        fields = [field.strip() for field in line.rsplit(",", 4)]
        if len(fields) != 5:
            continue
        name, load, used, total, power = fields
        try:
            watts = float(power)
        except ValueError:
            watts = 0
        devices.append({"name": name, "load": load, "used": used, "total": total,
                        "watts": watts if math.isfinite(watts) and watts > 0 else None})
    return devices


class HardwareMonitor:
    """仅在采样线程中使用 PDH 查询句柄。不要将包含子域的 RAPL _Total 当作整机。"""

    def __init__(self):
        self.query = ctypes.c_void_p()
        self.meter = ctypes.c_void_p()
        self.package = ctypes.c_void_p()
        try:
            self.pdh = ctypes.windll.pdh
            if not self.pdh.PdhOpenQueryW(None, 0, ctypes.byref(self.query)):
                for path, handle in ((r"\Power Meter(_Total)\Power", self.meter),
                                     (r"\Energy Meter(RAPL_Package0_PKG)\Power", self.package)):
                    self.pdh.PdhAddEnglishCounterW(self.query, path, 0, ctypes.byref(handle))
                self.pdh.PdhCollectQueryData(self.query)
        except (AttributeError, OSError):
            logger.debug("Windows 功率计不可用", exc_info=True)

    def close(self):
        if self.query:
            self.pdh.PdhCloseQuery(self.query)

    def _watts(self, handle) -> float | None:
        value = _CounterValue()
        # PDH_FMT_DOUBLE，两个计数器的单位均为 mW。
        if handle and not self.pdh.PdhGetFormattedCounterValue(
                handle, 0x200, None, ctypes.byref(value)):
            if value.status in (0, 1) and 0 < value.value < 0xFFFFFFFF:
                return value.value / 1000
        return None

    def sample(self) -> dict:
        devices = _gpus()
        gpu = sum(device["watts"] or 0 for device in devices)
        battery = meter = cpu = None
        try:
            battery = _battery_watts()
        except (AttributeError, OSError):
            logger.debug("读取电池放电功率失败", exc_info=True)
        try:
            if self.query and not self.pdh.PdhCollectQueryData(self.query):
                meter = self._watts(self.meter)
                cpu = self._watts(self.package)
        except (AttributeError, OSError):
            logger.debug("读取 Windows 功耗失败", exc_info=True)
        if battery:
            source, watts = "电池放电", battery
        elif meter:
            source, watts = "系统电表", meter
        elif cpu or gpu:
            source = "CPU + GPU" if cpu and gpu else "CPU" if cpu else "GPU"
            watts = (cpu or 0) + gpu
        else:
            source, watts = "", None
        return {"type": "hardware", "devices": devices, "cpu": cpu, "source": source, "watts": watts}


class EnergyUsage:
    """按真实采样间隔积分。暂停、长时间断采、计量范围改变时不跨区间插值。"""

    def __init__(self):
        self.since = time.monotonic()
        self.previous = None
        self.by_source = {}
        self.partial = False

    def _advance(self, sample=None):
        now = time.monotonic()
        seconds = now - self.since
        self.since = now
        reading = self.previous or sample
        if seconds <= 0:
            return
        if seconds > 6 or not reading or not reading["watts"]:
            self.partial = True
            return
        source, watts = reading["source"], reading["watts"]
        if sample and sample["source"] == source:
            watts = (watts + sample["watts"]) / 2
        self.by_source[source] = self.by_source.get(source, 0) + watts * seconds / 3600

    def sample(self, reading: dict):
        if self.since is not None:
            self._advance(reading)
            self.previous = reading

    def pause(self):
        if self.since is not None:
            self._advance()
            self.since = self.previous = None

    def resume(self):
        if self.since is None:
            self.since = time.monotonic()

    def finish(self) -> dict:
        self.pause()
        return {"wh": sum(self.by_source.values()) if self.by_source else None,
                "by_source": self.by_source, "partial": self.partial}
