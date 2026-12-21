// Run the production scripts with controlled response order, without a network or browser dependency.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

class Element {
  constructor(tag = 'div', text = '') {
    this.tagName = tag.toUpperCase(); this.children = []; this.textContent = text;
    this.dataset = {}; this.value = ''; this.disabled = false; this.hidden = false;
    this.open = false; this.listeners = {};
    this.classList = {add() {}, remove() {}, toggle() {}};
  }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
  setAttribute(name, value) { this[name] = value; }
  addEventListener(name, callback) { this.listeners[name] = callback; }
  querySelectorAll() { return []; }
  showModal() { this.open = true; }
  close() { this.open = false; this.listeners.close?.(); }
  click() { return this.onclick?.(); }
  focus() {}
}

function environment(api = () => new Promise(() => {})) {
  const nodes = new Map();
  const $ = id => { if (!nodes.has(id)) nodes.set(id, new Element()); return nodes.get(id); };
  const el = (tag, text, cls) => { const node = new Element(tag, text); node.className = cls || ''; return node; };
  const document = {getElementById: $, createElement: el, createDocumentFragment: () => new Element('fragment'),
    createTextNode: text => new Element('text', text), querySelectorAll: () => [], addEventListener() {}};
  const context = vm.createContext({$, el, document, api, window: {addEventListener() {}, dispatchEvent() {}},
    console, setTimeout, clearTimeout, URLSearchParams, Event, fetch: () => new Promise(() => {}),
    busy: false, lastResult: null, current: {}, modelConfigured: true, hasGenerationBasis: () => true,
    setBusy(value) { context.busy = value; }, error() {}, clearResult() {},
    readTeachingOptions: () => ({}), refreshRuns: async () => {}, showFailedTrace() {}});
  context.window = context;
  context.addEventListener = () => {};
  context.dispatchEvent = () => {};
  function load(file) { vm.runInContext(fs.readFileSync(path.join(__dirname, '../static', file), 'utf8'), context); }
  return {$, context, load};
}
const deferred = () => { let resolve; const promise = new Promise(r => { resolve = r; }); return {promise, resolve}; };
const flush = () => new Promise(resolve => setImmediate(resolve));

async function markdownOrder() {
  const e = environment(); e.load('app.js');
  const tree = vm.runInContext('renderMarkdown("- 前文\\n```\\nx = 1\\n```\\n- 后文")', e.context);
  assert.deepEqual(Array.from(tree.children, n => n.tagName), ['UL', 'PRE', 'UL'], 'formula must stay between the two lists');
  assert.equal(tree.children[0].children.length, 1);
}

async function markdownFenceContent() {
  const e = environment(); e.load('app.js');
  const tree = vm.runInContext('renderMarkdown("```\\nx = 1\\n~~~\\ny = 2\\n```")', e.context);
  assert.equal(tree.children[0].children.map(n => n.textContent).join(''), 'x = 1\n~~~\ny = 2\n');
}

async function automaticLengthRemainsOptional() {
  const e = environment(); e.load('teaching.js');
  vm.runInContext('restoreTeachingOptions({duration:5, target_characters:0})', e.context);
  assert.equal(vm.runInContext('readTeachingOptions().target_characters', e.context), 0);
  vm.runInContext('restoreTeachingOptions({target_characters:1200})', e.context);
  assert.equal(vm.runInContext('readTeachingOptions().target_characters', e.context), 0, 'the length always follows time and detail');
  assert.equal(vm.runInContext('readTeachingOptions().duration', e.context), 45);
  assert.ok(!/字/.test(e.$('lesson-length-note').textContent), 'the note speaks of minutes, not characters');
}

async function imagePreviewOrder() {
  const first = deferred(), second = deferred();
  const e = environment(url => url === '/api/vision/analyses' ? Promise.resolve({analyses: []}) : url.includes('/first/') ? first.promise : second.promise);
  e.load('vision.js');
  const a = vm.runInContext('showUploadImages("first")', e.context);
  const b = vm.runInContext('showUploadImages("second")', e.context);
  second.resolve({images: [{id: 'second-image', label: '第二份资料'}]}); await b;
  first.resolve({images: [{id: 'first-image', label: '第一份资料'}]}); await a;
  assert.deepEqual(Array.from(e.$('upload-preview-images').children, card => card.children[0].textContent), ['第二份资料'], 'slow old request must not replace the current document images');
}

async function uploadPreviewOrder() {
  const first = deferred(), second = deferred();
  const uploads = ['first', 'second'].map(id => ({id, title: id, filename: id+'.txt', characters: 3, created_at: new Date().toISOString()}));
  const e = environment(url => url === '/api/uploads' ? Promise.resolve({uploads}) : url.endsWith('/first') ? first.promise : second.promise);
  e.context.showUploadImages = async () => {};
  e.load('uploads.js'); await flush();
  const rows = e.$('upload-list').children;
  const a = rows[0].children[1].children[0].onclick();
  const b = rows[1].children[1].children[0].onclick();
  second.resolve({upload: {title: '第二份资料', content: 'second'}}); await b;
  first.resolve({upload: {title: '第一份资料', content: 'first'}}); await a;
  assert.equal(e.$('upload-preview-title').textContent, '第二份资料');
  assert.equal(e.$('upload-preview-content').textContent, 'second');
}

async function refreshingImagesKeepsLiveSelection() {
  const responses = [deferred(), deferred(), deferred()]; let calls = 0;
  const e = environment(() => responses[calls++].promise);
  const inputs = () => e.$('visual-evidence-options').children.flatMap(n => n.children).filter(n => n.tagName === 'INPUT');
  e.context.document.querySelectorAll = selector => inputs().filter(n => !selector.includes(':checked') || n.checked);
  e.load('vision.js');
  responses[0].resolve({analyses: [{id: 'image', label: '测试图', model: 'fixture'}]}); await flush();
  inputs()[0].checked = true;
  const refresh = vm.runInContext('refreshVisualEvidence()', e.context);
  inputs()[0].checked = false;
  responses[1].resolve({analyses: [{id: 'image', label: '测试图', model: 'fixture'}]}); await refresh;
  assert.equal(inputs()[0].checked, false, 'refresh must preserve changes made while the request was in flight');
  inputs()[0].checked = true;
  const failure = vm.runInContext('refreshVisualEvidence()', e.context);
  // A non-array response exercises the same error path as a rejected request.
  responses[2].resolve({}); await failure;
  assert.equal(inputs()[0]?.checked, true, 'failed refresh must not silently discard selected evidence');
}

async function jobsPanelClearsAfterLastTask() {
  const job = {id: 'job-1', status: 'queued', created_at: '2026-12-07T00:00:00Z'};
  let jobs = [];
  let poll;
  let onHashChange;
  const e = environment(async url => url === '/api/jobs?active=1' ? {jobs} : {});
  e.context.location = {hash: '#records/lectures'};
  e.context.addEventListener = (name, fn) => { if (name === 'hashchange') onHashChange = fn; };
  e.context.setTimeout = fn => { poll = fn; };
  e.context.clearTimeout = () => { poll = undefined; };
  e.load('jobs.js');
  await flush();
  assert.equal(e.$('jobs-panel').hidden, true);

  jobs = [job, {...job, id: 'job-2', status: 'running'}, {...job, id: 'job-3', status: 'running', ppt_generation: true}];
  poll();
  await flush();
  assert.equal(e.$('jobs-panel').hidden, false);
  assert.deepEqual(e.$('jobs-list').children.map(row => row.children.length), [2, 2, 1]);
  assert.equal(e.$('jobs-list').children[1].children[1].textContent, '停止生成');

  jobs = [];
  poll();
  await flush();
  assert.equal(e.$('jobs-list').children.length, 0);
  assert.equal(e.$('jobs-panel').hidden, true);

  e.context.location.hash = '#home';
  onHashChange();
  assert.equal(poll, undefined);
}

async function acceptedJobSurvivesHistoryFailure() {
  let refreshes = 0, observed = false;
  const e = environment(async (url, options) => {
    if (url === '/api/health') return {database_ok: true, endpoint_format_ok: true, model_present: true};
    if (url === '/api/jobs' && options?.method === 'POST') return {id: 'accepted'};
    if (url === '/api/jobs?active=1') { if (++refreshes === 2) throw new Error('history temporarily unavailable'); return {jobs: []}; }
    if (url === '/api/jobs/accepted') { observed = true; return {status: 'failed', run_id: 1, created_at: new Date().toISOString()}; }
    throw new Error('unexpected request: ' + url);
  });
  e.load('jobs.js'); await flush();
  await e.$('generate-form').onsubmit({preventDefault() {}});
  assert.equal(observed, true, 'an accepted generation must still be watched when history refresh fails');
}

async function teacherStopsWritingLecture() {
  let status = 'running', poll, requests = 0, previewClosed = false;
  const e = environment(async (url, options) => {
    if (url === '/api/jobs?active=1') return {jobs: []};
    if (url === '/api/health') return {};
    if (url === '/api/jobs/writing/cancel' && options?.method === 'POST') {
      requests++;
      return {status: status = 'cancelled'};
    }
    if (url === '/api/jobs/writing') return {status, created_at: new Date().toISOString()};
    throw new Error('unexpected request: ' + url);
  });
  e.context.setTimeout = fn => { poll = fn; };
  e.context.liveLecture = {start() {}, active: () => true, stop() { previewClosed = true; }};
  e.load('jobs.js');
  const watch = e.context.watchLectureJob('writing');
  await flush();
  const button = e.$('stop-generation');
  assert.equal(button.hidden, false);
  assert.equal(button.textContent, '停止生成');
  await button.click();
  assert.equal(button.disabled, true);
  assert.equal(requests, 1);
  poll();
  await watch;
  assert.equal(button.hidden, true);
  assert.equal(e.context.busy, false);
  assert.equal(previewClosed, true);
  assert.equal(e.$('progress').textContent, '已停止生成。');
}

async function backgroundCompletionPreservesPage() {
  const completed = deferred();
  const e = environment(); e.load('app.js');
  let page = 'workbench';
  e.context.openWorkspacePage = next => { page = next; };
  e.$('download-format').selectedOptions = [{textContent: 'Markdown'}];
  vm.runInContext("topics={linear:{title:'测试课程'}}; current={materials:[{}]}; modelConfigured=true", e.context);
  const lecture = {id: 5, topic_key: 'linear', topic: '测试课程', student_id: 1, goal: '目标', content: '# 测试讲义',
    model: 'fixture', elapsed_seconds: 0, citation_check: {has_citations: false},
    context: {topic: {key: 'linear', title: '测试课程'}, student: {name: '测试学生', profile: ''}, materials: []}};
  e.context.api = async (url, options) => {
    if (url === '/api/health') return {database_ok: true, endpoint_format_ok: true, model_present: true};
    if (url === '/api/jobs' && options?.method === 'POST') return {id: 'accepted'};
    if (url === '/api/jobs?active=1') return {jobs: []};
    if (url === '/api/jobs/accepted') return completed.promise;
    if (url === '/api/lectures/5') return lecture;
    if (url === '/api/bootstrap') return {history: []};
    throw new Error('unexpected request: '+url);
  };
  e.load('jobs.js'); await flush();
  const submitted = e.$('generate-form').onsubmit({preventDefault() {}});
  await flush(); page = 'profiles';
  completed.resolve({status: 'succeeded', lecture_id: 5, run_id: 1, usage: {}, created_at: new Date().toISOString()});
  await submitted;
  assert.equal(e.$('lecture').hidden, false, 'completed lecture should still be rendered');
  assert.equal(page, 'profiles', 'background completion must not interrupt the page the teacher selected');
}

async function richMarkdown() {
  const e = environment(); e.load('app.js');
  const source = ['## 核心 $a^2$', '由 $P(A\\mid B)=\\frac{1}{2}$ 得 **结论** [M1]，花费 $5 和 $8。', '$$', 'x = \\frac{1}{2}', '$$',
    '| 量 | 值 |', '|---|---|', '| $p$ | 0.6 |', '```figure', '{"type":"bar_chart"}', '```', '- 项', '```figure', '{"ty'].join('\n');
  const tree = vm.runInContext('renderMarkdown(' + JSON.stringify(source) + ')', e.context);
  const kinds = Array.from(tree.children, n => n.tagName + (n.className ? '.' + n.className : ''));
  assert.deepEqual(kinds, ['H2', 'P', 'DIV.math-display', 'DIV.table-wrap', 'DIV.figure-block', 'UL', 'DIV.figure-block']);
  const paragraph = tree.children[1].children;
  assert.equal(paragraph.filter(n => n.className === 'math-inline').length, 1, 'money amounts must not become formulas');
  assert.equal(paragraph.find(n => n.className === 'math-inline').dataset.tex, 'P(A\\mid B)=\\frac{1}{2}');
  assert.ok(paragraph.some(n => n.className === 'citation'), 'citations still render next to formulas');
  assert.equal(tree.children[2].dataset.tex, 'x = \\frac{1}{2}');
  const table = tree.children[3].children[0];
  assert.deepEqual(table.children.map(row => row.children.map(cell => cell.tagName).join()), ['TH,TH', 'TD,TD']);
  assert.match(tree.children[6].children[0].textContent, /正在准备图的数据/, 'an unfinished figure block shows a placeholder while streaming');
}

async function submissionCarriesPipelineChoices() {
  const calls = [];
  const e = environment(async (url, options) => { calls.push([url, options]); return new Promise(() => {}); });
  e.load('jobs.js');
  e.$('generation-mode').value = 'single'; e.$('lecture-format').value = 'plain';
  e.$('generate-form').onsubmit({preventDefault() {}});
  await flush();
  const sent = JSON.parse(calls.find(([url, options]) => url === '/api/jobs' && options)[1].body);
  assert.equal(sent.generation_mode, 'single');
  assert.equal(sent.lecture_format, 'plain');
  e.$('generation-mode').value = ''; e.$('lecture-format').value = '';
  assert.deepEqual([e.context.generationPayload().generation_mode, e.context.generationPayload().lecture_format], ['designed-v1', 'rich-v1']);
  // The teacher confirms the lesson design unless the box is unticked.
  e.$('design-review').checked = true;
  assert.equal(e.context.generationPayload().design_review, true);
  e.$('design-review').checked = false;
  assert.equal(e.context.generationPayload().design_review, false);
}

async function classTargetFollowsScope() {
  const calls = [];
  const e = environment(async (url, options) => { calls.push([url, options]); return new Promise(() => {}); });
  e.context.workspaceScope = {courseId: () => 1, klass: () => ({id: 5, name: '一班', student_ids: [1, 2]}), classOf: () => 5, set() {}, ready: Promise.resolve()};
  e.load('app.js');
  vm.runInContext("topics={a:{title:'A',course_id:1,student_ids:[1,2,3]},b:{title:'B',course_id:2,student_ids:[1]}};" +
    "students=[{id:1,name:'甲',subtitle:''},{id:2,name:'乙',subtitle:''},{id:3,name:'丙',subtitle:''}]; current={materials:[{}]}; drawTopics(); filterStudents()", e.context);
  assert.deepEqual(e.$('topic').children.map(o => o.value), ['a'], 'only lessons of the current course are offered');
  assert.deepEqual(e.$('student').children.map(o => String(o.value)), ['class:5', '1', '2'], 'the whole class comes first, then only its students');
  e.$('student').value = 'class:5';
  e.context.api = async (url, options) => { calls.push([url, options]); return new Promise(() => {}); };
  e.load('jobs.js');
  e.$('generate-form').onsubmit({preventDefault() {}});
  await flush();
  const sent = JSON.parse(calls.find(([url, options]) => url === '/api/jobs' && options)[1].body);
  assert.equal(sent.class_id, 5);
  assert.equal('student_id' in sent, false, 'a class lecture has no student target');
}

async function knowledgeReviewMergesAndConfirms() {
  const posts = [];
  const draft = {draft: {status: 'ready', method: 'rules+model', notice: '', version: 'v1', items: [
      {name: '随机变量', chapter: '第二章', section: '2.1', summary: '定义', units: [1, 2]},
      {name: '离散型', chapter: '第二章', section: '2.1', summary: '分类', units: [3, 4]},
      {name: '泊松分布', chapter: '第二章', section: '2.2', summary: '', units: [5, 5]}]},
    units: [1, 2, 3, 4, 5].map(n => ({n, label: `第 ${n} 页`, preview: '页' + n})), library: ['泊松分布'], upload: {title: '第二章'}};
  const e = environment((url, options) => {
    if (url === '/api/courses/2/knowledge') return Promise.resolve({points: [], drafts: []});
    if (url === '/api/knowledge/drafts/u1') return Promise.resolve(draft);
    if (url === '/api/knowledge/drafts/u1/confirm') { posts.push(JSON.parse(options.body)); return Promise.resolve({created: 1, reused: 1}); }
    return new Promise(() => {});
  });
  e.context.location = {hash: '#materials/resources'};
  e.context.workspaceScope = {courseId: () => 2, course: () => ({id: 2}), ready: Promise.resolve()};
  e.context.sourceHref = url => url;
  e.load('knowledge.js'); await flush();
  await e.context.courseKnowledge.review('u1');
  assert.equal(e.$('knowledge-dialog').open, true);
  assert.equal(e.$('knowledge-dialog-summary').textContent, '共 3 条：新增 2，合并到已有 1');
  // Row 2 joins row 1: ranges combine and the summaries are kept together.
  e.$('knowledge-dialog-items').children[1].children[2].children[1].click();
  assert.equal(e.$('knowledge-dialog-items').children.length, 2);
  e.$('knowledge-dialog-chapter').value = '第二章 随机变量与分布';
  await e.$('knowledge-dialog-form').onsubmit({preventDefault() {}}); await flush();
  assert.deepEqual(posts, [{version: 'v1', items: [
    {name: '随机变量', section: '2.1', summary: '定义；分类', units: [1, 4], chapter: '第二章 随机变量与分布'},
    {name: '泊松分布', section: '2.2', summary: '', units: [5, 5], chapter: '第二章 随机变量与分布'}]}]);
  assert.equal(e.$('knowledge-dialog').open, false);
  assert.match(e.$('upload-status').textContent, /新增 1 个，合并到已有 1 个/);
}

async function duplicatesOpenAfterTheCheckAndSendEachDecision() {
  const posts = []; let state = {checking: false, pending: 0};
  const draft = {draft: {status: 'ready', method: 'rules+model', notice: '', version: 'v1', items: [
      {name: '因特网检验和', chapter: '第六章', section: '6.2', summary: '', units: [1, 1]},
      {name: 'Traceroute原理', chapter: '第六章', section: '6.3', summary: '', units: [2, 2]}]},
    units: [1, 2].map(n => ({n, label: `第 ${n} 页`, preview: '页' + n})), library: [], upload: {title: '第六章'}};
  const point = (id, name) => ({id, name, chapter: '第三章', summary: '', sources: [{source_title: '第三章', section: '第 5 页'}]});
  const pairs = {checking: false, pending: 2, failed: null, check: {agent: {status: 'finished', note: '找到两组', record: null}}, pairs: [
    {id: 11, check_id: 5, reason: '都讲检验和', suggested: true, other_new: false, point: point(31, '因特网检验和'), other: point(4, '校验和')},
    {id: 12, check_id: 5, reason: '名称相近', suggested: false, other_new: false, point: point(32, 'Traceroute原理'), other: point(6, 'Traceroute工具')}]};
  const e = environment((url, options) => {
    if (url === '/api/courses/2/knowledge') return Promise.resolve({points: [], drafts: [], duplicates: state});
    if (url === '/api/knowledge/drafts/u1') return Promise.resolve(draft);
    if (url === '/api/knowledge/drafts/u1/confirm') { state = {checking: true, pending: 0}; return Promise.resolve({created: 2, reused: 0, check: 5}); }
    if (url === '/api/courses/2/knowledge/duplicates' && !options) return Promise.resolve(pairs);
    if (url === '/api/courses/2/knowledge/duplicates') { posts.push(JSON.parse(options.body)); state = {checking: false, pending: 0}; return Promise.resolve({merged: 1, dismissed: 1, skipped: 0}); }
    return new Promise(() => {});
  });
  const toasts = [];
  e.context.ui = {toast: message => toasts.push(message)};
  e.context.document.querySelector = () => null;
  e.context.location = {hash: '#materials/resources'};
  e.context.workspaceScope = {courseId: () => 2, course: () => ({id: 2}), ready: Promise.resolve()};
  e.context.sourceHref = url => url;
  e.load('knowledge.js'); await flush();
  await e.context.courseKnowledge.review('u1');
  await e.$('knowledge-dialog-form').onsubmit({preventDefault() {}}); await flush();
  assert.match(e.$('upload-status').textContent, /正在后台检查是否重复/);
  assert.equal(e.$('duplicates-dialog').open, false, 'nothing to show while the check runs');
  // The check finishes; the next look at the library opens the dialog by itself.
  state = {checking: false, pending: 2};
  await e.context.courseKnowledge.refresh(); await flush();
  assert.equal(e.$('duplicates-dialog').open, true);
  assert.deepEqual(toasts.slice(-1), ['发现 2 组疑似重复的知识点']);
  const rows = e.$('duplicates-pairs').children;
  assert.equal(rows.length, 2);
  const [first, second] = rows.map(row => ({tick: row.children[0], radios: row.children[1].children[2].children.slice(1).map(l => l.children[0])}));
  assert.equal(first.tick.checked, true, 'what the agent flagged comes ticked');
  assert.equal(second.tick.checked, false, 'a guess by name comes unticked');
  assert.equal(second.radios[0].disabled, true);
  assert.equal(e.$('duplicates-summary').textContent, '合并 1 组，其余 1 组记为不是重复');
  assert.match(e.$('duplicates-meta').textContent, /标出 1 组.*另有 1 组只是名称相近/);
  first.radios[1].checked = true; first.radios[1].onchange();          // keep the new point's name
  await e.$('duplicates-submit').click(); await flush();
  assert.deepEqual(posts, [{decisions: [{id: 11, action: 'merge', keep: 'point'}, {id: 12, action: 'dismiss', keep: 'other'}]}]);
  assert.equal(e.$('duplicates-dialog').open, false);
  assert.match(e.$('upload-status').textContent, /合并了 1 组，1 组记为不是重复/);
}

async function studentEditKeepsItsBaseRevision() {
  let revision = 3; const posts = [];
  const record = () => ({student: {id: 7, name: '王一', subtitle: '七年级', profile: '计算稳', profile_revision: revision},
    classes: [], states: [], profile_history: []});
  const e = environment(async (url, options) => {
    if (options?.method === 'POST') { posts.push([url, JSON.parse(options.body)]); revision++; }
    return record();
  });
  const listeners = {};
  e.context.addEventListener = (name, callback) => { (listeners[name] ||= []).push(callback); };
  e.context.location = {hash: '#profiles/students'};
  e.context.students = [{id: 7, name: '王一', subtitle: '七年级', profile: '计算稳'}];
  e.context.workspaceScope = {courseId: () => 1, classId: () => 5, classOf: () => 5, refresh: async () => {},
    course: () => ({name: '七年级数学', classes: [{id: 5, name: '一班'}]}), klass: () => ({id: 5, name: '一班', student_ids: [7]})};
  e.load('student-roster.js');
  const edit = e.$('student-roster').children[0].children[1].children[0];
  assert.equal(edit.textContent, '编辑', 'each roster card offers editing beside leaving the class');
  edit.click();
  assert.equal(e.context.location.hash, 'profiles/7');
  e.context.location.hash = '#profiles/7';
  listeners.hashchange.forEach(callback => callback());
  await flush();
  assert.equal(e.$('edit-student-form').hidden, false, 'the card opens the record with the form open');
  assert.equal(e.$('edit-student-name').value, '王一');
  revision = 4;  // someone else saves meanwhile; re-reading must not move the form's base
  e.$('view-current-profile').click();
  await flush();
  assert.equal(e.$('edit-student-form').hidden, false, 're-reading the same student keeps the draft');
  e.$('edit-student-name').value = '王小一'; e.$('edit-student-recorder').value = '王老师'; e.$('edit-student-reason').value = '更正姓名';
  await e.$('edit-student-form').onsubmit({preventDefault() {}});
  assert.equal(posts.length, 1);
  assert.equal(posts[0][0], '/api/students/7/profile?course_id=1');
  assert.equal(posts[0][1].expected_revision, 3, 'a concurrent change is refused by the server, not overwritten');
  assert.equal(posts[0][1].name, '王小一');
  assert.equal(posts[0][1].confirmed, true);
  assert.equal(e.$('edit-student-form').hidden, true);
  assert.match(e.$('student-edit-status').textContent, /已保存/);
}

async function tourCardPlacement() {
  const e = environment();
  Object.assign(e.context.document, {querySelector: () => null, body: new Element('body')});
  e.context.workspaceScope = {ready: new Promise(() => {})};
  e.load('tour.js');
  const {place} = e.context.zhiyeTour;
  const view = {width: 1280, height: 800}, card = {width: 360, height: 200};
  const box = (left, top, width, height) => ({left, top, width, height, right: left + width, bottom: top + height});
  // The sidebar: the card goes to its right, level with the middle of the lit area.
  const nav = place(box(10, 100, 200, 400), card, view);
  assert.equal(nav.side, 'right');
  assert.equal(nav.left, 224);
  assert.equal(nav.top, 200);
  assert.equal(nav.arrow, 100);
  // A bar across the top: no room beside it, so the card goes below, under its middle.
  const bar = place(box(240, 20, 1020, 50), card, view);
  assert.deepEqual([bar.side, bar.top, bar.left], ['bottom', 84, 570]);
  // A short item near the bottom: the card stays inside the window and the arrow still points at it.
  const low = place(box(10, 740, 200, 48), card, view);
  assert.equal(low.side, 'right');
  assert.equal(low.top, 588);
  assert.ok(low.arrow > 150 && low.arrow <= 178, 'the arrow follows the item, not the card centre');
  // Something filling the window: the card sits over its lower right corner instead of off screen.
  const full = place(box(6, 6, 1268, 788), card, view);
  assert.deepEqual([full.side, full.left, full.top], ['inside', 900, 580]);
  assert.ok(full.top + card.height <= view.height - 12);
  // Nothing lit (the welcome step): centred.
  assert.deepEqual({...place(null, card, view)}, {side: 'center', left: 460, top: 300});
}

async function scopeChoiceKeptByServer() {
  const listing = {unassigned_students: 0, courses: [
    {id: 1, name: '高等数学', stage: '大学', lesson_keys: [], classes: [{id: 11, name: '一班', student_ids: [1]}]},
    {id: 2, name: '线性代数', stage: '大学', lesson_keys: [], classes: [{id: 21, name: '甲班', student_ids: []}, {id: 22, name: '乙班', student_ids: [2]}]},
  ]};
  const start = (stored, browser) => {
    const puts = [];
    const e = environment(async (url, options = {}) => {
      if (url === '/api/courses') return listing;
      if (url === '/api/workspace-scope' && options.method === 'PUT') { puts.push(JSON.parse(options.body)); return {scope: JSON.parse(options.body)}; }
      if (url === '/api/workspace-scope') { if (stored instanceof Error) throw stored; return {scope: stored}; }
      throw new Error('unexpected ' + url);
    });
    const saved = {'zhiye.scope': browser && JSON.stringify(browser)};
    e.context.CustomEvent = CustomEvent;
    e.context.localStorage = {getItem: key => saved[key] ?? null, setItem: (key, value) => { saved[key] = value; }};
    e.load('context.js');
    return {e, puts, saved, scope: e.context.workspaceScope};
  };

  // The server's choice wins over this browser's (a new port starts with empty storage anyway).
  let t = start({course: 2, classes: {'1': 11, '2': 22, '9': 90}}, {course: 1, classes: {'1': 11}});
  await t.scope.ready; await flush();
  assert.equal(t.scope.courseId(), 2);
  assert.equal(t.scope.classId(), 22);
  assert.equal(t.puts.length, 1, 'only to drop the course that no longer exists');
  assert.deepEqual(t.puts[0], {course: 2, classes: {'1': 11, '2': 22}});
  t.e.$('ctx-class').value = '21'; t.e.$('ctx-class').onchange(); await flush();
  t.e.$('ctx-course').value = '1'; t.e.$('ctx-course').onchange(); await flush();
  assert.equal(t.scope.classId(), 11, 'each course keeps its own class');
  assert.deepEqual(t.puts.slice(1), [{course: 2, classes: {'1': 11, '2': 21}}, {course: 1, classes: {'1': 11, '2': 21}}]);
  t.e.$('ctx-course').value = '2'; t.e.$('ctx-course').onchange(); await flush();
  assert.equal(t.scope.classId(), 21, 'coming back finds the class chosen before');
  assert.equal(JSON.parse(t.saved['zhiye.scope']).course, 2, 'the browser keeps a copy as a fallback');

  // Nothing on the server yet: the choice this browser made before moves to the server once.
  t = start(null, {course: 1, classes: {'1': 11}});
  await t.scope.ready; await flush();
  assert.deepEqual([t.scope.courseId(), t.scope.classId()], [1, 11]);
  assert.deepEqual(t.puts, [{course: 1, classes: {'1': 11}}]);

  // The server cannot answer: the page still works from this browser's copy.
  t = start(new Error('数据库暂不可用。'), {course: 2, classes: {'2': 22}});
  await t.scope.ready; await flush();
  assert.deepEqual([t.scope.courseId(), t.scope.classId()], [2, 22]);
}

async function retrievalChoiceTravelsOnlyWhenChanged() {
  const e = environment(); e.load('retrieval.js'); e.load('jobs.js');
  const item = (key, role) => ({key, role, role_label: '', material_id: Number(key.slice(1, key.indexOf('#'))), title: '片段',
    content: '内容', char_length: 2, source_title: '资料', kind: 'text', selected_point: true,
    content_sha256: key.replace(/\D/g, '').padEnd(64, 'a')});
  const ctx = {materials: [{id: 11}, {id: 16}], retrieval: {mode: 'hybrid', scope: {materials: 6, chunks: 9}, vector: {used: true},
    embed_model: 'fixture', queries: [], removed: [], items: [item('M11#0', 'explain'), item('M16#0', 'practice')],
    alternatives: [item('M14#0', 'explain')]}};
  const draw = snapshot => vm.runInContext(`drawRetrieval(${JSON.stringify(ctx)}, ${snapshot})`, e.context);
  draw(false);
  assert.equal(e.context.generationPayload().retrieval_chunk_ids, undefined, 'the automatic pick is not sent');
  // Untick one and add a runner-up: exactly the kept chunks travel, in page order, each with its content hash.
  vm.runInContext("retrievalState.checked.delete('M11#0'); retrievalState.checked.add('M14#0')", e.context);
  assert.deepEqual(Array.from(e.context.generationPayload().retrieval_chunk_ids), ['M16#0@160aaaaaaaaaaaaa', 'M14#0@140aaaaaaaaaaaaa']);
  vm.runInContext('resetRetrievalSelection()', e.context);
  assert.equal(e.context.generationPayload().retrieval_chunk_ids, undefined);
  // A saved lecture shows what it used; generating again retrieves afresh.
  draw(true);
  vm.runInContext("retrievalState.checked.delete('M11#0')", e.context);
  assert.equal(e.context.generationPayload().retrieval_chunk_ids, undefined);
}

async function anchoredChoiceCoversOnlyPassages() {
  const e = environment(); e.load('retrieval.js'); e.load('jobs.js');
  const item = (key, role, anchor = false) => ({key, role, anchor, role_label: '', material_id: Number(key.slice(1, key.indexOf('#'))),
    title: '片段', content: '内容', char_length: 60, source_title: '资料', kind: 'text', selected_point: anchor,
    content_sha256: key.replace(/\D/g, '').padEnd(64, 'a')});
  const ctx = {materials: [{id: 11, content: '本课全文'}, {id: 16}], retrieval: {mode: 'anchored', embed_model: 'fixture',
    base: {kind: 'materials', characters: 300, budget: 400, materials: [{id: 11, title: '条件概率', characters: 300}]},
    queries: [{role: 'learner', label: '针对学情', text: '把方向弄反'}], vector: {used: true}, boundary: {later_points: 2},
    scope: {materials: 5, chunks: 9}, learner_in_lesson: [11], removed: [], items: [item('M16#0', 'learner')],
    alternatives: [item('M14#0', 'learner')]}};
  const draw = snapshot => vm.runInContext(`drawRetrieval(${JSON.stringify(ctx)}, ${snapshot})`, e.context);
  draw(false);
  assert.equal(e.context.generationPayload().retrieval_chunk_ids, undefined, 'the automatic pick is not sent');
  assert.equal(e.$('sources-summary').textContent, '本课资料全文 1 份 + 整门课补充 1 段');
  assert.match(e.$('sources-intro').textContent, /不含后面章节的 2 个知识点/);
  // Dropping the only passage leaves the whole material: the empty choice travels and is not a warning.
  vm.runInContext("retrievalState.checked.delete('M16#0'); retrievalSummary()", e.context);
  assert.deepEqual(Array.from(e.context.generationPayload().retrieval_chunk_ids), []);
  assert.equal(e.$('sources-note').textContent, vm.runInContext('retrievalState.note', e.context));
  // Whole material plus two passages is over the page's budget (300 + 60 + 60 > 400): said before generating.
  vm.runInContext("retrievalState.checked.add('M16#0'); retrievalState.checked.add('M14#0'); retrievalSummary()", e.context);
  assert.match(e.$('sources-note').textContent, /超过 400 字的上限/);
  assert.deepEqual(Array.from(e.context.generationPayload().retrieval_chunk_ids), ['M16#0@160aaaaaaaaaaaaa', 'M14#0@140aaaaaaaaaaaaa']);
  // A saved lecture shows what it used and sends nothing.
  draw(true);
  assert.equal(e.context.generationPayload().retrieval_chunk_ids, undefined);
  assert.equal(e.$('sources-summary').textContent, '生成时 · 本课资料全文 1 份 + 整门课补充 1 段');
}

// The 学情检索 Agent's picks: they take the fixed passages' place while the teacher has not changed the
// selection, are added once the teacher has, travel with the run's id, and show their reason.
async function learnerAgentPicksJoinTheSelection() {
  const texts = node => [node.textContent || '', ...(node.children || []).map(texts)].join(' ');
  const item = (key, role, extra = {}) => ({key, role, anchor: false, role_label: '', material_id: Number(key.slice(1, key.indexOf('#'))),
    title: '片段', content: '内容', char_length: 60, source_title: '资料', kind: 'example', selected_point: false,
    content_sha256: key.replace(/\D/g, '').padEnd(64, 'a'), ...extra});
  const run = 'a'.repeat(32), reason = '该生把条件概率的方向弄反，这是同类应用题';
  const found = {id: run, status: 'found', note: '', picks: [{key: 'M20#0', id: 'M20#0@200aaaaaaaaaaaaa', reason, evidence: '分母写成 P(A)',
    item: item('M20#0', 'learner_agent', {reason})}], agent: {status: 'finished', trace: [
      {step: 1, tool: 'search_course', label: '检索资料', summary: '「条件概率方向」：5 段'},
      {step: 2, tool: 'propose', label: '提交补充', summary: 'M20#0：' + reason}]}};
  const ctx = {personalization_mode: 'profile', materials: [{id: 11, content: '本课全文'}], retrieval: {mode: 'anchored',
    base: {kind: 'materials', characters: 300, budget: 1000, materials: [{id: 11, title: '条件概率', characters: 300}]},
    queries: [{role: 'learner', label: '针对学情', text: '把方向弄反'}], vector: {used: true}, scope: {materials: 5, chunks: 9},
    learner_in_lesson: [], removed: [], items: [item('M16#0', 'learner')], alternatives: [item('M14#0', 'learner')]}};
  const setup = () => {
    const calls = [], answers = [];
    const e = environment((url, options) => {
      if (!url.startsWith('/api/retrieval/learner-agent')) return new Promise(() => {});
      calls.push([url, options]); return new Promise(resolve => answers.push(resolve));
    });
    e.load('agent-trace.js'); e.load('retrieval.js'); e.load('jobs.js');
    e.context.setTimeout = callback => setImmediate(callback);
    e.context.lectureTarget = () => ({student_id: 11});
    vm.runInContext(`drawRetrieval(${JSON.stringify(ctx)}, false)`, e.context);
    return {e, calls, answers};
  };
  const payload = e => e.context.generationPayload();

  // Untouched: the pick replaces M16, which moves to 备选 unticked.
  let {e, calls, answers} = setup();
  assert.equal(calls[0][0], '/api/retrieval/learner-agent');
  assert.deepEqual(JSON.parse(calls[0][1].body), {student_id: 11, topic: '', goal: '', personalization_mode: '', retrieval_mode: 'anchored'});
  const running = () => vm.runInContext('learnerAgentRunning()', e.context);
  const asked = running();          // a submission now waits for the start request's answer, not for the run
  answers.shift()({id: run, status: 'running'}); await flush(); await flush();
  assert.equal(await asked, true);
  assert.match(texts(e.$('retrieval-picks')), /正在按学情查找/);
  assert.equal(payload(e).learner_agent_id, undefined, 'nothing travels while the agent is still looking');
  assert.equal(calls[1][0], '/api/retrieval/learner-agent/' + run);
  answers.shift()(found); await flush(); await flush();
  assert.equal(await running(), false);
  assert.deepEqual(Array.from(payload(e).retrieval_chunk_ids), ['M20#0@200aaaaaaaaaaaaa']);
  assert.equal(payload(e).learner_agent_id, run);
  assert.equal(e.$('sources-summary').textContent, '本课资料全文 1 份 + 整门课补充 1 段（含学情补充 1 段）');
  const shown = texts(e.$('retrieval-picks'));
  assert.match(shown, new RegExp('理由：' + reason));
  assert.match(shown, /找到 1 段，已勾选并写明理由；原先自动检索的片段已移到备选/);
  assert.match(shown, /处理过程（2 步）/);
  assert.match(e.$('retrieval-note').textContent, /按学情从整门课补充 1 段，其中学情检索 Agent 找到 1 段/);
  assert.equal(vm.runInContext("retrievalState.spare.map(item => item.key).join()", e.context), 'M16#0,M14#0');
  // 恢复 goes back to the list with the pick, which is not a change.
  vm.runInContext("retrievalState.checked.add('M16#0'); resetRetrievalSelection()", e.context);
  assert.deepEqual(Array.from(payload(e).retrieval_chunk_ids), ['M20#0@200aaaaaaaaaaaaa']);
  assert.equal(e.$('sources-reset').hidden, true);

  // Changed first: the pick is added, ticked, and the teacher's choice stays.
  ({e, calls, answers} = setup());
  vm.runInContext("retrievalState.checked.add('M14#0')", e.context);
  answers.shift()(found); await flush(); await flush();
  assert.deepEqual(Array.from(payload(e).retrieval_chunk_ids), ['M20#0@200aaaaaaaaaaaaa', 'M16#0@160aaaaaaaaaaaaa', 'M14#0@140aaaaaaaaaaaaa']);
  assert.equal(payload(e).learner_agent_id, run);

  // Agents switched off: the start request says so and nothing is shown or waited for.
  ({e, calls, answers} = setup());
  const off = vm.runInContext('learnerAgentRunning()', e.context);
  answers.shift()({status: 'skipped', note: '学情检索 Agent 已在设置里关闭。'}); await flush();
  assert.equal(await off, false);
  assert.equal(calls.length, 1);
  assert.doesNotMatch(texts(e.$('retrieval-picks')), /学情检索 Agent/);

  // A newer context drawn meanwhile ignores the old run; nothing found leaves the automatic pick.
  ({e, calls, answers} = setup());
  vm.runInContext(`drawRetrieval(${JSON.stringify(ctx)}, false)`, e.context);
  answers.shift()(found); await flush();
  assert.equal(payload(e).retrieval_chunk_ids, undefined);
  answers.shift()({id: run, status: 'none', note: '证据和之前的知识点无关', picks: []}); await flush();
  assert.equal(payload(e).retrieval_chunk_ids, undefined);
  assert.match(texts(e.$('retrieval-picks')), /没有找到合适的补充：证据和之前的知识点无关/);

  // A saved lecture shows the kept pick with its reason and starts nothing.
  ({e, calls} = (() => { const calls = []; const e = environment(url => { calls.push(url); return new Promise(() => {}); });
    e.load('agent-trace.js'); e.load('retrieval.js'); return {e, calls}; })());
  const saved = {...ctx, retrieval: {...ctx.retrieval, items: [item('M20#0', 'learner_agent', {reason})], alternatives: [],
    learner_agent: {status: 'found', picks: [{key: 'M20#0', reason, kept: true}], agent: found.agent}}};
  vm.runInContext(`drawRetrieval(${JSON.stringify(saved)}, true)`, e.context);
  assert.deepEqual(calls, []);
  assert.match(texts(e.$('retrieval-picks')), /学情检索 Agent 找到 1 段，生成时保留 1 段/);
  assert.match(texts(e.$('retrieval-picks')), new RegExp('理由：' + reason));
}

async function quickStartSendsTheConfirmedPoints() {
  const calls = [], library = [{id: 11, name: '条件概率', chapter: '第一章', position: 1, materials: 1},
    {id: 12, name: '全概率', chapter: '第一章', position: 2, materials: 1}, {id: 16, name: '应用题', chapter: '第二章', position: 3, materials: 1}];
  const api = async (url, options) => {
    calls.push([url, options ? JSON.parse(options.body) : undefined]);
    if (url.startsWith('/api/quick-lesson/library')) return {points: library, chapters: ['第一章', '第二章']};
    if (url === '/api/quick-lesson/suggest') return {points: library, chapters: ['第一章', '第二章'], suggestion: {
      chapter: '第一章', suggested: [12, 16], warnings: ['重点可能写得太笼统'], scope: {materials: 3, chunks: 3}, vector: {used: false},
      points: [{knowledge_id: 16, name: '应用题', share: 1, suggested: true, later: false, evidence: [{material_id: 16, heading: '', excerpt: '产线'}]},
        {knowledge_id: 12, name: '全概率', share: 0.6, suggested: true, later: false, evidence: []}]}};
    if (url === '/api/quick-lesson') return {key: 'quick-1', task: {}};
    throw new Error('unexpected ' + url);
  };
  const e = environment(api), opened = [], changed = [];
  let hash = '#workbench';
  e.context.location = {get hash() { return hash; }, set hash(value) { hash = '#' + value.replace(/^#/, ''); }};
  e.context.workspaceScope = {courseId: () => 2, classId: () => 22, course: () => ({name: '概率论'})};
  e.context.refreshWorkspaceCatalog = async key => { opened.push(key); };
  e.context.refreshCourseCatalog = async () => { opened.push('lesson list'); };
  e.$('topic').dispatchEvent = event => changed.push(event.type);
  e.load('quick-start.js');
  await e.context.openQuickStart();
  assert.equal(calls[0][0], '/api/quick-lesson/library?course_id=2&class_id=22');
  assert.equal(e.$('quick-create').disabled, true, 'nothing to create before a suggestion');
  e.$('quick-focus').value = ' 用贝叶斯公式求次品来自哪条产线 '; e.$('quick-chapter').value = '第一章';
  await e.context.suggestQuickPoints();
  assert.deepEqual(calls[1], ['/api/quick-lesson/suggest', {course_id: 2, class_id: 22, text: '用贝叶斯公式求次品来自哪条产线', chapter: '第一章'}]);
  assert.deepEqual(Array.from(vm.runInContext('[...quick.chosen]', e.context)), [12, 16]);
  assert.equal(e.$('quick-warnings').children.length, 1);
  assert.equal(e.$('quick-points').children.length, 2);
  // The teacher drops a suggestion and adds a point from the library.
  vm.runInContext('quick.chosen.delete(12)', e.context);
  e.$('quick-add-point').value = '11'; e.$('quick-add-button').onclick();
  assert.equal(e.$('quick-points').children.length, 3);
  assert.equal(e.$('quick-summary').textContent, '已选 2 个知识点');
  await e.context.createQuickLesson();
  assert.deepEqual(calls[2], ['/api/quick-lesson', {course_id: 2, class_id: 22, text: '用贝叶斯公式求次品来自哪条产线', title: '',
    chapter: '第一章', suggested_ids: [12, 16], knowledge_ids: [11, 16]}]);
  assert.deepEqual(opened, ['quick-1', 'lesson list']);
  assert.equal(hash, '#lesson/quick-1', 'the new lesson opens in the 备课 page editor');
  assert.equal(e.$('retrieval-mode').value, 'anchored');
  assert.deepEqual(changed, ['change']);
}

async function reopenedLectureShowsItsNewestVersion() {
  const report = {automatic: [], teacher_review: [], citation_locations: [], version: 'v'};
  const revision = (n, status) => ({revision_number: n, content: 'R' + n, status, quality_report: report,
    created_at: '2026-11-30T00:00:00Z', resolutions: []});
  const bundle = {original: {revision_number: 0, content: '原稿', status: 'unreviewed'}, issues: [], expected_revision: 2,
    revisions: [revision(2, 'needs_revision'), revision(1, 'draft')]};
  const posts = [], shown = [];
  const e = environment(async (url, options) => {
    if (!options) return bundle;
    posts.push(JSON.parse(options.body));
    return {...bundle, saved_revision: 3, revisions: [revision(3, 'reviewed'), ...bundle.revisions]};
  });
  e.context.showResult = r => shown.push(r.content);
  e.context.updateDownloadLabel = () => {};
  e.load('reviews.js');
  await e.context.loadLectureReview({id: 5, content: '原稿', quality_report: report, context: {materials: []}});
  assert.deepEqual(shown, ['R2'], 'a reopened lecture opens at its newest version, the one the lecture list describes');
  assert.equal(e.$('lecture-version').value, '2');
  await e.$('mark-reviewed').onclick();
  assert.equal(posts[0].base_revision, 2, '完成复核 marks the version on the page');
}

async function lectureBookmarksRevealOnlyOneSection() {
  const e = environment(async () => ({}));
  const classes = new Set(), events = new Map();
  e.context.students = [];
  e.context.queueMicrotask = queueMicrotask;
  e.context.addEventListener = (name, handler) => events.set(name, handler);
  e.context.document.body = new Element('body');
  e.context.document.body.classList.contains = () => false;
  e.$('page-workbench').classList = {
    contains: name => classes.has(name),
    toggle: (name, active) => active ? classes.add(name) : classes.delete(name),
  };
  const panel = e.$('handoff-panel');
  panel.hidden = true;
  e.load('workbench.js');
  assert.equal(panel.hidden, true);

  const names = ['lessons', 'review', 'evaluation', 'plan', 'version'];
  const check = selected => {
    assert.equal(panel.hidden, !selected);
    for (const name of names) {
      assert.equal(e.$(`handoff-${name}-section`).hidden, name !== selected);
      assert.equal(e.$(`handoff-bookmark-${name}`)['aria-expanded'], String(name === selected));
    }
  };
  e.$('handoff-bookmark-lessons').click();
  events.get('lecture-version-changed')();
  await flush();
  check('lessons');
  e.$('handoff-bookmark-lessons').click();
  check(null);
  for (const name of names) {
    e.$(`handoff-bookmark-${name}`).click();
    check(name);
  }
  e.$('handoff-bookmark-version').click();
  check(null);
  e.context.openHandoff('plan');
  check('plan');
  e.context.lastResult = {id: 7};
  events.get('lecture-version-changed')();
  await flush();
  check(null);
}

async function lectureEvaluationStaysWithItsLecture() {
  const report = {automatic: [], teacher_review: [], citation_locations: [], version: 'v'};
  const bundle = {original: {revision_number: 0, content: '原稿', status: 'unreviewed'},
    issues: [], revisions: [], ai_evaluation: null};
  const request = deferred();
  const calls = [];
  const e = environment(async (url, options) => {
    if (!options) return bundle;
    calls.push([url, options.method]);
    return request.promise;
  });
  e.context.updateDownloadLabel = () => {};
  e.load('reviews.js');
  const lecture = id => ({id, quality_report: report, context: {materials: []}});
  await e.context.loadLectureReview(lecture(5));
  assert.equal(e.$('lecture-evaluation').hidden, false);
  const button = e.$('run-lecture-evaluation');
  const saved = button.onclick();
  assert.equal(button.disabled, true);
  await button.onclick();
  await e.context.loadLectureReview(lecture(6));
  const record = {report: {usability: 'minor', accuracy: '核对第二段推导'}, evaluator_model: 'fixture-only'};
  request.resolve({ai_evaluation: record});
  await saved;
  assert.deepEqual(calls, [['/api/lectures/5/ai-evaluation', 'POST']]);
  assert.equal(e.$('lecture-evaluation-report').hidden, true);
  assert.equal(e.$('lecture-evaluation-status').textContent, '');
  assert.equal(button.disabled, false);
  await button.onclick();
  assert.equal(e.$('lecture-evaluation-report').hidden, false);
  assert.equal(e.$('lecture-evaluation-report').open, true);
  assert.equal(e.$('lecture-evaluation-summary').textContent, 'AI 判断 · 小改可用');
  assert.equal(e.$('lecture-evaluation-content').children[1].textContent, '核对第二段推导');
  const findingsPanel = e.$('lecture-evaluation-findings');
  assert.equal(findingsPanel.hidden, true, 'old reports still render without a checklist');
  record.report.findings = [
    {priority: 'high', category: 'accuracy', issue: '推导缺依据', action: '补充条件',
      location: 'matched', line: 2, quote: '原稿短引文'},
    {priority: 'medium', category: 'citations', issue: '核查引用', action: '对照教材',
      location: 'unverified', line: null, quote: null},
  ];
  await button.onclick();
  assert.equal(findingsPanel.hidden, false);
  const [first, second] = findingsPanel.children[1].children;
  assert.equal(first.children[0].textContent, '授课前必查 · 内容正确性');
  assert.equal(first.children[1].textContent, '原稿第 2 行「原稿短引文」');
  assert.equal(second.children[1].textContent, '引文未能定位，请核查原稿。');
}

async function reviewItemsTickOneAtATime() {
  const report = {automatic: [], citation_locations: [], version: 'v',
    teacher_review: ['goal', 'math', 'examples'].map(code => ({code, label: code}))};
  const bundle = {original: {revision_number: 0, content: '原稿', status: 'unreviewed'}, issues: [], expected_revision: 0,
    revisions: [], ticks: {}};
  const ticks = [];
  const e = environment(async (url, options) => {
    if (!options) return bundle;
    const body = JSON.parse(options.body);
    if (url.endsWith('/review-ticks')) { ticks.push(body); return {ticks: {0: body.code === '*' ? ['goal', 'math', 'examples'] : ['goal']}}; }
    throw new Error('unexpected ' + url);
  });
  e.context.showResult = () => {};
  e.context.updateDownloadLabel = () => {};
  e.load('reviews.js');
  await e.context.loadLectureReview({id: 5, content: '原稿', quality_report: report, context: {materials: []}});
  const button = e.$('mark-reviewed');
  assert.equal(button.disabled, true);
  assert.equal(button.textContent, '还差 3 项');
  await e.context.reviewChecks.toggle(['goal'], true);
  assert.deepEqual(ticks, [{revision: 0, code: 'goal', checked: true}], 'one click ticks one item');
  assert.deepEqual([...e.context.reviewChecks.ticked()], ['goal']);
  assert.equal(button.textContent, '还差 2 项');
  assert.equal(button.disabled, true, 'the version is not reviewed until every item is ticked');
  await e.context.reviewChecks.toggle(['math', 'examples'], true);
  assert.deepEqual(ticks[1], {revision: 0, code: '*', checked: true}, '全部勾选 saves in one request');
  assert.equal(button.textContent, '完成复核');
  assert.equal(button.disabled, false);
}

async function lessonPageTicksWholeChaptersAndSavesWhenGenerating() {
  const point = (id, chapter, upload) => ({id, chapter, name: '点' + id, summary: '', archived: false,
    sources: upload ? [{source_url: `upload:${upload}#p1-2`, source_title: '第二章.pdf'}] : []});
  const points = [1, 2, 3].map(id => point(id, '第一章')).concat(
    Array.from({length: 62}, (_, i) => point(10 + i, '第二章', i < 2 ? 'u1' : '')));
  const posts = [], submitted = [];
  let topics = {};
  const e = environment(async (url, options) => {
    if (url === '/api/course-tasks' && options?.method === 'POST') {
      const body = JSON.parse(options.body); posts.push(body);
      const task = {...body, custom: true, course_id: 2, knowledge_names: body.knowledge_ids.map(id => '点' + id), revision: 0};
      topics = {k1: task};
      return {key: 'k1', task};
    }
    if (url === '/api/course-tasks') return {topics, knowledge_points: []};
    if (url.startsWith('/api/uploads')) return {uploads: []};
    if (url.endsWith('/materials')) return {materials: []};
    throw new Error('unexpected ' + url);
  });
  let hash = '#lesson/new';
  e.context.location = {get hash() { return hash; }, set hash(value) { hash = '#' + value.replace(/^#/, ''); }};
  const course = {id: 2, name: '概率论', classes: [{id: 7, name: '一班', student_ids: [1]}]};
  e.context.workspaceScope = {courses: [course], course: () => course, courseId: () => 2, classId: () => 7, classOf: () => 7,
    courseLabel: c => c.name, set() {}, refresh: async () => {}, ready: Promise.resolve()};
  e.context.courseKnowledge = {load: async () => ({points}), refresh: async () => {}};
  e.context.students = [{id: 1, name: '甲', subtitle: '高一'}];
  e.context.refreshWorkspaceCatalog = async (key, who) => { if (key) { e.$('topic').value = key; e.$('student').value = who; } };
  e.context.loadContext = async () => {};
  e.context.openWorkspacePage = () => {};
  e.$('generate-form').requestSubmit = () => submitted.push(e.$('student').value);
  e.load('course-manager.js'); await flush(); await flush();
  const chapter = n => e.$('course-knowledge-groups').children[n].children[0];
  const form = id => e.$('course-task-form').listeners.input({target: {id}});
  // In a browser's order: the box changes, the form hears `input`, then the box's own handler runs.
  const tick = (box, on = true) => { box.checked = on; e.$('course-task-form').listeners.input({target: box}); box.onchange(); };
  const single = (n, i) => e.$('course-knowledge-groups').children[n].children[1].children[1 + i].children[0];
  assert.equal(e.$('page-workbench').dataset.view, 'lesson', '#lesson/new shows the editor on the 备课 page');
  assert.equal(e.$('course-audience').value, 'class:7', 'the whole current class is the default');
  assert.equal(e.$('use-course-task').disabled, true, 'nothing chosen yet');

  tick(chapter(0));
  assert.equal(e.$('course-knowledge-count').textContent, '已选 3 / 60');
  assert.deepEqual([e.$('course-chapter').value, e.$('course-task-title').value, e.$('course-goal').value],
    ['第一章', '点1、点2与点3', '理解并掌握点1、点2与点3']);
  tick(single(0, 1), false);
  assert.equal(e.$('course-knowledge-count').textContent, '已选 2 / 60');
  assert.deepEqual([chapter(0).checked, chapter(0).indeterminate, e.$('course-goal').value], [false, true, '理解并掌握点1与点3']);
  tick(single(0, 1));
  assert.equal(chapter(0).checked, true);
  // Over the limit nothing is dropped: the page says so and waits.
  e.$('course-knowledge-all').onclick();
  assert.equal(e.$('course-knowledge-count').textContent, '已选 65 / 60');
  assert.match(e.$('course-generate-note').textContent, /请再取消 5 个/);
  assert.deepEqual([e.$('use-course-task').disabled, e.$('save-course-task').disabled], [true, true]);
  e.$('course-knowledge-none').onclick();
  assert.equal(e.$('course-goal').value, '', 'an automatic goal follows the ticked points');

  // An upload brings in its own points; a goal the teacher wrote is left alone.
  e.$('course-goal').value = '自己写的目标'; form('course-goal');
  e.$('course-knowledge-source').value = 'u1'; e.$('course-knowledge-source').onchange();
  assert.equal(e.$('course-knowledge-count').textContent, '已选 2 / 60');
  assert.equal(chapter(1).indeterminate, true);
  assert.equal(e.$('course-goal').value, '自己写的目标');
  assert.match(e.$('course-manager-status').textContent, /第二章\.pdf/);
  tick(single(0, 0)); tick(single(0, 0), false);
  assert.equal(e.$('course-manager-status').textContent, '', 'the note about the upload goes once the choice changes');

  e.$('course-requirements').value = '多给一个反例';
  await e.$('use-course-task').onclick();
  assert.equal(posts.length, 1, '生成讲义 saves the lesson itself');
  assert.deepEqual([posts[0].knowledge_ids, posts[0].goal, posts[0].chapter, posts[0].preparation_copy],
    [[10, 11], '自己写的目标', '第二章', true]);
  assert.equal(e.$('teaching-requirements').value, '多给一个反例');
  assert.equal(e.$('retrieval-mode').value, 'anchored');
  assert.deepEqual(submitted, ['class:7']);
  assert.equal(hash, '#lesson/k1', 'the saved lesson is the one in the editor');
}

async function newLessonStartsWithRecommendedPoints() {
  const points = [1, 2, 3, 4].map(id => ({id, chapter: '第一章', name: '点' + id, summary: '', archived: false, sources: []}));
  const settle = async () => { for (let i = 0; i < 6; i++) { await new Promise(r => setTimeout(r, 0)); await flush(); } };
  // A new lesson page; `held` keeps the server's answers back until it resolves.
  function open(held = null) {
    const asked = [];
    const e = environment(async (url, options) => {
      if (url === '/api/course-tasks') return {topics: {}, knowledge_points: []};
      if (url.startsWith('/api/uploads')) return {uploads: []};
      if (url === '/api/courses/2/lesson-pacing') {
        const body = JSON.parse(options.body); asked.push(body);
        if (held) await held;
        const offered = body.teaching_options.duration === 90 ? [1, 2, 3, 4] : [1, 2];
        const ids = body.knowledge_ids.length ? body.knowledge_ids : body.recommend ? offered : [];
        return {verdict: ids.length ? 'fits' : 'empty', note: ids.length ? `预计约 ${ids.length * 20} 分钟，45 分钟的课够用。` : '',
          points: ids.map(id => ({id, name: '点' + id, minutes: 8, why: id === 2 ? ['不少学生还没掌握'] : []})),
          recommended: body.recommend ? offered : [], recommend_note: body.recommend ? '已按 45 分钟勾选了「第一章」里还没备过课的 2 个知识点（预计约 40 分钟），可以增减。' : ''};
      }
      throw new Error('unexpected ' + url);
    });
    let hash = '#lesson/new';
    e.context.location = {get hash() { return hash; }, set hash(value) { hash = '#' + value.replace(/^#/, ''); }};
    const course = {id: 2, name: '概率论', classes: [{id: 7, name: '一班', student_ids: [1]}]};
    e.context.workspaceScope = {courses: [course], course: () => course, courseId: () => 2, classId: () => 7, classOf: () => 7,
      courseLabel: c => c.name, set() {}, refresh: async () => {}, ready: Promise.resolve()};
    e.context.courseKnowledge = {load: async () => ({points}), refresh: async () => {}};
    e.context.students = [{id: 1, name: '甲', subtitle: '高一'}];
    e.context.readTeachingOptions = () => ({duration: e.duration || 45, lesson_type: 'new', detail: 'standard', examples: 2, exercises: 3});
    e.load('course-manager.js');
    const tick = n => { const box = e.$('course-knowledge-groups').children[0].children[1].children[1 + n].children[0];
      box.checked = true; e.$('course-task-form').listeners.input({target: box}); box.onchange(); };
    return {e, asked, tick};
  }

  const {e, asked, tick} = open(); await settle();
  assert.deepEqual(asked[0], {audience: 'class:7', knowledge_ids: [], recommend: true,
    teaching_options: {duration: 45, lesson_type: 'new', detail: 'standard', examples: 2, exercises: 3}});
  assert.equal(e.$('course-knowledge-count').textContent, '已选 2 / 60', 'an empty new lesson starts with the recommended points');
  assert.equal(e.$('course-goal').value, '理解并掌握点1与点2', 'the goal follows them like ticked points');
  assert.equal(e.$('course-pacing').hidden, false);
  assert.match(e.$('course-pacing-detail').textContent, /还没备过课的 2 个知识点/);
  // Untouched, the recommendation follows a longer lesson.
  e.duration = 90; e.$('lesson-duration').listeners.change(); await settle();
  assert.equal(e.$('course-knowledge-count').textContent, '已选 4 / 60', 'an untouched recommendation follows the length');
  e.duration = 45; e.$('lesson-duration').listeners.change(); await settle();
  assert.equal(e.$('course-knowledge-count').textContent, '已选 2 / 60');
  // A tick afterwards asks again, without recommending, and the reasons replace the note.
  tick(2);
  await new Promise(r => setTimeout(r, 300)); await settle();
  assert.deepEqual([asked.at(-1).knowledge_ids, asked.at(-1).recommend], [[1, 2, 3], false]);
  assert.equal(e.$('course-pacing-note').textContent, '预计约 60 分钟，45 分钟的课够用。');
  assert.equal(e.$('course-pacing-detail').textContent, '点2：不少学生还没掌握');
  e.duration = 90; e.$('lesson-duration').listeners.change(); await settle();
  assert.equal(e.$('course-knowledge-count').textContent, '已选 3 / 60', 'once the teacher has ticked, the length changes only the estimate');
  // Clearing every tick is a choice too: nothing comes back on its own.
  e.$('course-knowledge-none').onclick(); e.$('lesson-duration').listeners.change(); await settle();
  assert.equal(e.$('course-knowledge-count').textContent, '已选 0 / 60');

  // The teacher ticks before the recommendation arrives: their choice stays.
  let release; const late = open(new Promise(r => { release = r; })); await settle();
  assert.equal(late.asked[0].recommend, true);
  late.tick(3); release();
  await new Promise(r => setTimeout(r, 300)); await settle();
  assert.equal(late.e.$('course-knowledge-count').textContent, '已选 1 / 60', 'a recommendation never replaces ticked points');
}

async function lessonAudienceFollowsTheLectureTarget() {
  // The real scope, lecture side and lesson editor together, as the 备课 page runs them.
  const course = {id: 2, name: '概率论', stage: '大学', lesson_keys: ['k1'],
    classes: [{id: 7, name: '一班', student_ids: [1, 2]}, {id: 8, name: '二班', student_ids: [3]}]};
  const lesson = {title: '条件概率', custom: true, course_id: 2, chapter: '第一章', goal: '理解条件概率', revision: 0};
  const contexts = [], saves = [], submitted = [];
  const answer = async (url, options = {}) => {
    if (url === '/api/courses') return {unassigned_students: 0, courses: [course]};
    if (url === '/api/workspace-scope') return {scope: options.method === 'PUT' ? JSON.parse(options.body) : {course: 2, classes: {2: 7}}};
    if (url === '/api/bootstrap') return {configured: true, history: [], topics: {k1: {...lesson, student_ids: [1, 2, 3]}},
      students: [1, 2, 3].map(id => ({id, name: '学生' + id, subtitle: '高一'}))};
    if (url.startsWith('/api/course-tasks') && options.method) { saves.push(url); throw new Error('the lesson must not be saved'); }
    if (url === '/api/course-tasks') return {topics: {k1: {...lesson, knowledge_ids: [1], knowledge_names: ['条件概率']}}, knowledge_points: []};
    if (url === '/api/course-tasks/k1/materials') return {materials: []};
    if (url.startsWith('/api/uploads')) return {uploads: []};
    if (url.startsWith('/api/context?')) {
      const query = new URLSearchParams(url.split('?')[1]);
      contexts.push(query.has('class_id') ? 'class:' + query.get('class_id') : query.get('student_id'));
      return {student: {name: '', profile: ''}, materials: [], topic: {key: 'k1', ...lesson, preparation_copy: true, lesson_plan: ''}};
    }
    throw new Error('unexpected ' + url);
  };
  const e = environment(answer);
  // app.js brings its own api() over fetch.
  e.context.fetch = async (url, options) => {
    try { const body = await answer(url, options); return {ok: true, json: async () => body}; }
    catch (error) { return {ok: false, status: 400, json: async () => ({error: error.message})}; }
  };
  const listeners = {};
  e.context.addEventListener = (type, fn) => { (listeners[type] ||= []).push(fn); };
  e.context.dispatchEvent = event => { for (const fn of listeners[event.type] || []) fn(event); };
  e.context.CustomEvent = CustomEvent; e.context.queueMicrotask = queueMicrotask;
  e.context.localStorage = {getItem: () => null, setItem() {}};
  e.context.location = {hash: '#workbench'};
  e.context.courseKnowledge = {load: async () => ({points: []}), refresh: async () => {}};
  e.context.openWorkspacePage = () => {};
  // Options and the two 讲给谁 lists as a browser has them: values are text, and a list whose chosen
  // option is gone falls back to its first one.
  const text = node => { let value = ''; Object.defineProperty(node, 'value', {get: () => value, set: v => { value = String(v); }}); };
  const make = e.context.document.createElement;
  e.context.document.createElement = tag => { const node = make(tag); if (tag === 'option') text(node); return node; };
  for (const id of ['student', 'course-audience']) {
    const node = e.$(id), replace = node.replaceChildren.bind(node), offered = () => node.children.flatMap(n => n.tagName === 'OPTGROUP' ? n.children : [n]).map(o => o.value);
    let value = '';
    Object.defineProperty(node, 'value', {get: () => value, set: v => { value = offered().includes(String(v)) ? String(v) : ''; }});
    node.replaceChildren = (...nodes) => { replace(...nodes); if (!offered().includes(value)) value = offered()[0] ?? ''; };
  }
  e.$('generate-form').requestSubmit = () => submitted.push(e.$('student').value);
  e.load('context.js'); e.load('app.js'); e.load('course-manager.js');
  for (let i = 0; i < 6; i++) await flush();
  const audience = e.$('course-audience'), choose = value => { audience.value = value; audience.onchange(); };
  assert.equal(e.$('page-workbench').dataset.view, 'lesson');
  assert.deepEqual([e.$('student').value, audience.value], ['class:7', 'class:7'], 'the whole current class to begin with');

  // 学生 → 为该学生备课: 讲给谁 shows that student at once, and 生成讲义 writes for them.
  assert.equal(e.context.prepareLectureFor(1), true);
  assert.equal(audience.value, '1', '讲给谁 shows the student the page was opened for');
  await flush();
  assert.equal(contexts.at(-1), '1');
  await e.$('use-course-task').onclick();
  assert.deepEqual(submitted, ['1'], '生成讲义 writes for the target 讲给谁 shows');

  // Choosing in 讲给谁 moves the lecture side and reloads its materials, without saving the lesson.
  let before = contexts.length;
  choose('class:8');
  await flush();
  assert.deepEqual([e.$('student').value, e.context.workspaceScope.classId(), contexts.at(-1)], ['class:8', 8, 'class:8'],
    'another class: the class moves and the context is read for it');
  assert.ok(contexts.length > before);
  before = contexts.length;
  choose('2');
  await flush();
  assert.deepEqual([e.$('student').value, e.context.workspaceScope.classId(), audience.value], ['2', 7, '2']);
  assert.deepEqual(contexts.slice(before), ['2'], 'a student of another class: the context is read once, for them');
  assert.deepEqual(saves, [], '讲给谁 belongs to this lecture, not to the saved lesson');
  assert.equal(e.$('duplicate-course-task').disabled, false, 'the lesson is not marked as changed');
  assert.equal(e.$('course-generate-note').textContent, '');

  // A saved lecture brings its own target, and 讲给谁 follows it.
  vm.runInContext(`restoreLectureSettings(${JSON.stringify({topic_key: 'k1', topic: '条件概率', student_id: 3, class_id: 8, goal: '目标',
    context: {student: {name: '学生3', profile: ''}, materials: [], topic: {key: 'k1', ...lesson, preparation_copy: true, lesson_plan: ''}}})})`, e.context);
  assert.deepEqual([e.$('student').value, audience.value], ['3', '3']);

  // While a lecture is being written the target cannot move, here as on the lecture side.
  vm.runInContext('setBusy(true)', e.context);
  assert.deepEqual([e.$('student').disabled, audience.disabled], [true, true]);
  vm.runInContext('setBusy(false)', e.context);
  assert.equal(audience.disabled, false);
}

async function pageChangeDoesNotReplayEntryAnimations() {
  const e = environment(), ended = [];
  let animations = [], changeHash;
  e.context.document.addEventListener = (type, fn) => { if (type === 'animationend') ended.push(fn); };
  e.context.document.getAnimations = () => animations;
  e.context.document.body = new Element('body');
  e.context.addEventListener = (type, fn) => { if (type === 'hashchange') changeHash = fn; };
  e.context.scrollTo = () => {};
  e.context.history = {replaceState() {}};
  e.context.location = {hash: '#workbench'};
  e.context.MutationObserver = class { observe() {} };
  e.$('topic').options = [];
  e.load('navigation.js');
  const animation = (animationName, endTime = 200) => {
    const made = {animationName, finished: false, effect: {target: new Element(), getComputedTiming: () => ({endTime})}};
    made.finish = () => { made.finished = true; };
    return made;
  };
  const seen = animation('rise-in'), unseen = animation('rise-in'), tab = animation('fade-in'),
    arrive = animation('page-arrive'), waiting = animation('shimmer', Infinity);
  for (const one of [seen, arrive, waiting]) for (const fn of ended) fn({target: one.effect.target});
  animations = [seen, unseen, tab, arrive, waiting];
  const go = hash => { e.context.location.hash = hash; changeHash(); };
  go('#records');
  assert.deepEqual(animations.map(one => one.finished), [true, false, true, false, false],
    'a change of page ends what has played and the tab fade; new content, the page rise and spinners go on');
  for (const one of animations) one.finished = false;
  go('#records/quizzes');
  assert.ok(animations.every(one => !one.finished), 'switching a tab inside a page keeps its fade');
}

async function agentSwitchesSaveAndRevert() {
  const calls = [];
  let fail = false;
  const state = grading => ({agents: [{key: 'grading', label: '阅卷复查 Agent', enabled: grading},
      {key: 'retrieval', label: '学情检索 Agent', enabled: true}, {key: 'quiz', label: '答案核对 Agent', enabled: true}],
    tools: {model: 'm', status: 'supported', message: '工具调用可用，可以使用 Agent。', checked_at: null}});
  const e = environment(async (url, options) => {
    calls.push([url, options && JSON.parse(options.body)]);
    if (fail) throw new Error('数据库暂不可用，开关没有保存。');
    return state(!options);
  });
  const boxes = ['grading', 'retrieval', 'quiz'].map(key => {
    const box = new Element('input'); box.dataset.agent = key; box.parentElement = {textContent: key}; return box;
  });
  const panel = new Element('section'); panel.querySelectorAll = () => boxes;
  e.context.document.querySelector = selector => selector === '[data-settings="agents"]' ? panel : null;
  e.load('agents.js'); await flush();
  assert.deepEqual(boxes.map(box => [box.checked, box.disabled]), [[true, false], [true, false], [true, false]]);
  assert.match(e.$('agents-tools').textContent, /当前模型 m：工具调用可用/);
  boxes[0].checked = false; await boxes[0].listeners.change();
  assert.deepEqual(calls.at(-1), ['/api/agents', {enabled: {grading: false}}], 'one switch is saved on its own');
  assert.equal(boxes[0].checked, false);
  fail = true; boxes[1].checked = false; await boxes[1].listeners.change();
  assert.equal(boxes[1].checked, true, 'a switch that was not saved goes back');
  assert.equal(boxes[1].disabled, false);
  assert.match(e.$('agents-status').textContent, /没有保存/);
}

function agentTraceListsEveryStep() {
  const e = environment(); e.load('agent-trace.js');
  assert.equal(e.context.agentTrace.render(null), null);
  assert.equal(e.context.agentTrace.render({status: 'finished', trace: []}), null);
  const box = e.context.agentTrace.render({status: 'limit', note: '已用完 6 步', trace: [
    {step: 1, label: '重新识读', summary: '第 2 页下部：x = 3'},
    {step: 2, label: '提交评分', summary: '分数不能为负', error: 'refused'},
    {step: 2, label: '查参考答案', summary: '答案 x = 3'}]});
  assert.equal(box.tagName, 'DETAILS');
  const [summary, list, note] = box.children;
  assert.equal(summary.children[0].textContent, '处理过程（2 步）', 'steps are model calls, not tool calls');
  assert.match(summary.children[1].textContent, /未全部完成/);
  assert.equal(list.children.length, 3);
  assert.equal(list.children[1].className, 'agent-trace-step has-error');
  assert.deepEqual(list.children[0].children.map(c => c.textContent), ['重新识读', '第 2 页下部：x = 3']);
  assert.equal(note.textContent, '已用完 6 步');
}

async function gradingShowsWhatTheAgentDid() {
  const row = {id: 'x', filename: '答卷.pdf', status: 'completed', extracted: '…', reference_text: '', quiz_reference: null, objectives: [],
    result: {score: 10, max_score: 20, pending: 0, questions: [
      {number: '1', stem: '2+3=?', student_answer: '6', reference_answer: '5', basis: 'provided', max_score: 10, score: 0,
       status: 'graded', feedback: '算错。', review: {action: 'first_pass', from_score: 0, from_status: 'graded', note: ''}},
      {number: '2', stem: 'x+2=5', student_answer: 'x=3', reference_answer: 'x=3', basis: 'provided', max_score: 10, score: 10,
       status: 'graded', feedback: '放大后看清是 x=3。', cause: null, review: {action: 'changed', from_score: null, from_status: 'needs_review', note: ''}}]},
    agent: {ran: true, selected: [{number: '2', reasons: ['第一遍没能评分']}], questions: [{number: '2', action: 'changed',
      agent: {status: 'finished', trace: [{step: 1, label: '重新识读', summary: '第 1 页下部：x=3'}, {step: 2, label: '提交评分', summary: '10 / 10 分'}]}}]}};
  let shown = row;
  const sent = [];
  const e = environment(async url => url === '/api/grading' ? {records: []} : url === '/api/quizzes' ? {quizzes: []}
    : url === '/api/course-tasks' ? {students: [{id: 7, name: '许嘉禾', subtitle: '初一（2）班'}]} : shown);
  e.context.CustomEvent = class { constructor(name, options) { this.detail = options?.detail; } };
  e.context.localStorage = {getItem: () => 'x', setItem() {}};
  e.context.document.querySelector = () => null;
  e.context.FormData = class { constructor() { this.entries = []; } append(...pair) { this.entries.push(pair); } };
  e.context.fetch = async (url, options) => { sent.push(options.body.entries); return {ok: true, json: async () => ({id: 'x'})}; };
  e.load('agent-trace.js'); e.load('grading.js');
  for (let i = 0; i < 5; i++) await flush();
  const [note, first, second] = e.$('grading-results').children;
  assert.equal(note.textContent, '阅卷复查 Agent 核对了 1 题：1 题已改分。');
  const line = card => card.children.find(c => c.className === 'grading-review');
  assert.equal(line(first).children[1].textContent, '沿用第一遍');
  assert.equal(line(second).children[1].textContent, '已改分（原 待核对 → 10 分）');
  assert.equal(line(second).dataset.action, 'changed');
  const trace = second.children.find(c => c.tagName === 'DETAILS' && c.className === 'agent-trace');
  assert.equal(trace.children[0].children[0].textContent, '处理过程（2 步）');
  assert.ok(!first.children.some(c => c.className === 'agent-trace'), 'a question the agent did not take has no trace');
  assert.deepEqual(e.$('grading-student').children.map(o => [o.value, o.textContent]), [['', '不选择'], [7, '许嘉禾 · 初一（2）班']]);
  shown = {...row, status: 'checking', result: null, agent: {ran: true, selected: [{number: '1'}, {number: '2'}], questions: [{number: '1'}]}};
  e.$('grading-paper').files = [{size: 1}]; e.$('grading-reference').files = [{size: 1}];
  e.$('grading-student').value = '7';
  await e.$('grading-form').onsubmit({preventDefault() {}});
  assert.deepEqual(sent[0].find(([key]) => key === 'student_id'), ['student_id', '7'], 'whose paper it is travels with the upload');
  assert.equal(e.$('grading-status').textContent, '正在逐题核对（2/2）…');
  shown = {...row, agent: {version: 'grading-agent-v1', ran: false, reason: '阅卷复查 Agent 已在设置里关闭。'},
           result: {...row.result, questions: row.result.questions.map(({review, ...q}) => q)}};
  await e.$('grading-form').onsubmit({preventDefault() {}});
  for (let i = 0; i < 3; i++) await flush();
  const plain = e.$('grading-results').children;
  assert.equal(plain[0].textContent, '阅卷复查 Agent 已在设置里关闭。');
  assert.ok(!plain[1].children.some(c => c.className === 'grading-review'), 'without the agent there is no 处理 line');
  // The whole-paper read: its own status, who picked what, its steps, and why a question it picked was checked.
  shown = {...row, status: 'checking', result: null, agent: {ran: true, selected: [{number: '2', by: 'program'}], triage: null, questions: []}};
  await e.$('grading-form').onsubmit({preventDefault() {}});
  assert.equal(e.$('grading-status').textContent, '正在通读整份…');
  shown = {...row, agent: {...row.agent,
    selected: [{number: '1', by: 'agent', reasons: ['Agent 通读后挑出：作答 6 与参考答案 5 不同']}, {number: '2', by: 'program', reasons: ['第一遍没能评分']}],
    triage: {added: ['1'], note: '', agent: {status: 'finished', trace: [{step: 1, label: '挑出要复查的题', summary: '第 1 题：作答 6 与参考答案 5 不同'}]}}}};
  await e.$('grading-form').onsubmit({preventDefault() {}});
  for (let i = 0; i < 3; i++) await flush();
  const read = e.$('grading-results').children;
  assert.equal(read[0].textContent, '阅卷复查 Agent 核对了 2 题（自动检查挑出 1 题，Agent 通读后另挑 1 题）：1 题已改分。');
  assert.equal(read[1].children[0].children[0].textContent, '通读过程（1 步）');
  assert.equal(line(read[2]).children[1].textContent, '沿用第一遍（Agent 通读后挑出：作答 6 与参考答案 5 不同）');
  assert.equal(line(read[3]).children[1].textContent, '已改分（原 待核对 → 10 分）', 'a question the program picked keeps its line');
  for (const [selected, words] of [[[{number: '2', by: 'program'}], '（均由自动检查挑出，Agent 通读后未另行增加）'],
                                   [[{number: '1', by: 'agent'}], '（均为 Agent 通读后挑出）']]) {
    shown = {...row, agent: {...row.agent, selected, questions: [], triage: {added: [], note: '', agent: {status: 'finished', trace: []}}}};
    await e.$('grading-form').onsubmit({preventDefault() {}});
    for (let i = 0; i < 3; i++) await flush();
    assert.equal(e.$('grading-results').children[0].textContent, `阅卷复查 Agent 核对了 1 题${words}，分数都不变。`);
  }
  // A question handed to the teacher says why on its 处理 line.
  shown = {...row, agent: {...row.agent, triage: null}, result: {...row.result, questions: [{...row.result.questions[1], status: 'needs_review',
    score: null, review: {action: 'escalated', from_score: 2, from_status: 'graded', note: '两次识读不一致，没有改分，请对照原卷核对。'}}]}};
  await e.$('grading-form').onsubmit({preventDefault() {}});
  for (let i = 0; i < 3; i++) await flush();
  assert.equal(line(e.$('grading-results').children[1]).children[1].textContent, '交教师核对：两次识读不一致，没有改分，请对照原卷核对。');
}

// The lines between columns: limits while dragging and with keys, the kept width, and every line
// has a column in the page and a CSS width that follows it.
async function splittersKeepLimits() {
  const store = new Map();
  const context = vm.createContext({window: {}, document: {documentElement: {}}, console,
    localStorage: {getItem: key => store.has(key) ? store.get(key) : null, setItem: (key, value) => store.set(key, String(value)), removeItem: key => store.delete(key)}});
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../static/splitters.js'), 'utf8'), context);
  const {SPLITS, dragWidth, keyWidth, fitWidth, readWidth, keepWidth, mounted} = context.window.zhiyeSplitters;
  assert.equal(mounted.length, 0, 'nothing is placed without a page to measure');
  const split = name => SPLITS.find(item => item.name === name);
  const resources = split('resources'), handoff = split('handoff');
  // Dragging: a left column grows to the right until the adjacent column reaches its minimum.
  assert.equal(dragWidth(resources, 320, 60, 700), 380);
  assert.equal(dragWidth(resources, 320, 500, 600), 320 + 600 - resources.rest);
  assert.equal(dragWidth(resources, 320, 5000, 5000), resources.max);
  assert.equal(dragWidth(resources, 320, -500, 700), resources.min);
  // The shared bookmark panel grows as the line moves left.
  assert.equal(dragWidth(handoff, 296, -100, 700), 396);
  assert.equal(dragWidth(handoff, 296, 100, 700), handoff.min);
  // Keys move the line itself, a larger step with Shift; Home and End go to the limits.
  assert.equal(keyWidth(resources, 320, 'ArrowRight', false, 700), 336);
  assert.equal(keyWidth(resources, 320, 'ArrowLeft', true, 700), resources.min);
  assert.equal(keyWidth(handoff, 296, 'ArrowLeft', false, 700), 312);
  assert.equal(keyWidth(handoff, 296, 'ArrowRight', true, 700), handoff.min);
  assert.equal(keyWidth(resources, 320, 'Home', false, 700), resources.min);
  assert.equal(keyWidth(resources, 320, 'End', false, 560), 320 + 560 - resources.rest);
  assert.equal(keyWidth(resources, 320, 'Tab', false, 700), null);
  // A kept width gives way in a narrow window and comes back in a wide one.
  assert.equal(fitWidth(handoff, 440, 440, 340), 300);
  assert.equal(fitWidth(handoff, 440, 300, 900), 440);
  assert.equal(fitWidth(handoff, 440, 440, 100), handoff.min);
  // Kept in storage per line, read back within the limits; a double click forgets it.
  keepWidth(handoff, 320);
  assert.equal(store.get('zhiye-split-handoff'), '320');
  assert.equal(readWidth(handoff), 320);
  store.set('zhiye-split-handoff', '9999');
  assert.equal(readWidth(handoff), handoff.max);
  store.set('zhiye-split-handoff', 'wide');
  assert.equal(readWidth(handoff), null);
  keepWidth(handoff, null);
  assert.equal(store.has('zhiye-split-handoff'), false);
  // Every line names a column that is in the page, and the page's CSS follows its width.
  const page = fs.readFileSync(path.join(__dirname, '../templates/index.html'), 'utf8');
  assert.match(page, /src="\/static\/splitters\.js"/);
  assert.match(page, /href="\/static\/splitters\.css"/);
  const css = fs.readdirSync(path.join(__dirname, '../static')).filter(name => name.endsWith('.css'))
    .map(name => fs.readFileSync(path.join(__dirname, '../static', name), 'utf8')).join('\n');
  const tokens = selector => (selector.match(/[#.][\w-]+/g) || []).map(token => token.slice(1));
  for (const item of SPLITS) {
    assert.ok(item.min < item.max && item.rest > 0, item.name);
    for (const token of [...tokens(item.container), ...tokens(item.column), ...tokens(item.neighbor || '')]) {
      assert.ok(page.includes(`id="${token}"`) || new RegExp(`class="[^"]*\\b${token}\\b`).test(page), `${item.name}: ${token} is in the page`);
    }
    assert.ok(css.includes(`var(${item.variable || '--split-' + item.name}`), `${item.name}: a column follows its width`);
  }
}

const cases = {splittersKeepLimits, jobsPanelClearsAfterLastTask, agentSwitchesSaveAndRevert, agentTraceListsEveryStep, gradingShowsWhatTheAgentDid, reopenedLectureShowsItsNewestVersion, reviewItemsTickOneAtATime, lectureEvaluationStaysWithItsLecture, lessonPageTicksWholeChaptersAndSavesWhenGenerating, lessonAudienceFollowsTheLectureTarget, newLessonStartsWithRecommendedPoints, pageChangeDoesNotReplayEntryAnimations, anchoredChoiceCoversOnlyPassages, quickStartSendsTheConfirmedPoints, scopeChoiceKeptByServer, tourCardPlacement, knowledgeReviewMergesAndConfirms, duplicatesOpenAfterTheCheckAndSendEachDecision, studentEditKeepsItsBaseRevision, classTargetFollowsScope, richMarkdown, submissionCarriesPipelineChoices, markdownOrder, markdownFenceContent, automaticLengthRemainsOptional, imagePreviewOrder, uploadPreviewOrder, refreshingImagesKeepsLiveSelection, acceptedJobSurvivesHistoryFailure, backgroundCompletionPreservesPage, retrievalChoiceTravelsOnlyWhenChanged, learnerAgentPicksJoinTheSelection};
cases.teacherStopsWritingLecture = teacherStopsWritingLecture;
cases.lectureBookmarksRevealOnlyOneSection = lectureBookmarksRevealOnlyOneSection;
(async () => {
  const name = process.argv[2]; assert.ok(cases[name], 'choose a regression case');
  await cases[name](); console.log(name + ': OK');
})().catch(error => { console.error(error); process.exitCode = 1; });
