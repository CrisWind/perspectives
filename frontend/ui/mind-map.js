(function () {
  'use strict';

  const colors = { topic: '#403066', input: '#dcece8', view: '#ebe2fa', question: '#f8e6d6', note: '#e9e7f4' };
  const labels = { topic: '讨论问题', input: '我的输入', view: '讨论视角', question: '待确认', note: '我的笔记' };
  const format = 'perspectives-mind-map';
  const width = 240;
  const height = 88;

  function initial(session, card, claims, name) {
    const nodes = [];
    function add(text, kind, parent = null, sources = []) {
      if (typeof text !== 'string' || !text.trim()) return;
      const cleanText = text.trim().slice(0, 2000);
      if (kind === 'view' || kind === 'question') {
        const normalized = cleanText.replace(/\s+/g, '');
        const existing = nodes.find(n =>
          n.parent === parent && n.kind === kind && n.text.replace(/\s+/g, '') === normalized);
        if (existing) {
          existing.sources = [...new Map([...existing.sources, ...sources].map(s => [s.id, s])).values()].slice(0, 8);
          return existing.id;
        }
      }
      const id = 'n' + nodes.length;
      nodes.push({ id, parent, text: cleanText, kind, sources, dx: 0, dy: 0 });
      return id;
    }
    const root = add(session?.dilemma || '本次讨论', 'topic');
    const mine = add('我的想法', 'input', root);
    add(session?.leaning, 'input', mine);
    for (const reason of session?.reasons || []) add(reason.text || reason, 'input', mine);
    for (const fact of session?.facts || []) add(fact, 'input', mine);
    const views = add('其他视角', 'view', root);
    const sourceFor = ids => (ids || []).flatMap(id => {
      const item = claims.get(id);
      return item ? [{ id, name: name(item.entry.persona_id), text: item.claim.text }] : [];
    }).slice(0, 8);
    const trade = card.core_tradeoff;
    if (trade) add(trade.summary || [trade.a, trade.b].filter(Boolean).join(' ↔ '), 'view', views);
    const blindSpots = (card.blind_spots || []).slice(0, 6);
    const questionIds = new Set(blindSpots.flatMap(item => item.claim_ids || []));
    for (const item of (card.reason_checks || []).slice(0, 5)) {
      const sources = sourceFor(item.claim_ids);
      const seenSpeakers = new Set();
      for (const perspective of sources) {
        if (questionIds.has(perspective.id) || seenSpeakers.has(perspective.name)) continue;
        add(perspective.text, 'view', views, [perspective]);
        seenSpeakers.add(perspective.name);
        if (seenSpeakers.size === 2) break;
      }
    }
    const open = add('还有什么要确认？', 'question', root);
    for (const item of blindSpots) add(item.text, 'question', open, sourceFor(item.claim_ids));
    for (const item of (card.next_steps || []).slice(0, 3)) add(item, 'question', open);
    return { format, version: 1, nodes };
  }

  function validate(value) {
    if (value?.format !== format || value.version !== 1 || !Array.isArray(value.nodes) ||
        !value.nodes.length || value.nodes.length > 80) throw new Error('请选择有效的 Perspectives 导图文件。');
    const string = (value, max) => typeof value === 'string' && value.trim() && value.length <= max;
    const nodes = value.nodes.map(n => {
      if (!n || !string(n.id, 64) || !string(n.text, 2000) || !Object.hasOwn(colors, n.kind) ||
          ![n.dx, n.dy].every(v => Number.isFinite(v) && Math.abs(v) <= 2000) ||
          !Array.isArray(n.sources) || n.sources.length > 8) throw new Error('导图节点格式无效。');
      const sources = n.sources.map(s => {
        if (!s || !string(s.id, 64) || !string(s.name, 120) || !string(s.text, 4000)) throw new Error('节点来源格式无效。');
        return { id: s.id, name: s.name, text: s.text };
      });
      return { id: n.id, parent: n.parent, text: n.text, kind: n.kind, dx: n.dx, dy: n.dy, sources };
    });
    const byId = new Map(nodes.map(n => [n.id, n]));
    if (byId.size !== nodes.length || nodes.filter(n => n.parent === null).length !== 1) throw new Error('导图必须有一个中心节点。');
    for (const n of nodes) {
      const seen = new Set([n.id]);
      let current = n;
      while (current.parent !== null) {
        if (seen.size > 10 || seen.has(current.parent) || !byId.has(current.parent)) throw new Error('导图连接无效或层级过深。');
        seen.add(current.parent);
        current = byId.get(current.parent);
      }
    }
    return { format, version: 1, nodes };
  }

  function layout(nodes) {
    const positions = new Map();
    let row = 0;
    function visit(n, depth) {
      const children = nodes.filter(child => child.parent === n.id);
      const rows = children.map(child => visit(child, depth + 1));
      const y = rows.length ? (rows[0] + rows.at(-1)) / 2 : row++ * 110;
      positions.set(n.id, { x: depth * 310 + n.dx, y: y + n.dy });
      return y;
    }
    visit(nodes.find(n => n.parent === null), 0);
    const points = [...positions.values()];
    const left = Math.min(...points.map(p => p.x));
    const top = Math.min(...points.map(p => p.y));
    for (const p of points) { p.x += 20 - left; p.y += 20 - top; }
    return { positions, w: Math.max(...points.map(p => p.x)) + width + 20,
      h: Math.max(...points.map(p => p.y)) + height + 20 };
  }

  function draw(canvas, nodes, frame, selected, scale) {
    canvas.width = Math.ceil(frame.w * scale);
    canvas.height = Math.ceil(frame.h * scale);
    const ctx = canvas.getContext('2d');
    ctx.scale(scale, scale);
    ctx.fillStyle = '#faf7fc';
    ctx.fillRect(0, 0, frame.w, frame.h);
    ctx.strokeStyle = '#a898b6';
    ctx.lineWidth = 2;
    for (const n of nodes) {
      if (n.parent === null) continue;
      const a = frame.positions.get(n.parent), b = frame.positions.get(n.id);
      const x = a.x + width, y = a.y + height / 2, end = b.y + height / 2;
      const middle = (x + b.x) / 2;
      ctx.beginPath();
      ctx.moveTo(x, y);
      ctx.bezierCurveTo(middle, y, middle, end, b.x, end);
      ctx.stroke();
    }
    for (const n of nodes) {
      const { x, y } = frame.positions.get(n.id);
      ctx.beginPath();
      ctx.roundRect(x, y, width, height, 14);
      ctx.fillStyle = colors[n.kind];
      ctx.fill();
      if (n.id === selected) { ctx.strokeStyle = '#8350b4'; ctx.stroke(); }
      ctx.fillStyle = n.kind === 'topic' ? '#fff' : '#352744';
      ctx.font = '12px Microsoft YaHei, sans-serif';
      ctx.fillText(labels[n.kind], x + 14, y + 20);
      ctx.font = '15px Microsoft YaHei, sans-serif';
      const chars = Array.from(n.text.replace(/\s+/g, ' '));
      for (let line = 0; line < 3 && chars.length; line++) {
        let text = chars.shift();
        while (chars.length && ctx.measureText(text + chars[0] + '…').width < width - 28) text += chars.shift();
        ctx.fillText(text + (line === 2 && chars.length ? '…' : ''), x + 14, y + 40 + line * 18);
      }
    }
  }

  function element(tag, text, parent) {
    const el = document.createElement(tag);
    if (text) el.textContent = text;
    parent?.append(el);
    return el;
  }

  function mount(host, { session, card, claims, name, reveal, standalone = false, savedId, archived, transcript = [], focusNode }) {
    const key = 'perspectives.mind-map.v1:' + (session?.id || savedId || 'workspace');
    let model = initial(session, card, claims, name);
    let stored = false;
    try {
      const data = !archived && localStorage.getItem(key);
      if (data) { model = validate(JSON.parse(data)); stored = true; }
    } catch { /* A blocked or invalid cache does not prevent editing. */ }
    if (archived) model = validate(archived.graph);
    const links = Array.isArray(archived?.graph.links) ? [...archived.graph.links] : [];
    let selected = model.nodes.find(n => n.parent === null).id;
    if (model.nodes.some(n => n.id === focusNode)) selected = focusNode;
    const undoStack = [], redoStack = [], folded = new Set();
    let zoom = 1;
    let dragged = null;
    host.replaceChildren();
    host.classList.add('mind-map');
    const toolbar = element('div', null, host);
    toolbar.className = 'mind-map-toolbar';
    const action = (parent, text, run) => {
      const btn = element('button', text, parent);
      btn.type = 'button';
      btn.onclick = run;
      return btn;
    };
    const status = element('p', stored ? '已恢复此浏览器保存的导图' : '双击节点编辑，拖到另一节点可调整分支。', host);
    status.setAttribute('role', 'status');
    const viewport = element('div', null, host);
    viewport.className = 'mind-map-viewport';
    viewport.tabIndex = 0;
    viewport.setAttribute('aria-label', '可滚动的思维导图');
    const surface = element('div', null, viewport);
    surface.className = 'mind-map-surface';
    const canvas = element('canvas', null, surface);
    canvas.setAttribute('aria-hidden', 'true');
    const overlay = element('div', null, surface);
    viewport.onpointerdown = event => {
      if (event.pointerType !== 'mouse' || event.button !== 0 || event.target.closest('button,textarea')) return;
      const { clientX: x, clientY: y, pointerId } = event;
      const left = viewport.scrollLeft, top = viewport.scrollTop;
      viewport.setPointerCapture(pointerId);
      viewport.onpointermove = move => viewport.scrollTo(left + x - move.clientX, top + y - move.clientY);
      viewport.onlostpointercapture = () => { viewport.onpointermove = null; };
    };
    const editor = element('form', null, host);
    editor.className = 'mind-map-editor';
    const title = element('label', '节点文字', editor);
    const input = element('textarea', null, title);
    input.maxLength = 2000;
    input.required = true;
    const parentLabel = element('label', '连接到', editor);
    const parent = element('select', null, parentLabel);
    const controls = element('div', null, editor);
    controls.className = 'mind-map-toolbar';
    const save = element('button', '保存节点', controls);
    save.type = 'submit';
    const remove = action(controls, '删除节点', () => {
      const n = current();
      change(model.nodes.filter(item => item.id !== n.id).map(item =>
        item.parent === n.id ? { ...item, parent: n.parent } : item), n.parent);
    });
    for (const [label, dx, dy] of [['←', -24, 0], ['↑', 0, -24], ['↓', 0, 24], ['→', 24, 0]]) {
      action(controls, label, () => {
        const n = current();
        updateNode(n.id, {
          dx: Math.max(-2000, Math.min(2000, n.dx + dx)),
          dy: Math.max(-2000, Math.min(2000, n.dy + dy)),
        });
      }).setAttribute('aria-label', '移动节点 ' + label);
    }
    const sources = element('div', null, editor);
    const memory = element('aside', null, host);
    memory.className = 'history-related';
    const current = () => model.nodes.find(n => n.id === selected);
    function persist() {
      if (archived) { status.textContent = '有未保存的修改，请点「保存到历史」。'; return; }
      try {
        localStorage.setItem(key, JSON.stringify(model));
        status.textContent = '已保存到此浏览器';
      } catch { status.textContent = '浏览器无法保存，请导出 JSON 保留修改。'; }
    }
    function change(nodes, id) {
      try {
        const next = validate({ ...model, nodes });
        undoStack.push({ model, selected });
        if (undoStack.length > 50) undoStack.shift();
        redoStack.length = 0;
        model = next;
        selected = id;
        persist();
        render();
        return true;
      } catch (error) { status.textContent = error.message; return false; }
    }
    function updateNode(id, fields) {
      return change(model.nodes.map(n => n.id === id ? { ...n, ...fields } : n), id);
    }
    function restore(from, to) {
      if (!from.length) return;
      to.push({ model, selected });
      ({ model, selected } = from.pop());
      folded.clear();
      persist();
      render();
    }
    function visibleNodes() {
      const result = [];
      function visit(n) {
        result.push(n);
        if (!folded.has(n.id)) model.nodes.filter(child => child.parent === n.id).forEach(visit);
      }
      visit(model.nodes.find(n => n.parent === null));
      return result;
    }
    function canMove(id, parentId) {
      let node = model.nodes.find(n => n.id === parentId);
      while (node) {
        if (node.id === id) return false;
        node = model.nodes.find(n => n.id === node.parent);
      }
      return true;
    }
    function editInline(id) {
      const anchor = [...overlay.querySelectorAll('button')].find(btn => btn.dataset.node === id);
      if (!anchor || overlay.querySelector('textarea')) return;
      const field = element('textarea', null, overlay);
      field.className = 'mind-map-inline';
      field.setAttribute('aria-label', '直接编辑节点');
      field.maxLength = 2000;
      field.value = current().text;
      field.style.cssText = anchor.style.cssText;
      field.focus();
      field.select();
      const finish = save => {
        if (!field.isConnected) return;
        const text = field.value.trim();
        field.remove();
        if (save && text && text !== current().text) updateNode(id, { text });
      };
      field.onblur = () => finish(true);
      field.onkeydown = event => {
        if (event.isComposing) return;
        if (event.key === 'Escape' || (event.key === 'Enter' && !event.shiftKey)) {
          event.preventDefault();
          finish(event.key === 'Enter');
          overlay.querySelector('[aria-pressed="true"]')?.focus();
        }
      };
    }
    editor.onsubmit = event => {
      event.preventDefault();
      if (!input.value.trim()) { status.textContent = '请输入节点文字。'; return; }
      change(model.nodes.map(n => n.id === selected
        ? { ...n, text: input.value.trim(), parent: n.parent === null ? null : parent.value } : n), selected);
    };
    function renderGraph() {
      const nodes = visibleNodes();
      const frame = layout(nodes);
      draw(canvas, nodes, frame, null, Math.min(2, 4096 / Math.max(frame.w, frame.h)));
      surface.style.zoom = zoom;
      canvas.style.width = frame.w + 'px';
      canvas.style.height = frame.h + 'px';
      overlay.replaceChildren();
      for (const n of nodes) {
        const p = frame.positions.get(n.id);
        const btn = action(overlay, '', () => {
          selected = n.id;
          render(false);
        });
        btn.dataset.node = n.id;
        btn.ondblclick = () => editInline(n.id);
        btn.draggable = n.parent !== null;
        btn.ondragstart = event => {
          dragged = n.id;
          event.dataTransfer.setData('text/plain', n.id);
          event.dataTransfer.effectAllowed = 'move';
        };
        btn.ondragend = () => { dragged = null; };
        btn.ondragover = event => {
          if (!dragged || !canMove(dragged, n.id)) return;
          event.preventDefault();
          btn.classList.add('drop-target');
        };
        btn.ondragleave = () => btn.classList.remove('drop-target');
        btn.ondrop = event => {
          event.preventDefault();
          btn.classList.remove('drop-target');
          if (!dragged || !canMove(dragged, n.id)) return;
          const id = dragged;
          dragged = null;
          folded.delete(n.id);
          updateNode(id, { parent: n.id, dx: 0, dy: 0 });
        };
        btn.setAttribute('aria-label', labels[n.kind] + '：' + n.text);
        btn.setAttribute('aria-pressed', String(n.id === selected));
        Object.assign(btn.style, { left: p.x + 'px', top: p.y + 'px', width: width + 'px', height: height + 'px' });
      }
    }
    function render(graph = true) {
      if (graph) renderGraph();
      else for (const btn of overlay.querySelectorAll('button')) {
        btn.setAttribute('aria-pressed', String(btn.dataset.node === selected));
      }
      undo.disabled = !undoStack.length;
      redo.disabled = !redoStack.length;
      const n = current();
      input.value = n.text;
      parent.replaceChildren();
      parentLabel.hidden = remove.hidden = n.parent === null;
      for (const option of model.nodes.filter(item => canMove(selected, item.id))) {
        const entry = element('option', option.text.slice(0, 60), parent);
        entry.value = option.id;
      }
      parent.value = n.parent || '';
      sources.replaceChildren();
      for (const source of n.sources) {
        const details = element('details', null, sources);
        element('summary', '原始论点 · ' + source.name, details);
        element('p', source.text, details);
        if (reveal && claims.get(source.id)?.claim.text === source.text) action(details, '回看发言', () => reveal(source.id));
      }
      if (session?.id || archived) {
        PerspectivesHistory.related(memory, session?.id || savedId, selected, links, () => {
          status.textContent = '关联已修改，请点「保存到历史」。';
          render(false);
        });
      }
    }
    function addNode(parentId) {
      folded.delete(parentId);
      const id = 'user-' + Date.now() + '-' + Math.random().toString(36).slice(2);
      if (change([...model.nodes, { id, parent: parentId, text: '新节点', kind: 'note', sources: [], dx: 0, dy: 0 }], id)) editInline(id);
    }
    action(toolbar, '添加子节点', () => addNode(selected));
    const undo = action(toolbar, '撤销', () => restore(undoStack, redoStack));
    const redo = action(toolbar, '重做', () => restore(redoStack, undoStack));
    action(toolbar, '折叠／展开分支', () => {
      if (folded.has(selected)) folded.delete(selected);
      else folded.add(selected);
      renderGraph();
    });
    host.addEventListener('keydown', event => {
      if (event.target.matches('textarea,input,select') || event.isComposing) return;
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'z') {
        event.preventDefault();
        if (event.shiftKey) redo.click();
        else undo.click();
      } else if (event.target.matches('button[data-node]') &&
          (event.key === 'Enter' || event.key === 'Insert')) {
        event.preventDefault();
        selected = event.target.dataset.node;
        addNode(event.key === 'Insert' ? selected : current().parent || selected);
      } else if (event.target.matches('button[data-node]') && event.key === 'F2') {
        event.preventDefault();
        selected = event.target.dataset.node;
        editInline(selected);
      }
    });
    action(toolbar, '缩小', () => { zoom = Math.max(.2, zoom / 1.2); renderGraph(); });
    action(toolbar, '放大', () => { zoom = Math.min(2, zoom * 1.2); renderGraph(); });
    action(toolbar, '适应窗口', () => {
      const frame = layout(visibleNodes());
      zoom = Math.min(1, viewport.clientWidth / frame.w, viewport.clientHeight / frame.h);
      renderGraph();
      viewport.scrollTo(0, 0);
    });
    action(toolbar, '定位中心', () => {
      const root = model.nodes.find(n => n.parent === null);
      const point = layout(visibleNodes()).positions.get(root.id);
      viewport.scrollTo(point.x * zoom - 16, Math.max(0, (point.y + height / 2) * zoom - viewport.clientHeight / 2));
    });
    if (session?.id || archived) {
      const saveHistory = action(toolbar, '保存到历史', async () => {
        saveHistory.disabled = true;
        try {
          const id = session?.id || savedId;
          await PerspectivesHistory.api(PerspectivesHistory.documentPath(id), 'PUT', {
            title: model.nodes.find(n => n.parent === null).text,
            graph: { ...model, links: links.filter(link => model.nodes.some(node => node.id === link.from)) },
            transcript: archived?.transcript || transcript,
          });
          status.textContent = '已保存到账号的历史讨论。';
        } catch (error) { status.textContent = error.message + '。请检查登录状态或重试。'; }
        finally { saveHistory.disabled = false; }
      });
      if (!archived) {
        const historyLink = element('a', '我的讨论 / 登录', toolbar);
        historyLink.href = './mind-map/?account=1';
        historyLink.target = '_blank';
        historyLink.rel = 'noopener';
      }
    }
    function download(blob, extension) {
      const url = URL.createObjectURL(blob);
      const link = element('a', null, document.body);
      link.href = url;
      link.download = 'perspectives-mind-map.' + extension;
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    }
    action(toolbar, '导出 PNG', () => {
      const exportCanvas = document.createElement('canvas');
      const frame = layout(model.nodes);
      draw(exportCanvas, model.nodes, frame, null, Math.min(2, 8192 / Math.max(frame.w, frame.h)));
      exportCanvas.toBlob(blob => {
        if (blob) download(blob, 'png');
        else status.textContent = '图片导出失败，请重试。';
      }, 'image/png');
    });
    action(toolbar, '导出 JSON', () => download(new Blob([JSON.stringify(model, null, 2)], { type: 'application/json' }), 'json'));
    action(toolbar, '导出 Markdown', () => {
      const lines = [];
      function write(n, depth) {
        const indent = '  '.repeat(depth);
        lines.push(indent + '- **' + labels[n.kind] + '** ' + n.text.replace(/\r?\n/g, ' '));
        for (const source of n.sources) lines.push(indent + '  - 来源 · ' + source.name + ' — ' + source.text.replace(/\r?\n/g, ' '));
        model.nodes.filter(child => child.parent === n.id).forEach(child => write(child, depth + 1));
      }
      write(model.nodes.find(n => n.parent === null), 0);
      download(new Blob([lines.join('\n') + '\n'], { type: 'text/markdown;charset=utf-8' }), 'md');
    });
    if (!standalone) {
      action(toolbar, '重新生成导图', () => {
        if (!window.confirm('重新生成会替换这张导图的编辑内容。需要保留修改时，请先导出 JSON。')) return;
        const generated = initial(session, card, claims, name);
        change(generated.nodes, generated.nodes[0].id);
      });
      const link = element('a', '打开导图工作台', toolbar);
      link.href = './mind-map/?discussion=' + encodeURIComponent(session?.id || 'workspace');
      link.addEventListener('click', persist);
    }
    const file = element('input', null, toolbar);
    file.type = 'file';
    file.accept = '.json,application/json';
    file.hidden = true;
    action(toolbar, '导入 JSON', () => file.click());
    file.onchange = async () => {
      const chosen = file.files[0];
      file.value = '';
      if (!chosen) return;
      try {
        if (chosen.size > 4_000_000) throw new Error('导图文件过大。');
        const imported = validate(JSON.parse(await chosen.text()));
        if (!window.confirm('用此文件替换当前导图？可先导出现有导图作为备份。')) return;
        change(imported.nodes, imported.nodes.find(n => n.parent === null).id);
      } catch (error) { status.textContent = '导入失败：' + error.message; }
    };
    render();
    requestAnimationFrame(() => {
      const point = layout(model.nodes).positions.get(selected);
      viewport.scrollTop = Math.max(0, point.y - viewport.clientHeight / 2 + height / 2);
    });
  }

  window.PerspectivesMindMap = { mount };
})();
