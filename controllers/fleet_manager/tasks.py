"""Tasks of the ALIA fleet and the campus schedule that creates them."""

import random

KIND_LABEL = {
    'meal': 'Meal', 'breakfast': 'Breakfast', 'lunch': 'Lunch', 'dinner': 'Dinner', 'meds': 'Medication',
    'linen': 'Clean linen', 'parcel': 'Parcel', 'lab': 'Lab samples', 'water': 'Water', 'supplies': 'Care supplies',
    'kit': 'Emergency kit', 'waste': 'Waste', 'item': 'Personal item', 'mail': 'Mail', 'coffee': 'Coffee & cake',
}
PRIORITY = {'kit': 0, 'meds': 1, 'meal': 2, 'water': 2, 'lab': 2, 'parcel': 3, 'linen': 3, 'supplies': 3,
            'waste': 4, 'item': 3, 'mail': 4}
LOAD_S = {'meal': 6.0, 'meds': 5.0, 'kit': 3.0, 'linen': 6.0, 'parcel': 4.0, 'lab': 4.0, 'water': 3.0}


class Task:
    _next = 1

    def __init__(self, kind, origin_node, dest_node, label, origin_room=None, dest_room=None, priority=None,
                 needs_approval=False, created='', created_sim=0.0, deadline_s=1800.0, payload=None, outdoor=False):
        self.id = Task._next
        Task._next += 1
        self.kind = kind
        self.origin_node = origin_node
        self.dest_node = dest_node
        self.origin = origin_room
        self.dest = dest_room
        self.label = label
        self.priority = PRIORITY.get(kind, 3) if priority is None else priority
        self.needs_approval = needs_approval
        self.state = 'awaiting_approval' if needs_approval else 'queued'
        self.created = created
        self.created_sim = created_sim
        self.deadline_sim = created_sim + deadline_s
        self.robot = None
        self.assigned_sim = None
        self.done_sim = None
        self.eta_s = None
        self.payload = payload or kind
        self.outdoor = outdoor
        self.attempts = 0
        self.chain = None   # task to create when this one is done (parcel: rover -> indoor robot)

    def to_dict(self):
        return dict(id=self.id, kind=self.kind, label=self.label, origin=self.origin, dest=self.dest, robot=self.robot,
                    state=self.state, priority=self.priority, created=self.created,
                    eta_s=None if self.eta_s is None else int(self.eta_s), needs_approval=self.needs_approval and
                    self.state == 'awaiting_approval')


class Schedule:
    """Creates tasks from the campus clock: meals, medication rounds, linen, lab samples, requests."""

    # (hour, name) events; each fires once per campus day
    EVENTS = [(7.25, 'breakfast'), (8.0, 'meds'), (9.25, 'lab'), (10.0, 'linen'), (11.75, 'lunch'),
              (13.0, 'meds'), (14.75, 'coffee'), (17.5, 'dinner'), (19.5, 'meds')]

    def __init__(self, campus, seed=11):
        self.c = campus
        self.rnd = random.Random(seed)
        self.done = set()
        self.day = None
        self.epoch = None
        self.next_request = None
        self.pois = campus.pois
        self.commons = sorted([r for r in campus.data['rooms'] if r['kind'] == 'common' and r['nav']],
                              key=lambda r: (r['floor'], r['id']))
        self.residents = [r for r in campus.data['rooms'] if r['kind'] in ('care', 'apartment', 'lab_apartment')
                          and r['nav']]
        self.nurse_rooms = [r for r in campus.data['rooms'] if r['kind'] == 'nurse' and r['nav']]
        self.utility = [r for r in campus.data['rooms'] if r['kind'] == 'wing_supply' and r['nav']]
        self.supply = [r for r in campus.data['rooms'] if r['kind'] in ('supply', 'wing_supply') and r['nav']]

    def room_label(self, rid):
        parts = rid.split('-')
        r = self.c.rooms.get(rid)
        if parts[0].startswith('W') and len(parts) == 3:
            if parts[2] == 'WK':
                return '%s kitchen, floor %s' % (parts[0], parts[1])       # "W1 kitchen, floor 0"
            what = {'care': 'room', 'apartment': 'apt.', 'lab_apartment': 'lab apt.',
                    'wing_supply': 'utility room'}.get(r['kind'] if r else None)
            if what:
                return '%s %s %s.%s' % (parts[0], what, parts[1], parts[2])  # "W3 apt. 2.01"
        return r['name_en'] if r else rid

    def _task(self, kind, origin_poi, dest_room, sim, clock, label=None, approval=False, deadline=1800.0):
        origin_node = self.pois.get(origin_poi) if isinstance(origin_poi, str) and origin_poi in self.pois else origin_poi
        origin_room = None
        if isinstance(origin_node, str):
            n = self.c.nav.nodes.get(origin_node)
            origin_room = n.get('room') if n else None
        dest = self.c.rooms[dest_room]
        lab = label or '%s to %s' % (KIND_LABEL.get(kind, kind.title()), self.room_label(dest_room))
        return Task(kind if kind not in ('breakfast', 'lunch', 'dinner', 'coffee') else 'meal', origin_node, dest['nav'],
                    lab, origin_room=origin_room, dest_room=dest_room, needs_approval=approval, created=clock,
                    created_sim=sim, deadline_s=deadline, payload=kind)

    def meals(self, name, sim, clock):
        word = {'breakfast': 'Breakfast', 'lunch': 'Lunch', 'dinner': 'Dinner', 'coffee': 'Coffee & cake',
                'meal': 'Meal'}[name]
        out = []
        for r in self.commons:
            out.append(self._task(name, 'kitchen', r['id'], sim, clock, label='%s for %s' % (word, self.room_label(r['id']))))
        return out

    def meds(self, sim, clock):
        out = []
        for r in self.nurse_rooms + self.utility:
            out.append(self._task('meds', 'pharmacy', r['id'], sim, clock, approval=True, deadline=2400.0))
        return out

    def linen(self, sim, clock):
        return [self._task('linen', 'laundry', r['id'], sim, clock) for r in self.supply]

    def lab(self, sim, clock):
        out = []
        for r in self.nurse_rooms:
            t = Task('lab', r['nav'], self.pois.get('lab'), 'Lab samples from %s' % r['name_en'], origin_room=r['id'],
                     dest_room=self.c.nav.nodes[self.pois['lab']].get('room') if self.pois.get('lab') else None,
                     created=clock, created_sim=sim, deadline_s=1800.0)
            out.append(t)
        return out

    def request(self, kind, room, sim, clock):
        origin = {'water': 'cafe', 'meal': 'kitchen', 'item': 'store', 'linen': 'laundry', 'supplies': 'store',
                  'parcel': 'reception', 'mail': 'reception', 'meds': 'pharmacy'}.get(kind, 'store')
        return self._task(kind, origin, room, sim, clock, approval=(kind == 'meds'))

    def update(self, hour, day, sim, clock, scale, epoch=None):
        """Return the tasks due now. ``epoch`` (from the twin's env) changes at every clock jump."""
        out = []
        if (day, epoch) != (self.day, self.epoch):
            # a new day, or the clock jumped (forward or back, also on the same date): start over like the
            # first day instead of releasing every round the jump passed over at once. On the same date the
            # rounds already sent up to the new time stay done (a short jump forward must not send one twice)
            kept = {e for e in self.done if e[0] <= hour} if day == self.day else set()
            self.day, self.epoch = day, epoch
            self.done = kept
            # events earlier than the current hour on the first day are skipped (no backlog at start)
            for h, name in self.EVENTS:
                if h < hour - 0.25:
                    self.done.add((h, name))
        for h, name in self.EVENTS:
            if (h, name) in self.done or hour < h:
                continue
            self.done.add((h, name))
            if name in ('breakfast', 'lunch', 'dinner', 'coffee'):
                out += self.meals(name, sim, clock)
            elif name == 'meds':
                out += self.meds(sim, clock)
            elif name == 'linen':
                out += self.linen(sim, clock)
            elif name == 'lab':
                out += self.lab(sim, clock)
        # resident requests from the bedside tablet between 08:00 and 21:00
        if 8.0 <= hour < 21.0:
            if self.next_request is None:
                self.next_request = sim + self.rnd.uniform(20.0, 60.0)
            if sim >= self.next_request:
                self.next_request = sim + self.rnd.uniform(35.0, 90.0) * max(0.5, min(2.0, 30.0 / max(1.0, scale)))
                r = self.rnd.choice(self.residents)
                kind = self.rnd.choice(['water', 'water', 'item', 'mail', 'supplies'])
                out.append(self.request(kind, r['id'], sim, clock))
        return out
