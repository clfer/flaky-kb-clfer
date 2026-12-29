// The Candidates site: reads data/*.json (written by `flaky_scan.py pages`) and fills index.html.
// Excerpts, test names and branch names come from upstream CI, so anyone can write them: they only ever go in textContent,
// and only https addresses become links.
'use strict';
(() => {
  const $ = (id) => document.getElementById(id);
  const BUILD = document.querySelector('meta[name="build"]').content;
  const REPO_KEY = 'flaky-candidates-repo';
  const CHUNK = 200; // list items added at a time
  const str = (v) => (v == null ? '' : String(v));
  const num = (v) => Number(v) || 0;
  const list = (v) => (Array.isArray(v) ? v : []);
  const okRepo = (s) => typeof s === 'string' && /^[\w.-]+\/[\w.-]+$/.test(s);
  const https = (u) => typeof u === 'string' && /^https:\/\//.test(u);
  const dirsOf = (x) => (list(x.dirs).length ? x.dirs : [str(x.dir)]);
  const utc = (v) => { const d = new Date(v); return isNaN(d) ? str(v) : d.toISOString().slice(0, 16).replace('T', ' ') + ' UTC'; };
  // A repository's short name: the owner is dropped when it repeats the name (acme/acme shows as acme).
  const repoLabel = (r) => { const [o, n] = str(r).split('/'); return !r ? '(no repository)' : n && o.toLowerCase() === n.toLowerCase() ? n : r; };
  // One color per repository of the site, the same whatever the menu shows: hues evenly spaced, given out in strides so that
  // names next to each other in the alphabet get distant ones. Every other hue has a deeper tint (style.css, .cd-repo).
  const colors = new Map();
  const setColors = (names) => {
    const n = names.length, gcd = (a, b) => (b ? gcd(b, a % b) : a);
    let stride = Math.max(1, Math.round(n * 0.4));
    while (gcd(n, stride) !== 1) stride++;
    [...names].sort().forEach((r, i) => { const at = (i * stride) % n; colors.set(r, { hue: Math.round((at * 360) / n), deep: at % 2 === 1 }); });
  };
  const repoChip = (el, r) => {
    const c = colors.get(r);
    el.textContent = repoLabel(r); el.classList.add('cd-chip');
    if (c) { el.classList.add('cd-repo'); el.classList.toggle('cd-deep', c.deep); el.style.setProperty('--hue', c.hue); }
    return el;
  };
  const link = (a, url, text) => { a.href = url; a.target = '_blank'; a.rel = 'noopener noreferrer'; a.textContent = text; a.hidden = false; return a; };
  const newLink = (url, text) => link(document.createElement('a'), url, text);

  // Text with its full references (owner/repo#123) linked. A bare #123 names no repository and stays text.
  const refText = (el, text) => {
    let at = 0;
    for (const m of text.matchAll(/(?<![\w./-])([\w.-]+\/[\w.-]+)#(\d+)\b/g)) {
      el.append(text.slice(at, m.index), newLink(`https://github.com/${m[1]}/issues/${m[2]}`, m[0]));
      at = m.index + m[0].length;
    }
    el.append(text.slice(at));
  };
  const setN = (box, n) => {
    box.querySelectorAll('[data-n]').forEach((b) => { b.textContent = n; });
    box.querySelectorAll('[data-one]').forEach((x) => { x.hidden = n !== 1; });
    box.querySelectorAll('[data-many]').forEach((x) => { x.hidden = n === 1; });
  };
  const clone = (id) => {
    const el = $(id).content.firstElementChild.cloneNode(true);
    return [el, (n) => el.querySelector(`[data-slot="${n}"]`)];
  };

  // ---- data
  const load = async (name) => {
    const r = await fetch(`data/${name}.json?v=${encodeURIComponent(BUILD)}`);
    if (!r.ok) throw new Error(`${name}.json: ${r.status}`);
    const d = await r.json();
    // A page and data of two deploys can meet in a cache.
    if (d.meta.commit !== BUILD) $('stale').hidden = false;
    return d;
  };
  let realsig = null; // the promise of realsig.json, asked for once
  // Its rows are one per repository and message: the tests of each, with what the row says for all of them.
  const testsOf = (g) => list(g.tests).map((t) => ({ ...t, repo: g.repo, msg: g.msg, jobs: list(t.jobs).map((j) => ({ excerpt: g.message, ...j })) }));
  const loadRealsig = () => { realsig = realsig || load('realsig').then((d) => d.rows.flatMap(testsOf)).catch((e) => { realsig = null; throw e; }); return realsig; };

  const byFailures = (a, b) => (num(b.occurrences) - num(a.occurrences)) || str(b.last_seen).localeCompare(str(a.last_seen));
  const CI_STATES = { torule: ['Needs a verdict', 'warn'], repeat: ['Failed again after a no', 'bad'], fix: ['Actionable', 'ok'], parked: ['Parked', 'muted'] };
  const ciLate = (c) => (c.group[0] === 'ci' && c.group[1] !== 'torule' && c.group[1] !== 'repeat' ? 1 : 0);
  const byCard = (a, b) => (ciLate(a) - ciLate(b)) || (num(b.failures) - num(a.failures)) || str(b.last_seen).localeCompare(str(a.last_seen));

  // Rows and cards per repository.
  const buildModel = (cand, oth, grp) => {
    const tpl = $('cd-groups-tpl').content;
    const known = new Set([...tpl.querySelectorAll('details.cd-sub')].map((d) => d.dataset.g + '/' + d.dataset.s));
    const cardG = new Set([...tpl.querySelectorAll('details.cd-g[data-cards]')].map((d) => d.dataset.g));
    // Card groups the page shows in folds, one per subgroup.
    const folded = new Set([...known].map((k) => k.split('/')[0]).filter((g) => cardG.has(g)));
    const recs = new Map(), repoOf = new Map(), repos = new Map(), unlisted = new Map();
    const all = [...cand.rows, ...oth.rows], real = list(oth.meta.realsig_by_repo);
    for (const r of all) {
      // A signature seen in several scan directories of one repository is one record, found from each of them.
      for (const d of dirsOf(r)) { recs.set(d + '\n' + r.test + '#' + r.sig, r); if (!repoOf.has(d)) repoOf.set(d, str(r.repo)); }
    }
    for (const x of real) for (const d of list(x.dirs)) if (!repoOf.has(d)) repoOf.set(d, str(x.repo));
    // Cards carry no repository: theirs is the one of their directories.
    const repoFor = (x) => (okRepo(x.repo) ? x.repo : dirsOf(x).map((d) => repoOf.get(d)).find(Boolean) || '');
    const of = (x) => { const k = repoFor(x); if (!repos.has(k)) repos.set(k, { buckets: new Map(), cards: new Map(), realsig: 0, realsigMsgs: 0 }); return repos.get(k); };
    const push = (m, k, v) => { if (!m.has(k)) m.set(k, []); m.get(k).push(v); };
    for (const r of all) {
      const [g, s] = [str(list(r.group)[0]), str(list(r.group)[1])];
      if (cardG.has(g)) { of(r); continue; } // shown in its card
      const k = g + '/' + s;
      if (!known.has(k)) unlisted.set(k, (unlisted.get(k) || 0) + 1);
      push(of(r).buckets, known.has(k) ? k : 'unlisted/', r);
    }
    for (const c of grp.rows) {
      const [g, s] = [str(list(c.group)[0]), str(list(c.group)[1])], k = folded.has(g) ? g + '/' + s : g;
      if (cardG.has(g) && (k === g || known.has(k))) push(of(c).cards, g, c); else unlisted.set('card ' + k, (unlisted.get('card ' + k) || 0) + 1);
    }
    for (const x of real) { const r = of({ repo: x.repo, dirs: x.dirs }); r.realsig += num(x.entries); r.realsigMsgs += num(x.messages); }
    return { recs, repoFor, repos, cardG, unlisted, realsigMsgs: num(oth.meta.realsig_messages) };
  };
  // The lists of the repositories shown, as one set, most failures first.
  const shownLists = (m, repo) => {
    const out = { buckets: new Map(), cards: new Map(), realsig: 0, realsigMsgs: 0 };
    const add = (to, from) => { for (const [k, l] of from) to.set(k, (to.get(k) || []).concat(l)); };
    for (const [k, rm] of m.repos) if (!repo || k === repo) { add(out.buckets, rm.buckets); add(out.cards, rm.cards); out.realsig += rm.realsig; out.realsigMsgs += rm.realsigMsgs; }
    if (!repo) out.realsigMsgs = m.realsigMsgs; // a message of two repositories is one
    for (const l of out.buckets.values()) l.sort(byFailures);
    for (const l of out.cards.values()) l.sort(byCard);
    return out;
  };
  const cardsOf = (rm, g, s) => (rm.cards.get(g) || []).filter((c) => !s || c.group[1] === s);
  const countOf = (m, rm, g, s) => {
    if (m.cardG.has(g)) return cardsOf(rm, g, s).length;
    if (g === 'others' && s === 'realsig') return rm.realsig;
    if (s) return (rm.buckets.get(g + '/' + s) || []).length;
    let n = g === 'others' ? rm.realsig : 0;
    for (const [k, l] of rm.buckets) if (k.startsWith(g + '/')) n += l.length;
    return n;
  };

  // The messages of a section of rows, as its list folds them (byMessage); a group: the sum of its sections.
  const messagesOf = (rm, g, s) => {
    if (g === 'others' && s === 'realsig') return rm.realsigMsgs;
    if (s) return new Set((rm.buckets.get(g + '/' + s) || []).map(msgKey)).size;
    let n = g === 'others' ? rm.realsigMsgs : 0;
    for (const k of rm.buckets.keys()) if (k.startsWith(g + '/')) n += messagesOf(rm, g, k.slice(g.length + 1));
    return n;
  };

  // ---- rows and cards
  const branches = (el, x) => {
    const n = num(x.branch_count);
    if (!n) return false;
    el.hidden = false; el.textContent = `${n} branch${n === 1 ? '' : 'es'}`;
    el.title = 'Distinct branches the failures came from (a pull request counts as its head branch)';
    return true;
  };
  const where = (el, x, m) => { repoChip(el, m.repoFor(x)); el.title = 'Scanned in ' + dirsOf(x).join(' + '); };
  // The pull request once it is open, the record's id before.
  const prLink = (a, ref) => {
    const pr = /^([\w.-]+\/[\w.-]+)#(\d+)$/.exec(str(ref));
    const mr = /^https:\/\/[\w.-]+\/([\w./-]+)\/-\/merge_requests\/(\d+)$/.exec(str(ref)); // a GitLab merge request
    if (mr) link(a, mr[0], `${mr[1]}!${mr[2]}`);
    else if (pr) link(a, `https://github.com/${pr[1]}/pull/${pr[2]}`, pr[0]);
    return Boolean(mr || pr);
  };
  const fixChip = (slot, x) => {
    if (!prLink(slot('pr'), x.pr) && x.board) { const b = slot('board'); b.hidden = false; b.textContent = x.board; b.title = 'Fix record'; }
  };
  const message = (r) => str((list(r.jobs).find((j) => str(j.excerpt).trim()) || {}).excerpt).trim();
  // What makes two messages the same: the scan's number for it (real bug signatures), else its text, numbers apart.
  const msgKey = (r) => ('msg' in r ? r.msg : message(r).replace(/\d+/g, '0'));

  const rowEl = (r, m) => {
    const [li, slot] = clone('cd-row-tpl');
    const t = str(r.test), i = t.lastIndexOf('::');
    slot('occ').textContent = num(r.occurrences);
    slot('method').textContent = i < 0 ? t : t.slice(i + 2);
    slot('cls').textContent = i < 0 ? '' : t.slice(0, i);
    where(slot('where'), r, m);
    branches(slot('branches'), r);
    fixChip(slot, r);
    slot('hold').hidden = !r.hold;
    if (okRepo(r.repo) && (num(r.fixed_pr) ? r.pr !== `${r.repo}#${r.fixed_pr}` : https(r.fixed_commit))) {
      const a = slot('fixedpr'); slot('fixedby').hidden = false;
      // `fixed_url` is there for a GitLab project only; empty, the number has no address.
      const url = !num(r.fixed_pr) ? r.fixed_commit : 'fixed_url' in r ? r.fixed_url : `https://github.com/${r.repo}/pull/${num(r.fixed_pr)}`;
      const text = num(r.fixed_pr) ? `${r.repo}#${num(r.fixed_pr)}` : `${r.repo}@${url.split('/').pop().slice(0, 10)}`;
      if (https(url)) link(a, url, text); else a.textContent = text;
    }
    if (prLink(slot('theirpr'), r.other_pr)) slot('theirs').hidden = false;
    slot('last').textContent = str(r.last_seen);
    if (r.first_seen && r.first_seen !== r.last_seen) { slot('firstwrap').hidden = false; slot('first').textContent = r.first_seen; }
    slot('state').textContent = [r.class, r.status].filter(Boolean).join(' · ') + (r.inherited ? ` (decided in ${r.inherited})` : '');
    const sug = list(r.suggested).filter((s) => s && s.rule);
    if (sug.length) {
      const chip = slot('suggested'); chip.hidden = false;
      chip.textContent = 'suggested real: ' + sug.map((s) => 'rule ' + s.rule).join(' + ');
      chip.title = sug.map((s) => `rule ${s.rule}: ${str(s.evidence)}`).join('\n');
    }
    slot('sig').textContent = str(r.sig); slot('sig').title = 'Failure signature';
    refText(slot('ex'), str(r.notes).trim() || message(r) || str(r.reason).trim());
    const jobs = list(r.jobs);
    if (jobs.length) {
      slot('jobswrap').hidden = false;
      slot('njobs').textContent = jobs.length < num(r.occurrences) ? `${jobs.length} of ${num(r.occurrences)}` : jobs.length;
      slot('jobswrap').addEventListener('toggle', () => {
        for (const j of jobs) {
          const item = document.createElement('li');
          item.append(`${str(j.date)} · ${str(j.branch)} · `, https(j.url) ? newLink(j.url, str(j.job) || j.url) : str(j.job));
          if (str(j.excerpt).trim()) { const ex = document.createElement('div'); ex.className = 'cd-jex'; ex.textContent = j.excerpt.trim(); item.append(ex); }
          slot('jobs').append(item);
        }
      }, { once: true });
    }
    return li;
  };

  // Distinct workflow runs behind a card's failures; `more` when a member does not list all its failed jobs.
  const runsOf = (recs) => {
    const runs = new Set();
    let more = false;
    for (const r of recs) {
      const jobs = list(r && r.jobs);
      if (!r || jobs.length < num(r.occurrences)) more = true;
      for (const j of jobs) { const x = /\/runs\/(\d+)/.exec(str(j.url)); if (x) runs.add(x[1]); else more = true; }
    }
    return runs.size ? `${more ? 'at least ' : ''}${runs.size} run${runs.size === 1 ? '' : 's'}` : '';
  };
  const copy = async (btn, text) => {
    const label = 'Copy prompt';
    try { await navigator.clipboard.writeText(text); btn.textContent = 'Copied'; setTimeout(() => { btn.textContent = label; }, 1500); }
    catch (e) { const s = getSelection(); s.selectAllChildren(btn.closest('[data-slot="promptwrap"]').querySelector('pre')); btn.textContent = 'Selected: copy it with your keyboard'; }
  };
  const openCards = new Set();
  const cardEl = (c, m) => {
    const [det, slot] = clone('cd-card-tpl');
    const id = str(c.card_id), members = list(c.members);
    const recOf = (k) => dirsOf(c).map((d) => m.recs.get(d + '\n' + k)).find(Boolean) || null;
    const show = (wrap) => { slot(wrap).hidden = false; };
    fixChip(slot, c);
    const first = members.length ? recOf(members[0]) : null;
    slot('title').textContent = str(c.title) || (first ? first.test.split('::').pop() : id);
    setN(slot('failures'), num(c.failures));
    // `open_tests`: on the card of a fix record, whose tests can be part open, part done.
    const nTests = num(c.entries), open = num(c.open_tests);
    slot('entries').textContent = `${open && open < nTests ? `${open} of ` : ''}${nTests} test${nTests === 1 ? '' : 's'}${open && open < nTests ? ' open' : ''}`;
    slot('last').textContent = str(c.last_seen);
    where(slot('where'), c, m);
    if (c.type !== 'branch' && branches(slot('branches'), c)) show('brwrap');
    const runs = runsOf(members.map(recOf));
    if (runs) { show('runswrap'); slot('runs').textContent = runs; }
    // A branch that stays red: its card counts red runs, and says since when.
    const red = c.type === 'branch' && c.lead;
    if (red) {
      const green = red.last_green || {}, url = `https://github.com/${str(c.repo)}/actions/runs/${num(green.run)}`;
      show('redwrap'); show('runword'); slot('failword').hidden = true;
      slot('redbranch').textContent = str(red.branch); slot('redflow').textContent = str(red.workflow);
      slot('redsince').textContent = str(red.since); slot('redlast').textContent = str(red.last_run);
      if (num(green.run) && okRepo(c.repo)) slot('redgreen').append(newLink(url, str(green.date))); else slot('redgreen').textContent = 'not in the scan';
    }
    if (prLink(slot('theirpr'), c.other_pr)) show('theirs');
    refText(slot('mech'), ({ read: 'Read in the code: ', likely: 'Likely: ', guess: 'A guess: ' }[c.confidence] || '') + str(c.mechanism));
    const [g, state] = c.group, ty = slot('type');
    if (g === 'ci' && CI_STATES[state]) { ty.hidden = false; [ty.textContent, ty.dataset.tone] = CI_STATES[state]; }
    else if (red && g === 'branch' && c.hold) { ty.hidden = false; ty.textContent = 'On hold'; ty.dataset.tone = 'muted'; }
    else if (red && g === 'branch' && c.state === 'already-open') { ty.hidden = false; ty.textContent = 'Open elsewhere'; ty.dataset.tone = 'info'; }
    else if (c.ended) { ty.hidden = false; ty.textContent = `Record to ${c.ended}`; ty.dataset.tone = 'warn'; }
    else if (c.type === 'state-leak') { ty.hidden = false; ty.textContent = 'State leak'; ty.dataset.tone = 'info'; }
    // The body is built when the card is first opened.
    let filled = false;
    const fill = () => {
      if (filled || !det.open) return;
      filled = true;
      if (g === 'ci' && c.actionable) {
        show('verdictwrap');
        refText(slot('verdict'), `${c.actionable === 'yes' ? 'Actionable' : 'Not actionable'}, by ${str(c.actionable_by)} on ${str(c.actionable_on)}: ${str(c.actionable_why)}`);
      }
      if (list(c.evidence).length) { show('evwrap'); for (const x of c.evidence) { const li = document.createElement('li'); refText(li, str(x)); slot('ev').append(li); } }
      if (str(c.fix_idea).trim()) { show('fixwrap'); refText(slot('fix'), c.fix_idea); }
      const ticket = str(c.ticket).trim();
      if (ticket && ticket !== 'none') { show('ticketwrap'); if (https(ticket)) slot('ticket').append(newLink(ticket, ticket)); else refText(slot('ticket'), ticket); }
      if (str(c.prompt).trim()) { show('promptwrap'); slot('prompt').textContent = c.prompt; slot('copy').onclick = () => copy(slot('copy'), c.prompt); }
      const pairs = members.map((k) => [k, recOf(k)]).sort((a, b) => (a[1] && b[1] ? (a[1].done ? 1 : 0) - (b[1].done ? 1 : 0) || byFailures(a[1], b[1]) : a[1] ? -1 : b[1] ? 1 : 0));
      for (const [k, r] of pairs) {
        if (r) { slot('members').append(rowEl(r, m)); continue; }
        const li = document.createElement('li'); li.className = 'cd-row cd-test'; li.textContent = k; slot('members').append(li);
      }
    };
    det.open = openCards.has(id);
    det.addEventListener('toggle', (e) => { if (e.target !== det) return; if (det.open) openCards.add(id); else openCards.delete(id); fill(); });
    fill();
    return det;
  };

  // ---- lists
  // Adds the items CHUNK at a time: a list can hold thousands.
  const fillList = (ul, makers) => {
    let at = 0;
    const more = document.createElement('li'); more.className = 'cd-more';
    const b = document.createElement('button'); b.type = 'button'; b.className = 'cd-btn'; more.append(b);
    const next = () => {
      more.remove();
      ul.append(...makers.slice(at, at + CHUNK).map((f) => f()));
      at += CHUNK;
      if (at < makers.length) { b.textContent = `Show more (${makers.length - at} left)`; ul.append(more); }
    };
    b.onclick = next;
    next();
  };
  // Rows that fail with the same message (numbers apart) fold together, most failures first; a message of one row stays a row.
  const byMessage = (rows, m) => {
    const by = new Map();
    for (const r of rows) { const k = msgKey(r); if (!by.has(k)) by.set(k, []); by.get(k).push(r); }
    const sum = (l) => l.reduce((t, r) => t + num(r.occurrences), 0);
    return [...by.values()].map((l) => [sum(l), l]).sort((a, b) => b[0] - a[0]).map(([n, l]) => () => {
      if (l.length === 1) return rowEl(l[0], m);
      const [li, slot] = clone('cd-msg-tpl');
      slot('tests').textContent = l.length; slot('failures').textContent = n;
      slot('message').textContent = message(l[0]) || 'No message captured';
      li.firstElementChild.addEventListener('toggle', () => fillList(slot('rows'), l.map((r) => () => rowEl(r, m))), { once: true });
      return li;
    });
  };
  const openGroups = new Map(); // open state of the groups, kept when the repository changes
  const keep = (det, key) => {
    if (openGroups.has(key)) det.open = openGroups.get(key);
    det.addEventListener('toggle', (e) => { if (e.target === det) openGroups.set(key, det.open); });
  };
  const allOpen = (d) => { for (let x = d; x; x = x.parentElement && x.parentElement.closest('details')) if (!x.open) return false; return true; };

  const groupsEl = (m, repo) => {
    const rm = shownLists(m, repo), root = $('cd-groups-tpl').content.firstElementChild.cloneNode(true), fills = [];
    root.querySelectorAll('details.cd-g, details.cd-sub').forEach((d) => {
      const { g, s } = d.dataset, n = countOf(m, rm, g, s), cards = cardsOf(rm, g, s);
      d.hidden = !n;
      keep(d, g + '|' + (s || ''));
      d.querySelectorAll(':scope > summary .cd-n').forEach((box) => setN(box, box.dataset.nOf === 'entries' ? cards.reduce((t, c) => t + num(c.entries), 0) : box.dataset.nOf === 'messages' ? messagesOf(rm, g, s) : n));
      // Causes that failed once go to the group's fold, when it has one.
      const fold = d.querySelector(':scope > details.cd-one'), once = fold ? cards.filter((c) => num(c.failures) < 2) : [];
      const put = (box, l) => { let done = false; fills.push(() => { if (done || !allOpen(box.closest('details'))) return; done = true; box.append(...l.map((c) => cardEl(c, m))); }); };
      d.querySelectorAll(':scope > div[data-cards]').forEach((box) => put(box, cards.filter((c) => !once.includes(c))));
      if (fold) {
        fold.hidden = !once.length; keep(fold, g + '|once');
        fold.querySelectorAll(':scope > summary .cd-n').forEach((box) => setN(box, once.length));
        put(fold.querySelector('[data-cards-once]'), once);
      }
      d.querySelectorAll(':scope > ul[data-rows]').forEach((ul) => {
        let done = false;
        fills.push(async () => {
          if (done || !n || !allOpen(d)) return;
          done = true;
          let rows = rm.buckets.get(g + '/' + (s || '')) || [];
          if (ul.dataset.lazy) {
            const wait = document.createElement('li'); wait.className = 'cd-more'; wait.textContent = 'Loading…'; ul.replaceChildren(wait);
            try { rows = (await loadRealsig()).filter((r) => !repo || r.repo === repo).sort(byFailures); ul.replaceChildren(); }
            catch (e) { wait.textContent = 'These records did not load. Close and open this section to try again.'; done = false; return; }
          }
          fillList(ul, g === 'todo' || g === 'others' ? byMessage(rows, m) : rows.map((r) => () => rowEl(r, m)));
        });
      });
    });
    const fill = () => fills.forEach((f) => f());
    root.querySelectorAll('details.cd-g, details.cd-sub, details.cd-one').forEach((d) => d.addEventListener('toggle', fill));
    fill();
    return root;
  };
  const drawScans = (pipe, repo) => {
    const rows = pipe.filter((x) => !repo || x.repo === repo).sort((a, b) => num(b.to_classify) - num(a.to_classify) || str(a.dir).localeCompare(str(b.dir)));
    $('scans').hidden = !rows.length;
    $('scans-n').textContent = rows.reduce((t, x) => t + num(x.to_classify), 0);
    $('scans-rows').replaceChildren(...rows.map((x) => {
      const tr = document.createElement('tr');
      tr.insertCell().append(repoChip(document.createElement('span'), str(x.repo)));
      [num(x.to_classify), num(x.candidates), num(x.alerts), str(x.until) || '—', x.dir].forEach((v, i) => { const td = tr.insertCell(); td.textContent = v; if (i < 3) td.className = 'cd-num'; });
      return tr;
    }));
  };

  const start = async () => {
    $('reload').onclick = () => location.reload();
    $('loading').hidden = false;
    let cand, oth, grp, pipe;
    try { [cand, oth, grp, pipe] = await Promise.all(['candidates', 'others', 'groups', 'pipe'].map(load)); }
    catch (e) { $('failed').hidden = false; $('failed-what').textContent = e.message; return; }
    finally { $('loading').hidden = true; }
    const { built, commit, repository } = cand.meta;
    $('build').hidden = false; $('built').textContent = utc(built);
    if (https(repository)) link($('commit'), `${repository}/commit/${commit}`, commit.slice(0, 12)); else $('commit').textContent = commit.slice(0, 12);
    if (https(repository)) { // the header's drawing leads to the analysis repository
      const mark = $('mark'), name = repository.replace(/^https:\/\/[^/]+\//, '');
      mark.href = repository; mark.target = '_blank'; mark.rel = 'noopener noreferrer'; mark.title = name; mark.querySelector('img').alt = name;
    }
    const m = buildModel(cand, oth, grp), sel = $('repo');
    if (m.unlisted.size) {
      $('unlisted').hidden = false;
      $('unlisted-n').textContent = [...m.unlisted.values()].reduce((a, b) => a + b, 0);
      $('unlisted-pairs').textContent = [...m.unlisted].map(([k, n]) => `${k} ${n}`).join(', ');
    }
    const names = [...new Set([...m.repos.keys(), ...pipe.rows.map((x) => x.repo)])].filter(Boolean).sort((a, b) => repoLabel(a).localeCompare(repoLabel(b)));
    setColors(names);
    sel.append(...names.map((r) => new Option(repoLabel(r), r)));
    try { const saved = localStorage.getItem(REPO_KEY); if (names.includes(saved)) sel.value = saved; } catch (e) { /* storage refused: all repositories */ }
    // A link to one repository, `#repo=owner/name` (the board's Repos tab): it wins over the saved choice and is not saved.
    // A repository the site does not list shows all of them rather than the saved one.
    const fromHash = () => {
      const h = /^#repo=(.+)$/.exec(location.hash);
      if (!h) return false;
      let r = '';
      try { r = decodeURIComponent(h[1]); } catch (e) { /* malformed: all repositories */ }
      sel.value = names.includes(r) ? r : '';
      return true;
    };
    const draw = () => {
      $('none-shown').hidden = !sel.value || m.repos.has(sel.value);
      $('groups').replaceChildren(groupsEl(m, sel.value));
      drawScans(pipe.rows, sel.value);
    };
    sel.onchange = () => {
      try { localStorage.setItem(REPO_KEY, sel.value); } catch (e) { /* not kept */ }
      if (location.hash) history.replaceState(null, '', location.pathname + location.search); // else a reload undoes the choice
      draw();
    };
    window.addEventListener('hashchange', () => { if (fromHash()) draw(); });
    fromHash();
    draw();
  };
  start();
})();
