/* workday_maintenance 两页共用层：HA 连接、读写、变更订阅、提示条、主题同步、公共助手。
 *
 * 连接策略：面板是 HA 侧边栏里的 iframe，只认父页面的 hassConnection（{auth, conn}）。
 * 不再自己解析 localStorage / 刷新 token / 自建 WebSocket——那套逻辑脆弱且难维护，
 * 直接把页面地址复制到新标签页打开会提示"请从侧边栏打开"（这是有意的）。
 */
window.MW = (function () {
  'use strict';
  var DOMAIN = 'workday_maintenance';
  var EVENT = 'workday_maintenance_updated';
  var listeners = [], connSubscribed = false, connUnsub = null, closed = false, ready = false;

  function $(id) { return document.getElementById(id); }
  function esc(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }
  function isHA() {
    return location.protocol === 'http:' || location.protocol === 'https:';
  }
  // 从候选对象里取出"真正的" conn（带 callWS 的那个）。
  // HA 前端的 window.hassConnection 是 {auth, conn}；旧版是裸 conn；也可能是 Promise。
  function extractConn(v) {
    if (!v) return null;
    if (typeof v.callWS === 'function') return v;          // 已经是 conn
    if (v.conn && typeof v.conn.callWS === 'function') return v.conn;  // {auth, conn}
    return null;
  }
  function parentHassConn() {
    var cands = [];
    try { if (window.hassConnection) cands.push(window.hassConnection); } catch (e) {}
    try {
      if (window.parent && window.parent !== window && window.parent.hassConnection) {
        cands.push(window.parent.hassConnection);
      }
    } catch (e) {}
    if (!cands.length) return null;   // 没有候选时返回 null（保持"无父连接"语义）
    var tries = cands.map(function (c) {
      return Promise.resolve(c).then(extractConn).catch(function () { return null; });
    });
    return Promise.all(tries).then(function (list) {
      for (var i = 0; i < list.length; i++) if (list[i]) return list[i];
      return null;
    });
  }
  var NO_CONN = '未连接到 Home Assistant，请从侧边栏打开本页面';
  // 手机 App 里 HA 主页面建立连接比 iframe 慢：轮询等待，超时才判"未连接"。
  var connWaitMs = 15000;
  function setConnWait(ms) { connWaitMs = ms; }   // 测试用
  function waitForConn() {
    var deadline = Date.now() + connWaitMs;
    return new Promise(function (resolve, reject) {
      function attempt() {
        var connP = parentHassConn();
        if (!connP) return retry();
        connP.then(function (c) { c ? resolve(c) : retry(); }).catch(retry);
      }
      function retry() {
        if (Date.now() > deadline) { reject(new Error(NO_CONN)); return; }
        setTimeout(attempt, 500);
      }
      attempt();
    });
  }
  function requireConn() { return waitForConn(); }
  function unwrap(x) {
    if (x && typeof x === 'object' && !Array.isArray(x)) {
      if (x.service_response !== undefined) return x.service_response;
      if (x.response !== undefined) return x.response;
    }
    return x;
  }
  function callViaConn(c, service, data, wantResponse) {
    var msg = { type: 'call_service', domain: DOMAIN, service: service,
      service_data: data || {}, return_response: !!wantResponse };
    return c.callWS(msg).then(function (res) { return wantResponse ? unwrap(res) : res; });
  }
  function call(service, data, wantResponse) {
    return requireConn().then(function (c) {
      return callViaConn(c, service, data, wantResponse);
    });
  }
  function snapshot() {
    return requireConn().then(function (c) {
      return c.callWS({ type: 'workday_maintenance/snapshot' });
    });
  }
  function onUpdate(fn) { if (typeof fn === 'function') listeners.push(fn); }
  function broadcast(scope) {
    listeners.forEach(function (fn) { try { fn(scope); } catch (e) { console.warn(e); } });
  }
  function connect() {
    if (!isHA() || closed) return;
    if (connSubscribed) return;
    waitForConn().then(function (c) {
      if (closed || connSubscribed) return;
      connSubscribed = true;
      try {
        c.subscribeEvents(function (ev) {
          broadcast((ev && ev.data && ev.data.scope) || 'all');
        }, EVENT).then(function (unsub) { connUnsub = unsub; });
      } catch (e) {}
    }).catch(function () { /* 未在 HA 内打开：start() 已给出提示 */ });
  }
  // ── 提示条 ────────────────────────────────────────────────
  // 普通提示 2.5 秒自动消失；错误默认常驻，右侧 × 手动关闭；sticky=true 时附带「重新加载」。
  var toastTimer = null;
  function toast(text, isErr, opt) {
    var el = $('msg');
    if (toastTimer) { clearTimeout(toastTimer); toastTimer = null; }
    if (!el) return;
    var msg = text || '';
    var sticky = !!(isErr && opt !== false);   // opt === false 表示"错误但可自动消失"
    var withRetry = sticky && opt === true;
    el.innerHTML = msg
      ? '<span class="msg-text">' + esc(msg) + '</span>' +
        (withRetry ? '<button type="button" class="msg-btn" data-msg-retry>重新加载</button>' : '') +
        (isErr ? '<button type="button" class="msg-close" data-msg-close aria-label="关闭">×</button>' : '')
      : '';
    el.hidden = !msg;
    el.className = 'msg' + (isErr ? ' err' : '');
    el.onclick = function (e) {
      var t = e && e.target;
      if (!t || !t.getAttribute) return;
      if (t.getAttribute('data-msg-close') !== null) { toast(''); return; }
      if (t.getAttribute('data-msg-retry') !== null) location.reload();
    };
    if (msg && !sticky) {
      toastTimer = setTimeout(function () {
        el.innerHTML = ''; el.hidden = true; toastTimer = null;
      }, isErr ? 4000 : 2500);
    }
  }
  function setReady(value) {
    ready = !!value;
    if (ready) toast('');
  }
  function guard(e) {
    if (ready) return;
    var t = e.target;
    // 提示条里的按钮（重新加载 / 关闭）不受加载保护拦截。
    if (t && t.closest && t.closest('#msg')) return;
    e.preventDefault();
    e.stopPropagation();
    toast('数据还在加载，请稍候', true, false);
  }
  function installGuards() {
    document.addEventListener('click', guard, true);
    document.addEventListener('change', guard, true);
    document.addEventListener('keydown', guard, true);
    window.addEventListener('error', function (e) {
      toast('页面错误：' + (e.message || '未知错误'), true);
    });
    window.addEventListener('beforeunload', function () {
      closed = true;
      if (connUnsub) { try { connUnsub(); } catch (err) { } }
    });
  }
  // ── 主题同步：跟随 HA 当前主题的深浅，而不是只看系统设置 ──
  function isDarkColor(color) {
    var m = String(color || '').match(/rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)/);
    if (!m) return null;
    var l = (0.2126 * Number(m[1]) + 0.7152 * Number(m[2]) + 0.0722 * Number(m[3])) / 255;
    return l < 0.5;
  }
  function syncTheme() {
    if (!window.parent || window.parent === window) return;   // 本地预览：跟随系统
    try {
      var doc = window.parent.document, win = window.parent;
      var rootStyle = win.getComputedStyle(doc.documentElement);
      var bg = rootStyle.getPropertyValue('--primary-background-color') ||
               win.getComputedStyle(doc.body).backgroundColor;
      var dark = isDarkColor(bg);
      if (dark === null) return;
      document.documentElement.classList.toggle('dark', dark);
      document.documentElement.classList.toggle('light', !dark);
    } catch (e) { /* 取不到父页面主题：保持跟随系统 */ }
  }
  function watchTheme() {
    syncTheme();
    try {
      if (!window.parent || window.parent === window || typeof MutationObserver !== 'function') return;
      var target = window.parent.document.documentElement;
      new MutationObserver(syncTheme).observe(target, { attributes: true, attributeFilter: ['style', 'class'] });
    } catch (e) { /* 跨域等情况忽略 */ }
  }
  function today() {
    var d = new Date();
    return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
  }
  function dateOf(iso) { return new Date(iso + 'T00:00:00'); }
  function dayDiff(a, b) {
    return Math.round((dateOf(a) - dateOf(b)) / 86400000);
  }
  function start() {
    installGuards();
    watchTheme();
    if (!isHA()) { toast('预览模式 · 部署到 Home Assistant 后从侧边栏打开', true); return; }
    toast('正在加载数据…');
    connect();
  }
  // ---- 单条提醒规则编辑（纪念日/维护小项共用）----
  // prefix 如 "ann" / "item"，生成一组 id 为 {prefix}PushMode 等的表单元素。
  function pushFormHtml(prefix, showWeekday) {
    var wdRow = showWeekday
      ? '<div><label>每周</label><select id="' + prefix + 'PushWeekday">' +
        ['一','二','三','四','五','六','日'].map(function (d, i) {
          return '<option value="' + i + '">周' + d + '</option>';
        }).join('') + '</select></div>'
      : '';
    return '<div class="push-box" id="' + prefix + 'PushBox">' +
      '<div><label>提醒</label><select id="' + prefix + 'PushMode">' +
      '<option value="inherit">跟随全局默认</option>' +
      '<option value="custom">单独设置</option>' +
      '<option value="off">不提醒</option></select></div>' +
      '<div class="push-custom" id="' + prefix + 'PushCustom" hidden>' +
      '<div><label>提前天数</label><input id="' + prefix + 'PushDays" placeholder="7,3,1"></div>' +
      '<div><label>提醒时间</label><input type="time" id="' + prefix + 'PushTime" value="08:00"></div>' +
      wdRow + '</div></div>';
  }
  function bindPushForm(prefix) {
    var sel = $(prefix + 'PushMode');
    if (!sel) return;
    sel.onchange = function () {
      var box = $(prefix + 'PushCustom');
      if (box) box.hidden = sel.value !== 'custom';
    };
  }
  function fillPushForm(prefix, push) {
    var p = push || {}, mode = p.mode || 'inherit';
    var sel = $(prefix + 'PushMode'); if (sel) sel.value = mode;
    if ($(prefix + 'PushDays')) $(prefix + 'PushDays').value = (p.advance_days || []).join(',');
    if ($(prefix + 'PushTime')) $(prefix + 'PushTime').value = p.time || '08:00';
    if ($(prefix + 'PushWeekday') && p.weekday != null) $(prefix + 'PushWeekday').value = p.weekday;
    var box = $(prefix + 'PushCustom'); if (box) box.hidden = mode !== 'custom';
  }
  function readPushForm(prefix) {
    var sel = $(prefix + 'PushMode');
    var mode = sel ? sel.value : 'inherit';
    var out = { mode: mode };
    if (mode === 'custom') {
      var days = String(($(prefix + 'PushDays') || {}).value || '').split(',')
        .map(function (x) { return Number(String(x).trim()); })
        .filter(function (x) { return !isNaN(x) && x >= 0 && x <= 365; });
      out.advance_days = days;
      out.time = (($(prefix + 'PushTime') || {}).value || '08:00');
      if ($(prefix + 'PushWeekday')) out.weekday = Number($(prefix + 'PushWeekday').value);
    }
    return out;
  }

  // ---- 页面公共助手（workday / maintenance 共用，避免重复实现分叉）----

  // 日期输入框：点整行任意位置都能弹出系统日历（原生日历图标铺满 + showPicker 双保险）。
  function bindDateFields() {
    var list = document.querySelectorAll('input[type=date]');
    Array.prototype.forEach.call(list, function (el) {
      var row = el.parentNode, last = 0;
      if (row && row.classList) {
        row.classList.add('date-field');
        var lab = row.querySelector && row.querySelector('label');
        if (lab && el.id && !lab.htmlFor) lab.htmlFor = el.id;
      }
      if (row) row.addEventListener('click', function (e) {
        if (el.disabled || el.readOnly) return;
        var now = Date.now();
        if (now - last < 250) return;
        last = now;
        try {
          if (typeof el.showPicker === 'function') el.showPicker();
          else el.focus();
        } catch (err) { el.focus(); }
      });
    });
  }

  // 通用加载骨架：两页 load() 的 busy/snapshot/重试逻辑完全相同，业务差异用回调注入。
  // opts: { validate(d)->bool, onData(d), render() }
  // 失败自动重试 3 次；用尽后停止并给出常驻提示 + 「重新加载」按钮，不再静默卡在"正在加载"。
  function createLoader(opts) {
    var busy = false, retries = 0;
    function retryLoad() {
      if (retries >= 3) return;
      retries++;
      setTimeout(load, 2000);
    }
    function load() {
      // 走 MW 对象动态取方法，保证 demo-data.js 等覆盖层能生效（本地预览取虚拟数据）。
      var api = window.MW;
      if (busy || !api.isHA()) return Promise.resolve();
      busy = true;
      return api.snapshot().then(function (d) {
        if (!d || !opts.validate(d)) {
          throw new Error('快照格式异常：' + JSON.stringify(d).slice(0, 160));
        }
        retries = 0;
        opts.onData(d);
        api.setReady(true);
        opts.render();
      }).catch(function (e) {
        api.setReady(false);
        var err = (e && e.message) ? e.message : String(e);
        if (retries >= 3) {
          api.toast('加载失败：' + err, true, true);
          return;
        }
        api.toast('加载失败：' + err + '，自动重试中', true, false);
        retryLoad();
      }).finally(function () { busy = false; });
    }
    return { load: load, retryLoad: retryLoad };
  }

  // 二次确认删除：同一 key 连点两次才返回 true；reset() 供表单重置时清空。
  function createArmDel() {
    var pending = null;
    return {
      arm: function (key) {
        if (pending !== key) { pending = key; return false; }
        pending = null; return true;
      },
      peek: function (key) { return pending === key; },
      reset: function () { pending = null; }
    };
  }

  return {
    $: $, esc: esc, call: call, snapshot: snapshot, onUpdate: onUpdate,
    toast: toast, setReady: setReady, today: today, dateOf: dateOf,
    dayDiff: dayDiff, start: start, broadcast: broadcast, isHA: isHA,
    bindDateFields: bindDateFields, createLoader: createLoader, createArmDel: createArmDel,
    pushFormHtml: pushFormHtml, bindPushForm: bindPushForm,
    fillPushForm: fillPushForm, readPushForm: readPushForm,
    setConnWait: setConnWait
  };
})();
