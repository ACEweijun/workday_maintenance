"""v2.16 新功能测试：导入预览/校验、回收站、原子替换记录、token 打码、自动备份文件、主题工具。

全部是纯函数或用桩模块加载的行为测试，不需要安装 Home Assistant。
"""
from __future__ import annotations

import datetime as dt
import importlib.util
import json
import pathlib
import sys
import tempfile
import types
import unittest


ROOT = pathlib.Path(__file__).resolve().parent.parent
PKG = ROOT / 'custom_components' / 'workday_maintenance'
TODAY = dt.date(2026, 12, 3)


def _stub_ha(session_holder=None):
    """最小 HA 桩：store / notify 只用到这几个名字。"""
    for k in [m for m in sys.modules if m.startswith('workday_maintenance')]:
        sys.modules.pop(k, None)

    def mk(name, **kw):
        m = types.ModuleType(name)
        for k2, v in kw.items():
            setattr(m, k2, v)
        sys.modules[name] = m
        return m

    mk('homeassistant')
    mk('homeassistant.core', HomeAssistant=type('H', (), {}))
    mk('homeassistant.exceptions')
    mk('homeassistant.util')
    mk('homeassistant.util.dt', now=lambda: None)
    mk('homeassistant.helpers')
    mk('homeassistant.helpers.storage', Store=type('Store', (), {}))
    mk('homeassistant.helpers.aiohttp_client',
       async_get_clientsession=lambda hass: (session_holder or {}).get('s'))
    pkg = types.ModuleType('workday_maintenance')
    pkg.__path__ = [str(PKG)]
    sys.modules['workday_maintenance'] = pkg

    def load(name):
        spec = importlib.util.spec_from_file_location('workday_maintenance.' + name, PKG / (name + '.py'))
        m = importlib.util.module_from_spec(spec)
        sys.modules['workday_maintenance.' + name] = m
        spec.loader.exec_module(m)
        return m

    return load


def _archive_project(slug='car', name='卡罗拉'):
    return {
        'slug': slug, 'name': name, 'need_counter': True, 'counter': 68500,
        'counter_unit': '公里', 'counter_label': '里程',
        'items': [
            {'id': 'i1', 'name': '机油', 'interval_days': 180, 'interval_counter': 10000,
             'last_date': '2026-06-01', 'last_counter': 61000, 'note': ''},
            {'id': 'i2', 'name': '空调滤芯', 'interval_days': 365, 'last_date': None},
        ],
        'history': [
            {'id': 'r1', 'date': '2026-06-01', 'counter': 61000,
             'entries': [{'item_id': 'i1', 'note': '4S 店'}]},
        ],
    }


class TestImportBuildAndValidate(unittest.TestCase):
    def setUp(self):
        self.mnt = _stub_ha()('maintenance')

    def test_valid_project_keeps_ids_and_history(self):
        proj, errs = self.mnt.build_import_project(_archive_project(), TODAY)
        self.assertEqual(errs, [])
        self.assertEqual([i['id'] for i in proj['items']], ['i1', 'i2'])
        self.assertEqual(proj['history'][0]['entries'][0]['note'], '4S 店')

    def test_legacy_project_without_history_generates_records(self):
        p = _archive_project()
        p.pop('history')
        proj, errs = self.mnt.build_import_project(p, TODAY)
        self.assertEqual(errs, [])
        self.assertEqual(len(proj['history']), 1)          # 只有 i1 有 last_date
        self.assertEqual(proj['history'][0]['entries'][0]['item_id'], 'i1')

    def test_invalid_fields_reject_whole_project(self):
        cases = [
            ('interval_days 为 0', {'items': [{'name': 'a', 'interval_days': 0}]}),
            ('interval_days 不是整数', {'items': [{'name': 'a', 'interval_days': 'abc'}]}),
            ('last_date 非法', {'items': [{'name': 'a', 'interval_days': 30, 'last_date': '2026-13-40'}]}),
            ('history 日期非法', {'items': [], 'history': [{'date': 'bad', 'entries': []}]}),
            ('slug 非法', {'slug': 'Bad Slug!', 'items': []}),
        ]
        base = _archive_project()
        for label, patch in cases:
            p = json.loads(json.dumps(base))
            p.update(patch)
            proj, errs = self.mnt.build_import_project(p, TODAY)
            self.assertIsNone(proj, label)
            self.assertTrue(errs, label)
            self.assertTrue(all(isinstance(e, str) for e in errs), label)

    def test_missing_name_is_an_error(self):
        proj, errs = self.mnt.build_import_project({'slug': 'x'}, TODAY)
        self.assertIsNone(proj)
        self.assertIn('项目缺少名称', errs[0])


class TestImportPlanAndApply(unittest.TestCase):
    def setUp(self):
        self.mnt = _stub_ha()('maintenance')
        self.incoming = [self.mnt.build_import_project(_archive_project('car', '新车名'), TODAY)[0],
                         self.mnt.build_import_project(_archive_project('bike', '摩托'), TODAY)[0]]

    def test_merge_plan_skips_same_slug(self):
        existing = [_archive_project('car', '旧名')]
        plan = self.mnt.plan_import(existing, self.incoming, None, 'merge')
        self.assertEqual([r['slug'] for r in plan['add']], ['bike'])
        self.assertEqual([r['slug'] for r in plan['skip']], ['car'])
        self.assertEqual(plan['replace'], [])
        self.assertFalse(plan['workday_overwrite'])

    def test_replace_plan_marks_same_slug(self):
        existing = [_archive_project('car', '旧名')]
        plan = self.mnt.plan_import(existing, self.incoming, {'todos': []}, 'replace')
        self.assertEqual([r['slug'] for r in plan['replace']], ['car'])
        self.assertEqual(plan['skip'], [])
        self.assertTrue(plan['workday_overwrite'])

    def test_apply_replace_returns_old_project(self):
        existing = [_archive_project('car', '旧名')]
        replaced = self.mnt.apply_import(existing, self.incoming, 'replace')
        self.assertEqual(len(replaced), 1)
        self.assertEqual(replaced[0]['name'], '旧名')           # 旧项目交给回收站
        self.assertEqual([p['name'] for p in existing], ['新车名', '摩托'])

    def test_apply_merge_keeps_existing(self):
        existing = [_archive_project('car', '旧名')]
        replaced = self.mnt.apply_import(existing, self.incoming, 'merge')
        self.assertEqual(replaced, [])
        self.assertEqual([p['name'] for p in existing], ['旧名', '摩托'])


class TestTrash(unittest.TestCase):
    def setUp(self):
        self.mnt = _stub_ha()('maintenance')

    def test_add_prune_pop(self):
        items = []
        items = self.mnt.trash_add(items, _archive_project('a', 'A'), '2026-12-03')
        items = self.mnt.trash_add(items, _archive_project('b', 'B'), '2026-10-01')   # 已超 30 天
        items = self.mnt.trash_add(items, _archive_project('a', 'A2'), '2026-12-04')  # 同 slug 覆盖
        self.assertEqual([i['name'] for i in items], ['B', 'A2'])
        items = self.mnt.trash_prune(items, TODAY)
        self.assertEqual([i['slug'] for i in items], ['a'])
        summary = self.mnt.trash_list(items)
        self.assertEqual(summary[0]['name'], 'A2')
        self.assertEqual(summary[0]['items'], 2)
        self.assertNotIn('project', summary[0])
        rest, project = self.mnt.trash_pop(items, 'a')
        self.assertEqual(rest, [])
        self.assertEqual(project['slug'], 'a')

    def test_pop_missing_returns_none(self):
        rest, project = self.mnt.trash_pop([{'slug': 'a'}], 'zzz')
        self.assertEqual(len(rest), 1)
        self.assertIsNone(project)


class TestReplaceRecord(unittest.TestCase):
    def setUp(self):
        self.mnt = _stub_ha()('maintenance')
        self.today = dt.date(2026, 11, 13)
        self.project = self.mnt.make_project('corolla', '卡罗拉', 'vehicle', True, '公里', '里程', 82000, self.today)
        a, b = self.project['items'][0], self.project['items'][1]
        self.rid = self.mnt.log_service(self.project, [a['id'], b['id']], '2026-10-01', 81000,
                                        {a['id']: 'A', b['id']: 'B'}, self.today)

    def test_replace_entries_and_date_atomically(self):
        a = self.project['items'][0]
        self.mnt.replace_record_entry(self.project, self.rid, '2026-10-05', 81500,
                                      [{'item_id': a['id'], 'note': '改过'}])
        rec = self.project['history'][0]
        self.assertEqual(rec['date'], '2026-10-05')
        self.assertEqual(rec['counter'], 81500)
        self.assertEqual(rec['entries'], [{'item_id': a['id'], 'note': '改过'}])
        self.assertEqual(self.project['items'][0]['last_date'], '2026-10-05')
        self.assertIsNone(self.project['items'][1]['last_date'])       # 被移出后基准清空

    def test_empty_entries_deletes_record(self):
        self.mnt.replace_record_entry(self.project, self.rid, None, None, [])
        self.assertEqual(self.project['history'], [])
        self.assertTrue(all(i['last_date'] is None for i in self.project['items']))

    def test_unknown_item_rejects_without_change(self):
        before = json.dumps(self.project, sort_keys=True)
        with self.assertRaises(ValueError):
            self.mnt.replace_record_entry(self.project, self.rid, None, None,
                                          [{'item_id': 'nope', 'note': ''}])
        self.assertEqual(json.dumps(self.project, sort_keys=True), before)

    def test_missing_record(self):
        with self.assertRaises(ValueError):
            self.mnt.replace_record_entry(self.project, 'nope', None, None, [])


class TestTokenMask(unittest.TestCase):
    def setUp(self):
        load = _stub_ha()
        self.store = load('store')
        self.notify = load('notify')

        class Cfg:
            def __init__(self):
                self.data = {'magicpush': {'url': 'http://x', 'token': 'abcdefgh1234', 'enabled': True},
                             'anniversary': {'enabled': False}, 'maintenance': {'enabled': False},
                             'sent': {'k': '2026-12-03'}}

            async def async_load(self):
                return json.loads(json.dumps(self.data))

            async def async_save(self, data):
                self.data = json.loads(json.dumps(data))

        class Coord:
            settings_store = Cfg()

        self.cfg = Coord.settings_store
        self.mgr = self.notify.NotifyManager(type('H', (), {})(), Coord())

    def test_mask_helpers(self):
        self.assertEqual(self.notify.mask_token('abcdefgh1234'), '****1234')
        self.assertEqual(self.notify.mask_token('abc'), '****')
        self.assertEqual(self.notify.mask_token(''), '')
        self.assertTrue(self.notify.is_masked('****1234'))
        self.assertFalse(self.notify.is_masked('real'))

    def test_get_settings_masks_token_and_drops_sent(self):
        import asyncio
        out = asyncio.run(self.mgr.get_settings())
        self.assertEqual(out['magicpush']['token'], '****1234')
        self.assertNotIn('sent', out)
        self.assertEqual(self.cfg.data['magicpush']['token'], 'abcdefgh1234')   # 存储未变

    def test_save_with_masked_token_keeps_real_one(self):
        import asyncio
        asyncio.run(self.mgr.save_settings({'magicpush': {'token': '****1234', 'url': 'http://new'}}))
        self.assertEqual(self.cfg.data['magicpush']['token'], 'abcdefgh1234')
        self.assertEqual(self.cfg.data['magicpush']['url'], 'http://new')
        asyncio.run(self.mgr.save_settings({'magicpush': {'token': 'newtoken9999'}}))
        self.assertEqual(self.cfg.data['magicpush']['token'], 'newtoken9999')

    def test_test_push_with_masked_token_uses_saved(self):
        import asyncio
        calls = []

        class Resp:
            status = 200

            async def text(self):
                return 'ok'

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

        class Session:
            def post(self, url, json=None, headers=None, timeout=None):
                calls.append(headers['Authorization'])
                return Resp()

        # 替换 session：重新加载 notify 并绑定带 session 的桩
        holder = {'s': Session()}
        load = _stub_ha(holder)
        notify = load('notify')
        mgr = notify.NotifyManager(type('H', (), {})(), type('C', (), {'settings_store': self.cfg})())
        r = asyncio.run(mgr.test_push('http://x', '****1234'))
        self.assertTrue(r['ok'])
        self.assertEqual(calls, ['Bearer abcdefgh1234'])


class TestBackupAndMigration(unittest.TestCase):
    def setUp(self):
        load = _stub_ha()
        self.store = load('store')
        self.mnt = load('maintenance')

    def test_build_archive_shape(self):
        raw = {'workday': {'todos': [{'id': 't', 'date': '2026-12-03', 'text': 'x', 'done': False}],
                           'anniversaries': [], 'custom_work': [], 'custom_rest': [], 'year_override': {}},
               'maintenance': {'projects': [_archive_project()]}}
        data = self.store.build_archive(raw, '2026-12-03')
        self.assertEqual(data['format'], 'workday_maintenance')
        self.assertEqual(data['version'], 2)
        self.assertEqual(data['workday']['todos'][0]['text'], 'x')
        self.assertEqual(data['maintenance']['projects'][0]['slug'], 'car')
        self.assertNotIn('sent', json.dumps(data))

    def test_write_backup_keeps_latest_seven(self):
        with tempfile.TemporaryDirectory() as folder:
            for d in range(1, 11):
                self.store.write_backup_file({'d': d}, folder, f'2026-11-{d:02d}')
            files = sorted(p.name for p in pathlib.Path(folder).glob('*.json'))
            self.assertEqual(len(files), 7)
            self.assertEqual(files[0], 'workday_maintenance_2026-11-04.json')
            # 临时文件不应残留
            self.assertEqual(list(pathlib.Path(folder).glob('*.tmp')), [])
            # 同一天重复写 = 覆盖
            self.store.write_backup_file({'d': 99}, folder, '2026-11-10')
            self.assertEqual(json.loads((pathlib.Path(folder) / 'workday_maintenance_2026-11-10.json')
                                      .read_text(encoding='utf-8')), {'d': 99})

    def test_migrate_fills_missing_structure(self):
        out = self.store._migrate_merged(0, {'workday': {'todos': []}})
        self.assertIn('custom_work', out['workday'])
        self.assertEqual(out['maintenance'], {'projects': []})

    def test_store_migration_kwarg_matches_signature(self):
        """Store 迁移参数按实际签名自动挑选：不认识的 kwarg 不能让集成起不来。"""
        import inspect

        store_mod = self.store

        def with_store(cls):
            store_mod.Store = cls
            store_mod._STORE_ASYNC_MIGRATE = "async_migrate_func" in inspect.signature(cls.__init__).parameters
            store_mod._STORE_SYNC_MIGRATE = "migrate_func" in inspect.signature(cls.__init__).parameters
            made = store_mod._make_store(type('H', (), {})())
            store_mod.Store = None
            return made

        class NewStore:  # 假设未来版本提供 async_migrate_func
            def __init__(self, hass, version, key, *, async_migrate_func=None):
                self.migrate = async_migrate_func

        class MidStore:  # 历史上曾存在的同步 migrate_func
            def __init__(self, hass, version, key, *, migrate_func=None):
                self.migrate = migrate_func

        class OldStore:  # 当前最新 HA：没有任何迁移参数
            def __init__(self, hass, version, key):
                self.migrate = None

        self.assertIsNotNone(with_store(NewStore).migrate)
        mid = with_store(MidStore)
        self.assertIsNotNone(mid.migrate)
        self.assertEqual(mid.migrate(0, {'workday': {}})['workday'].get('custom_work'), [])
        self.assertIsNone(with_store(OldStore).migrate)
        self.assertIsNone(store_mod.Store)

    def test_trash_normalize(self):
        self.assertEqual(self.store.normalize_trash(None), {'version': 1, 'items': []})
        self.assertEqual(self.store.normalize_trash({'items': [{'slug': 'a'}]})['items'][0]['slug'], 'a')


class TestSyncTodosKeepsDone(unittest.TestCase):
    """C7：用户勾完成的同步待办在重建时保留，不再"次日复活"。"""

    def test_source_keeps_done_sync_items(self):
        src = (PKG / 'coordinator.py').read_text(encoding='utf-8')
        fn = src.split('async def async_sync_due_todos')[1]
        self.assertIn('done_ids', fn)
        self.assertIn('if sync_id in done_ids:', fn)


class TestHolidayRetryAndHeaders(unittest.TestCase):
    def test_non_network_years_retry_daily(self):
        src = (PKG / 'coordinator.py').read_text(encoding='utf-8')
        ensure = src.split('async def _ensure_holidays')[1].split('def _holidays_for')[0]
        self.assertIn('self._sources.get(year) == "network"', ensure)
        self.assertIn('self._net_retry_day == now', ensure)
        self.assertIn('self._net_retry_day = now', ensure)

    def test_static_cache_headers(self):
        src = (PKG / '__init__.py').read_text(encoding='utf-8')
        self.assertIn('"X-Frame-Options": "SAMEORIGIN"', src)
        self.assertIn('headers["Cache-Control"] = "no-cache"', src)                       # html
        self.assertIn('headers["Cache-Control"] = "public, max-age=31536000, immutable"', src)  # css/js

    def test_midnight_runs_backup(self):
        src = (PKG / '__init__.py').read_text(encoding='utf-8')
        self.assertIn('if coordinator.auto_backup:', src)
        self.assertIn('await coordinator.async_write_backup()', src)

    def test_notify_service_option_removed(self):
        for f in ('const.py', 'config_flow.py', 'strings.json'):
            self.assertNotIn('notify_service', (PKG / f).read_text(encoding='utf-8'))
        self.assertIn('CONF_AUTO_BACKUP', (PKG / 'config_flow.py').read_text(encoding='utf-8'))

    def test_calendar_uses_ha_timezone(self):
        src = (PKG / 'calendar.py').read_text(encoding='utf-8')
        self.assertIn('dt_util.now().date()', src)
        self.assertNotIn('dt.date.today()', src)

    def test_services_yaml_lists_new_services(self):
        sv = (PKG / 'services.yaml').read_text(encoding='utf-8')
        for name in ('replace_record:', 'list_trash:', 'restore_project:'):
            self.assertIn(name, sv)
        for f in ('strings.json', 'translations/en.json', 'translations/zh-Hans.json'):
            # 服务文案只保留 services.yaml 一处，不再重复维护
            self.assertNotIn('services', json.loads((PKG / f).read_text(encoding='utf-8')))


if __name__ == '__main__':
    unittest.main()
