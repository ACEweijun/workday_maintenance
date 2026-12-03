"""服务注册：所有 workday_maintenance 域服务的 handler 与注册。

从 __init__.py 拆出，逻辑不变。__init__ 只负责 setup / 面板 / WebSocket / 调度。
"""

from __future__ import annotations

import datetime as dt
import json
import logging

from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from . import maintenance as mnt
from . import push_rule as _pr
from . import workday as wd
from .const import (
    DOMAIN,
    EVENT_UPDATED,
    MODE_AUTO,
    MODE_REST,
    MODE_WORK,
    SCOPE_ALL,
    SCOPE_MAINTENANCE,
    SCOPE_WORKDAY,
    SERVICE_ADD_ITEM,
    SERVICE_ADD_PROJECT,
    SERVICE_CLEAR_CUSTOM,
    SERVICE_DELETE_ITEM,
    SERVICE_DELETE_PROJECT,
    SERVICE_DELETE_RECORD,
    SERVICE_EXPORT,
    SERVICE_EXPORT_ALL,
    SERVICE_GET_SETTINGS,
    SERVICE_GET_SNAPSHOT,
    SERVICE_IMPORT_PROJECTS,
    SERVICE_LIST_PROJECTS,
    SERVICE_LIST_TRASH,
    SERVICE_LOG_SERVICE,
    SERVICE_REFRESH,
    SERVICE_REPLACE_RECORD,
    SERVICE_RESTORE_PROJECT,
    SERVICE_SET_ANNIVERSARIES,
    SERVICE_SET_BASELINE,
    SERVICE_SET_COUNTER,
    SERVICE_SET_CUSTOM,
    SERVICE_SET_DAY,
    SERVICE_SET_SETTINGS,
    SERVICE_SET_TODOS,
    SERVICE_SET_YEAR,
    SERVICE_SYNC_TODOS,
    SERVICE_TEST_PUSH,
    SERVICE_UPDATE_ITEM,
    SERVICE_UPDATE_PROJECT,
    SERVICE_UPDATE_RECORD,
)
from .coordinator import MergedCoordinator
from .notify import NotifyManager
from .store import build_archive


_LOGGER = logging.getLogger(__name__)


def _today() -> dt.date:
    return dt_util.now().date()


def _project(raw: dict, slug: str) -> dict:
    for project in raw["maintenance"]["projects"]:
        if project.get("slug") == slug:
            return project
    raise HomeAssistantError(f"找不到维护项目：{slug}")


def _item(project: dict, item_id: str) -> dict:
    for item in project["items"]:
        if item.get("id") == item_id:
            return item
    raise HomeAssistantError(f"找不到维护小项：{item_id}")


def _iso(value) -> str:
    return wd.parse_date(value).isoformat()


def _plan_rows(projects: list[dict]) -> list[dict]:
    return [{"slug": p["slug"], "name": p["name"], "items": len(p.get("items") or [])} for p in projects]


def async_register_services(
    hass: HomeAssistant, coordinator: MergedCoordinator, notifier: NotifyManager | None = None
) -> None:
    def register(name, handler):
        if not hass.services.has_service(DOMAIN, name):
            hass.services.async_register(DOMAIN, name, handler, supports_response=SupportsResponse.OPTIONAL)

    async def snapshot(_call: ServiceCall) -> dict:
        if not coordinator.data:
            await coordinator.async_refresh()
        data = dict(coordinator.data or {})
        if not data:
            raise HomeAssistantError("快照为空：协调器尚未产生数据")
        return data

    async def set_day(call: ServiceCall) -> dict:
        day = _iso(call.data.get("date"))
        mode = str(call.data.get("mode") or MODE_WORK)

        def mutate(raw):
            work = set(raw["workday"]["custom_work"])
            rest = set(raw["workday"]["custom_rest"])
            work.discard(day)
            rest.discard(day)
            if mode == MODE_WORK:
                work.add(day)
            elif mode == MODE_REST:
                rest.add(day)
            elif mode != MODE_AUTO:
                raise HomeAssistantError(f"不认识的 mode：{mode}")
            raw["workday"]["custom_work"] = sorted(work)
            raw["workday"]["custom_rest"] = sorted(rest)

        await coordinator.async_mutate(SCOPE_WORKDAY, mutate)
        return {"date": day, "mode": mode, "month_left": (coordinator.data or {})["workday"]["stats"]["left"]}

    async def set_custom(call: ServiceCall) -> dict:
        work = wd.normalize_dates(call.data.get("work"))
        rest = wd.normalize_dates(call.data.get("rest"))
        both = work & rest
        if both:
            raise HomeAssistantError(f"同一天不能既算上班又算休息：{sorted(both)}")

        def mutate(raw):
            raw["workday"]["custom_work"] = sorted(work)
            raw["workday"]["custom_rest"] = sorted(rest)

        await coordinator.async_mutate(SCOPE_WORKDAY, mutate)
        return {"work": len(work), "rest": len(rest)}

    async def clear_custom(_call: ServiceCall) -> dict:
        def mutate(raw):
            raw["workday"]["custom_work"] = []
            raw["workday"]["custom_rest"] = []

        await coordinator.async_mutate(SCOPE_WORKDAY, mutate)
        return {"cleared": True}

    async def set_year(call: ServiceCall) -> dict:
        year = int(call.data.get("year") or _today().year)
        text = str(call.data.get("data") or "")

        def mutate(raw):
            overrides = raw["workday"]["year_override"]
            if text.strip():
                overrides[str(year)] = text
            else:
                overrides.pop(str(year), None)

        await coordinator.async_mutate(SCOPE_WORKDAY, mutate)
        await coordinator.async_force_refresh()
        return {"year": year, "set": bool(text.strip())}

    async def set_todos(call: ServiceCall) -> dict:
        supplied = call.data.get("todos")
        items = supplied if isinstance(supplied, list) else wd.parse_todos(call.data.get("data"))

        def mutate(raw):
            raw["workday"]["todos"] = items

        await coordinator.async_mutate(SCOPE_WORKDAY, mutate)
        return {"count": len(items)}

    async def set_anniversaries(call: ServiceCall) -> dict:
        supplied = call.data.get("anniversaries")
        items = supplied if isinstance(supplied, list) else wd.parse_anniversaries(call.data.get("data"))

        def mutate(raw):
            raw["workday"]["anniversaries"] = items

        await coordinator.async_mutate(SCOPE_WORKDAY, mutate)
        return {"count": len(items)}

    async def refresh(_call: ServiceCall) -> dict:
        return await coordinator.async_force_refresh()

    async def add_project(call: ServiceCall) -> dict:
        name = str(call.data.get("name") or "").strip()
        slug = str(call.data.get("slug") or mnt.slugify(name)).strip()
        if not name or not slug:
            raise HomeAssistantError("中文项目名必须提供英文标识 slug")
        kind = str(call.data.get("type") or "custom")

        def mutate(raw):
            projects = raw["maintenance"]["projects"]
            if any(p.get("slug") == slug for p in projects):
                raise HomeAssistantError(f"项目标识已存在：{slug}")
            projects.append(
                mnt.make_project(
                    slug,
                    name,
                    kind,
                    bool(call.data.get("need_counter")),
                    str(call.data.get("counter_unit") or ""),
                    str(call.data.get("counter_label") or ""),
                    call.data.get("counter"),
                    _today(),
                )
            )

        await coordinator.async_mutate(SCOPE_MAINTENANCE, mutate)
        return {"slug": slug, "name": name}

    async def import_projects(call: ServiceCall) -> dict:
        """导入存档（三步：解析校验 -> 预览 -> 落地）。

        - json / projects：v2 完整存档、旧格式项目数组或单对象。
        - dry_run=true：只返回预览不写盘。前端先调它展示"将新增/覆盖/跳过"。
        - mode：merge（默认，同名跳过）/ replace（同名项目整体覆盖，旧项目进回收站）。
        工作日侧数据（待办、纪念日、自定义班休、整年覆盖）两种模式都是整体覆盖。
        """
        text = str(call.data.get("json") or "").strip()
        raw_projects = call.data.get("projects")
        archive = None  # v2 完整存档里的 workday 部分
        if raw_projects is None and text:
            try:
                parsed = json.loads(text)
            except ValueError as err:
                raise HomeAssistantError(f"json 不是合法 JSON：{err}") from err
            # v2 完整存档：顶层有 workday 或 maintenance 键
            if isinstance(parsed, dict) and ("workday" in parsed or "maintenance" in parsed):
                archive = parsed.get("workday") if isinstance(parsed.get("workday"), dict) else {}
                archive = archive or {}
                raw_projects = (
                    (parsed.get("maintenance") or {}).get("projects")
                    if isinstance(parsed.get("maintenance"), dict)
                    else None
                ) or []
            else:
                raw_projects = parsed
        if isinstance(raw_projects, dict):
            raw_projects = [raw_projects]
        if not isinstance(raw_projects, list):
            raw_projects = []
        mode = str(call.data.get("mode") or "merge")
        if mode not in ("merge", "replace"):
            raise HomeAssistantError(f"不认识的导入模式：{mode}（应为 merge 或 replace）")

        # 1) 逐项目校验：任何字段不合法都整项目拒绝，原因放进 errors。
        incoming, errors = [], []
        for p in raw_projects:
            proj, errs = mnt.build_import_project(p, _today())
            label = str((p if isinstance(p, dict) else {}).get("name") or "?")
            if proj is None:
                errors.extend(f"{label}：{e}" for e in errs)
            else:
                incoming.append(proj)

        # 2) 预览（dry_run 只到这里）
        def build_plan(raw):
            return mnt.plan_import(raw["maintenance"]["projects"], incoming, archive, mode)

        if call.data.get("dry_run"):
            # 预览只读：绝不走 async_mutate（它会写盘并广播事件）。
            raw = await coordinator.store.async_load()
            return {"dry_run": True, "errors": errors, "plan": build_plan(raw)}

        # 3) 落地：被覆盖的旧项目进回收站
        def mutate(raw):
            if archive is not None:
                for key in ("custom_work", "custom_rest", "todos", "anniversaries"):
                    if isinstance(archive.get(key), list):
                        raw["workday"][key] = archive[key]
                if isinstance(archive.get("year_override"), dict):
                    raw["workday"]["year_override"] = archive["year_override"]
            return mnt.apply_import(raw["maintenance"]["projects"], incoming, mode)

        async def trash_replaced(replaced):
            if not replaced:
                return
            items = await coordinator.trash.async_load()
            now = _today().isoformat()
            for old in replaced:
                items = mnt.trash_add(items, old, now)
            await coordinator.trash.async_save(items)

        replaced = await coordinator.async_mutate(SCOPE_ALL, mutate, before_save=trash_replaced)
        return {
            "added": [r for r in _plan_rows(incoming) if r["slug"] not in {x.get("slug") for x in replaced}],
            "replaced": [{"slug": x.get("slug"), "name": x.get("name")} for x in replaced],
            "errors": errors,
            "workday_restored": archive is not None,
        }

    async def update_project(call: ServiceCall) -> dict:
        slug = str(call.data.get("slug") or "")

        def mutate(raw):
            project = _project(raw, slug)
            for key in ("name", "need_counter", "counter_unit", "counter_label"):
                if key in call.data:
                    project[key] = call.data[key]

        await coordinator.async_mutate(SCOPE_MAINTENANCE, mutate)
        return {"slug": slug}

    async def delete_project(call: ServiceCall) -> dict:
        slug = str(call.data.get("slug") or "")

        def mutate(raw):
            projects = raw["maintenance"]["projects"]
            removed = _project(raw, slug)
            raw["maintenance"]["projects"] = [p for p in projects if p.get("slug") != slug]
            return removed

        async def to_trash(removed):
            # 删除前先进回收站（保留 30 天），可在设置页「回收站」恢复。
            items = await coordinator.trash.async_load()
            items = mnt.trash_prune(items, _today())
            await coordinator.trash.async_save(mnt.trash_add(items, removed, _today().isoformat()))

        await coordinator.async_mutate(SCOPE_MAINTENANCE, mutate, before_save=to_trash)
        return {"deleted": slug, "in_trash": True}

    async def list_trash(_call: ServiceCall) -> dict:
        items = mnt.trash_prune(await coordinator.trash.async_load(), _today())
        return {"trash": mnt.trash_list(items)}

    async def restore_project(call: ServiceCall) -> dict:
        """从回收站恢复最近一次删除的项目；同名项目已存在时拒绝，避免覆盖。"""
        slug = str(call.data.get("slug") or "")
        await coordinator.async_restore_from_trash(slug)
        return {"restored": slug}

    async def replace_record(call: ServiceCall) -> dict:
        """原子替换一条维护记录：一次调用改完日期、计数、勾选的小项与逐项备注。"""
        slug = str(call.data.get("slug") or "")
        record_id = str(call.data.get("record_id") or "")
        entries = call.data.get("entries")
        if not isinstance(entries, list):
            raise HomeAssistantError("entries 必须是数组：[{item_id, note}]")

        def mutate(raw):
            mnt.replace_record_entry(
                _project(raw, slug), record_id, call.data.get("date"), call.data.get("counter"), entries
            )

        await coordinator.async_mutate(SCOPE_MAINTENANCE, mutate)
        return {"slug": slug, "record_id": record_id}

    async def list_projects(_call: ServiceCall) -> dict:
        return {"projects": (coordinator.data or {})["maintenance"]["summaries"]}

    async def set_counter(call: ServiceCall) -> dict:
        slug, value = str(call.data.get("slug") or ""), int(call.data.get("value") or 0)

        def mutate(raw):
            _project(raw, slug)["counter"] = value

        await coordinator.async_mutate(SCOPE_MAINTENANCE, mutate)
        return {"slug": slug, "value": value}

    async def add_item(call: ServiceCall) -> dict:
        slug = str(call.data.get("slug") or "")

        def mutate(raw):
            project = _project(raw, slug)
            item = {
                "id": mnt._uid("i", slug, call.data.get("name"), _today().isoformat()),
                "name": str(call.data.get("name") or "新小项"),
                "interval_days": int(call.data.get("interval_days") or 180),
                "interval_counter": call.data.get("interval_counter"),
                "last_date": None,
                "last_counter": None,
                "note": str(call.data.get("note") or ""),
                "push": _pr.normalize_push(call.data.get("push")),
                "disabled": bool(call.data.get("disabled", False)),
            }
            project["items"].append(item)
            return item["id"]

        item_id = await coordinator.async_mutate(SCOPE_MAINTENANCE, mutate)
        return {"slug": slug, "item_id": item_id}

    async def update_item(call: ServiceCall) -> dict:
        slug, item_id = str(call.data.get("slug") or ""), str(call.data.get("item_id") or "")

        def mutate(raw):
            item = _item(_project(raw, slug), item_id)
            for key in ("name", "interval_days", "interval_counter", "note", "push", "disabled"):
                if key in call.data:
                    if key == "push":
                        item[key] = _pr.normalize_push(call.data[key])
                    elif key == "disabled":
                        item[key] = bool(call.data[key])
                    else:
                        item[key] = call.data[key]

        await coordinator.async_mutate(SCOPE_MAINTENANCE, mutate)
        return {"slug": slug, "item_id": item_id}

    async def delete_item(call: ServiceCall) -> dict:
        slug, item_id = str(call.data.get("slug") or ""), str(call.data.get("item_id") or "")

        def mutate(raw):
            project = _project(raw, slug)
            _item(project, item_id)
            project["items"] = [i for i in project["items"] if i.get("id") != item_id]

        await coordinator.async_mutate(SCOPE_MAINTENANCE, mutate)
        return {"deleted": item_id}

    async def set_baseline(call: ServiceCall) -> dict:
        slug, item_id = str(call.data.get("slug") or ""), str(call.data.get("item_id") or "")

        def mutate(raw):
            item = _item(_project(raw, slug), item_id)
            if call.data.get("last_date") is not None:
                item["last_date"] = _iso(call.data.get("last_date"))
            if call.data.get("last_counter") is not None:
                item["last_counter"] = int(call.data["last_counter"])

        await coordinator.async_mutate(SCOPE_MAINTENANCE, mutate)
        return {"slug": slug, "item_id": item_id}

    async def log_service(call: ServiceCall) -> dict:
        slug = str(call.data.get("slug") or "")
        item_ids = call.data.get("item_ids") or []
        if isinstance(item_ids, str):
            item_ids = [x.strip() for x in item_ids.split(",") if x.strip()]
        date = _iso(call.data.get("date") or _today())
        notes = call.data.get("item_notes") or {}
        if call.data.get("note"):
            notes = {i: call.data["note"] for i in item_ids}

        def mutate(raw):
            return mnt.log_service(
                _project(raw, slug), list(item_ids), date, call.data.get("counter"), notes, _today()
            )

        record_id = await coordinator.async_mutate(SCOPE_MAINTENANCE, mutate)
        return {"slug": slug, "record_id": record_id}

    async def update_record(call: ServiceCall) -> dict:
        slug = str(call.data.get("slug") or "")

        def mutate(raw):
            mnt.update_record_entry(
                _project(raw, slug),
                str(call.data.get("record_id") or ""),
                str(call.data.get("item_id") or ""),
                call.data.get("date"),
                call.data.get("counter"),
                call.data.get("note"),
            )

        await coordinator.async_mutate(SCOPE_MAINTENANCE, mutate)
        return {"slug": slug}

    async def delete_record(call: ServiceCall) -> dict:
        slug = str(call.data.get("slug") or "")

        def mutate(raw):
            mnt.delete_record_entry(
                _project(raw, slug),
                str(call.data.get("record_id") or ""),
                str(call.data.get("item_id") or ""),
            )

        await coordinator.async_mutate(SCOPE_MAINTENANCE, mutate)
        return {"slug": slug}

    async def export(call: ServiceCall) -> dict:
        slug = str(call.data.get("slug") or "")
        raw = await coordinator.store.async_load()
        project = _project(raw, slug)
        return {"markdown": mnt.export_markdown(project, _today(), coordinator.soon_days)}

    async def export_all(call: ServiceCall) -> dict:
        """导出全部用户数据（工作日 + 维护台账）为规范化存档，与 import_projects 对称。"""
        raw = await coordinator.store.async_load()
        data = build_archive(raw, _today().isoformat())
        return {"json": json.dumps(data, ensure_ascii=False, indent=2)}

    async def get_settings(_call: ServiceCall) -> dict:
        return await notifier.get_settings()

    async def set_settings(call: ServiceCall) -> dict:
        return await notifier.save_settings(dict(call.data))

    async def test_push(call: ServiceCall) -> dict:
        """用调用方传来的 url/token 发一条测试消息，不依赖已保存设置。"""
        return await notifier.test_push(
            str(call.data.get("url") or "").strip(),
            str(call.data.get("token") or "").strip(),
        )

    async def sync_todos(_call: ServiceCall) -> dict:
        added = await coordinator.async_sync_due_todos(True)
        await coordinator.async_refresh()
        hass.bus.async_fire(EVENT_UPDATED, {"scope": SCOPE_WORKDAY})
        return {"added": added}

    handlers = (
        (SERVICE_GET_SNAPSHOT, snapshot),
        (SERVICE_SET_DAY, set_day),
        (SERVICE_SET_CUSTOM, set_custom),
        (SERVICE_CLEAR_CUSTOM, clear_custom),
        (SERVICE_REFRESH, refresh),
        (SERVICE_SET_YEAR, set_year),
        (SERVICE_SET_TODOS, set_todos),
        (SERVICE_SET_ANNIVERSARIES, set_anniversaries),
        (SERVICE_ADD_PROJECT, add_project),
        (SERVICE_UPDATE_PROJECT, update_project),
        (SERVICE_IMPORT_PROJECTS, import_projects),
        (SERVICE_DELETE_PROJECT, delete_project),
        (SERVICE_LIST_PROJECTS, list_projects),
        (SERVICE_SET_COUNTER, set_counter),
        (SERVICE_ADD_ITEM, add_item),
        (SERVICE_UPDATE_ITEM, update_item),
        (SERVICE_DELETE_ITEM, delete_item),
        (SERVICE_SET_BASELINE, set_baseline),
        (SERVICE_LOG_SERVICE, log_service),
        (SERVICE_UPDATE_RECORD, update_record),
        (SERVICE_DELETE_RECORD, delete_record),
        (SERVICE_REPLACE_RECORD, replace_record),
        (SERVICE_LIST_TRASH, list_trash),
        (SERVICE_RESTORE_PROJECT, restore_project),
        (SERVICE_EXPORT, export),
        (SERVICE_EXPORT_ALL, export_all),
        (SERVICE_SYNC_TODOS, sync_todos),
        (SERVICE_GET_SETTINGS, get_settings),
        (SERVICE_SET_SETTINGS, set_settings),
        (SERVICE_TEST_PUSH, test_push),
    )
    for name, handler in handlers:
        register(name, handler)
