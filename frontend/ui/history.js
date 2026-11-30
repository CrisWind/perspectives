(() => {
  'use strict';
  async function api(path, method = 'GET', body) {
    const response = await window.fetch('/api/history' + path, {
      method, credentials: 'same-origin', cache: 'no-store',
      ...(body ? { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {}),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : '请求失败，请重试。');
    return data;
  }
  const documentPath = id => '/documents/' + encodeURIComponent(id);

  function related(panel, currentId, selected, links, refresh) {
    panel.replaceChildren();
    const heading = document.createElement('h3');
    heading.textContent = '关联的历史节点';
    panel.append(heading);
    for (const link of links.filter(link => link.from === selected)) {
      const card = document.createElement('div');
      card.className = 'history-memory';
      const open = document.createElement('a');
      open.href = '/mind-map/?history=' + encodeURIComponent(link.document) + '&node=' + encodeURIComponent(link.node);
      open.textContent = '打开历史节点';
      api(documentPath(link.document)).then(record => {
        const node = record.graph.nodes?.find(node => node.id === link.node);
        open.textContent = node?.text || '该历史节点已删除';
      }).catch(() => { open.textContent = '历史记录不可用'; });
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.textContent = '解除关联';
      remove.onclick = () => { links.splice(links.indexOf(link), 1); refresh(); };
      card.append(open, remove);
      panel.append(card);
    }
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = '关联旧节点';
    panel.append(button);
    button.onclick = async () => {
      button.disabled = true;
      const picker = document.createElement('div');
      panel.append(picker);
      try {
        const records = (await api('/documents')).filter(record => record.id !== currentId);
        if (!records.length) { picker.textContent = '请先保存另一场讨论。'; return; }
        const docs = new Option('选择历史讨论', '');
        const docSelect = document.createElement('select');
        docSelect.setAttribute('aria-label', '历史讨论');
        docSelect.add(docs);
        records.forEach(record => docSelect.add(new Option(record.title, record.id)));
        const nodeSelect = document.createElement('select');
        nodeSelect.setAttribute('aria-label', '历史节点');
        nodeSelect.disabled = true;
        const add = document.createElement('button');
        add.type = 'button';
        add.textContent = '确认关联';
        add.disabled = true;
        picker.append(docSelect, nodeSelect, add);
        docSelect.onchange = async () => {
          const id = docSelect.value;
          nodeSelect.replaceChildren();
          nodeSelect.disabled = add.disabled = true;
          if (!id) return;
          try {
            const record = await api(documentPath(id));
            if (docSelect.value !== id) return;
            for (const node of record.graph.nodes || []) nodeSelect.add(new Option(node.text.slice(0, 100), node.id));
            nodeSelect.disabled = add.disabled = !nodeSelect.options.length;
          } catch (error) { picker.append(document.createTextNode(error.message)); }
        };
        add.onclick = () => {
          if (!docSelect.value || !nodeSelect.value || links.length >= 100) return;
          if (!links.some(link => link.from === selected && link.document === docSelect.value && link.node === nodeSelect.value)) {
            links.push({ from: selected, document: docSelect.value, node: nodeSelect.value });
          }
          refresh();
        };
      } catch (error) { picker.textContent = error.message + '，可在导图工作台登录。'; }
    };
  }
  window.PerspectivesHistory = { api, documentPath, related };
})();
