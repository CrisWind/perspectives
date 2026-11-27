(() => {
 const $=id=>document.getElementById(id), prior=Council.read('perspectives.workshop')||{};
 const returnTo=new URLSearchParams(location.search).get('from')==='selection' ? '/?workshop=return' : '/choose/';
 document.querySelectorAll('a[href="/choose/"]').forEach(a=>a.href=returnTo);
 let avatar=prior.avatar||'', sages=[], frameworks=[];
 $('name').value=prior.name||''; $('style').value=prior.style||'';
 function render(){
  $('preview-name').textContent=$('name').value.trim()||'你的新嘉宾';
  $('preview-style').textContent=$('style').value.trim()||'每一种想法，都值得拥有自己的位置。';
  $('portrait').replaceChildren();
  if(avatar){const img=document.createElement('img');img.src=avatar;img.alt='上传照片的圆形席位预览';$('portrait').append(img)}else{$('portrait').textContent='✦'}
  $('preview-tags').replaceChildren();
  const chosen=[...$('sources').querySelectorAll('input:checked')].map(i=>i.dataset.name);
  for(const text of chosen.length?chosen:['等待选择思想资料']){const tag=document.createElement('span');tag.textContent=text;$('preview-tags').append(tag)}
 }
 for(const id of ['name','style'])$(id).addEventListener('input',render);
 $('avatar').onchange=()=>{
  const file=$('avatar').files[0];if(!file)return;
  if(!['image/png','image/jpeg','image/webp'].includes(file.type)||file.size>5*1024*1024){$('error').textContent='请选择 5 MB 以内的 PNG、JPG 或 WebP 图片。';$('avatar').value='';return;}
  const img=new Image(), url=URL.createObjectURL(file);
  img.onload=()=>{try{const c=document.createElement('canvas');c.width=c.height=400;const ctx=c.getContext('2d');const size=Math.min(img.naturalWidth,img.naturalHeight);ctx.drawImage(img,(img.naturalWidth-size)/2,(img.naturalHeight-size)/2,size,size,0,0,400,400);avatar=c.toDataURL('image/jpeg',.82);$('upload-title').textContent='更换照片';$('error').textContent='';render()}finally{URL.revokeObjectURL(url)}};
  img.onerror=()=>{URL.revokeObjectURL(url);$('error').textContent='这张图片无法读取，请换一张。'}; img.src=url;
 };
 $('sources').onchange=e=>{if($('sources').querySelectorAll('input:checked').length>3){e.target.checked=false;$('error').textContent='最多选择三份思想资料。'}else $('error').textContent='';render()};
 $('save').onclick=()=>{const name=$('name').value.trim(),framework=$('framework').value;if(!name||!framework){$('error').textContent='请填写角色名字并选择思考方式。';return}const corpus_ids=[...$('sources').querySelectorAll('input:checked')].map(i=>i.value);const role={name,framework,style:$('style').value.trim(),corpus_ids,avatar};try{localStorage.setItem('perspectives.workshop',JSON.stringify(role));location.href=returnTo}catch{$('error').textContent='浏览器无法保存角色，请检查存储权限或换一张图片。'}};
 Council.api('/personas').then(data=>{sages=data.sages||[];frameworks=data.frameworks||[];$('framework').replaceChildren(new Option('请选择角色的思考方式',''));for(const f of frameworks)$('framework').add(new Option(f.name,f.id));$('framework').value=prior.framework||'';$('sources').replaceChildren();for(const s of sages){const l=document.createElement('label');l.className='source';const i=document.createElement('input');i.type='checkbox';i.value=s.id;i.dataset.name=s.name;i.checked=(prior.corpus_ids||[]).includes(s.id);l.append(i,document.createTextNode(s.name));$('sources').append(l)}render()}).catch(()=>{$('error').textContent='无法加载思想资料，请检查服务连接后刷新。';$('framework').replaceChildren(new Option('暂时无法加载',''))});
 render();
})();
