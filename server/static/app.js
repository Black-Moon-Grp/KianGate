function app() {
  return {
    token: localStorage.getItem('kiangate_token') || '',
    tab: 'exits',
    toast: { show: false, message: '', type: 'success' },
    loginForm: { username: 'admin', password: '' },
    overview: { xray_running: false, public_host: '', total_exits: 0, enabled_exits: 0, total_clients: 0, active_clients: 0, total_traffic_bytes: 0 },
    exits: [],
    exitSearch: '',
    showAllExits: false,
    selectedExits: [],
    clients: [],
    importForm: { subscription_url: '', links_text: '' },
    clientForm: { username: '', quota_mb: 0, expires_in_days: 30 },
    settingsForm: { public_host: '' },
    pwForm: { current_password: '', new_password: '' },
    modal: { open: false, username: '', uuid: '', subUrl: '', qrUrl: '' },

    init() {
      if (this.token) this.refreshAll();
      setInterval(() => { if (this.token) { this.loadOverview(); this.loadClients(); } }, 10000);
    },

    notify(message, type = 'success') {
      this.toast = { show: true, message, type };
      setTimeout(() => { this.toast.show = false; }, 3500);
    },

    async api(path, opts = {}) {
      const headers = opts.headers || {};
      if (this.token) headers['Authorization'] = `Bearer ${this.token}`;
      if (opts.body) headers['Content-Type'] = 'application/json';
      const res = await fetch(path, { ...opts, headers });
      if (res.status === 401) { this.logout(); throw new Error('Session expired'); }
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: res.statusText }));
        let msg = 'Request failed';
        if (Array.isArray(err.detail)) msg = err.detail.map(e => `${(e.loc || []).slice(-1)[0]}: ${e.msg}`).join(', ');
        else if (typeof err.detail === 'string') msg = err.detail;
        throw new Error(msg);
      }
      return res;
    },

    async login() {
      try {
        const data = await (await fetch('/api/auth/login', {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(this.loginForm),
        })).json();
        if (!data.access_token) throw new Error(data.detail || 'Login failed');
        this.token = data.access_token;
        localStorage.setItem('kiangate_token', this.token);
        this.loginForm.password = '';
        await this.refreshAll();
      } catch (e) { this.notify(e.message, 'error'); }
    },

    logout() { this.token = ''; localStorage.removeItem('kiangate_token'); },

    async refreshAll() {
      await Promise.all([this.loadOverview(true), this.loadExits(), this.loadClients()]);
    },

    async loadOverview(sync = false) {
      try {
        this.overview = await (await this.api('/api/system/overview')).json();
        if (sync) this.settingsForm.public_host = this.overview.public_host;
      } catch {}
    },

    async loadExits() { try { this.exits = await (await this.api('/api/exits')).json(); } catch {} },
    async loadClients() { try { this.clients = await (await this.api('/api/clients')).json(); } catch {} },

    async importExits() {
      const cleanedLinks = (this.importForm.links_text || '')
        .split(/\r?\n/)
        .map(l => l.trim())
        .filter(Boolean)
        .join('\n');
      const subUrl = (this.importForm.subscription_url || '').trim();
      if (!cleanedLinks && !subUrl) {
        this.notify('Please enter at least one config link or subscription URL', 'error');
        return;
      }
      try {
        const res = await (await this.api('/api/exits/import', {
          method: 'POST',
          body: JSON.stringify({ links_text: cleanedLinks || null, subscription_url: subUrl || null }),
        })).json();
        this.importForm = { subscription_url: '', links_text: '' };
        this.notify(`Imported ${res.imported} exits (${res.skipped_duplicates} duplicates)`);
        await this.refreshAll();
      } catch (e) { this.notify(e.message, 'error'); }
    },

    async toggleExit(id) {
      try { await this.api(`/api/exits/${id}/toggle`, { method: 'PATCH' }); await this.refreshAll(); }
      catch (e) { this.notify(e.message, 'error'); }
    },

    async deleteExit(id) {
      try { await this.api(`/api/exits/${id}`, { method: 'DELETE' }); await this.refreshAll(); }
      catch (e) { this.notify(e.message, 'error'); }
    },

    filteredExits() {
      const q = (this.exitSearch || '').trim().toLowerCase();
      const list = q ? this.exits.filter(e => e.name.toLowerCase().includes(q) || e.protocol.toLowerCase().includes(q) || e.address.toLowerCase().includes(q)) : this.exits;
      return (this.showAllExits || q) ? list : list.slice(0, 100);
    },

    toggleSelectAllExits(checked) {
      this.selectedExits = checked ? this.filteredExits().map(e => String(e.id)) : [];
    },

    async bulkDeleteExits() {
      if (!this.selectedExits.length) return;
      if (!confirm(`Delete ${this.selectedExits.length} selected exits?`)) return;
      try {
        const res = await (await this.api('/api/exits/bulk-delete', {
          method: 'POST', body: JSON.stringify({ ids: this.selectedExits.map(Number) }),
        })).json();
        this.selectedExits = [];
        this.notify(`Deleted ${res.deleted} exits`);
        await this.refreshAll();
      } catch (e) { this.notify(e.message, 'error'); }
    },

    async deleteAllExits() {
      if (!confirm(`Delete ALL ${this.exits.length} exits from server?`)) return;
      try {
        const res = await (await this.api('/api/exits/all', { method: 'DELETE' })).json();
        this.selectedExits = [];
        this.notify(`Deleted ${res.deleted} exits`);
        await this.refreshAll();
      } catch (e) { this.notify(e.message, 'error'); }
    },

    async createClient() {
      try {
        const payload = {
          username: (this.clientForm.username || '').trim(),
          quota_mb: Number(this.clientForm.quota_mb) || 0,
          expires_in_days: this.clientForm.expires_in_days ? Number(this.clientForm.expires_in_days) : null,
        };
        const created = await (await this.api('/api/clients', { method: 'POST', body: JSON.stringify(payload) })).json();
        this.clientForm.username = '';
        this.notify('Client created & synced to all exits');
        if (created.client_token) {
          this.modal = { open: true, username: created.username, uuid: created.client_token };
        }
        await this.refreshAll();
      } catch (e) { this.notify(e.message, 'error'); }
    },

    async toggleClient(c) {
      try { await this.api(`/api/clients/${c.id}`, { method: 'PATCH', body: JSON.stringify({ enabled: !c.enabled }) }); await this.loadClients(); }
      catch (e) { this.notify(e.message, 'error'); }
    },

    async resetTraffic(id) {
      try { await this.api(`/api/clients/${id}`, { method: 'PATCH', body: JSON.stringify({ reset_traffic: true, enabled: true }) }); this.notify('Traffic reset'); await this.loadClients(); }
      catch (e) { this.notify(e.message, 'error'); }
    },

    async deleteClient(id) {
      try { await this.api(`/api/clients/${id}`, { method: 'DELETE' }); await this.refreshAll(); }
      catch (e) { this.notify(e.message, 'error'); }
    },

    async viewToken(c) {
      try {
        const res = await (await this.api(`/api/clients/${c.id}/token`)).json();
        this.modal = { open: true, username: res.username, uuid: res.client_token };
      } catch (e) { this.notify(e.message, 'error'); }
    },

    async regenerateToken(c) {
      try {
        const res = await (await this.api(`/api/clients/${c.id}/regenerate-token`, { method: 'POST' })).json();
        this.modal = { open: true, username: res.username, uuid: res.client_token };
      } catch (e) { this.notify(e.message, 'error'); }
    },

    copy(text) { navigator.clipboard.writeText(text || ''); this.notify('Copied'); },

    async saveSettings() {
      try { await this.api('/api/system/settings', { method: 'PATCH', body: JSON.stringify(this.settingsForm) }); this.notify('Saved'); await this.loadOverview(); }
      catch (e) { this.notify(e.message, 'error'); }
    },

    async changePassword() {
      try { await this.api('/api/auth/change-password', { method: 'POST', body: JSON.stringify(this.pwForm) }); this.pwForm = { current_password: '', new_password: '' }; this.notify('Password updated'); }
      catch (e) { this.notify(e.message, 'error'); }
    },

    formatMB(bytes) { return `${((bytes || 0) / (1024 * 1024)).toFixed(2)} MB`; },
    formatTime(iso) { try { return new Date(iso).toLocaleString(); } catch { return iso; } },
  };
}
