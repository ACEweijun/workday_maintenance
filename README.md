# workday_maintenance（工作日 · 维护台账）

一个 Home Assistant 集成，帮你把**上班/休息日、待办、纪念日、设备维护**都放进一个月历里管，手机电脑都能看。

## 它帮你做什么

- **月历**：自动显示法定节假日和调休（蓝底=上班、灰底=休息、红边=你手动改过）
- **待办和纪念日**：逾期的排前面，能打勾完成；纪念日支持每周/每月/每季度/每年重复
- **维护台账**：记家里的灯、空调、车、净水器……多久该保养一次，到期自动提醒
- **自动提醒**：到期的事通过「魔法推送」发到你手机
- **自动备份与回收站**：每天凌晨自动备份一份数据；删掉的项目保留 30 天可恢复
- **实时同步**：两个网页共用一个连接，这边改了那边立刻看到

## 安装（3 步）

1. HACS → 自定义存储库 → 填 `https://github.com/ACEweijun/workday_maintenance` → 类型选「集成」→ 搜索 `workday_maintenance` → 下载
2. **完整重启 Home Assistant**（不能只点"重新加载"）
3. 设置 → 设备与服务 → 添加集成 → 搜 `workday_maintenance` → 提交

手动安装：把 `custom_components/workday_maintenance` 整个文件夹复制到 `/config/custom_components/`，重启后做第 3 步。

## 两个页面

侧栏多出两个入口，切换请用侧边栏：

| 入口 | 你能做什么 |
|---|---|
| **我的工作日** | 月历、统计卡、待办、纪念日、自定义工作日、维护到期 |
| **维护台账** | 加项目、加维护小项（间隔天数+计数）、记一次维护、看历史、设置（提醒 / 备份 / 回收站） |

### 维护台账页面怎么用（重点）

- **维护小项不用了**：编辑小项时勾选「**禁用这个小项**」——它不再提醒、按状态排到列表最后、整行灰化加删除线并标「已禁用」。想恢复，点它右边的「**恢复**」按钮即可。
- **记一次维护**：点小项名称下方的按钮或空白处，填日期（和里程）即可。
- **改一条维护记录**：点历史记录 → 改日期、计数、勾选的小项和备注 → 保存。整条记录一次写完，不会改一半。
- **⚙ 设置**（项目栏最左）：魔法推送、纪念日 / 维护提醒时间、导出、导入、回收站都在这里。

### 导出、导入与备份

- **导出全部数据**：⚙ 设置 → 「导出全部数据 (.json)」，文件名带日期和时分，同一天多次导出不会覆盖。
- **导入**：粘贴存档 → 点「**检查并导入**」→ 页面显示"将新增 X、覆盖 / 跳过 Y"→ 选「合并」或「覆盖」→ 点「**确认导入**」。
  - 合并：同名项目跳过；覆盖：同名项目整体替换，旧项目进回收站。
  - 待办、纪念日、自定义班休两种方式都会**整体覆盖**。
  - 字段不合法的项目（日期写错、间隔天数不是正整数等）不会导入，预览里会说明原因。
- **自动备份**：每天凌晨自动把存档写到 `/config/workday_maintenance_backup/`，只保留最近 7 份。在集成的「配置」选项里可以关闭。
- **回收站**：删除项目自动进回收站，保留 30 天；⚙ 设置最下方可点「恢复」。已有同名项目时会提示先删除或改名。

### 我的工作日页面怎么用（重点）

- **统计卡**：三个格子分别是「本月进度」「今天上班还是休息」「距离下一个节假日或纪念日」。点第二格回到本月，点第三格跳到那个日子。
- **改某天上班还是休息**：在那个格子上 **点右键**（手机**长按**）→ 菜单最顶上会出现「标为上班」或「标为休息」→ 点它。
  （注意：**单击格子只是选中，不会改班休**——这是故意的，防误触）
- **翻月份**：手指或鼠标**按住日历左右拖**（左滑下个月、右滑上个月），或点上方的 ← → 箭头。上下滑是滚动页面，不会翻月。
- **新增待办/纪念日**：点格子弹出菜单里的「+ 新增」。
- **收起下面那一堆内容**：点日历下方的「**更多设置**」按钮，待办/纪念日/自定义工作日/维护到期四块一起收起或展开。
- **改格子颜色**：见下面「前端定制」。

## 配置提醒（魔法推送）

打开「**维护台账**」→ 点项目栏最左的「**⚙ 设置**」→ 填魔法推送的**服务地址**和 **Token** → 点「发送测试推送」，收到消息就说明配好了，最后点「保存设置」。纪念日提醒和维护提醒都靠它发。

保存后 Token 只显示末 4 位（前面打码），这是正常的：测试推送和实际推送都会用已保存的完整 Token。

## 集成选项

设置 → 设备与服务 → workday_maintenance → 配置：

| 选项 | 作用 |
|---|---|
| 自动把维护到期项写成待办 | 每天凌晨把到期 / 快到期的维护项同步成「[维护]」开头的待办；你勾完成的不会被重置 |
| 提前几天算快到期 | 默认 7 天 |
| 放假数据地址模板 | 保留 `{year}` 占位符；留空用默认源 |
| 每天自动备份 | 默认开启，见上面「导出、导入与备份」 |

---

# 以下是维护信息

## 面向 AI / 开发者：接手前必读

> 人是看上面那段就能用的；这一段是给"下一次接手修改的 AI"看的，改代码前务必读完再动手。

### 数据模型

`.storage` 里有三个键，各管一摊：

```
workday_maintenance.merged     业务数据：workday（自定义班休 / 待办 / 纪念日）+ maintenance（项目 / 小项 / 历史）
workday_maintenance.settings   运行态：magicpush 配置、提醒规则、推送去重。不进导出存档——这是有意的，别改
workday_maintenance.trash      回收站：被删除 / 被覆盖的项目，保留 30 天，不进导出存档
```

放假数据来自 [holiday-cn](https://github.com/NateScarlet/holiday-cn)（jsDelivr），每年自动拉当年与次年；**最终兜底**是 `holidays_snapshot/` 里的本地 json。
落在快照 / 兜底的年份**每天会自动重试一次网络源**（`coordinator._net_retry_day`），所以次年安排公布后无需手动刷新。

自动备份是普通文件：`/config/workday_maintenance_backup/workday_maintenance_YYYY-MM-DD.json`，内容与 `export_all` 完全相同。

### 实体

| 实体 ID | 说明 |
|---|---|
| `sensor.workday_maintenance_today` / `tomorrow` | 今天 / 明天是否上班（显示是/否） |
| `sensor.workday_maintenance_left` / `total` / `month_progress` | 本月剩余 / 总数 / 进度 |
| `sensor.workday_maintenance_left_total` | 本月剩余/总数合并展示（如 `8/21`，属性带 left/total/percent） |
| `sensor.workday_maintenance_next_holiday` | 距下个节假日 |
| `sensor.workday_maintenance_due_maintenance` | 到期维护项数，属性带到期清单 |
| `sensor.workday_maintenance_today_tasks` | 今天要做的事：待办 + 已到期维护 |
| `calendar.workday_maintenance` | 班休、节假日、维护到期事件 |

曾经有个 `..._today_rest`（今天是否休息日）已删除——它只是"是否工作日"取反，冗余。**别再加回来。**
今天 / 明天两个实体曾是 binary_sensor，现已迁到 sensor 平台；`binary_sensor.py` 已删除，不要重建。

### 服务

统一命名空间 `workday_maintenance.*`，全部支持 `response_variable`。共 **30 个**，字段文档只在 `services.yaml` 一处维护：

| 分组 | 服务 |
|---|---|
| 读取 | `get_snapshot`、`get_settings`（Token 打码）、`list_projects`、`list_trash`、`export_markdown`、`export_all` |
| 工作日 | `set_day`、`set_custom`、`clear_custom`、`refresh_data`、`set_year_data` |
| 待办 / 纪念日 | `set_todos`、`set_anniversaries` |
| 维护项目 | `add_project`、`update_project`、`delete_project`（自动进回收站）、`restore_project`、`import_projects`、`set_counter` |
| 维护小项 | `add_item`、`update_item`、`delete_item`、`set_baseline` |
| 维护记录 | `log_service`、`replace_record`（原子整条替换，**前端编辑记录用它**）、`update_record`、`delete_record` |
| 联动 / 推送 | `sync_maintenance_todos`、`test_push`、`set_settings` |

- `import_projects`：先传 `dry_run: true` 拿预览，再带 `mode: merge | replace` 正式导入。**dry_run 只读，绝不能走 `async_mutate`**（它会写盘并广播事件）。
- `set_todos` / `set_anniversaries` 可直接传数组以保留记录 ID。
- `set_settings` 收到 `****` 开头的打码 token 时保留已保存的真实 token；`test_push` 同理。

### 代码地图

```
__init__.py       setup / 侧栏面板 / 前端静态文件路由 / WebSocket / 调度（不含业务逻辑）
   ├─ services.py      全部 workday_maintenance.* 服务 handler（30 个）
   ├─ coordinator.py   唯一协调器：读数据、算快照、广播变更、持锁写入、自动备份、回收站取回
   │    └─ store.py        三个 .storage 键的读写 + 存档生成 + 备份文件写入
   ├─ notify.py         提醒：取设置、逐项判断、推 magicpush、去重、test_push、Token 打码
   ├─ push_rule.py      push 规则解析（纯函数，无 HA 依赖）
   ├─ workday.py        工作日 / 节假日 / 待办 / 纪念日纯逻辑（无 HA 依赖）
   ├─ maintenance.py    项目 / 小项 / 历史 / 导入校验与预览 / 回收站 纯逻辑（无 HA 依赖）
   ├─ sensor.py / calendar.py   HA 实体（薄封装，读 coordinator.data）
   └─ config_flow.py    集成选项（soon_days / holiday_url / 自动同步 / 自动备份）
const.py             所有常量。被几乎所有模块依赖，改一个名字要全局搜。
frontend/
   shared.js          两页共用：HA 连接、读写、变更订阅、提示条、主题同步、公共助手
   shared.css         两页共用样式（已合并去重，一个选择器只定义一次）
   demo-data.js       本地预览的虚拟数据层，服务行为需与后端保持一致
```

`workday.py` / `maintenance.py` / `push_rule.py` 是**纯函数层**，不 import HA——
这是刻意设计，方便 `tests/` 用桩模块直接测。别往里加 `homeassistant.*` 依赖。

### 删前必读（看着像垃圾，其实要命）

| 文件 | 为什么不能删 |
|---|---|
| `frontend/demo-data.js` | 本地预览的虚拟数据层。两页 HTML 都 `<script src>` 引它，`__init__.py` 的前端白名单也列了它——删了页面 404、控制台报错 |
| `holidays_snapshot/2026.json`、`2027.json` | 节假日网络源全挂时的最终兜底；`coordinator.py` 跨年补年份也读这里。删了断网就按周末规则降级 |
| `services.yaml` | 服务的字段文档，**唯一一处**。服务名与 `const.py` 的 `SERVICE_*` 一一对应，测试会校验两者一致（现在 30 个） |
| `translations/*.json`、`strings.json` | 集成选项界面的多语言文案（不含服务文案） |
| `brand/icon.png` | 集成图标 |
| `tests/test_*.py` | 含 DOM 嵌套、服务对齐、竞态、push 规则、手势方向、导入预览、回收站等契约测试。**改完必须全跑**，它们抓过好几次真 bug |

### 历史踩过的坑（别再踩）

1. **读路径不能写盘**：`_async_update_data` 只读；写盘全在 `coordinator.async_mutate` 的锁内。
   以前在读路径清理 todo 并写盘，刷新与用户保存并发时会静默吞掉用户数据。`import_projects` 的 `dry_run` 同理，只读 `store.async_load()`。
2. **写盘前的附带动作用 `before_save` 钩子**：删除项目进回收站、覆盖导入的旧项目进回收站，都通过 `async_mutate(..., before_save=...)`。
   它在主数据落盘**之前**执行；它失败则主数据也不保存，不会出现"项目删了但回收站没存"。
3. **前端连接是三级兜底链，别砍**：父页面 `hassConnection` 直接 callWS -> 父页面 / localStorage 的 token 走 REST API -> 快照还有自建 WebSocket 兜底。
   v2.16.0 曾删掉后两级"简化"连接层，结果手机 Companion App 里父页面连接拿不到 callWS 通道、又没有 token 可走 REST，两个页面全挂（v2.16.3 恢复）。
   手机 App 的 token 在 `auth.data.access_token`，App 的 localStorage 里没有 `hassTokens`——两条路径都要留。
4. **HTML 闭合标签要成对**：`normalView` 曾经提前闭合，导致切到设置页时小项和历史仍显示。
   改完 HTML 结构跑 `TestViewDomStructure`（栈式校验）。
5. **服务实现在 services.py**：`__init__.py` 里找不到 `async def set_todos` 是正常的，别以为丢了。
6. **导出的存档不含运行态**：`magicpush` token 和去重记录存独立的 `settings` 键，不进导出 JSON——这是有意的，
   别为了让存档"更全"把它们塞进去。给页面 / 服务的设置里 token 是打码的（`****` + 末 4 位）。
7. **日历交互是刻意设计的**：单击只选中；切班休在菜单顶部按钮（`data-mdayset`）；翻月**只左右**——上下滑必须留给页面滚动，
   否则手机上滑翻月会带着整页滚。四个折叠项收在 `morePanel` 里由 `moreToggle` 统一控制。改手势前先看 `TestCalendarGestures`。
8. **提示条语义**：普通提示 2.5 秒消失；错误常驻、带 ×；加载重试 3 次用尽后才出现「重新加载」。
   `toast(text, true, false)` 表示"错误但可自动消失"，只有加载保护提示在用。
9. **编辑维护记录用 `replace_record` 一次提交**：以前拆成多次 `delete_record` / `update_record` 链式调用，中途失败会只改一半。

### 前端定制

- **格子颜色**：`frontend/shared.css` 顶部「日历格子颜色配置区」——上班 / 休息 / 标休 / 标班四组 + 红边色，浅色 / 深色主题各一份。
- **主题**：`shared.js` 的 `syncTheme()` 读取 HA 父页面的背景色深浅，给 `<html>` 加 `.dark` 或 `.light`；本地预览没有父页面时跟随系统深浅色。
- **本地预览**：直接用浏览器打开 `frontend/*.html`，`demo-data.js` 会接管数据；部署到 HA 后自动失效。
  注意文件路径里不要带 `workday_maintenance/` 目录名（预览层据此判断"已在 HA 里"）。
- **移动端**：620px 断点；日历只左右滑翻月，上下滑滚页面；"更多设置"收纳次要区块。

### 改完自检

```bash
python -m unittest discover -s tests -v   # 必须全绿（含 Node 行为测试，需要本机有 node）
python -m ruff check custom_components tests   # 代码检查
python -m ruff format --check custom_components
```

tests 用桩模块加载纯逻辑，不需要安装 Home Assistant。改前端再确认两页内联脚本语法。
CI 每次提交自动跑单测 + ruff + hassfest + HACS 校验。

## 许可

MIT
