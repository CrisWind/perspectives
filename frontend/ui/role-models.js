(() => {
  const storageKey = 'perspectives.roleModels';
  const read = key => {
    try { return localStorage.getItem(key); } catch { return null; }
  };
  function savedAssignments() {
    try { return JSON.parse(read(storageKey)) || {}; } catch { return {}; }
  }
  let catalog = null;
  let loading;
  function load() {
    loading ||= window.fetch('/api/model-connections', {cache:'no-store', signal:AbortSignal.timeout(7000)})
      .then(response => {
        if (!response.ok) throw new Error('无法读取模型列表');
        return response.json();
      });
    return loading;
  }

  function modelField(role, caption = role.name) {
    const label = document.createElement('label');
    const name = document.createElement('span');
    name.textContent = caption;
    const select = document.createElement('select');
    select.setAttribute('aria-label', role.name + '的模型');
    select.add(new Option('跟随设置中的默认模型', ''));
    select.add(new Option('平台模型 · 自动', 'platform:auto'));
    for (const model of catalog.platform_models) {
      select.add(new Option('平台 · ' + model.model, 'platform:' + model.id));
    }
    for (const model of catalog.connections) {
      select.add(new Option('个人 · ' + model.provider + ' / ' + model.model, 'personal:' + model.id));
    }
    const saved = savedAssignments()[role.id] || '';
    if (![...select.options].some(option => option.value === saved)) {
      select.add(new Option('原选择已失效，请重新选择', saved));
    }
    select.value = saved;
    select.onchange = () => {
      const assignments = savedAssignments();
      if (select.value) assignments[role.id] = select.value;
      else delete assignments[role.id];
      try { localStorage.setItem(storageKey, JSON.stringify(assignments)); } catch {}
    };
    label.append(name, select);
    return label;
  }

  function mountSage(anchor, getSage, observed) {
    const row = document.createElement('div');
    row.className = 'sage-model-picker';
    row.hidden = true;
    anchor.after(row);
    let shownId = null;
    async function render() {
      const sage = getSage();
      const id = sage?.id || null;
      if (id === shownId) return;
      shownId = id;
      row.hidden = !sage;
      if (!sage) return;
      row.textContent = '正在加载思想家模型…';
      try {
        catalog = await load();
        if (shownId === id) row.replaceChildren(modelField(sage, sage.name + '使用的模型'));
      } catch {
        loading = null;
        if (shownId !== id) return;
        row.textContent = '无法加载思想家模型。';
        const retry = document.createElement('button');
        retry.type = 'button';
        retry.textContent = '重试';
        retry.onclick = () => { shownId = null; render(); };
        row.append(retry);
      }
    }
    const observer = new MutationObserver(render);
    for (const target of observed) {
      observer.observe(target, {subtree:true, childList:true, attributes:true, attributeFilter:['aria-pressed']});
      target.addEventListener('change', render);
    }
    render();
  }

  function payload(roles) {
    const assignments = savedAssignments();
    return {
      use_personal_model: read('perspectives.usePersonalModel') === '1',
      default_model_connection: read('perspectives.defaultModelConnection') || null,
      role_models: Object.fromEntries(roles.filter(role => assignments[role.id])
        .map(role => [role.id, assignments[role.id]])),
    };
  }

  function mount(anchor, getRoles, observed) {
    const panel = document.createElement('details');
    panel.className = 'role-model-picker';
    const heading = document.createElement('summary');
    heading.textContent = '为每位角色选择模型';
    const description = document.createElement('p');
    description.textContent = '角色可各用不同的模型。混合使用时，讨论内容会在你选中的模型间传递，主持与总结使用默认模型。';
    const rows = document.createElement('div');
    const settings = document.createElement('a');
    settings.href = location.pathname.startsWith('/choose') ? '/settings/?from=choose' : '/settings/';
    settings.textContent = '管理个人模型';
    panel.append(heading, description, rows, settings);
    anchor.after(panel);
    function render() {
      if (!panel.open || !catalog) return;
      rows.replaceChildren(...getRoles().map(role => modelField(role)));
    }
    panel.addEventListener('toggle', async () => {
      if (!panel.open) return;
      try { catalog = await load(); render(); }
      catch { rows.textContent = '无法加载模型列表，请刷新后重试。'; loading = null; }
    });
    const observer = new MutationObserver(render);
    for (const target of observed) observer.observe(target, {subtree:true, childList:true, attributes:true, attributeFilter:['aria-pressed']});
    document.addEventListener('change', event => {
      if (!panel.contains(event.target)) render();
    });
  }
  window.RoundtableModels = {mount, mountSage, payload};
})();
