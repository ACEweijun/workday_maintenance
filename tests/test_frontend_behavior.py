"""前端行为测试：用 Node vm 真实执行 shared.js / demo-data.js，验证交互逻辑。

这些是行为断言（输入 -> 输出），补充 test_core.py 里大量脆弱的源码文本断言。
"""
from __future__ import annotations

import pathlib
import shutil
import subprocess
import tempfile
import textwrap
import unittest


ROOT = pathlib.Path(__file__).resolve().parent.parent
FE = ROOT / 'custom_components' / 'workday_maintenance' / 'frontend'


def node_available() -> bool:
    return shutil.which('node') is not None


@unittest.skipUnless(node_available(), 'node 不可用')
class TestFrontendBehavior(unittest.TestCase):
    def run_node(self, script: str) -> str:
        with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False,
                                         encoding='utf-8') as f:
            f.write(script)
            path = f.name
        try:
            r = subprocess.run([shutil.which('node'), path],
                               capture_output=True, text=True, timeout=30)
            if r.returncode != 0:
                self.fail('node 执行失败：' + r.stderr[:500])
            return r.stdout
        finally:
            pathlib.Path(path).unlink(missing_ok=True)

    def _env_setup(self, pathname='C:/preview/workday.html', demo=True):
        tpl = '''
            const fs=require('fs'),vm=require('vm');
            const DIR=__DIR__;
            const shared=fs.readFileSync(DIR+'/shared.js','utf8');
            const demo=fs.readFileSync(DIR+'/demo-data.js','utf8');
            const el={hidden:true,textContent:'',className:'msg',style:{},value:'',
                        addEventListener:()=>{},getBoundingClientRect:()=>({left:0,top:0,bottom:0,right:0})};
            const doc={getElementById:()=>el,addEventListener:()=>{},
                        querySelectorAll:()=>[],querySelector:()=>null,
                        createElement:()=>({click:()=>{},style:{}}),
                        body:{appendChild:()=>{},removeChild:()=>{}}};
            const w={};w.window=w;w.location={protocol:'file:',pathname:__PATH__};
            w.localStorage={getItem:()=>null};w.document=doc;w.addEventListener=()=>{};
            w.fetch=()=>Promise.reject(new Error('no fetch'));
            const sb={Promise,Date,Math,JSON,Number,String,Array,Object,
                        setTimeout:()=>1,clearTimeout:()=>{},console};   // 测试默认不执行定时器，个别测试自己接管
            sb.window=w;sb.location=w.location;sb.localStorage=w.localStorage;sb.document=doc;
            vm.createContext(sb);vm.runInContext(shared,sb);if(__DEMO__)vm.runInContext(demo,sb);
        '''
        tpl = tpl.replace('__DIR__', repr(str(FE).replace(chr(92), '/')))
        tpl = tpl.replace('__PATH__', repr(pathname))
        tpl = tpl.replace('__DEMO__', 'true' if demo else 'false')
        return textwrap.dedent(tpl)

    def test_shared_helpers_exist(self):
        script = self._env_setup() + '''
            const M=w.MW;
            console.log(['bindDateFields','createLoader','createArmDel'].every(k=>typeof M[k]==='function')?'OK':'FAIL');
        '''
        self.assertIn('OK', self.run_node(script))

    def test_extract_conn_handles_all_shapes(self):
        """HA 前端窗口连接可能是 {auth,conn}/裸conn/Promise，解包必须都能拿到带 callWS 的 conn。"""
        script = self._env_setup() + '''
            const src = require('fs').readFileSync(DIR+'/shared.js','utf8');
            const m = src.match(/function extractConn\\(v\\) \\{[\\s\\S]*?\\n  \\}/);
            if(!m){console.log('FAIL no extractConn');return;}
            const extractConn = eval('(' + m[0] + ')');
            const mk=()=>({callWS:()=>Promise.resolve('ok')});
            const cases=[
              {auth:{accessToken:'AT'},conn:mk()},   // 新版 HA：{auth, conn}
              mk(),                                    // 旧版：裸 conn
              Promise.resolve({auth:{},conn:mk()}),    // Promise 包装
              Promise.resolve(mk())
            ];
            Promise.all(cases.map(v=>Promise.resolve(v).then(extractConn).catch(()=>null)))
              .then(list=>{
                const ok = list.every(c=>c && typeof c.callWS==='function');
                const unknown = extractConn({foo:1});
                console.log(ok && unknown===null ? 'OK' : 'FAIL');
              }).catch(e=>console.log('ERR '+e.message));
        '''
        self.assertIn('OK', self.run_node(script))

    def test_parent_conn_absent_returns_null(self):
        """没有父连接时必须返回 null（falsy），否则 connect() 永远不会走自建 WS 分支。"""
        script = self._env_setup() + '''
            const src = require('fs').readFileSync(DIR+'/shared.js','utf8');
            const m = src.match(/function parentHassConn\\(\\) \\{[\\s\\S]*?\\n  \\}/);
            if(!m){console.log('FAIL no parentHassConn');return;}
            const parentHassConn = eval('(' + m[0] + ')');
            const r = parentHassConn();
            console.log(r===null || r===undefined ? 'OK' : 'FAIL '+typeof r);
        '''
        self.assertIn('OK', self.run_node(script))

    def test_no_parent_connection_rejects_clearly(self):
        """不在 HA 侧边栏内打开（没有父页面连接）时，读写都要给出明确提示，而不是静默失败。"""
        script = self._env_setup(demo=False) + """
            (async()=>{
              const M=w.MW;
              M.setConnWait(30);   // 测试：轮询 30ms 后放弃
              sb.setTimeout=setTimeout;   // 这个测试要真计时
              const msg=[];
              await M.call('get_settings',{},true).then(()=>msg.push('resolved'),e=>msg.push(e.message));
              await M.snapshot().then(()=>msg.push('resolved'),e=>msg.push(e.message));
              const ok = msg.length===2 && msg.every(m=>m.indexOf('请从侧边栏打开')>=0);
              console.log(ok?'OK':'FAIL '+JSON.stringify(msg));
            })();
        """
        self.assertIn('OK', self.run_node(script))

    def test_create_loader_loads_demo_data(self):
        """createLoader 真实走 demo 覆盖层取数并触发 render。"""
        script = self._env_setup() + '''
            (async()=>{
              const M=w.MW;
              const ld=M.createLoader({
                validate:d=>!!(d&&d.workday),
                onData:d=>{sb.GOT=d.today;},
                render:()=>{sb.RENDERED=true;}
              });
              await ld.load();
              console.log(sb.GOT&&sb.RENDERED?'OK':'FAIL');
            })().catch(e=>console.log('ERR '+e.message));
        '''
        out = self.run_node(script)
        self.assertIn('OK', out)

    def test_create_arm_del_two_step_confirm(self):
        script = self._env_setup() + '''
            const g=w.MW.createArmDel();
            const r1=g.arm('x')===false && g.peek('x');
            const r2=g.arm('x')===true && !g.peek('x');
            g.arm('y');g.reset();
            console.log(r1&&r2&&!g.peek('y')?'OK':'FAIL');
        '''
        self.assertIn('OK', self.run_node(script))

    def test_demo_snapshot_has_full_data(self):
        script = self._env_setup() + '''
            (async()=>{
              const s=await w.MW.snapshot();
              console.log(s.today&&s.workday&&s.maintenance&&s.maintenance.projects?'OK':'FAIL');
            })().catch(e=>console.log('ERR '+e.message));
        '''
        self.assertIn('OK', self.run_node(script))

    def test_import_export_roundtrip(self):
        """导出 -> 导入 -> 数据一致（含小项 id 与 history）。"""
        script = self._env_setup() + '''
            (async()=>{
              const M=w.MW;
              const seed='[{"name":"测试车","slug":"test_car","counter":100,'+
                '"items":[{"id":"i_oil","name":"机油","interval_days":365,'+
                '"last_date":"2026-11-01","last_counter":0}],'+
                '"history":[{"id":"r_oil","date":"2026-11-01","counter":0,'+
                '"entries":[{"item_id":"i_oil","note":"4S店"}]}]}]';
              await M.call('import_projects',{json:seed},true);
              const exp=(await M.call('export_all',{},true)).service_response.json;
              const parsed=JSON.parse(exp);
              const projects = parsed.maintenance ? parsed.maintenance.projects : parsed.projects;
              const p=projects.find(x=>x.slug==='test_car');
              const ok=p&&p.items[0].id==='i_oil'&&p.history[0].id==='r_oil'&&
                       p.history[0].entries[0].note==='4S店'&&p.counter===100;
              console.log(ok?'OK':'FAIL');
            })().catch(e=>console.log('ERR '+e.message));
        '''
        self.assertIn('OK', self.run_node(script))

    def test_zero_counter_not_due(self):
        """里程基准 0 不误报到期（与后端行为一致）。"""
        script = self._env_setup() + '''
            (async()=>{
              const M=w.MW;
              const seed='[{"name":"车","slug":"z","counter":43000,'+
                '"items":[{"id":"i1","name":"机油","interval_days":365,'+
                '"interval_counter":10000,"last_date":"2026-11-01","last_counter":0}]}]';
              await M.call('import_projects',{json:seed},true);
              const s=await M.snapshot();
              const sm=s.maintenance.summaries.find(x=>x.slug==='z');
              console.log(sm.items[0].status==='ok'?'OK':'FAIL '+sm.items[0].status);
            })().catch(e=>console.log('ERR '+e.message));
        '''
        self.assertIn('OK', self.run_node(script))

    def test_full_archive_v2_roundtrip(self):
        """v2 完整存档：导出含 workday+maintenance+说明，改后导入完整恢复。"""
        script = self._env_setup() + '''
            (async()=>{
              const M=w.MW;
              const d=JSON.parse((await M.call('export_all',{},true)).service_response.json);
              const shape = d.version===2 && d._说明 && d.workday && d.maintenance &&
                            Array.isArray(d.workday.todos) && Array.isArray(d.maintenance.projects);
              if(!shape){console.log('FAIL shape');return;}
              d.workday.todos[0].text='【AI改】测试待办';
              d.maintenance.projects[0].counter=99999;
              const slug=d.maintenance.projects[0].slug;
              await M.call('delete_project',{slug},true);
              const r=(await M.call('import_projects',{json:JSON.stringify(d)},true)).service_response||{};
              const s=await M.snapshot();
              const p=s.maintenance.projects.find(x=>x.slug===slug);
              const ok = r.workday_restored && s.workday.todos[0].text==='【AI改】测试待办' &&
                         p && p.counter===99999 && p.items.length>0 && p.history.length>0;
              console.log(ok?'OK':'FAIL');
            })().catch(e=>console.log('ERR '+e.message));
        '''
        self.assertIn('OK', self.run_node(script))


    def test_due_text_countdown(self):
        """小项主行倒计时文案：已超期/还剩，超期很久用年+月表述。"""
        script = self._env_setup() + '''
            const src = require('fs').readFileSync(DIR+'/maintenance.html','utf8');
            const grab=(name)=>{
              const m=src.match(new RegExp('function '+name+'\\\\([^)]*\\\\)\\\\s*\\\\{[\\\\s\\\\S]*?\\\\n  \\\\}'));
              if(!m) throw new Error('no '+name);
              return eval('('+m[0]+')');
            };
            const dueText=grab('dueText');
            const humanDays=grab('humanDays');
            const P={need_counter:true,counter_unit:'公里'};
            const t=(st)=>dueText(st,P);
            const checks=[
              t({remaining_days:-2230,remaining_counter:null})==='已超期 6 年 1 个月',
              t({remaining_days:-12,remaining_counter:null})==='已超期 12 天',
              t({remaining_days:45,remaining_counter:null})==='还剩 45 天',
              t({remaining_days:100,remaining_counter:-2000})==='已超期 2000 公里',
              t({remaining_days:100,remaining_counter:3000})==='还剩 3000 公里',
              t({remaining_days:null,remaining_counter:null})==='未设基准',
              humanDays(425)==='1 年 2 个月', humanDays(30)==='30 天'
            ];
            console.log(checks.every(Boolean)?'OK':'FAIL '+JSON.stringify(checks));
        '''
        self.assertIn('OK', self.run_node(script))


    def test_token_never_read_from_localstorage(self):
        """前端不再自己解析 localStorage / 刷新 token / 自建 WebSocket，只认父页面连接。"""
        script = self._env_setup() + """
            const src = require('fs').readFileSync(DIR+'/shared.js','utf8');
            const bad = ['hassTokens','refresh_token','grant_type','legacyToken','tokenFromAuth','new WebSocket(']
                  .filter(t=>src.indexOf(t)>=0);
            console.log(bad.length?'FAIL '+bad.join(','):'OK');
        """
        self.assertIn('OK', self.run_node(script))

    def test_settings_view_toggle(self):
        """设置按钮切换视图：设置页/正常页互斥，保存走 set_settings 服务。"""
        script = self._env_setup() + '''
            const src=require('fs').readFileSync(DIR+'/maintenance.html','utf8');
            const checks=[
              src.includes('id="settingsView"'), src.includes('id="normalView"'),
              src.includes('function showView(v)'),
              src.includes("$('settingsView').hidden = (v !== 'settings')"),
              src.includes("$('normalView').hidden = (v === 'settings')"),
              src.includes("e.target.closest('#projSetting')"),
              src.includes("M.call('set_settings', payload, true)"),
              src.includes("M.call('get_settings', {}, true)")
            ];
            console.log(checks.every(Boolean)?'OK':'FAIL '+JSON.stringify(checks));
        '''
        self.assertIn('OK', self.run_node(script))

    def test_demo_settings_roundtrip(self):
        """本地预览：设置写入后读回一致。"""
        script = self._env_setup() + '''
            (async()=>{
              const M=w.MW;
              await M.call('set_settings',{anniversary:{enabled:true,advance_days:[5,2],time:'07:30'}});
              const r=(await M.call('get_settings',{},true)).service_response;
              const a=r.anniversary;
              console.log(a.enabled&&a.time==='07:30'&&a.advance_days.join()==='5,2'?'OK':'FAIL '+JSON.stringify(a));
            })().catch(e=>console.log('ERR '+e.message));
        '''
        self.assertIn('OK', self.run_node(script))


    def test_push_form_roundtrip(self):
        """push 表单：custom 模式的提前天数/时间/星期可正确填充与读回。"""
        script = self._env_setup() + '''
            const M=w.MW;
            const els={
              xPushMode:{value:'custom',hidden:false,onchange:null},
              xPushCustom:{value:'',hidden:true,onchange:null},
              xPushDays:{value:'5,1',hidden:false,onchange:null},
              xPushTime:{value:'07:45',hidden:false,onchange:null},
              xPushWeekday:{value:'3',hidden:false,onchange:null}
            };
            doc.getElementById=function(id){return els[id]||null;};
            const got=M.readPushForm('x');
            const ok = got.mode==='custom' && got.advance_days.join()==='5,1' &&
                       got.time==='07:45' && got.weekday===3;
            M.fillPushForm('x',{mode:'off'});
            const ok2 = els.xPushMode.value==='off' && els.xPushCustom.hidden===true;
            console.log(ok&&ok2?'OK':'FAIL '+JSON.stringify(got));
        '''
        self.assertIn('OK', self.run_node(script))


    def test_swipe_direction_mapping_horizontal_only(self):
        """只左右翻月：左->下月，右->上月；垂直滑动不翻（交还页面滚动）。"""
        w = (FE / 'workday.html').read_text(encoding='utf-8')
        fn = w.split('function applySwipe(dx, dy) {')[1].split('\n  }')[0]
        js = 'const calls=[];'
        js += 'const prevMonth=()=>calls.push("prev");const nextMonth=()=>calls.push("next");'
        js += 'function applySwipe(dx, dy) {' + fn + '}'
        js += 'applySwipe(-80,10);applySwipe(80,-10);applySwipe(10,-80);applySwipe(-10,80);'
        js += 'console.log(calls.join(","));'
        out = self.run_node(js)
        self.assertEqual(out.strip(), 'next,prev')  # 两个垂直滑动不触发翻月

    def test_day_toggle_label_uses_classify(self):
        """菜单顶部按钮：上班->标为休息，休息->标为上班。"""
        w = (FE / 'workday.html').read_text(encoding='utf-8')
        self.assertIn("classify(M.dateOf(menuDate)).work", w)
        self.assertIn("curWork ? '标为休息' : '标为上班'", w)
        self.assertIn("classify(M.dateOf(key)).work ? 'rest' : 'work'", w)


    def test_item_disable_ui(self):
        """禁用勾选框、垫底排序、灰化标注、一键恢复。"""
        h = (FE / 'maintenance.html').read_text(encoding='utf-8')
        for token in ('id="itemDisabled"', "itemDisabled').checked",
                      "disabled: !!$('itemDisabled').checked", 'disabled: 4',
                      'st-disabled', 'disabled-badge', 'data-itemenable'):
            self.assertIn(token, h)


    def test_import_dry_run_replace_and_trash_roundtrip(self):
        """导入两步走：dry_run 只预览不写；replace 覆盖同名项目且旧项目进回收站，可恢复。"""
        script = self._env_setup() + """
            (async()=>{
              const M=w.MW;
              const seed=JSON.stringify({version:2,workday:{todos:[{id:'tz',date:'2026-01-01',text:'Z',done:false}]},
                maintenance:{projects:[{name:'公司车X',slug:'car',items:[{id:'ci1',name:'机油',interval_days:180}]}]}});
              const before=(await M.snapshot()).maintenance.projects.length;
              const dry=(await M.call('import_projects',{json:seed,dry_run:true},true)).service_response;
              const plan=dry.plan;
              const a = dry.dry_run===true && plan.mode==='merge' && plan.skip.length===1 &&
                        plan.add.length===0 && plan.workday_overwrite===true &&
                        (await M.snapshot()).maintenance.projects.length===before;
              const dry2=(await M.call('import_projects',{json:seed,dry_run:true,mode:'replace'},true)).service_response;
              const b = dry2.plan.replace.length===1 && dry2.plan.skip.length===0;
              const res=(await M.call('import_projects',{json:seed,mode:'replace'},true)).service_response;
              const s=await M.snapshot();
              const car=s.maintenance.projects.find(x=>x.slug==='car');
              const c = res.replaced.length===1 && res.added.length===0 && car.name==='公司车X' &&
                        s.workday.todos.some(t=>t.id==='tz');
              const trash=(await M.call('list_trash',{},true)).service_response.trash;
              const d = trash.length===1 && trash[0].slug==='car' && trash[0].items===3;
              await M.call('delete_project',{slug:'car'},true);
              const restored=(await M.call('restore_project',{slug:'car'},true)).service_response;
              const s2=await M.snapshot();
              const e = restored.restored==='car' && s2.maintenance.projects.some(x=>x.slug==='car');
              const f = (await M.call('list_trash',{},true)).service_response.trash.length===0;
              console.log([a,b,c,d,e,f].every(Boolean)?'OK':'FAIL '+JSON.stringify([a,b,c,d,e,f]));
            })().catch(e=>console.log('ERR '+e.message));
        """
        self.assertIn('OK', self.run_node(script))

    def test_import_rejects_invalid_fields(self):
        script = self._env_setup() + """
            (async()=>{
              const M=w.MW;
              const seed=JSON.stringify([{name:'坏车',slug:'bad_car',items:[{name:'x',interval_days:0}]}]);
              const r=(await M.call('import_projects',{json:seed},true)).service_response;
              const s=await M.snapshot();
              console.log(r.errors.length===1 && !s.maintenance.projects.some(x=>x.slug==='bad_car')?'OK':'FAIL');
            })().catch(e=>console.log('ERR '+e.message));
        """
        self.assertIn('OK', self.run_node(script))

    def test_replace_record_atomic(self):
        """整条替换记录：改备注/日期一次完成；entries 为空删除整条。"""
        script = self._env_setup() + """
            (async()=>{
              const M=w.MW;
              const s=await M.snapshot();
              const car=s.maintenance.projects.find(x=>x.slug==='car');
              const rec=car.history.find(r=>r.id==='hr1');
              const r1=(await M.call('replace_record',{slug:'car',record_id:'hr1',date:'2026-05-02',
                counter:60000,entries:[{item_id:'ci1',note:'改过'}]},true)).service_response;
              let p=(await M.snapshot()).maintenance.projects.find(x=>x.slug==='car');
              const a = r1.record_id==='hr1' && p.history.find(r=>r.id==='hr1').date==='2026-05-02' &&
                        p.history.find(r=>r.id==='hr1').entries[0].note==='改过';
              await M.call('replace_record',{slug:'car',record_id:'hr1',entries:[]},true);
              p=(await M.snapshot()).maintenance.projects.find(x=>x.slug==='car');
              const b = !p.history.some(r=>r.id==='hr1');
              let rejected=false;
              await M.call('replace_record',{slug:'car',record_id:'hr2',entries:[{item_id:'nope'}]},true)
                .then(()=>{},()=>{rejected=true;});
              console.log(a&&b&&rejected?'OK':'FAIL '+JSON.stringify([a,b,rejected]));
            })().catch(e=>console.log('ERR '+e.message));
        """
        self.assertIn('OK', self.run_node(script))

    def test_settings_token_masked_in_demo(self):
        """页面拿到的是打码 token；把打码值原样保存不会覆盖真实 token。"""
        script = self._env_setup() + """
            (async()=>{
              const M=w.MW;
              await M.call('set_settings',{magicpush:{url:'http://x',token:'abcdefgh1234',enabled:true}},true);
              const got=(await M.call('get_settings',{},true)).service_response;
              const a = got.magicpush.token==='****1234' && got.sent===undefined;
              await M.call('set_settings',{magicpush:{token:'****1234',url:'http://y'}},true);
              const st=(await M.call('get_settings',{},true)).service_response;
              const b = st.magicpush.url==='http://y' && st.magicpush.token==='****1234';
              console.log(a&&b?'OK':'FAIL '+JSON.stringify(st));
            })().catch(e=>console.log('ERR '+e.message));
        """
        self.assertIn('OK', self.run_node(script))

    def test_toast_and_loader_give_up_with_retry_button(self):
        """错误提示常驻并带 ×；加载重试用尽后停止，并给出「重新加载」按钮。"""
        script = self._env_setup(demo=False) + """
            const M=w.MW;
            const msgEl=doc.getElementById('msg');
            // 只让重试的定时器立即执行；提示条自动消失的定时器不执行
            sb.setTimeout=function(f,ms){ if(ms===2000) setTimeout(f,0); return 1; };
            M.isHA=function(){return true;};
            // 1) 普通错误：常驻、有关闭按钮、没有定时器
            M.toast('保存失败', true);
            const a = !msgEl.hidden && msgEl.innerHTML.indexOf('data-msg-close')>=0 && msgEl.innerHTML.indexOf('重新加载')<0;
            // 2) 可自动消失的错误（加载保护）
            M.toast('数据还在加载，请稍候', true, false);
            const b = msgEl.innerHTML.indexOf('data-msg-close')>=0;
            // 3) 加载失败 4 次（首次 + 3 次重试）后：停止重试，提示带重新加载
            let calls=0;
            M.snapshot=function(){calls++;return Promise.reject(new Error('boom'));};
            const ld=M.createLoader({validate:d=>!!d,onData:function(){},render:function(){}});
            return ld.load().then(function(){
              return new Promise(function(r){setTimeout(r,80);});   // 等 3 次重试跑完
            }).then(function(){
              const c = calls===4 && msgEl.innerHTML.indexOf('data-msg-retry')>=0 && msgEl.innerHTML.indexOf('boom')>=0;
              // 4) 点重新加载 -> location.reload
              let reloaded=false; w.location.reload=function(){reloaded=true;};
              msgEl.onclick({target:{getAttribute:function(k){return k==='data-msg-retry'?'':null;}}});
              console.log(a&&b&&c&&reloaded?'OK':'FAIL '+JSON.stringify([a,b,c,reloaded,calls]));
            });
        """
        self.assertIn('OK', self.run_node(script))

    def test_theme_follows_parent_ha_theme(self):
        """跟随 HA 主题深浅：父页面背景深 -> .dark，浅 -> .light。"""
        script = self._env_setup(demo=False) + """
            const M=w.MW;
            const toggles=[];
            const root={classList:{toggle:function(k,on){toggles.push(k+'='+on);}}};
            let bg='rgb(21, 23, 26)';
            w.parent={document:{documentElement:{},body:{}},
                      getComputedStyle:function(){return {getPropertyValue:function(){return bg;}};}};
            Object.defineProperty(sb,'document',{value:Object.assign({},doc,{documentElement:root}),configurable:true});
            M.start();
            bg='rgb(246, 247, 249)';
            M.start();
            console.log(toggles.join(',')==='dark=true,light=false,dark=false,light=true'?'OK':'FAIL '+toggles.join(','));
        """
        self.assertIn('OK', self.run_node(script))

    def test_third_stat_never_shows_maintenance_due(self):
        """A3：统计卡第三格只显示"距离下一个节假日/纪念日"，不再混用维护到期数。"""
        w = (FE / 'workday.html').read_text(encoding='utf-8')
        stats = w.split('function renderStats()')[1].split('function jumpToday()')[0]
        self.assertNotIn('due_total', stats)
        self.assertIn('暂无节假日或纪念日', stats)
        self.assertIn('>距离 - ', stats)

    def test_css_consolidated_no_dead_selectors(self):
        """A5：样式已合并去重，旧页面残留的选择器不再存在；日历格子禁用长按文本选择（B2）。"""
        css = (FE / 'shared.css').read_text(encoding='utf-8')
        for gone in ('.bar{', '.tabs{', '.form{', '.item{', '.logtable', '#overview',
                     '.proj-head', '.proj-title', '.action-row', '.rec-toggle', '.item-note{'):
            self.assertNotIn(gone, css, gone)
        self.assertEqual(css.count('.mt-side{width:100%'), 1)
        self.assertEqual(css.count('.rec-ent{display:'), 1)
        self.assertIn('-webkit-touch-callout:none', css)
        self.assertIn('user-select:none', css)
        self.assertLess(len(css), 27000, '合并后的样式应比原来 30KB 更精简')

    def test_import_modal_empty_and_two_step(self):
        """B3/D2：导入框默认为空；第一次点击只检查，预览后才出现模式选择与「确认导入」。"""
        m = (FE / 'maintenance.html').read_text(encoding='utf-8')
        self.assertIn('<textarea id="importText" rows="10" spellcheck="false" placeholder="在这里粘贴存档 JSON"></textarea>', m)
        self.assertIn('id="importModeBox" hidden', m)
        self.assertIn("$('importSave').textContent = '确认导入'", m)
        self.assertIn("$('importSave').textContent = '检查并导入'", m)

    def test_record_edit_uses_single_atomic_call(self):
        """B4：编辑/删除记录不再拆成多次 delete_record/update_record 链式调用。"""
        m = (FE / 'maintenance.html').read_text(encoding='utf-8')
        save = m.split('function saveRecForm()')[1].split('function deleteRec()')[0]
        self.assertIn("M.call('replace_record', data)", save)
        self.assertNotIn("M.call('delete_record'", save)
        self.assertNotIn("M.call('update_record'", m)
        dele = m.split('function deleteRec()')[1].split("$('projSide').onclick")[0]
        self.assertIn("M.call('replace_record'", dele)

    def test_trash_and_backup_hint_in_settings(self):
        """D1/D3/D4：设置页有回收站与自动备份说明；导出文件名带时分。"""
        m = (FE / 'maintenance.html').read_text(encoding='utf-8')
        self.assertIn('id="trashList"', m)
        self.assertIn("M.call('list_trash', {}, true)", m)
        self.assertIn("M.call('restore_project'", m)
        self.assertIn('workday_maintenance_backup', m)
        self.assertIn("pad(d.getHours()) + pad(d.getMinutes())", m)


    def test_conn_wait_polls_until_parent_ready(self):
        """手机 App 时序：父页面连接晚于 iframe 就绪时，读写要轮询等待而不是立即判死。"""
        script = self._env_setup(demo=False) + """
            (async()=>{
              const M=w.MW;
              M.setConnWait(5000);
              sb.setTimeout=setTimeout;   // 这个测试要真计时
              const mk=()=>({callWS:(m)=>Promise.resolve({service_response:{ok:true}})});
              let conn=null;
              w.parent={get hassConnection(){return conn;}};
              setTimeout(()=>{conn=Promise.resolve({auth:{},conn:mk()});},120);
              const t0=Date.now();
              const r=await M.call('get_settings',{},true).then(x=>x.ok===true,()=>null);
              console.log(r!==null && Date.now()-t0>=100 ? 'OK' : 'FAIL r='+JSON.stringify(r));
            })();
        """
        self.assertIn('OK', self.run_node(script))

if __name__ == '__main__':
    unittest.main()
