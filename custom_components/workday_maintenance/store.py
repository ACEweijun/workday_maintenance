"""统一存储：一个 .storage 键承载工作日与维护台账的全部数据。

三个键各管一摊：
- merged    ：业务数据（工作日 + 维护台账），进导出存档。
- settings  ：提醒规则 / magicpush 配置 / 推送去重，**不进**存档（有意，别改）。
- trash     ：回收站，删除项目或覆盖导入时自动留存，30 天后清理。
"""

from __future__ import annotations

import inspect
import json
from pathlib import Path

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import (
    BACKUP_KEEP,
    SETTINGS_KEY,
    SETTINGS_VERSION,
    STORAGE_KEY,
    STORAGE_VERSION,
    TRASH_KEY,
    TRASH_VERSION,
)


def default_data() -> dict:
    return {
        "version": STORAGE_VERSION,
        "workday": {
            "custom_work": [],
            "custom_rest": [],
            "year_override": {},
            "todos": [],
            "anniversaries": [],
        },
        "maintenance": {"projects": []},
    }


def normalize(raw) -> dict:
    data = default_data()
    if not isinstance(raw, dict):
        return data
    workday = raw.get("workday") or {}
    maintenance = raw.get("maintenance") or {}
    for key in ("custom_work", "custom_rest", "todos", "anniversaries"):
        value = workday.get(key)
        if isinstance(value, list):
            data["workday"][key] = value
    if isinstance(workday.get("year_override"), dict):
        data["workday"]["year_override"] = workday["year_override"]
    if isinstance(maintenance.get("projects"), list):
        data["maintenance"]["projects"] = maintenance["projects"]
    return data


def _migrate_merged(old_version: int, data: dict) -> dict:
    """旧版本数据升级入口：目前只有 v1，先补齐缺省结构，后续加版本时在这里逐级升。

    注意是同步函数：某些 HA 版本的 Store 若提供 migrate_func / async_migrate_func，
    都能接收它；当前所有 HA 版本都没有迁移参数，此时靠 async_load 里的 normalize 兜底。
    """
    if old_version < STORAGE_VERSION:
        data = normalize(data)
    return data


# HA 的 Store.__init__ 实际签名随版本变化（当前最新版没有任何迁移参数）。
# 按实际签名挑参数，避免集成传了不认识的 kwarg 起不来。
_STORE_ASYNC_MIGRATE = "async_migrate_func" in inspect.signature(Store.__init__).parameters
_STORE_SYNC_MIGRATE = "migrate_func" in inspect.signature(Store.__init__).parameters


def _make_store(hass: HomeAssistant) -> Store:
    """按当前 HA 版本挑选受支持的迁移参数；都没有就一个也不传。"""
    kwargs = {}
    if _STORE_ASYNC_MIGRATE:
        kwargs["async_migrate_func"] = _migrate_merged
    elif _STORE_SYNC_MIGRATE:
        kwargs["migrate_func"] = _migrate_merged
    return Store(hass, STORAGE_VERSION, STORAGE_KEY, **kwargs)


def build_archive(raw: dict, exported_at: str) -> dict:
    """导出存档（纯函数）：工作日侧用户数据 + 维护项目，与 import_projects 对称。"""
    wd_raw = raw.get("workday") or {}
    clone = lambda o: json.loads(json.dumps(o, ensure_ascii=False))  # noqa: E731
    return {
        "format": "workday_maintenance",
        "version": 2,
        "exported_at": exported_at,
        "_说明": {
            "用途": "这是 workday_maintenance 的完整数据存档，可直接发回给 AI 编辑后重新导入。",
            "导入": "维护台账 -> ⚙ 设置 -> 导入数据，整段粘贴；先「检查」看预览，再选合并或覆盖。",
            "workday": "工作日侧用户数据：待办、纪念日、自定义班休、整年覆盖（导入时整体覆盖）。",
            "maintenance.projects": "维护项目，每项含小项 items 与历史记录 history。",
            "字段": {
                "todos[].date": "YYYY-MM-DD",
                "todos[].text": "待办内容",
                "todos[].done": "是否完成",
                "anniversaries[].date": "MM-DD 或 YYYY-MM-DD",
                "anniversaries[].repeat": "none/week/month/quarter/year",
                "custom_work / custom_rest": "手动标记上班/休息的日期数组 YYYY-MM-DD",
                "year_override": "年份 -> 放假安排文本（每行 日期 名称，'班'字表示补班）",
                "projects[].need_counter": "是否需要里程/次数计数",
                "projects[].counter": "当前计数",
                "items[].interval_days": "间隔天数（大于 0 的整数）",
                "items[].interval_counter": "间隔计数（里程，大于 0 的整数）",
                "items[].last_date": "上次维护日期",
                "items[].last_counter": "上次维护时的计数",
                "history[].date": "维护日期 YYYY-MM-DD",
                "history[].entries[]": "item_id + note，引用 items[].id",
            },
        },
        "workday": {
            "todos": clone(wd_raw.get("todos") or []),
            "anniversaries": clone(wd_raw.get("anniversaries") or []),
            "custom_work": clone(wd_raw.get("custom_work") or []),
            "custom_rest": clone(wd_raw.get("custom_rest") or []),
            "year_override": clone(wd_raw.get("year_override") or {}),
        },
        "maintenance": {"projects": clone((raw.get("maintenance") or {}).get("projects") or [])},
    }


def write_backup_file(data: dict, folder, today: str) -> str:
    """把存档写到备份目录（纯函数，线程池里调用）。

    文件名 workday_maintenance_YYYY-MM-DD.json；先写临时文件再原子替换，避免写一半留下坏存档；
    只保留最近 BACKUP_KEEP 份。
    """
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"workday_maintenance_{today}.json"
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(target)
    for old in sorted(folder.glob("workday_maintenance_*.json"))[:-BACKUP_KEEP]:
        old.unlink(missing_ok=True)
    return str(target)


class MergedStore:
    def __init__(self, hass: HomeAssistant) -> None:
        self._store = _make_store(hass)

    async def async_load(self) -> dict:
        return normalize(await self._store.async_load())

    async def async_save(self, data: dict) -> None:
        await self._store.async_save(data)


# ── 提醒设置（独立存储，不进导出存档）────────────────────────────

DEFAULT_SETTINGS = {
    "version": SETTINGS_VERSION,
    "magicpush": {
        "url": "",  # 例：https://push.example.com
        "token": "",  # 推送接口 token
        "enabled": False,
    },
    "anniversary": {
        "enabled": False,
        "advance_days": [7, 3, 1],
        "time": "08:00",
    },
    "maintenance": {
        "enabled": False,
        "weekday": 6,  # 0=周一 ... 6=周日
        "time": "09:00",
    },
    "sent": {},  # 去重：key -> ISO 日期，推送后记录
}


def normalize_settings(raw) -> dict:
    """容错合并：缺字段用默认，保留已保存的值。"""
    out = json.loads(json.dumps(DEFAULT_SETTINGS))  # 深拷贝
    if not isinstance(raw, dict):
        return out
    for section in ("magicpush", "anniversary", "maintenance"):
        src = raw.get(section)
        if isinstance(src, dict):
            for k, v in src.items():
                if k in out[section]:
                    out[section][k] = v
    if isinstance(raw.get("sent"), dict):
        out["sent"] = raw["sent"]
    return out


class SettingsStore:
    def __init__(self, hass: HomeAssistant) -> None:
        self._store = Store(hass, SETTINGS_VERSION, SETTINGS_KEY)

    async def async_load(self) -> dict:
        return normalize_settings(await self._store.async_load())

    async def async_save(self, data: dict) -> None:
        await self._store.async_save(data)


# ── 回收站（独立存储，不进导出存档）──────────────────────────────


def normalize_trash(raw) -> dict:
    if isinstance(raw, dict) and isinstance(raw.get("items"), list):
        return {"version": TRASH_VERSION, "items": raw["items"]}
    return {"version": TRASH_VERSION, "items": []}


class TrashStore:
    def __init__(self, hass: HomeAssistant) -> None:
        self._store = Store(hass, TRASH_VERSION, TRASH_KEY)

    async def async_load(self) -> list[dict]:
        return normalize_trash(await self._store.async_load())["items"]

    async def async_save(self, items: list[dict]) -> None:
        await self._store.async_save({"version": TRASH_VERSION, "items": items})
