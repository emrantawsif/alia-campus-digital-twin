/**
 * tasks.js - the nurse-in-the-loop approval card for medication, and the "Tasks & deliveries" card
 * (KPI strip, active / queued / recently completed tasks).
 *
 * Priorities follow the fleet manager (controllers/fleet_manager/tasks.py): 0 is the most urgent
 * (emergency kit), 1 medication, 2 meals / water / lab, 3 parcels / linen / supplies, 4 waste / mail.
 * The queue arrives sorted by (priority, age).
 */

import {
  h, byId, setText, setAttr, setClass, setHidden, isNum, num, fmt, fmtInt, fmtEta, humanize, floorShort, roomTitle, prettyLabel,
} from './util.js';
import { icon, taskIcon } from './icons.js';

const TASK_STATE = {
  queued: ['Queued', 'muted'], awaiting_approval: ['Needs approval', 'warn'], assigned: ['Assigned', 'accent'],
  to_pickup: ['To pickup', 'accent'], loading: ['Loading', 'teal'], to_dropoff: ['Delivering', 'accent'],
  unloading: ['Unloading', 'teal'], done: ['Done', 'ok'], failed: ['Failed', 'alarm'], cancelled: ['Cancelled', 'muted'],
};
const KIND_NAMES = {
  meal: 'Meal', meds: 'Medication', linen: 'Linen', parcel: 'Parcel', lab: 'Lab samples', water: 'Water',
  supplies: 'Care supplies', kit: 'Emergency kit', waste: 'Waste', item: 'Personal item', mail: 'Mail',
};
const PRIORITY = [
  ['Urgent', 'urgent'], ['High', 'high'], ['Normal', 'normal'], ['Low', 'low'], ['Lowest', 'low'],
];
/** How long a nurse decision may stay unconfirmed before the buttons come back with a warning. */
const DECISION_TIMEOUT_MS = 8000;

/** Keep `container`'s children in sync with `items` (create, update, reorder, remove) by key. */
function syncList(container, cache, items, key, create, update) {
  const seen = new Set();
  items.forEach((item, i) => {
    const k = key(item);
    seen.add(k);
    let node = cache.get(k);
    if (!node) {
      node = create(item);
      node.classList.add('is-new');
      setTimeout(() => node.classList.remove('is-new'), 1200);
      cache.set(k, node);
    }
    update(node, item);
    if (container.children[i] !== node) container.insertBefore(node, container.children[i] || null);
  });
  for (const [k, node] of cache) {
    if (!seen.has(k)) {
      node.remove();
      cache.delete(k);
    }
  }
}

export class TasksCard {
  constructor(ctx) {
    this.ctx = ctx;
    this.root = byId('card-tasks');
    this.counts = byId('tasks-counts');
    this.approvalCard = byId('card-approvals');
    this.approvalList = byId('approval-list');
    this.approvalCount = byId('approval-count');
    this.approvalCalm = byId('approval-calm');
    this.kpiEls = {};
    this.buildKpis();
    this.lists = {
      active: { el: byId('task-active'), cache: new Map(), count: byId('count-active'), empty: 'No deliveries on the way' },
      queue: { el: byId('task-queue'), cache: new Map(), count: byId('count-queue'), empty: 'Queue is empty' },
      done: { el: byId('task-done'), cache: new Map(), count: byId('count-done'), empty: 'Nothing completed yet' },
    };
    this.approvalCache = new Map();
    this.deciding = new Map(); // task id -> {action, until, label}
    this.pending = 0; // approvals waiting (read by the header attention pill)
  }

  buildKpis() {
    const host = byId('task-kpis');
    const defs = [
      ['deliveries', 'check', 'Deliveries today'], ['avg', 'timer', 'Avg delivery'], ['ontime', 'target', 'On time'],
      ['km', 'route', 'Driven'], ['trips', 'elevator', 'Elevator trips'], ['pending', 'nurse', 'Approvals'],
    ];
    for (const [key, ic, label] of defs) {
      const v = h('span', { class: 'kpi-v' });
      const u = h('span', { class: 'kpi-u' });
      const node = h('div', { class: 'kpi', 'data-key': key }, h('div', { class: 'kpi-k' }, icon(ic), h('span', { text: label })), h('div', { class: 'kpi-val' }, v, u));
      host.append(node);
      this.kpiEls[key] = { v, u, node };
    }
  }

  room(id) {
    return id ? this.ctx.rooms.get(id) : null;
  }

  /** "Apartment 2.2.02 · 2.OG" (falls back to the raw id for rooms the campus model does not know). */
  destText(t) {
    const room = this.room(t.dest);
    if (!room) return t.dest || '';
    return `${roomTitle(room)} · ${floorShort(room.floor)}`;
  }

  originText(t) {
    const room = this.room(t.origin);
    return room ? roomTitle(room) : t.origin || '';
  }

  label(t) {
    return t.label ? prettyLabel(t.label, this.ctx.rooms) : `${KIND_NAMES[t.kind] || humanize(t.kind)} #${t.id}`;
  }

  update(state) {
    const tk = state.tasks || {};
    const active = Array.isArray(tk.active) ? tk.active.filter((t) => t && t.id !== undefined) : [];
    const queue = Array.isArray(tk.queue) ? tk.queue.filter((t) => t && t.id !== undefined) : [];
    const done = Array.isArray(tk.done) ? tk.done.filter((t) => t && t.id !== undefined) : [];
    const needsApproval = (t) => t.needs_approval === true || t.state === 'awaiting_approval';
    const approvals = [...active, ...queue].filter(needsApproval);
    const nActive = active.filter((t) => !needsApproval(t)).length;
    const nQueued = queue.filter((t) => !needsApproval(t)).length;
    setText(this.counts, `${nActive} active · ${nQueued} queued`);

    // --- nurse approvals: their own pinned card at the top of the side panel
    this.pending = approvals.length;
    setHidden(this.approvalCard, approvals.length === 0);
    setHidden(this.approvalCalm, approvals.length > 0);
    setText(this.approvalCount, String(approvals.length));
    this.settleDecisions(new Set(approvals.map((t) => t.id)));
    syncList(this.approvalList, this.approvalCache, approvals, (t) => t.id, (t) => this.makeApproval(t), (node, t) => this.updateApproval(node, t));

    // --- KPIs
    const k = state.kpi || {};
    const put = (key, value, unit, tone) => {
      setText(this.kpiEls[key].v, value);
      setText(this.kpiEls[key].u, unit);
      setAttr(this.kpiEls[key].node, 'data-tone', tone || '');
    };
    put('deliveries', fmtInt(k.deliveries_today), '');
    put('avg', fmt(k.avg_delivery_min, 1), 'min');
    put('ontime', fmt(k.on_time_pct, 0), '%', isNum(k.on_time_pct) && k.on_time_pct < 90 ? 'warn' : '');
    put('km', fmt(k.distance_km, 1), 'km');
    put('trips', fmtInt(k.elevator_trips), '');
    const pending = num(k.approvals_pending, approvals.length);
    put('pending', fmtInt(pending), '', pending > 0 ? 'warn' : '');

    // --- lists (non-approval tasks; approvals already have their own card)
    const lists = {
      active: active.filter((t) => !needsApproval(t)),
      queue: queue.filter((t) => !needsApproval(t)),
      done, // the twin sends the 15 most recent, newest first: show them all (the list scrolls)
    };
    for (const [name, items] of Object.entries(lists)) {
      const L = this.lists[name];
      setText(L.count, String(items.length));
      syncList(L.el, L.cache, items, (t) => t.id, (t) => this.makeTask(t, name), (node, t) => this.updateTask(node, t, name));
      setAttr(L.el, 'data-empty', items.length ? '' : L.empty);
    }
  }

  /* -------------------------------------------------------------- approval rows */

  makeApproval(t) {
    const el = {};
    el.icon = h('span', { class: 'ap-ic' }, icon(taskIcon(t.kind)));
    el.title = h('div', { class: 'ap-title' });
    el.destText = h('span');
    el.dest = h('div', { class: 'ap-dest' }, icon('pin'), el.destText);
    el.sub = h('div', { class: 'ap-sub' });
    el.deny = h('button', { type: 'button', class: 'btn btn-deny' }, icon('close'), h('span', { text: 'Deny' }));
    el.approve = h('button', { type: 'button', class: 'btn btn-approve' }, icon('check'), h('span', { text: 'Approve' }));
    const node = h('div', { class: 'approval', role: 'group' },
      el.icon,
      h('div', { class: 'ap-main' }, el.title, el.dest, el.sub),
      h('div', { class: 'ap-actions' }, el.deny, el.approve));
    node._el = el;
    const decide = (action) => {
      const task = node._task || t;
      const label = this.label(task);
      this.deciding.set(t.id, { action, until: performance.now() + DECISION_TIMEOUT_MS, label });
      this.updateApproval(node, task);
      // the API only queues the command: say what was sent, the outcome is confirmed by the next snapshots
      this.ctx.command({ cmd: action, task: t.id },
        action === 'approve' ? `Approval sent · #${t.id}` : `Denial sent · #${t.id}`,
        `${label} · waiting for the twin to confirm`, 'info')
        .then((ok) => {
          if (!ok) this.deciding.delete(t.id);
          this.updateApproval(node, node._task || t);
        });
    };
    el.approve.addEventListener('click', () => decide('approve'));
    el.deny.addEventListener('click', () => decide('deny'));
    return node;
  }

  /** Confirm (task left the approval queue) or time out (still waiting) pending nurse decisions. */
  settleDecisions(waitingIds) {
    const now = performance.now();
    for (const [id, d] of this.deciding) {
      if (!waitingIds.has(id)) {
        this.deciding.delete(id);
        if (d.action === 'approve') this.ctx.toast(`#${id} released for delivery`, `${d.label}: the fleet manager assigns a robot`, 'ok');
        else this.ctx.toast(`#${id} cancelled`, `${d.label}: the medication stays in the pharmacy`, 'info');
      } else if (now > d.until) {
        this.deciding.delete(id);
        this.ctx.toast(`No confirmation for #${id}`, `The twin did not ${d.action} it yet: the task is still waiting for a nurse`, 'warn');
      }
    }
  }

  updateApproval(node, t) {
    node._task = t;
    const el = node._el;
    const label = this.label(t);
    setText(el.title, label);
    setAttr(el.title, 'title', label);
    setText(el.destText, this.destText(t) || 'Destination unknown');
    const bits = [`#${t.id}`];
    if (t.created) bits.push(`requested ${t.created}`);
    const origin = this.originText(t);
    if (origin) bits.push(`from ${origin}`);
    setText(el.sub, bits.join(' · '));
    const d = this.deciding.get(t.id);
    const busy = !!d;
    el.approve.disabled = busy;
    el.deny.disabled = busy;
    node.classList.toggle('is-busy', busy);
    setText(el.approve.querySelector('span'), busy && d.action === 'approve' ? 'Approving…' : 'Approve');
    setText(el.deny.querySelector('span'), busy && d.action === 'deny' ? 'Denying…' : 'Deny');
    setAttr(el.approve, 'aria-label', `Approve ${label}`);
    setAttr(el.deny, 'aria-label', `Deny ${label}`);
  }

  /* -------------------------------------------------------------- task rows */

  makeTask() {
    const el = {};
    el.icon = h('span', { class: 'tr-ic' });
    el.label = h('span', { class: 'tr-label' });
    el.meta = h('span', { class: 'tr-meta' });
    el.state = h('span', { class: 'badge' });
    el.right = h('span', { class: 'tr-right' });
    const node = h('div', { class: 'task-row' },
      el.icon, h('span', { class: 'tr-main' }, el.label, el.meta), h('span', { class: 'tr-side' }, el.state, el.right));
    node._el = el;
    return node;
  }

  updateTask(node, t, list) {
    const el = node._el;
    if (el.kind !== t.kind) {
      el.kind = t.kind;
      el.icon.replaceChildren(icon(taskIcon(t.kind)));
      el.icon.dataset.kind = t.kind || '';
    }
    const label = this.label(t);
    setText(el.label, label);
    setAttr(el.label, 'title', label);
    const meta = [];
    if (t.robot) meta.push(t.robot);
    const dest = this.destText(t);
    if (dest) meta.push(dest);
    if (list !== 'active' && t.created) meta.push(list === 'done' ? `from ${t.created}` : `since ${t.created}`);
    setText(el.meta, meta.join(' · '));
    const [txt, tone] = TASK_STATE[t.state] || [humanize(t.state), 'muted'];
    setClass(el.state, `badge tone-${tone}`);
    setText(el.state, txt);
    // priority: 0 = most urgent. Shown on queued rows (it explains the order); urgent tasks are marked everywhere
    const p = isNum(t.priority) ? Math.max(0, Math.round(t.priority)) : null;
    const [pName, pTone] = p !== null ? PRIORITY[Math.min(p, PRIORITY.length - 1)] : ['', ''];
    let right = '';
    if (list === 'active' && isNum(t.eta_s)) right = `ETA ${fmtEta(t.eta_s)}`;
    else if (list === 'queue' && p !== null) right = `P${p} ${pName}`;
    setText(el.right, right);
    setAttr(el.right, 'data-prio', list === 'queue' ? pTone : '');
    setAttr(el.right, 'title', list === 'queue' && p !== null ? `Priority ${p} (0 = most urgent, 4 = lowest)` : '');
    node.classList.toggle('is-urgent', p === 0 && list !== 'done');
  }
}
