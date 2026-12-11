/* Examination Management Portal - Vue 3 (CDN build) single page app */
const charts = {};  // Chart.js instances kept outside Vue's reactivity

const TABS = {
  admin: ['dashboard', 'courses', 'exams', 'examiners', 'students', 'slots', 'bookings', 'search', 'profile'],
  examiner: ['dashboard', 'slots', 'evaluations', 'profile'],
  student: ['dashboard', 'exams', 'bookings', 'results', 'profile'],
};

Vue.createApp({
  data() {
    return {
      token: localStorage.getItem('emp_token'), user: null, mode: 'login', tab: 'dashboard',
      alert: { msg: '', type: 'success' },
      loginF: {}, regF: {}, profileF: {},
      types: ['Viva', 'Practical', 'Project Demo', 'Assessment'],
      statuses: ['Draft', 'Slot Creation', 'Booking Open', 'Closed', 'Completed'],
      // shared lists
      stats: null, dash: null, courses: [], exams: [], examiners: [], students: [], slots: [], bookings: [], results: [],
      filter: { q: '', type: '', status: '' }, q1: '',
      // admin forms
      courseF: { status: 'Active' }, examF: {}, examinerF: {}, sel: null, assignIds: [], rubrics: [], rubricF: {},
      slotEdit: null, resched: null, found: null,
      // examiner
      myExams: [], slotF: {}, evalSel: null, evalRubrics: [], evalF: { scores: {}, remarks: '' }, onlyPending: false,
      // student
      slotView: null,
      // notifications
      notes: [], showNotes: false, lastNote: null, timer: null,
    };
  },
  computed: {
    role() { return this.user ? this.user.role : ''; },
    tabs() { return TABS[this.role] || []; },
    unread() { return this.notes.filter(n => !n.is_read).length; },
  },
  async mounted() {
    if (this.token) {
      try { this.user = await this.api('GET', '/api/me'); this.start(); } catch (e) { this.logout(true); }
    }
  },
  methods: {
    // ---------- infrastructure ----------
    async api(method, url, body) {
      const o = { method, headers: {} };
      if (this.token) o.headers.Authorization = 'Bearer ' + this.token;
      if (body !== undefined) { o.headers['Content-Type'] = 'application/json'; o.body = JSON.stringify(body); }
      const r = await fetch(url, o);
      let data = {};
      try { data = await r.json(); } catch (e) { /* empty body */ }
      if (r.status === 401 && this.user) this.logout(true);
      if (!r.ok) throw new Error(data.error || 'Request failed (' + r.status + ')');
      return data;
    },
    // runs fn, shows success/error message; returns undefined on failure
    async act(fn, okMsg) {
      try { const r = await fn(); if (okMsg) this.flash(okMsg, 'success'); return r === undefined ? true : r; }
      catch (e) { this.flash(e.message, 'danger'); }
    },
    flash(msg, type) {
      this.alert = { msg, type: type || 'success' };
      clearTimeout(this._ft);
      this._ft = setTimeout(() => { this.alert.msg = ''; }, 6000);
    },
    async download(link, fallbackName) {
      const r = await fetch(link, { headers: { Authorization: 'Bearer ' + this.token } });
      if (!r.ok) return this.flash('Download failed', 'danger');
      const a = document.createElement('a');
      a.href = URL.createObjectURL(await r.blob());
      a.download = fallbackName || link.split('/').pop();
      a.click();
      URL.revokeObjectURL(a.href);
    },

    // ---------- auth ----------
    async login() {
      const r = await this.act(() => this.api('POST', '/api/auth/login', this.loginF));
      if (!r) return;
      this.token = r.token; localStorage.setItem('emp_token', r.token);
      this.user = r.user; this.loginF = {}; this.start();
    },
    async register() {
      const r = await this.act(() => this.api('POST', '/api/auth/register', this.regF), 'Registered successfully. Please log in.');
      if (r) { this.mode = 'login'; this.regF = {}; }
    },
    logout(expired) {
      clearInterval(this.timer);
      this.token = null; this.user = null; localStorage.removeItem('emp_token');
      this.notes = []; this.lastNote = null; this.showNotes = false;
      if (expired === true) this.flash('Please log in again', 'warning');
    },
    start() {
      this.profileF = { ...this.user };
      this.go('dashboard');
      this.poll();
      this.timer = setInterval(this.poll, 8000);
    },
    go(t) { this.tab = t; this.alert.msg = ''; this.load(); },

    // ---------- notifications ----------
    async poll() {
      if (!this.user) return;
      try {
        const list = await this.api('GET', '/api/notifications');
        const top = list.length ? Math.max(...list.map(n => n.id)) : 0;
        if (this.lastNote !== null) {
          const fresh = list.filter(n => n.id > this.lastNote && !n.is_read);
          if (fresh.length) { this.flash(fresh[0].message, 'info'); this.load(); }
        }
        this.lastNote = top; this.notes = list;
      } catch (e) { /* ignore transient errors */ }
    },
    async markRead() { await this.act(() => this.api('POST', '/api/notifications/read')); this.poll(); },

    // ---------- loading per tab ----------
    async load() {
      const k = this.role + ':' + this.tab;
      const a = {
        'admin:dashboard': async () => { this.stats = await this.api('GET', '/api/admin/stats'); this.drawCharts(); },
        'admin:courses': () => this.loadCourses(),
        'admin:exams': async () => { await Promise.all([this.loadCourses(), this.loadExaminers(), this.loadExams()]); },
        'admin:examiners': () => this.loadExaminers(),
        'admin:students': () => this.loadStudents(),
        'admin:slots': async () => { await this.loadExaminers(); await this.loadAdminSlots(); },
        'admin:bookings': () => this.loadAdminBookings(),
        'examiner:dashboard': async () => { this.dash = await this.api('GET', '/api/examiner/dashboard'); },
        'examiner:slots': async () => { this.myExams = (await this.api('GET', '/api/examiner/dashboard')).exams; await this.loadMySlots(); },
        'examiner:evaluations': () => this.loadEvalBookings(),
        'student:dashboard': async () => { this.dash = await this.api('GET', '/api/student/dashboard'); },
        'student:exams': async () => { await Promise.all([this.loadExams(), this.loadMyBookings()]); },
        'student:bookings': () => this.loadMyBookings(),
        'student:results': async () => { this.results = await this.api('GET', '/api/student/results'); },
      }[k];
      this.q1 = ''; this.found = null;
      if (a) await this.act(a);
    },
    qs(o) { return Object.entries(o).filter(([, v]) => v).map(([k, v]) => k + '=' + encodeURIComponent(v)).join('&'); },
    async loadCourses() { this.courses = await this.api('GET', '/api/courses'); },
    async loadExams() { this.exams = await this.act(() => this.api('GET', '/api/exams?' + this.qs(this.filter))) || []; },
    async loadExaminers() { this.examiners = await this.api('GET', '/api/admin/examiners?q=' + encodeURIComponent(this.q1)); },
    async loadStudents() { this.students = await this.api('GET', '/api/admin/students?q=' + encodeURIComponent(this.q1)); },
    async loadAdminSlots() { this.slots = await this.api('GET', '/api/admin/slots?q=' + encodeURIComponent(this.q1)); },
    async loadAdminBookings() { this.bookings = await this.api('GET', '/api/admin/bookings?q=' + encodeURIComponent(this.q1)); },
    async loadMySlots() { this.slots = await this.api('GET', '/api/examiner/slots'); },
    async loadEvalBookings() { this.bookings = await this.api('GET', '/api/examiner/bookings' + (this.onlyPending ? '?pending=1' : '')); },
    async loadMyBookings() { this.bookings = await this.api('GET', '/api/student/bookings'); },

    // ---------- admin: charts / report ----------
    drawCharts() {
      this.$nextTick(() => {
        const s = this.stats;
        const mk = (id, type, labels, data, label) => {
          const el = document.getElementById(id);
          if (!el || typeof Chart === 'undefined') return;
          if (charts[id]) charts[id].destroy();
          charts[id] = new Chart(el, { type, data: { labels, datasets: [{ label, data, backgroundColor: '#0d6efd', borderColor: '#0d6efd' }] },
            options: { plugins: { legend: { display: false } }, scales: { y: { beginAtZero: true, ticks: { precision: 0 } } } } });
        };
        mk('c1', 'bar', s.popular_exams.map(x => x.name), s.popular_exams.map(x => x.n), 'Bookings');
        mk('c2', 'bar', s.examiner_workload.map(x => x.name), s.examiner_workload.map(x => x.n), 'Students');
        const t = s.booking_trend.slice().reverse();
        mk('c3', 'line', t.map(x => x.d), t.map(x => x.n), 'Bookings');
      });
    },
    sendReport() { this.act(async () => this.flash((await this.api('POST', '/api/admin/report', {})).message)); },

    // ---------- admin: courses ----------
    async saveCourse() {
      const f = this.courseF;
      const ok = await this.act(() => f.id ? this.api('PUT', '/api/courses/' + f.id, f) : this.api('POST', '/api/courses', f), 'Course saved');
      if (ok) { this.courseF = { status: 'Active' }; this.loadCourses(); }
    },
    async delCourse(c) {
      if (confirm('Delete course ' + c.code + '?') && await this.act(() => this.api('DELETE', '/api/courses/' + c.id), 'Course deleted')) this.loadCourses();
    },

    // ---------- admin: examinations / rubrics ----------
    async saveExam() {
      const f = this.examF;
      const ok = await this.act(() => f.id ? this.api('PUT', '/api/exams/' + f.id, f) : this.api('POST', '/api/exams', f), 'Examination saved');
      if (ok) { this.examF = {}; this.loadExams(); }
    },
    async delExam(e) {
      if (confirm('Delete ' + e.name + '?') && await this.act(() => this.api('DELETE', '/api/exams/' + e.id), 'Examination deleted')) { this.sel = null; this.loadExams(); }
    },
    async manage(e) {
      this.sel = e; this.assignIds = [...e.examiner_ids]; this.rubricF = {};
      await this.act(async () => { this.rubrics = await this.api('GET', '/api/exams/' + e.id + '/rubrics'); });
    },
    async refreshSel() {
      await this.loadExams();
      this.sel = this.exams.find(x => x.id === this.sel.id) || null;
    },
    async setStatus(st) {
      if (await this.act(() => this.api('POST', '/api/exams/' + this.sel.id + '/status', { status: st }), 'Status set to ' + st)) this.refreshSel();
    },
    async publish() {
      if (confirm('Publish results to students?'))
        if (await this.act(async () => this.flash((await this.api('POST', '/api/exams/' + this.sel.id + '/publish')).message))) this.refreshSel();
    },
    async saveAssign() {
      if (await this.act(() => this.api('PUT', '/api/exams/' + this.sel.id + '/examiners', { examiner_ids: this.assignIds }), 'Examiners saved')) this.refreshSel();
    },
    async saveRubric() {
      const f = this.rubricF, id = this.sel.id;
      const ok = await this.act(() => f.id ? this.api('PUT', '/api/rubrics/' + f.id, f) : this.api('POST', '/api/exams/' + id + '/rubrics', f), 'Rubric saved');
      if (ok) { this.rubricF = {}; this.rubrics = await this.api('GET', '/api/exams/' + id + '/rubrics'); this.refreshSel(); }
    },
    async delRubric(r) {
      if (await this.act(() => this.api('DELETE', '/api/rubrics/' + r.id), 'Criterion removed')) {
        this.rubrics = await this.api('GET', '/api/exams/' + this.sel.id + '/rubrics'); this.refreshSel();
      }
    },

    // ---------- admin: examiners / students ----------
    async saveExaminer() {
      const f = this.examinerF;
      const ok = await this.act(() => f.id ? this.api('PUT', '/api/admin/examiners/' + f.id, f) : this.api('POST', '/api/admin/examiners', f), 'Examiner saved');
      if (ok) { this.examinerF = {}; this.loadExaminers(); }
    },
    async toggleUser(u, reload) {
      const st = u.status === 'Active' ? 'Inactive' : 'Active';
      if (await this.act(() => this.api('PUT', '/api/admin/users/' + u.id + '/status', { status: st }), u.name + ' is now ' + st)) reload();
    },

    // ---------- admin: slots / bookings / search ----------
    openSlotEdit(s) { this.slotEdit = { ...s }; },
    async saveSlotEdit() {
      if (await this.act(() => this.api('PUT', '/api/admin/slots/' + this.slotEdit.id, this.slotEdit), 'Slot updated')) { this.slotEdit = null; this.loadAdminSlots(); }
    },
    async openResched(b) {
      const slots = await this.act(() => this.api('GET', '/api/exams/' + b.exam_id + '/slots'));
      if (slots) this.resched = { booking: b, slots: slots.filter(s => s.id !== b.slot_id), slot_id: '' };
    },
    async moveBooking() {
      if (!this.resched.slot_id) return this.flash('Select a slot', 'warning');
      if (await this.act(() => this.api('PUT', '/api/admin/bookings/' + this.resched.booking.id, { slot_id: this.resched.slot_id }), 'Booking rescheduled')) { this.resched = null; this.loadAdminBookings(); }
    },
    async adminSearch() { this.found = await this.act(() => this.api('GET', '/api/admin/search?q=' + encodeURIComponent(this.q1))); },

    // ---------- examiner ----------
    async saveSlot() {
      const f = this.slotF;
      const ok = await this.act(() => f.id ? this.api('PUT', '/api/examiner/slots/' + f.id, f) : this.api('POST', '/api/examiner/slots', f), 'Slot saved');
      if (ok) { this.slotF = {}; this.loadMySlots(); }
    },
    async delSlot(s) {
      if (confirm('Remove this slot?') && await this.act(() => this.api('DELETE', '/api/examiner/slots/' + s.id), 'Slot removed')) this.loadMySlots();
    },
    async openEval(b) {
      const r = await this.act(() => this.api('GET', '/api/examiner/bookings/' + b.id + '/evaluation'));
      if (!r) return;
      this.evalSel = b; this.evalRubrics = r.rubrics;
      const scores = {}; r.rubrics.forEach(x => { scores[x.id] = x.marks === null ? '' : x.marks; });
      this.evalF = { scores, remarks: r.remarks || '' };
    },
    async submitEval() {
      const scores = this.evalRubrics.map(r => ({ rubric_id: r.id, marks: this.evalF.scores[r.id] }));
      const r = await this.act(() => this.api('POST', '/api/examiner/bookings/' + this.evalSel.id + '/evaluate', { scores, remarks: this.evalF.remarks }));
      if (r) { this.flash('Evaluation saved. Total: ' + r.total_marks); this.evalSel = null; this.loadEvalBookings(); }
    },
    async completeExam(e) {
      await this.act(async () => { this.flash((await this.api('POST', '/api/examiner/exams/' + e.id + '/complete')).message); this.load(); });
    },

    // ---------- student ----------
    bookedExam(eid) { return this.bookings.some(b => b.exam_id === eid && b.status !== 'Cancelled'); },
    async viewSlots(e) {
      const r = await this.act(async () => ({ exam: e, slots: await this.api('GET', '/api/exams/' + e.id + '/slots'), rubrics: await this.api('GET', '/api/exams/' + e.id + '/rubrics') }));
      if (r) this.slotView = r;
    },
    async book(s) {
      if (await this.act(() => this.api('POST', '/api/student/bookings', { slot_id: s.id }), 'Slot booked successfully')) {
        await this.loadMyBookings(); await this.loadExams(); this.viewSlots(this.slotView.exam);
      }
    },
    async cancel(b) {
      if (confirm('Cancel this booking?') && await this.act(() => this.api('DELETE', '/api/student/bookings/' + b.id), 'Booking cancelled')) this.loadMyBookings();
    },
    exportCsv() { this.act(async () => this.flash((await this.api('POST', '/api/student/export')).message, 'info')); },
    scorecard(r) {
      const rows = r.scores.map(s => '<tr><td>' + s.criterion + '</td><td>' + s.marks + ' / ' + s.max_marks + '</td></tr>').join('');
      const esc = t => String(t == null ? '' : t).replace(/[&<>]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c]));
      const html = '<html><body style="font-family:Arial"><h2>Scorecard</h2><p><b>' + esc(this.user.name) + '</b> (' + esc(this.user.email) + ')</p><p>' +
        esc(r.exam) + ' - ' + esc(r.course_name) + '</p><table border="1" cellpadding="6" cellspacing="0">' + rows + '</table><h3>Total: ' +
        r.total_marks + ' / ' + r.max_marks + '</h3><p>Examiner: ' + esc(r.examiner) + '<br>Remarks: ' + esc(r.remarks) + '</p></body></html>';
      const a = document.createElement('a');
      a.href = URL.createObjectURL(new Blob([html], { type: 'text/html' }));
      a.download = 'scorecard_' + r.exam_id + '.html'; a.click(); URL.revokeObjectURL(a.href);
    },

    // ---------- profile ----------
    async saveProfile() {
      const r = await this.act(() => this.api('PUT', '/api/me', this.profileF), 'Profile updated');
      if (r) { this.user = r; this.profileF = { ...r }; }
    },
  },
}).mount('#app');
