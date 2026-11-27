(() => {
  const element = id => document.getElementById(id);
  const endpoint = '/api/model-connections';
  const preference = 'perspectives.usePersonalModel';
  const labels = {deepseek:'DeepSeek', qwen:'通义千问', zhipu:'智谱', moonshot:'月之暗面', doubao:'豆包', openai:'OpenAI', mimo:'小米 MiMo'};
  const defaultKey = 'perspectives.defaultModelConnection';
  let providers = [], connections = [], available = false;
  const status = message => { element('status').textContent = message; };
  if (new URLSearchParams(location.search).get('from') === 'choose') element('back').href = '/choose/';

  async function request(path = '', method = 'GET', data) {
    const result = await fetch(endpoint + path, {
      method, cache:'no-store', signal:AbortSignal.timeout(22000),
      ...(data ? {headers:{'Content-Type':'application/json'}, body:JSON.stringify(data)} : {}),
    });
    const body = await result.json();
    if (!result.ok) throw new Error(typeof body.detail === 'string' ? body.detail : '请求失败，请重试');
    return body;
  }

  function paint(busy = false) {
    element('connected').textContent = connections.length ? '已保存的个人模型' : '当前没有连接自带模型';
    element('fields').disabled = !available || busy;
    element('use').disabled = busy || !connections.length;
    element('use').checked = !!connections.length && localStorage.getItem(preference) === '1';
    element('platform').checked = !element('use').checked;
    element('platform').disabled = busy;
    const savedId = localStorage.getItem(defaultKey);
    const chosen = connections.find(item => item.id === savedId) || (!savedId && connections[0]);
    element('default-connection').replaceChildren(new Option('选择一个已保存的模型', ''),
      ...connections.map(item => new Option((labels[item.provider] || item.provider) + ' / ' + item.model, item.id)));
    element('default-connection').value = chosen?.id || '';
    element('default-connection').disabled = busy || !connections.length;
    element('connections').replaceChildren(...connections.map(item => {
      const row = document.createElement('li');
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.textContent = '移除';
      remove.setAttribute('aria-label', '移除 ' + item.model);
      remove.disabled = busy;
      remove.onclick = () => removeConnection(item.id);
      row.append(document.createTextNode((labels[item.provider] || item.provider) + ' / ' + item.model + ' '), remove);
      return row;
    }));
  }
  const formData = () => ({provider:element('provider').value, model:element('model').value.trim(), api_key:element('key').value.trim()});
  function selectSuggested() {
    element('model').value = providers.find(item => item.id === element('provider').value)?.suggested_model || '';
  }
  element('provider').onchange = selectSuggested;
  element('use').onchange = () => {
    localStorage.setItem(preference, '1');
    if (element('default-connection').value) localStorage.setItem(defaultKey, element('default-connection').value);
  };
  element('platform').onchange = () => localStorage.setItem(preference, '0');
  element('reset-platform').onclick = () => {
    localStorage.setItem(preference, '0');
    localStorage.removeItem('perspectives.roleModels');
    paint();
    status('新讨论的所有角色将使用平台模型。已保存的个人连接仍可选用。');
  };
  element('default-connection').onchange = () => localStorage.setItem(defaultKey, element('default-connection').value);
  element('test').onclick = async () => {
    if (!element('model-form').reportValidity()) return;
    const data = formData();
    paint(true); status('正在测试连接…');
    try {
      const result = await request('/test', 'POST', data);
      status(result.ok ? '连接成功，可以保存。' : result.detail || '连接失败，请检查模型、密钥与服务商额度。');
    } catch (error) { status(error.message); }
    finally { paint(); }
  };
  element('model-form').onsubmit = async event => {
    event.preventDefault();
    const data = formData();
    paint(true); status('正在验证并保存…');
    try {
      const connection = await request('?add=true', 'PUT', data);
      connections.push(connection);
      if (!element('default-connection').value) localStorage.setItem(defaultKey, connection.id);
      element('key').value = '';
      status('连接已保存，可以设为默认或分配给圆桌角色。');
    } catch (error) { status(error.message); }
    finally { paint(); }
  };
  async function removeConnection(id) {
    paint(true);
    try {
      await request('?connection_id=' + encodeURIComponent(id), 'DELETE');
      connections = connections.filter(item => item.id !== id);
      if (localStorage.getItem(defaultKey) === id) {
        localStorage.removeItem(defaultKey);
        localStorage.setItem(preference, '0');
      }
      element('key').value = '';
      status('连接已移除。使用此连接的角色需要重新选择模型。');
    } catch (error) { status(error.message); }
    finally { paint(); }
  }
  request().then(settings => {
    ({available, providers, connections} = settings);
    element('provider').replaceChildren(...providers.map(item => new Option(labels[item.id] || item.id, item.id)));
    selectSuggested();
    status(available ? '' : '请在 HTTPS 页面或本机预览中连接模型。');
    paint();
  }).catch(() => status('无法读取设置，请检查后端连接后刷新。'));
})();
