/**
 * 注册页（挂载在 v2 前端里，数据来自 reg-worker）
 *
 * 本文件独立于 index.js / index.html，升级 v2 时只需保留：
 *   1) index.html 里的一行 <script defer src="/register.js"></script>
 *   2) index.js 里 routes 的一行 /register
 *   3) index.js 里 adminNav 的一行导航项
 * 页面模板与样式都在这里，避免改动体积大的构建产物。
 */
(function () {
  const SESSION_KEY = "chatgpt2api_session";

  const PROVIDER_TYPES = [
    { value: "cloudflare_temp_email", label: "cloudflare_temp_email", fields: ["api_base", "admin_password", "domain", "subdomain", "email_prefix"] },
    { value: "cloudmail_gen", label: "cloudmail_gen", fields: ["api_base", "admin_email", "admin_password", "domain"] },
    { value: "tempmail_lol", label: "tempmail_lol", fields: ["api_base", "api_key", "domain", "subdomain", "email_prefix"] },
    { value: "moemail", label: "moemail", fields: ["api_base", "api_key", "domain"] },
    { value: "inbucket", label: "inbucket_mail", fields: ["api_base", "domain"] },
    { value: "yyds_mail", label: "yyds_mail", fields: ["api_base", "api_key", "domain", "subdomain", "email_prefix", "wildcard"] },
    { value: "ddg_mail", label: "ddg_mail（DDG + CF 中转）", fields: ["api_base", "admin_password", "ddg_token", "cf_inbox_jwt"] },
    { value: "duckmail", label: "duckmail", fields: ["api_base", "api_key", "domain"] },
    { value: "gptmail", label: "gptmail（未测试）", fields: ["api_base", "api_key", "domain"] },
    { value: "outlook_token", label: "outlook_token（Outlook 邮箱池）", fields: ["mode", "imap_host", "message_limit"] },
  ];

  const FIELD_META = {
    api_base: { label: "API Base", kind: "text", placeholder: "https://example.com" },
    api_key: { label: "API Key", kind: "text" },
    admin_email: { label: "管理员邮箱", kind: "text" },
    admin_password: { label: "Admin Password", kind: "text" },
    domain: { label: "域名（每行一个，留空用服务默认）", kind: "list" },
    subdomain: { label: "子域名（每行一个）", kind: "list" },
    email_prefix: { label: "邮箱前缀", kind: "text", placeholder: "留空随机" },
    wildcard: { label: "泛域名解析", kind: "bool" },
    cf_inbox_jwt: { label: "CF Inbox JWT", kind: "text" },
    ddg_token: { label: "DDG Token", kind: "text" },
    mode: { label: "读取方式", kind: "mode" },
    imap_host: { label: "IMAP Host", kind: "text", placeholder: "outlook.office365.com" },
    message_limit: { label: "单次读取邮件数", kind: "number" },
  };

  const TEMPLATE = `
<template id="page-register">
  <div class="page" x-data="register">
    <div class="page-head">
      <h1 class="title-page">注册</h1>
      <div class="row row-wrap">
        <span class="text-muted" x-show="sync.last_run" x-text="'上次同步 ' + sync.last_run"></span>
        <button type="button" class="btn btn-sm" :disabled="loading" @click="load()">
          <ui-icon name="refresh-cw" class="icon-sm" :class="{ spin: loading }"></ui-icon>刷新
        </button>
        <button type="button" class="btn btn-sm btn-primary" :disabled="!!busy || cfg.enabled" @click="act('start')">
          <ui-icon name="play" class="icon-sm"></ui-icon>启动注册
        </button>
        <button type="button" class="btn btn-sm" :disabled="!!busy || !cfg.enabled" @click="act('stop')">
          <ui-icon name="circle-stop" class="icon-sm"></ui-icon>停止
        </button>
        <button type="button" class="btn btn-sm" :disabled="!!busy" @click="act('sync')">
          <ui-icon name="plug-zap" class="icon-sm"></ui-icon>立即同步
        </button>
      </div>
    </div>

    <div class="vstack vstack-lg">
      <div role="alert" class="alert alert-error alert-soft" x-show="error" x-cloak>
        <ui-icon name="circle-x"></ui-icon><span x-text="error"></span>
      </div>

      <div class="grid grid-4">
        <div class="metric-tile">
          <div class="metric-label"><span>可用账号</span><ui-icon name="users-round" class="icon-sm"></ui-icon></div>
          <div class="metric-value" x-text="sync.v2_active ?? '-'"></div>
          <div class="metric-meta" x-text="'目标 ' + (cfg.target_available ?? '-') + ' 个'"></div>
        </div>
        <div class="metric-tile">
          <div class="metric-label"><span>剩余额度</span><ui-icon name="coins" class="icon-sm"></ui-icon></div>
          <div class="metric-value" x-text="sync.v2_quota ?? '-'"></div>
          <div class="metric-meta" x-text="'账号总数 ' + (sync.v2_total ?? '-') + ' 个'"></div>
        </div>
        <div class="metric-tile">
          <div class="metric-label"><span>注册成功</span><ui-icon name="circle-check" class="icon-sm"></ui-icon></div>
          <div class="metric-value" x-text="stats.success ?? 0"></div>
          <div class="metric-meta" x-text="'平均 ' + (stats.avg_seconds || 0) + ' 秒/个'"></div>
        </div>
        <div class="metric-tile">
          <div class="metric-label"><span>注册失败</span><ui-icon name="circle-x" class="icon-sm"></ui-icon></div>
          <div class="metric-value" x-text="stats.fail ?? 0"></div>
          <div class="metric-meta" x-text="'成功率 ' + (stats.success_rate || 0) + '%'"></div>
        </div>
      </div>

      <section class="panel">
        <div class="panel-head">
          <h2 class="title-section">注册策略</h2>
          <div class="row">
            <span class="badge" :class="cfg.enabled ? 'badge-success' : 'badge-neutral'" x-text="cfg.enabled ? '运行中' : '已停止'"></span>
            <button type="button" class="btn btn-sm btn-primary" :disabled="!!busy || !dirty" @click="saveStrategy()">保存</button>
          </div>
        </div>
        <div class="reg-form">
          <div class="reg-row">
            <div class="reg-text">
              <div class="reg-name">停止条件</div>
              <p class="reg-desc">按可用账号数、剩余额度，或固定注册总数决定何时停止。</p>
            </div>
            <ui-select x-model="form.mode" @change="dirty = true">
              <option value="available">可用账号数</option>
              <option value="quota">剩余额度</option>
              <option value="total">注册总数</option>
            </ui-select>
          </div>
          <div class="reg-row" x-show="form.mode === 'available'">
            <div class="reg-text">
              <div class="reg-name">目标可用账号</div>
              <p class="reg-desc">号池里正常状态的账号少于该数量时开始注册。</p>
            </div>
            <input class="input input-sm mono" type="number" min="1" x-model.number="form.target_available" @input="dirty = true">
          </div>
          <div class="reg-row" x-show="form.mode === 'quota'">
            <div class="reg-text">
              <div class="reg-name">目标剩余额度</div>
              <p class="reg-desc">号池剩余额度低于该数值时开始注册。</p>
            </div>
            <input class="input input-sm mono" type="number" min="1" x-model.number="form.target_quota" @input="dirty = true">
          </div>
          <div class="reg-row" x-show="form.mode === 'total'">
            <div class="reg-text">
              <div class="reg-name">注册总数</div>
              <p class="reg-desc">本次任务最多注册多少个账号。</p>
            </div>
            <input class="input input-sm mono" type="number" min="1" x-model.number="form.total" @input="dirty = true">
          </div>
          <div class="reg-row">
            <div class="reg-text">
              <div class="reg-name">并发线程</div>
              <p class="reg-desc">同时注册的线程数，过高容易被上游风控。</p>
            </div>
            <input class="input input-sm mono" type="number" min="1" max="10" x-model.number="form.threads" @input="dirty = true">
          </div>
          <div class="reg-row">
            <div class="reg-text">
              <div class="reg-name">检查间隔</div>
              <p class="reg-desc">每隔多少秒检查一次号池是否达到目标。</p>
            </div>
            <input class="input input-sm mono" type="number" min="10" x-model.number="form.check_interval" @input="dirty = true">
          </div>
        </div>
      </section>

      <section class="panel">
        <div class="panel-head">
          <h2 class="title-section">邮箱来源</h2>
          <div class="row">
            <span class="text-muted" x-show="cfg.enabled" x-cloak>运行中不可修改，请先停止</span>
            <button type="button" class="btn btn-sm" :disabled="cfg.enabled" @click="addProvider()">
              <ui-icon name="plus" class="icon-sm"></ui-icon>新增来源
            </button>
            <button type="button" class="btn btn-sm btn-primary" :disabled="!!busy || !mailDirty || cfg.enabled" @click="saveMail()">保存</button>
          </div>
        </div>

        <div class="reg-form">
          <div class="reg-row">
            <div class="reg-text">
              <div class="reg-name">邮箱服务 API 走注册代理</div>
              <p class="reg-desc">关闭后邮箱平台 API 直连，注册 OpenAI 的请求仍走注册代理。</p>
            </div>
            <input type="checkbox" class="toggle toggle-sm" x-model="mail.api_use_register_proxy" :disabled="cfg.enabled" @change="mailDirty = true">
          </div>
          <div class="reg-row">
            <div class="reg-text">
              <div class="reg-name">请求超时 / 等待验证码 / 轮询间隔（秒）</div>
              <p class="reg-desc">邮箱服务接口超时、等待验证码的最长时间、以及轮询验证码的间隔。</p>
            </div>
            <div class="reg-inline">
              <input class="input input-sm mono" type="number" min="5" x-model.number="mail.request_timeout" :disabled="cfg.enabled" @input="mailDirty = true">
              <input class="input input-sm mono" type="number" min="10" x-model.number="mail.wait_timeout" :disabled="cfg.enabled" @input="mailDirty = true">
              <input class="input input-sm mono" type="number" min="1" x-model.number="mail.wait_interval" :disabled="cfg.enabled" @input="mailDirty = true">
            </div>
          </div>
        </div>

        <div class="reg-providers">
          <template x-for="(provider, index) in (mail.providers || [])" :key="index">
            <article class="reg-provider" :class="{ 'is-on': provider.enable }">
              <header class="reg-provider-head">
                <label class="check-row">
                  <input type="checkbox" class="toggle toggle-sm" x-model="provider.enable" :disabled="cfg.enabled" @change="mailDirty = true">
                  <span x-text="provider.enable ? '已启用' : '已停用'"></span>
                </label>
                <div class="row">
                  <span class="reg-provider-type" x-text="provider.type"></span>
                  <button type="button" class="btn btn-ghost btn-sm btn-square" title="删除来源" :disabled="cfg.enabled || (mail.providers || []).length <= 1" @click="removeProvider(index)">
                    <ui-icon name="trash-2" class="icon-sm"></ui-icon>
                  </button>
                </div>
              </header>

              <div class="reg-grid">
                <label class="reg-cell">
                  <span class="field-label">类型</span>
                  <ui-select x-model="provider.type" :disabled="cfg.enabled" @change="changeType(index)">
                    <template x-for="option in types" :key="option.value">
                      <option :value="option.value" x-text="option.label"></option>
                    </template>
                  </ui-select>
                </label>

                <template x-for="key in fieldsOf(provider.type)" :key="key">
                  <label class="reg-cell" :class="{ 'reg-cell-wide': FIELD_META[key] && FIELD_META[key].kind === 'list' }">
                    <span class="field-label" x-text="FIELD_META[key] ? FIELD_META[key].label : key"></span>

                    <template x-if="FIELD_META[key] && FIELD_META[key].kind === 'list'">
                      <textarea class="input input-sm mono reg-textarea" rows="2"
                        :placeholder="FIELD_META[key].placeholder || ''"
                        :value="draftOf(index, key)"
                        :disabled="cfg.enabled"
                        @input="setDraft(index, key, $event.target.value)"></textarea>
                    </template>

                    <template x-if="FIELD_META[key] && FIELD_META[key].kind === 'bool'">
                      <input type="checkbox" class="toggle toggle-sm" x-model="provider[key]" :disabled="cfg.enabled" @change="mailDirty = true">
                    </template>

                    <template x-if="FIELD_META[key] && FIELD_META[key].kind === 'number'">
                      <input class="input input-sm mono" type="number" min="1" x-model.number="provider[key]" :disabled="cfg.enabled" @input="mailDirty = true">
                    </template>

                    <template x-if="FIELD_META[key] && FIELD_META[key].kind === 'mode'">
                      <ui-select x-model="provider[key]" :disabled="cfg.enabled" @change="mailDirty = true">
                        <option value="graph">Graph API</option>
                        <option value="imap">IMAP (XOAUTH2)</option>
                        <option value="auto">自动（Graph→IMAP）</option>
                      </ui-select>
                    </template>

                    <template x-if="FIELD_META[key] && (FIELD_META[key].kind === 'text' || FIELD_META[key].kind === 'password')">
                      <input class="input input-sm mono"
                        :placeholder="FIELD_META[key].placeholder || ''"
                        x-model="provider[key]"
                        :disabled="cfg.enabled"
                        @input="mailDirty = true">
                    </template>
                  </label>
                </template>
              </div>

              <div class="reg-outlook" x-show="provider.type === 'outlook_token'" x-cloak>
                <div class="reg-row reg-row-flat">
                  <div class="reg-text">
                    <div class="reg-name">邮箱池导入</div>
                    <p class="reg-desc">每行一个：邮箱----密码----client_id----refresh_token。已保存的凭据不会回显，此处仅用于新增或覆盖。</p>
                  </div>
                  <span class="text-muted" x-text="'已保存 ' + (provider.mailboxes_count || 0) + ' 个'"></span>
                </div>
                <textarea class="input input-sm mono reg-textarea reg-textarea-lg" rows="4"
                  :disabled="cfg.enabled"
                  placeholder="user@outlook.com----password----client-id----refresh-token"
                  x-model="provider.mailboxes"
                  @input="mailDirty = true"></textarea>

                <div class="reg-badges">
                  <span class="reg-badge">未使用 <b x-text="outlookStat(provider, 'unused')"></b></span>
                  <span class="reg-badge reg-badge-blue">占用中 <b x-text="outlookStat(provider, 'in_use')"></b></span>
                  <span class="reg-badge reg-badge-green">已用 <b x-text="outlookStat(provider, 'used')"></b></span>
                  <span class="reg-badge reg-badge-amber">token 失效 <b x-text="outlookStat(provider, 'token_invalid')"></b></span>
                  <span class="reg-badge reg-badge-red">失败 <b x-text="outlookStat(provider, 'failed')"></b></span>
                </div>

                <p class="reg-desc" x-show="(provider.mailboxes_preview || []).length">
                  已保存邮箱（脱敏）：<span x-text="(provider.mailboxes_preview || []).slice(0, 8).join('、')"></span>
                  <span x-show="(provider.mailboxes_preview || []).length > 8" x-text="' 等 ' + (provider.mailboxes_preview || []).length + ' 个'"></span>
                </p>

                <div class="row row-wrap">
                  <button type="button" class="btn btn-sm" :disabled="cfg.enabled || !!busy" @click="resetOutlook('failed')">清除失败/占用状态</button>
                  <button type="button" class="btn btn-sm" :disabled="cfg.enabled || !!busy" @click="resetOutlook('unused')">清空未使用</button>
                  <button type="button" class="btn btn-sm btn-error btn-soft" :disabled="cfg.enabled || !!busy" @click="resetOutlook('all')">重置全部状态</button>
                </div>
              </div>
            </article>
          </template>
        </div>
      </section>

      <section class="panel">
        <div class="panel-head">
          <h2 class="title-section">运行日志</h2>
          <span class="text-muted" x-text="logs.length + ' 条'"></span>
        </div>
        <div class="reg-log">
          <template x-for="(item, index) in logs" :key="index">
            <div class="reg-log-row">
              <span class="reg-log-time" x-text="(item.time || '').slice(11, 19)"></span>
              <span x-text="item.text"></span>
            </div>
          </template>
          <div class="text-muted" x-show="!logs.length">暂无日志</div>
        </div>
      </section>
    </div>
  </div>
</template>`;

  const STYLE = `
<style id="register-style">
.reg-form { padding: 4px 0 8px; }
.reg-row { display: flex; align-items: center; justify-content: space-between; gap: 16px; padding: 12px 18px; border-bottom: 1px solid var(--color-base-200, #e5e7eb); }
.reg-row:last-child { border-bottom: none; }
.reg-row .reg-text { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.reg-row .reg-name { font-size: 13px; font-weight: 500; }
.reg-row .reg-desc { font-size: 12px; opacity: .6; margin: 0; }
.reg-row > input:not([type="checkbox"]), .reg-row > ui-select { width: 180px; flex: none; }
.reg-row > input[type="checkbox"] { flex: none; margin: 0; }
.reg-inline { display: flex; gap: 8px; flex: none; }
.reg-inline .input { width: 92px; }

.reg-providers { display: flex; flex-direction: column; gap: 12px; padding: 4px 18px 18px; }
.reg-provider { border: 1px solid var(--color-base-200, #e5e7eb); border-radius: 12px; padding: 14px 16px; background: var(--color-base-100, #fff); }
.reg-provider.is-on { border-color: #a7f3d0; }
.reg-provider-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 12px; }
.reg-provider-type { font-size: 12px; opacity: .55; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
.reg-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.reg-cell { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.reg-cell-wide { grid-column: 1 / -1; }
.reg-textarea { width: 100%; height: auto; min-height: 56px; padding: 8px 10px; line-height: 1.6; resize: vertical; }
.reg-textarea-lg { min-height: 96px; margin: 0 0 10px; }

.reg-outlook { margin-top: 14px; padding-top: 6px; border-top: 1px dashed var(--color-base-200, #e5e7eb); }
.reg-row-flat { padding-left: 0; padding-right: 0; }
.reg-badges { display: flex; flex-wrap: wrap; gap: 6px; margin: 4px 0 10px; }
.reg-badge { font-size: 12px; padding: 2px 9px; border-radius: 999px; background: var(--color-base-200, #f1f2f4); }
.reg-badge b { font-weight: 600; }
.reg-badge-blue { background: #eff6ff; color: #1d4ed8; }
.reg-badge-green { background: #ecfdf5; color: #047857; }
.reg-badge-amber { background: #fffbeb; color: #b45309; }
.reg-badge-red { background: #fef2f2; color: #b91c1c; }

.reg-log { max-height: 420px; overflow: auto; padding: 8px 18px 16px; font-size: 12px; line-height: 1.9; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
.reg-log-row { display: flex; gap: 10px; }
.reg-log-time { opacity: .45; flex: none; }
@media (max-width: 720px) {
  .reg-row { flex-direction: column; align-items: stretch; }
  .reg-row > input, .reg-row > ui-select { width: 100%; }
  .reg-grid { grid-template-columns: minmax(0, 1fr); }
}
</style>`;

  function sessionKey() {
    try {
      return JSON.parse(localStorage.getItem(SESSION_KEY) || "{}").key || "";
    } catch {
      return "";
    }
  }

  async function call(path, options) {
    const { method = "GET", body } = options || {};
    const headers = { "Content-Type": "application/json" };
    const key = sessionKey();
    if (key) headers.Authorization = `Bearer ${key}`;
    const response = await fetch(`/reg-api/${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    });

    const text = await response.text();
    let data = null;
    try {
      data = text ? JSON.parse(text) : {};
    } catch {
      data = null;
    }

    // 反代没配好时，请求会落到 v2 的 SPA 兜底并返回 index.html
    if (data === null) {
      throw new Error(`当前域名没有配置 /reg-api 反代（返回了 HTML 而非 JSON，HTTP ${response.status}）`);
    }
    if (!response.ok) {
      const detail = typeof data.detail === "string" ? data.detail : data.detail?.error || "";
      throw new Error(detail || `请求失败（${response.status}）`);
    }
    return data;
  }

  if (!document.getElementById("register-style")) document.head.insertAdjacentHTML("beforeend", STYLE);
  if (!document.getElementById("page-register")) document.body.insertAdjacentHTML("beforeend", TEMPLATE);

  document.addEventListener("alpine:init", () => {
    window.Alpine.data("register", () => ({
      types: PROVIDER_TYPES,
      FIELD_META,
      cfg: {},
      stats: {},
      sync: {},
      logs: [],
      loading: true,
      busy: "",
      error: "",
      dirty: false,
      mailDirty: false,
      timer: null,
      drafts: {},
      form: { mode: "available", target_available: 3, target_quota: 25, total: 10, threads: 1, check_interval: 60 },
      mail: { providers: [] },

      init() {
        this.load();
        this.timer = setInterval(() => this.load(true), 5000);
      },

      destroy() {
        clearInterval(this.timer);
      },

      async load(silent) {
        if (!silent) this.loading = true;
        try {
          const [reg, sync] = await Promise.all([call("register"), call("sync")]);
          const data = reg.register || {};
          this.cfg = data;
          this.stats = data.stats || {};
          this.logs = (data.logs || []).slice(-200).reverse();
          this.sync = sync.sync || {};
          if (!this.dirty) {
            this.form = {
              mode: data.mode || "available",
              target_available: data.target_available ?? 3,
              target_quota: data.target_quota ?? 25,
              total: data.total ?? 10,
              threads: data.threads ?? 1,
              check_interval: data.check_interval ?? 60,
            };
          }
          if (!this.mailDirty) {
            const mail = data.mail || {};
            this.mail = { ...mail, providers: JSON.parse(JSON.stringify(mail.providers || [])) };
            this.drafts = {};
          }
          this.error = "";
        } catch (error) {
          this.error = error.message;
        } finally {
          this.loading = false;
        }
      },

      async act(name) {
        this.busy = name;
        try {
          const path = { start: "register/start", stop: "register/stop", reset: "register/reset", sync: "sync/run" }[name];
          await call(path, { method: "POST" });
          await this.load(true);
        } catch (error) {
          this.error = error.message;
        } finally {
          this.busy = "";
        }
      },

      async saveStrategy() {
        this.busy = "strategy";
        try {
          await call("register", { method: "POST", body: this.form });
          this.dirty = false;
          await this.load(true);
        } catch (error) {
          this.error = error.message;
        } finally {
          this.busy = "";
        }
      },

      async saveMail() {
        this.busy = "mail";
        try {
          this.applyDrafts();
          await call("register", { method: "POST", body: { mail: this.mail } });
          this.mailDirty = false;
          this.drafts = {};
          await this.load(true);
        } catch (error) {
          this.error = error.message;
        } finally {
          this.busy = "";
        }
      },

      async resetOutlook(scope) {
        const tips = {
          failed: "清除失败与占用中的标记，让这些邮箱可以重新参与注册？",
          unused: "从邮箱池中删除所有未使用的邮箱？此操作会移除已保存的凭据。",
          all: "重置整个邮箱池状态？所有邮箱都会被标记为可重新使用。",
        };
        if (!window.confirm(tips[scope] || "确定继续？")) return;
        this.busy = "outlook";
        try {
          await call("register/outlook-pool/reset", { method: "POST", body: { scope } });
          this.mailDirty = false;
          await this.load(true);
        } catch (error) {
          this.error = error.message;
        } finally {
          this.busy = "";
        }
      },

      fieldsOf(type) {
        const found = PROVIDER_TYPES.find((item) => item.value === type);
        return found ? found.fields : ["api_base"];
      },

      draftOf(index, key) {
        const draftKey = index + ":" + key;
        if (Object.prototype.hasOwnProperty.call(this.drafts, draftKey)) return this.drafts[draftKey];
        const provider = (this.mail.providers || [])[index];
        if (!provider) return "";
        const value = provider[key];
        if (Array.isArray(value)) return value.join("\n");
        return value == null ? "" : String(value);
      },

      setDraft(index, key, text) {
        this.drafts = { ...this.drafts, [index + ":" + key]: text };
        this.mailDirty = true;
      },

      applyDrafts() {
        Object.keys(this.drafts).forEach((draftKey) => {
          const [rawIndex, key] = draftKey.split(":");
          const index = Number(rawIndex);
          const provider = (this.mail.providers || [])[index];
          if (!provider) return;
          const items = String(this.drafts[draftKey])
            .split(/[\n,]/)
            .map((item) => item.trim())
            .filter(Boolean);
          provider[key] = typeof provider[key] === "string" ? items.join(",") : items;
        });
      },

      changeType(index) {
        const provider = (this.mail.providers || [])[index];
        if (!provider) return;
        if (provider.type === "outlook_token") {
          provider.mode = provider.mode || "graph";
          provider.imap_host = provider.imap_host || "outlook.office365.com";
          provider.message_limit = provider.message_limit || 10;
          provider.mailboxes = provider.mailboxes || "";
        }
        this.mailDirty = true;
      },

      addProvider() {
        if (!Array.isArray(this.mail.providers)) this.mail.providers = [];
        this.mail.providers.push({
          enable: false,
          type: "cloudflare_temp_email",
          api_base: "",
          admin_email: "",
          admin_password: "",
          domain: [],
          subdomain: [],
          email_prefix: "",
        });
        this.mailDirty = true;
      },

      removeProvider(index) {
        const providers = this.mail.providers || [];
        if (providers.length <= 1) return;
        providers.splice(index, 1);
        this.drafts = {};
        this.mailDirty = true;
      },

      outlookStat(provider, key) {
        const stats = provider.mailboxes_stats || {};
        return stats[key] ?? 0;
      },
    }));
  });
})();
