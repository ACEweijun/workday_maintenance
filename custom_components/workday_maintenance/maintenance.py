"""维护项目、小项、历史的纯逻辑，不依赖 Home Assistant。"""

from __future__ import annotations

import datetime as dt
import hashlib
import re

from . import push_rule
from .const import (
    PRESETS,
    STATUS_DISABLED,
    STATUS_DUE,
    STATUS_OK,
    STATUS_SOON,
    STATUS_UNSET,
    TRASH_KEEP_DAYS,
)
from .workday import parse_date


def slugify(name: str) -> str:
    text = str(name or "").strip()
    clean = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    if clean:
        return clean
    return "p_" + hashlib.md5(text.encode("utf-8")).hexdigest()[:8]


def _uid(prefix: str, *parts) -> str:
    raw = "|".join(str(p) for p in parts)
    return prefix + hashlib.md5(raw.encode("utf-8")).hexdigest()[:8]


def preset_items(kind: str, today: dt.date) -> list[dict]:
    _label, _need, _unit, _lbl, rows = PRESETS.get(kind, PRESETS["custom"])
    return [
        {
            "id": _uid("i", today.isoformat(), name),
            "name": name,
            "interval_days": days,
            "interval_counter": interval,
            "last_date": None,
            "last_counter": None,
            "note": "",
        }
        for name, days, interval in rows
    ]


def make_project(
    slug: str, name: str, kind: str, need_counter: bool, unit: str, label: str, counter, today: dt.date
) -> dict:
    _label, preset_need, preset_unit, preset_label, _rows = PRESETS.get(kind, PRESETS["custom"])
    return {
        "slug": slug,
        "name": name,
        "type": kind,
        "need_counter": bool(need_counter),
        "counter_unit": unit or (preset_unit if preset_need else ""),
        "counter_label": label or (preset_label if preset_need else ""),
        "counter": int(counter) if counter not in (None, "") else None,
        "items": preset_items(kind, today),
        "history": [],
    }


def item_state(item: dict, project: dict, today: dt.date, soon_days: int) -> dict:
    # 禁用的小项：状态直接标 disabled，不参与到期/快到判断（但仍返回完整字段供界面显示）
    if item.get("disabled"):
        return {
            "id": item.get("id"),
            "name": item.get("name"),
            "status": STATUS_DISABLED,
            "remaining_days": None,
            "remaining_counter": None,
            "due_date": None,
            "last_date": item.get("last_date"),
            "last_counter": item.get("last_counter"),
            "interval_days": item.get("interval_days"),
            "interval_counter": item.get("interval_counter"),
            "note": item.get("note") or "",
            "disabled": True,
        }
    last_date = item.get("last_date")
    interval_days = item.get("interval_days")
    remaining_days = None
    if last_date and interval_days:
        try:
            remaining_days = int(interval_days) - (today - parse_date(last_date)).days
        except (ValueError, TypeError):
            remaining_days = None

    counter = project.get("counter")
    last_counter = item.get("last_counter")
    interval_counter = item.get("interval_counter")
    remaining_counter = None
    # 里程基准必须 > 0 才参与判断。last_counter=0 通常是"没填/占位"（没有车在 0 公里做保养），
    # 若按 0 计算，0 + 间隔 - 当前里程 必然为负，导致只填了天数的小项被误报"已到期"。
    # 用户后续在"记一次维护"里填了真实里程（>0）后，里程判断会自动恢复。
    last_counter_num = None
    if last_counter not in (None, ""):
        try:
            last_counter_num = int(last_counter)
        except (ValueError, TypeError):
            last_counter_num = None
    has_counter_base = last_counter_num is not None and last_counter_num > 0
    if project.get("need_counter") and counter is not None and has_counter_base and interval_counter:
        remaining_counter = last_counter_num + int(interval_counter) - int(counter)

    if not last_date and last_counter is None:
        status = STATUS_UNSET
    elif (remaining_days is not None and remaining_days <= 0) or (
        remaining_counter is not None and remaining_counter <= 0
    ):
        status = STATUS_DUE
    elif remaining_days is not None and remaining_days <= soon_days:
        status = STATUS_SOON
    else:
        status = STATUS_OK

    due_date = None
    if last_date and interval_days:
        try:
            due_date = (parse_date(last_date) + dt.timedelta(days=int(interval_days))).isoformat()
        except (ValueError, TypeError):
            due_date = None

    return {
        "id": item.get("id"),
        "name": item.get("name"),
        "status": status,
        "remaining_days": remaining_days,
        "remaining_counter": remaining_counter,
        "due_date": due_date,
        "last_date": last_date,
        "last_counter": last_counter,
        "interval_days": interval_days,
        "interval_counter": interval_counter,
        "note": item.get("note") or "",
        "disabled": False,
    }


def project_summary(project: dict, today: dt.date, soon_days: int) -> dict:
    states = [item_state(i, project, today, soon_days) for i in project.get("items", [])]
    due = [s for s in states if s["status"] == STATUS_DUE]
    soon = [s for s in states if s["status"] == STATUS_SOON]
    unset = [s for s in states if s["status"] == STATUS_UNSET]
    ranked = due + soon
    next_item = ranked[0] if ranked else (unset[0] if unset else None)
    return {
        "slug": project.get("slug"),
        "name": project.get("name"),
        "due_count": len(due),
        "soon_count": len(soon),
        "unset_count": len(unset),
        "due_names": [s["name"] for s in due],
        "soon_names": [s["name"] for s in soon],
        "next": next_item,
        "items": states,
    }


def recompute_baselines(project: dict) -> None:
    records = sorted(project.get("history", []), key=lambda r: str(r.get("date") or ""))
    for item in project.get("items", []):
        last_date = None
        last_counter = None
        for rec in records:
            if any(e.get("item_id") == item.get("id") for e in rec.get("entries", [])):
                last_date = rec.get("date")
                last_counter = rec.get("counter")
        item["last_date"] = last_date
        item["last_counter"] = last_counter


def log_service(project: dict, item_ids: list[str], date: str, counter, notes: dict, today: dt.date) -> str:
    valid = [i for i in project.get("items", []) if i.get("id") in item_ids]
    if not valid:
        raise ValueError("没有选中任何维护小项")
    day = parse_date(date).isoformat()
    value = int(counter) if counter not in (None, "") else project.get("counter")
    record = {
        "id": _uid("r", project.get("slug"), day, len(project.get("history", []))),
        "date": day,
        "counter": value,
        "entries": [{"item_id": i.get("id"), "note": str((notes or {}).get(i.get("id"), ""))} for i in valid],
    }
    project.setdefault("history", []).append(record)
    if value is not None:
        project["counter"] = value
    for item in valid:
        item["last_date"] = day
        item["last_counter"] = value
    return record["id"]


def update_record_entry(project: dict, record_id: str, item_id: str, date, counter, note) -> None:
    rec = next((r for r in project.get("history", []) if r.get("id") == record_id), None)
    if not rec:
        raise ValueError("找不到这条记录")
    if date not in (None, ""):
        rec["date"] = parse_date(date).isoformat()
    if counter not in (None, ""):
        rec["counter"] = int(counter)
    for entry in rec.get("entries", []):
        if entry.get("item_id") == item_id and note is not None:
            entry["note"] = str(note)
    recompute_baselines(project)


def delete_record_entry(project: dict, record_id: str, item_id: str) -> None:
    rec = next((r for r in project.get("history", []) if r.get("id") == record_id), None)
    if not rec:
        raise ValueError("找不到这条记录")
    rec["entries"] = [e for e in rec.get("entries", []) if e.get("item_id") != item_id]
    if not rec["entries"]:
        project["history"] = [r for r in project["history"] if r.get("id") != record_id]
    recompute_baselines(project)


def replace_record_entry(project: dict, record_id: str, date, counter, entries: list) -> None:
    """一次性替换整条维护记录（原子编辑，前端不再逐项拆成多次调用）。

    entries 为空列表时删除整条记录。小项 ID 必须存在，否则整条拒绝、不落任何修改。
    """
    rec = next((r for r in project.get("history", []) if r.get("id") == record_id), None)
    if not rec:
        raise ValueError("找不到这条记录")
    valid_ids = {i.get("id") for i in project.get("items", [])}
    clean = []
    for entry in entries or []:
        if not isinstance(entry, dict) or not entry.get("item_id"):
            continue
        item_id = str(entry["item_id"])
        if item_id not in valid_ids:
            raise ValueError(f"小项不存在：{item_id}")
        clean.append({"item_id": item_id, "note": str(entry.get("note") or "")})
    if not clean:
        project["history"] = [r for r in project["history"] if r.get("id") != record_id]
        recompute_baselines(project)
        return
    if date not in (None, ""):
        rec["date"] = parse_date(date).isoformat()
    if counter not in (None, ""):
        rec["counter"] = int(counter)
    rec["entries"] = clean
    recompute_baselines(project)


def all_due_items(projects: list[dict], today: dt.date, soon_days: int) -> list[dict]:
    out = []
    for project in projects:
        summary = project_summary(project, today, soon_days)
        for state in summary["items"]:
            if state["status"] in (STATUS_DUE, STATUS_SOON):
                out.append(
                    {
                        "slug": project.get("slug"),
                        "project": project.get("name"),
                        "item_id": state["id"],
                        "name": state["name"],
                        "status": state["status"],
                        "due_date": state["due_date"] or today.isoformat(),
                        "remaining_days": state["remaining_days"],
                    }
                )
    return out


def export_markdown(project: dict, today: dt.date, soon_days: int) -> str:
    summary = project_summary(project, today, soon_days)
    lines = [f"# {project.get('name', '')}", ""]
    if project.get("need_counter"):
        lines.append(
            f"当前{project.get('counter_label') or '计数'}：{project.get('counter')} "
            f"{project.get('counter_unit') or ''}"
        )
        lines.append("")
    lines.append("| 维护小项 | 状态 | 上次维护 | 还剩 |")
    lines.append("|---|---|---|---|")
    labels = {
        STATUS_DUE: "已到期",
        STATUS_SOON: "快到了",
        STATUS_OK: "正常",
        STATUS_UNSET: "未设基准",
        STATUS_DISABLED: "已禁用",
    }
    for s in summary["items"]:
        left = f"{s['remaining_days']} 天" if s["remaining_days"] is not None else "—"
        lines.append(f"| {s['name']} | {labels.get(s['status'], '')} | {s['last_date'] or '—'} | {left} |")
    lines.extend(["", "## 历史记录", ""])
    for rec in sorted(project.get("history", []), key=lambda r: r.get("date", ""), reverse=True):
        names = [
            i.get("name")
            for i in project.get("items", [])
            if i.get("id") in [e.get("item_id") for e in rec.get("entries", [])]
        ]
        lines.append(f"- {rec.get('date')} · {'、'.join(names)}")
    return "\n".join(lines)


# ── 导入：解析 → 校验 → 预览 → 落地 ───────────────────────────
# 全部是纯函数：services.py 先用 build_import_project / plan_import 生成预览（dry_run），
# 用户确认后再用 apply_import 真正写入。

_SLUG_RE = re.compile(r"^[a-z0-9_]+$")


def _int_or_none(value, minimum: int, label: str, errors: list[str]):
    """整数且不小于 minimum；空值视为未填。不合法时记一条错误并返回 None。"""
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        errors.append(f"{label} 必须是整数")
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        errors.append(f"{label} 必须是整数：{value!r}")
        return None
    if number < minimum:
        errors.append(f"{label} 不能小于 {minimum}：{number}")
        return None
    return number


def _date_or_none(value, label: str, errors: list[str]):
    """合法 ISO 日期 -> 规范化字符串；空值 -> None；否则记错误。"""
    if value in (None, ""):
        return None
    try:
        return parse_date(value).isoformat()
    except (ValueError, TypeError):
        errors.append(f"{label} 不是合法日期（应为 YYYY-MM-DD）：{value!r}")
        return None


def build_import_project(p, today: dt.date) -> tuple[dict | None, list[str]]:
    """把存档里的一个项目规整为可入库结构；任何字段不合法都整项目拒绝并返回原因。"""
    p = p if isinstance(p, dict) else {}
    errors: list[str] = []
    name = str(p.get("name") or "").strip()
    slug = str(p.get("slug") or slugify(name)).strip()
    if not name:
        errors.append("项目缺少名称")
    if not _SLUG_RE.match(slug):
        errors.append(f"项目标识只能用小写字母、数字和下划线：{slug!r}")
    if errors:
        return None, errors
    counter = _int_or_none(p.get("counter"), 0, "counter", errors)
    project = make_project(
        slug,
        name,
        str(p.get("type") or "custom"),
        bool(p.get("need_counter")),
        str(p.get("counter_unit") or ""),
        str(p.get("counter_label") or ""),
        counter,
        today,
    )

    raw_items = p.get("items") if isinstance(p.get("items"), list) else []
    items = []
    for idx, it in enumerate(raw_items):
        it = it if isinstance(it, dict) else {}
        item_name = str(it.get("name") or f"小项{idx + 1}")
        errs: list[str] = []
        # 全量备份带 id 时原样保留，保证 history.entries.item_id 引用不失效。
        items.append(
            {
                "id": str(it.get("id")) if it.get("id") else _uid("i", today.isoformat(), str(idx)),
                "name": item_name,
                "interval_days": _int_or_none(it.get("interval_days"), 1, "interval_days", errs),
                "interval_counter": _int_or_none(it.get("interval_counter"), 1, "interval_counter", errs),
                "last_date": _date_or_none(it.get("last_date"), "last_date", errs),
                "last_counter": _int_or_none(it.get("last_counter"), 0, "last_counter", errs),
                "note": str(it.get("note") or ""),
                # 细项提醒规则随存档往返，缺省 inherit 不影响旧存档。
                "push": push_rule.normalize_push(it.get("push")),
                "disabled": bool(it.get("disabled", False)),
            }
        )
        errors.extend(f"小项「{item_name}」{msg}" for msg in errs)
    if errors:
        return None, errors
    project["items"] = items

    histories = []
    raw_history = p.get("history") if isinstance(p.get("history"), list) else []
    for hi, hr in enumerate(raw_history):
        hr = hr if isinstance(hr, dict) else {}
        errs = []
        date = _date_or_none(hr.get("date") or today.isoformat(), f"第 {hi + 1} 条历史的 date", errs)
        histories.append(
            {
                "id": str(hr.get("id")) if hr.get("id") else _uid("r", slug, str(hi)),
                "date": date,
                "counter": _int_or_none(hr.get("counter"), 0, f"第 {hi + 1} 条历史的 counter", errs),
                "entries": [
                    {"item_id": str(e.get("item_id") or ""), "note": str(e.get("note") or "")}
                    for e in (hr.get("entries") or [])
                    if isinstance(e, dict)
                ],
            }
        )
        errors.extend(errs)
    if errors:
        return None, errors
    if raw_history:
        # 全量备份带 history 时原样还原；旧格式没有 history 时按小项 last_date 生成流水。
        histories.sort(key=lambda r: r.get("date") or "")
    else:
        for it in items:
            if it.get("last_date"):
                histories.append(
                    {
                        "id": _uid("r", slug, it["last_date"], it["id"]),
                        "date": it["last_date"],
                        "counter": it.get("last_counter"),
                        "entries": [{"item_id": it["id"], "note": it.get("note") or ""}],
                    }
                )
        histories.sort(key=lambda r: r["date"])
    project["history"] = histories
    return project, []


def plan_import(projects: list[dict], incoming: list[dict], archive, mode: str) -> dict:
    """导入预览：哪些项目会新增 / 覆盖 / 跳过，工作日数据是否会被覆盖。"""
    existing = {p.get("slug") for p in projects}
    plan = {"mode": mode, "add": [], "replace": [], "skip": [], "workday_overwrite": archive is not None}
    for proj in incoming:
        row = {"slug": proj["slug"], "name": proj["name"], "items": len(proj["items"])}
        slug = proj["slug"]
        if slug not in existing:
            plan["add"].append(row)
        elif mode == "replace":
            plan["replace"].append(row)
        else:
            plan["skip"].append(row)
    return plan


def apply_import(projects: list[dict], incoming: list[dict], mode: str) -> list[dict]:
    """落地导入；返回被覆盖的旧项目（调用方送进回收站）。"""
    replaced = []
    for proj in incoming:
        slug = proj["slug"]
        idx = next((i for i, x in enumerate(projects) if x.get("slug") == slug), None)
        if idx is None:
            projects.append(proj)
        elif mode == "replace":
            replaced.append(projects[idx])
            projects[idx] = proj
    return replaced


# ── 回收站 ───────────────────────────────────────────────────
def trash_prune(items, today: dt.date, keep_days: int = TRASH_KEEP_DAYS) -> list[dict]:
    """只保留最近 keep_days 天的回收站条目。"""
    limit = (today - dt.timedelta(days=keep_days)).isoformat()
    return [i for i in items or [] if isinstance(i, dict) and str(i.get("deleted_at") or "") >= limit]


def trash_add(items, project: dict, now_iso: str) -> list[dict]:
    """放入回收站（同 slug 只留最新一份）。"""
    kept = [i for i in items or [] if i.get("slug") != project.get("slug")]
    kept.append(
        {"slug": project.get("slug"), "name": project.get("name"), "deleted_at": now_iso, "project": project}
    )
    return kept


def trash_pop(items, slug: str) -> tuple[list[dict], dict | None]:
    """取出并移除某个项目；返回 (剩余列表, 项目) 。"""
    hit = next((i for i in items or [] if i.get("slug") == slug), None)
    rest = [i for i in items or [] if i is not hit]
    return rest, (hit.get("project") if hit else None)


def trash_list(items) -> list[dict]:
    """回收站摘要（不带项目正文，避免响应过大）。"""
    return [
        {
            "slug": i.get("slug"),
            "name": i.get("name"),
            "deleted_at": i.get("deleted_at"),
            "items": len((i.get("project") or {}).get("items") or []),
            "history": len((i.get("project") or {}).get("history") or []),
        }
        for i in items or []
        if isinstance(i, dict)
    ]
