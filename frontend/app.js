const defaults={
 users:[
  {id:'u1',name:'Amaro Araneda',email:'admin@vision.local',role:'Administrador técnico',active:true,lastAccess:'Hoy, 09:18',password:'Admin2026!'},
  {id:'u2',name:'Camila Soto',email:'supervisor@vision.local',role:'Supervisor',active:true,lastAccess:'Hoy, 08:42',password:'Supervisor2026!'},
  {id:'u3',name:'José Valverde',email:'reponedor@vision.local',role:'Reponedor',active:true,lastAccess:'Ayer, 18:10',password:'Reponedor2026!'}
 ]
};
const storageKey='gondola-vision-phase2';
const trialInboxKey='gv-trial-inbox';
let trialNotices=JSON.parse(sessionStorage.getItem(trialInboxKey)||'[]');
const getState=()=>JSON.parse(localStorage.getItem(storageKey)||JSON.stringify(defaults));
let state=getState(),session=JSON.parse(sessionStorage.getItem('gv-session')||'null'),editing=null,confirming=null;
const $=s=>document.querySelector(s),$$=s=>[...document.querySelectorAll(s)];
const save=()=>localStorage.setItem(storageKey,JSON.stringify(state));
const toast=message=>{const node=$('#toast');node.textContent=message;node.classList.remove('hidden');clearTimeout(toast.timer);toast.timer=setTimeout(()=>node.classList.add('hidden'),3200)};
const initials=name=>name.split(' ').slice(0,2).map(x=>x[0]).join('').toUpperCase();
const avatar=(name,role)=>`<span class="avatar" aria-hidden="true">${initials(name)}</span><span><strong>${escapeHtml(name)}</strong><small>${escapeHtml(role)}</small></span>`;
const escapeHtml=text=>String(text).replace(/[&<>'"]/g,x=>({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#039;','"':'&quot;'}[x]));
const modelLabels={companero:'Detector de productos · Principal',principal:'Detector de productos · Comparativo (YOLO26n)'};
function setSession(user){session={id:user.id};sessionStorage.setItem('gv-session',JSON.stringify(session));clearTimeout(toast.timer);$('#toast').classList.add('hidden');showApp()}
function currentUser(){return state.users.find(u=>u.id===session?.id&&u.active)}
function isAdmin(){return currentUser()?.role==='Administrador técnico'}
function isReplenisher(){return currentUser()?.role==='Reponedor'}
function canPrepareTrialNotice(){return isAdmin()||currentUser()?.role==='Supervisor'}
function showApp(){const user=currentUser();if(!user){session=null;sessionStorage.removeItem('gv-session');$('#app-shell').classList.add('hidden');$('#login-screen').classList.remove('hidden');return}$('#login-screen').classList.add('hidden');$('#app-shell').classList.remove('hidden');$('#current-user-name').textContent=user.name;$('#current-user-role').textContent=user.role;$('#user-avatar').textContent=initials(user.name);$$('[data-admin-only]').forEach(x=>x.classList.toggle('hidden',!isAdmin()));if(!isAdmin()&&$('.nav-link.active')?.dataset.route==='users')navigate('dashboard');renderAll()}
function navigate(route){if(route==='users'&&!isAdmin()){toast('No tienes permisos para administrar usuarios.');return}$$('.view').forEach(v=>v.classList.remove('active'));$(`#${route}-view`).classList.add('active');$$('.nav-link').forEach(n=>n.classList.toggle('active',n.dataset.route===route));const labels={dashboard:['OPERACIÓN','Resumen operativo'],analysis:['VISIÓN ARTIFICIAL','Análisis visual beta'],users:['ADMINISTRACIÓN','Usuarios']};$('#page-kicker').textContent=labels[route][0];$('#page-title').textContent=labels[route][1];$('#app-shell').classList.remove('menu-open');if(route==='analysis')checkModel()}
function renderAll(){renderDashboard();renderUsers()}
function renderDashboard(){const activeUsers=state.users.filter(u=>u.active);$('#metric-users').textContent=activeUsers.length;renderTrialInbox()}

function saveTrialNotices(next){
 try{
  sessionStorage.setItem(trialInboxKey,JSON.stringify(next));
  trialNotices=next;
  return true;
 }catch{
  toast('No se pudo guardar el aviso de prueba en esta pestaña.');
  return false;
 }
}

function renderTrialInbox(){
 const visible=isReplenisher();
 $('#trial-inbox').classList.toggle('hidden',!visible);
 if(!visible)return;
 const pending=trialNotices.filter(notice=>!notice.reviewed).length;
 $('#trial-inbox-status').textContent=pending===0?'Sin avisos pendientes.':pending===1?'1 aviso pendiente de revisión.':`${pending} avisos pendientes de revisión.`;
 $('#trial-inbox-items').innerHTML=trialNotices.map(notice=>{
  const levels=notice.levels.map(level=>`Nivel ${Number(level.id)} · hasta ${level.occupancy_upper_bound_percent.toFixed(1)} %`).join(' · ');
  return `<li class="compact-row"><div><strong>${escapeHtml(notice.photo)}</strong><small>${levels}</small></div>${notice.reviewed?'<span class="badge active">Revisado</span>':`<button type="button" class="button secondary" data-review-trial="${escapeHtml(notice.id)}">Marcar revisado</button>`}</li>`;
 }).join('');
}

function prepareTrialNotice(button){
 if(!canPrepareTrialNotice()||!analysisNotice||button.disabled)return;
 const notice={...analysisNotice,id:crypto.randomUUID(),reviewed:false};
 if(!saveTrialNotices([notice,...trialNotices]))return;
 analysisNotice=null;
 button.disabled=true;
 $('#prepare-test-status').textContent='Disponible en el Resumen del perfil Reponedor en esta pestaña.';
}

function reviewTrialNotice(id){
 if(!isReplenisher())return;
 const notice=trialNotices.find(item=>item.id===id);
 if(!notice||notice.reviewed)return;
 const updated=trialNotices.map(item=>item===notice?{...item,reviewed:true}:item);
 if(saveTrialNotices(updated)){renderTrialInbox();toast('Aviso de prueba marcado como revisado.')}
}
async function checkModel(){try{if(location.protocol==='file:')throw Error('file');const response=await fetch('/api/health');if(!response.ok)throw Error('http');const data=await response.json();const select=$('#analysis-model'),current=select.value;select.innerHTML=(data.models||[]).map(model=>`<option value="${escapeHtml(model.id)}" ${model.available?'':'disabled'}>${escapeHtml(modelLabels[model.id]||model.label)}${model.available?'':' · no disponible'}</option>`).join('');select.value=[...select.options].some(option=>option.value===current&&!option.disabled)?current:([...select.options].find(option=>!option.disabled)?.value||'');const candidate=$('#analysis-void-candidates');candidate.disabled=!data.void_candidate_available;if(candidate.disabled)candidate.checked=false;const selected=(data.models||[]).find(model=>model.id===select.value);const score=selected?.validation?.test_map50;$('#model-status').textContent=selected?.available?`${modelLabels[selected.id]||selected.label}${Number.isFinite(score)?` · mAP50 test local ${(score*100).toFixed(1)} %`:''}`:'Modelo de productos no disponible';$('#model-status').className='status-chip warning'}catch{$('#analysis-void-candidates').disabled=true;$('#model-status').textContent=location.protocol==='file:'?'Abre la página con INICIAR_MVP.cmd, no como archivo':'API desconectada · inicia el servidor y recarga la página';$('#model-status').className='status-chip warning'}}
let imageUrl=null,analyzing=false,analysisNotice=null;
function clearTrialNoticeSource(){
 analysisNotice=null;
 $('#prepare-test-notice')?.remove();
 $('#prepare-test-status')?.remove();
}
$('#analysis-model').addEventListener('change',()=>{clearTrialNoticeSource();$('#analysis-result').innerHTML='<div class="empty-state"><strong>Modelo cambiado</strong><span>Analiza la fotografía para ver el resultado de este modelo.</span></div>';checkModel()});
$('#analysis-file').addEventListener('change',e=>{clearTrialNoticeSource();if(imageUrl)URL.revokeObjectURL(imageUrl);const file=e.target.files[0];$('#image-stage').classList.toggle('hidden',!file);if(file){imageUrl=URL.createObjectURL(file);$('#analysis-preview').src=imageUrl}});
function renderAnalysis(result,photo){
 const measurable=Number.isFinite(result.occupancy_percent);
 const structures=result.structural_shelves?.length||0;
 const shelfRows=(result.shelves||[]).map(shelf=>{
  const bound=shelf.occupancy_upper_bound_percent;
  const hasEstimate=Number.isFinite(shelf.occupancy_percent);
  const value=Number.isFinite(bound)?`Hasta ${bound.toFixed(1)} %`:hasEstimate?`${shelf.occupancy_percent.toFixed(1)} %`:'Sin confirmar';
  const detail=Number.isFinite(bound)
   ?(shelf.module_frontage?'Hueco amplio dentro de un módulo del estante':shelf.partial_frontage?'Ocupación estimada en el tramo visible':'Hueco amplio detectado entre bordes del estante')
   :hasEstimate?'Frente visible estimado':'La foto no aporta evidencia suficiente de bajo stock';
  return `<div class="compact-row"><div><strong>Nivel ${shelf.id}</strong><small>${detail}</small></div><span class="badge ${hasEstimate?'active':'inactive'}">${value}</span></div>`;
 }).join('');
 const structureNote=structures?`<p>Contornos violetas · ${structures===1?'1 posible estante':`${structures} posibles estantes`} con ocupación pendiente.</p>`:'';
 const preview=result.replenishment_preview;
 analysisNotice=canPrepareTrialNotice()&&preview?.mode==='simulation'&&preview.levels?.length
  ?{photo,levels:preview.levels}:null;
 const preparation=analysisNotice?'<button id="prepare-test-notice" class="button secondary" type="button">Preparar aviso de prueba</button><p id="prepare-test-status" class="subtle" role="status"></p>':'';
 $('#analysis-result').innerHTML=`<div class="result-head"><span class="status-chip warning">Estimación visual · requiere revisión</span><p>Resultado: ${escapeHtml(modelLabels[result.model_id]||result.model)}</p><h2>${measurable?`${result.occupancy_percent.toFixed(1)} %`:'Sin promedio'}</h2><p>${measurable?'Promedio de frente ocupado en niveles con estimación puntual. Los máximos se muestran por separado.':'Revisa los resultados por nivel.'}</p>${result.low_stock_candidate?`<p>Posible bajo stock bajo el ${Number(result.threshold_percent)} %. Revisa el nivel señalado.</p>`:''}${structureNote}</div><img class="result-image" alt="Foto con estimaciones en azul, contornos estructurales en violeta y detecciones de producto en verde o ámbar" src="${result.annotated_image}"><div class="result-detail"><strong>Por nivel</strong>${shelfRows||'<span>Sin niveles medibles.</span>'}<span>Azul: frente estimado · verde/ámbar: productos${result.void_candidate_requested?' · rojo: hueco candidato':''}. Avisos automáticos desactivados.</span></div>${preparation}`;
 $('#metric-last-analysis').textContent=measurable?`${Number(result.occupancy_percent).toFixed(1)} % estimado`:'No evaluable';
 toast(result.low_stock_candidate?'Posible bajo stock. Revisa el resultado por nivel.':measurable?'Ocupación visual estimada.':'Sin estimación global.');
}
async function analyzeImage(blob){
 if(analyzing)return;const err=$('#analysis-error');
 const owner=session,model=$('#analysis-model').value;
 clearTrialNoticeSource();
 analyzing=true;err.classList.add('hidden');const button=$('#analyze-button');button.disabled=true;button.textContent='Analizando…';
 try{const data=new FormData();data.append('image',blob,blob.name||'image.jpg');data.append('threshold',30);data.append('model_id',model);data.append('include_void_candidates',$('#analysis-void-candidates').checked);const response=await fetch('/api/analyze',{method:'POST',body:data}),result=await response.json();if(!response.ok)throw Error(typeof result.detail==='string'?result.detail:`Error HTTP ${response.status}`);if(owner===session&&model===$('#analysis-model').value&&blob===$('#analysis-file').files[0])renderAnalysis(result,blob.name)}
 catch(error){if(owner===session){err.textContent=error.message;err.classList.remove('hidden')}}
 finally{analyzing=false;button.disabled=false;button.textContent='Analizar góndola'}
}
$('#analysis-form').addEventListener('submit',e=>{e.preventDefault();const file=$('#analysis-file').files[0];if(file)analyzeImage(file);else{const err=$('#analysis-error');err.textContent='Selecciona una fotografía.';err.classList.remove('hidden')}});
function renderUsers(){if(!isAdmin())return;const term=$('#user-search')?.value.toLowerCase()||'',filter=$('#user-role-filter')?.value||'all';const rows=state.users.filter(u=>`${u.name} ${u.email}`.toLowerCase().includes(term)&&(filter==='all'||u.role===filter));$('#users-table').innerHTML=rows.map(u=>`<tr><td><div style="display:flex;gap:.7rem;align-items:center">${avatar(u.name,u.role)}<span><small>${escapeHtml(u.email)}</small></span></div></td><td><span class="badge role">${escapeHtml(u.role)}</span></td><td><span class="badge ${u.active?'active':'inactive'}">${u.active?'Activo':'Inactivo'}</span></td><td>${escapeHtml(u.lastAccess)}</td><td><div class="action-set"><button data-edit-user="${u.id}">Editar</button>${u.id!==currentUser()?.id?`<button class="deactivate" data-toggle-user="${u.id}">${u.active?'Desactivar':'Activar'}</button>`:''}</div></td></tr>`).join('');$('#users-empty').classList.toggle('hidden',rows.length>0)}
function openForm(id=null){editing={id};const record=id?state.users.find(x=>x.id===id):null;$('#dialog-kicker').textContent='ADMINISTRACIÓN DE ACCESO';$('#dialog-title').textContent=record?'Editar usuario':'Nueva cuenta de usuario';$('#save-entity').textContent=record?'Guardar cambios':'Crear';$('#entity-form-error').classList.add('hidden');$('#form-fields').innerHTML=userFields(record);$('#entity-dialog').showModal()}
const userFields=u=>`<label class="full">Nombre completo<input name="name" required value="${u?escapeHtml(u.name):''}" placeholder="Nombre y apellido"></label><label class="full">Correo electrónico<input name="email" type="email" required value="${u?escapeHtml(u.email):''}" placeholder="nombre@empresa.cl"></label><label>Rol<select name="role" required>${['Administrador técnico','Supervisor','Reponedor'].map(role=>`<option ${u?.role===role?'selected':''}>${role}</option>`).join('')}</select></label><label>Contraseña ${u?'<small>(opcional)</small>':''}<input name="password" type="password" ${u?'':'required minlength="8"'} placeholder="Mínimo 8 caracteres"></label>`;
function submitEntity(e){e.preventDefault();const data=Object.fromEntries(new FormData(e.target));const duplicate=state.users.find(item=>item.email.toLowerCase()===data.email.toLowerCase()&&item.id!==editing.id);if(duplicate){const err=$('#entity-form-error');err.textContent='Ese correo ya está registrado.';err.classList.remove('hidden');return}if(editing.id){const target=state.users.find(x=>x.id===editing.id);Object.assign(target,{name:data.name.trim(),email:data.email.trim().toLowerCase(),role:data.role,...(data.password?{password:data.password}:{})})}else{state.users.unshift({id:crypto.randomUUID(),name:data.name.trim(),email:data.email.trim().toLowerCase(),role:data.role,password:data.password,active:true,lastAccess:'Sin acceso'})}save();$('#entity-dialog').close();renderAll();toast(editing.id?'Cambios guardados correctamente.':'Usuario creado correctamente.')}
function askToggle(id){const target=state.users.find(x=>x.id===id);confirming={id};const action=target.active?'Desactivar':'Activar';$('#confirm-title').textContent=`¿${action} este usuario?`;$('#confirm-copy').textContent=target.active?'El registro se conservará para trazabilidad, pero no estará disponible para la operación.':'El registro volverá a estar disponible para operación.';$('#confirm-action').textContent=action;$('#confirm-action').className=`button ${target.active?'danger':'primary'}`;$('#confirm-dialog').showModal()}
function confirmToggle(){const target=state.users.find(x=>x.id===confirming.id);target.active=!target.active;save();$('#confirm-dialog').close();renderAll();toast(`Usuario ${target.active?'activado':'desactivado'} correctamente.`)}
$('#login-form').addEventListener('submit',e=>{e.preventDefault();const email=$('#login-email').value.trim().toLowerCase(),password=$('#login-password').value;const user=state.users.find(u=>u.email===email&&u.password===password&&u.active);if(!user){const err=$('#login-error');err.textContent='Las credenciales son inválidas o la cuenta está inactiva.';err.classList.remove('hidden');return}$('#login-error').classList.add('hidden');setSession(user)});
$$('[data-demo]').forEach(button=>button.addEventListener('click',()=>{
 const id={admin:'u1',supervisor:'u2',reponedor:'u3'}[button.dataset.demo];
 const user=state.users.find(item=>item.id===id);
 const message=$('#demo-selection');
 if(!user||!user.active){message.textContent='Esta cuenta de demostración no está disponible.';return}
 const email=$('#login-email'),password=$('#login-password');
 email.value=user.email;password.value=user.password;
 email.dispatchEvent(new Event('input',{bubbles:true}));
 password.dispatchEvent(new Event('input',{bubbles:true}));
 $('#login-error').classList.add('hidden');
 message.textContent=`${user.role}: correo y contraseña completados. Pulsa Ingresar.`;
 $$('#login-form [data-demo]').forEach(option=>option.setAttribute('aria-pressed',String(option===button)));
}));
$$('.nav-link[data-route]').forEach(button=>button.addEventListener('click',()=>navigate(button.dataset.route)));$$('[data-goto]').forEach(button=>button.addEventListener('click',()=>navigate(button.dataset.goto)));$('#logout-button').addEventListener('click',()=>{clearTrialNoticeSource();session=null;sessionStorage.removeItem('gv-session');showApp();toast('Sesión cerrada.')});$('#mobile-menu').addEventListener('click',()=>$('#app-shell').classList.toggle('menu-open'));
$$('[data-open-form]').forEach(button=>button.addEventListener('click',()=>openForm()));$('#entity-form').addEventListener('submit',submitEntity);$$('[data-close-dialog]').forEach(b=>b.addEventListener('click',()=>$('#entity-dialog').close()));$$('[data-close-confirm]').forEach(b=>b.addEventListener('click',()=>$('#confirm-dialog').close()));$('#confirm-action').addEventListener('click',confirmToggle);
$('#user-search').addEventListener('input',renderUsers);$('#user-role-filter').addEventListener('change',renderUsers);
document.addEventListener('click',e=>{const editUser=e.target.closest('[data-edit-user]'),toggleUser=e.target.closest('[data-toggle-user]');if(editUser)openForm(editUser.dataset.editUser);if(toggleUser)askToggle(toggleUser.dataset.toggleUser)});
$('#analysis-result').addEventListener('click',e=>{
 const button=e.target.closest('#prepare-test-notice');
 if(button)prepareTrialNotice(button);
});
$('#trial-inbox-items').addEventListener('click',e=>{
 const button=e.target.closest('[data-review-trial]');
 if(button)reviewTrialNotice(button.dataset.reviewTrial);
});
showApp();
