'use strict';
const $=id=>document.getElementById(id), names=['월','화','수','목','금'];
const statusNames={ready:'신청 가능',not_booked:'미신청',existing:'예약됨 · 취소',booked:'예약됨 · 취소',cancelled:'취소됨',uncertain:'확인 필요',unavailable:'상품 없음',blocked:'조건 확인',waiting:'조회 전',retrying:'자동 재시도 대기',running:'진행 중',ok:'완료',attention:'확인 필요',error:'확인 필요',interrupted:'중단됨'};
let state=null,dirty=false,saving=false,editingLogin=false,submittingLogin=false,initializedWeek='',selection=new Set(),cancelTarget=null,confirmDates=[],seenOutcome=null;
function el(tag,text,cls){const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;}
function flash(message,error=false){$('notice').hidden=false;$('notice').textContent=message;$('notice').className=error?'error':'';}
function timeLabel(iso){return new Intl.DateTimeFormat('ko-KR',{timeZone:'Asia/Seoul',month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false}).format(new Date(iso));}
function badge(status){return el('span',statusNames[status]||status,`badge ${['ready','existing','booked','ok'].includes(status)?'good':['uncertain','unavailable','blocked','retrying','error','attention'].includes(status)?'warn':''}`);}
for(let i=0;i<5;i++){const label=el('label',undefined,'weekday'),input=el('input');input.type='checkbox';input.value=i;input.name='weekday';input.setAttribute('aria-label',names[i]+'요일');label.append(input,el('span',names[i]));$('weekdays').append(label);}
async function api(path,body){const response=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':state.token},body:JSON.stringify(body)});const value=await response.json();if(!response.ok)throw new Error(value.error||'요청을 처리하지 못했어요.');return value;}
function latestDays(){const latest={};for(const run of state.runs){for(const row of run.result.days||[]){if(!latest[row.date])latest[row.date]=row;}}for(const row of state.booking_result?.days||[]){if(!latest[row.date])latest[row.date]=row;}return latest;}
function allDates(){const first=state.dates[0];if(!first)return [];const d=new Date(first+'T12:00:00+09:00');d.setDate(d.getDate()-((d.getDay()+6)%7));return names.map((_,i)=>{const day=new Date(d);day.setDate(d.getDate()+i);return `${day.getFullYear()}-${String(day.getMonth()+1).padStart(2,'0')}-${String(day.getDate()).padStart(2,'0')}`;});}
function drawDays(){
 const dates=allDates(),latest=latestDays(),week=dates[0]||'';
 if(initializedWeek!==week){selection=new Set(dates.filter(day=>!['existing','booked','uncertain','blocked'].includes(latest[day]?.status)));initializedWeek=week;}
 $('day-cards').replaceChildren();
 dates.forEach((day,i)=>{const row=latest[day],booked=['existing','booked'].includes(row?.status),uncertain=['uncertain','blocked','unavailable'].includes(row?.status);if(booked||uncertain)selection.delete(day);const selected=selection.has(day);const button=el('button',undefined,`day-card ${booked?'booked':uncertain?'uncertain':selected?'selected':''}`);button.type='button';button.dataset.date=day;button.setAttribute('aria-pressed',String(booked||selected));button.setAttribute('aria-label',`${names[i]}요일 ${day} ${booked?'예약 취소':selected?'선택됨':'선택 안 됨'}`);button.disabled=(state.busy&&booked)||uncertain;button.title=row?.message||'';button.append(el('span',names[i],'weekday-name'),el('span',day.slice(5).replace('-','.'),'date'),el('span',booked?'예약됨 · 취소':uncertain?'확인 필요':selected?'선택됨':row?.status==='cancelled'?'취소됨':'선택','status'));button.addEventListener('click',()=>{if(booked){cancelTarget={date:day,order_id:row.order_id};$('cancel-text').textContent=`${day} (${names[i]}) 중식 샐러드 1개, 오전 11시 픽업 예약을 실제로 취소해요.`;$('cancel-confirm').returnValue='';$('cancel-confirm').showModal();}else{if(selection.has(day))selection.delete(day);else selection.add(day);drawDays();}});$('day-cards').append(button);});
 $('run').textContent=selection.size?`선택한 ${selection.size}일 예약 신청 ↗`:'신청할 요일을 선택하세요';$('run').disabled=state.busy||saving||!state.connection.connected||selection.size===0;
 $('week-range').textContent=dates.length?`${dates[0].replaceAll('-','.')} — ${dates.at(-1).replaceAll('-','.')}`:'';
}
function render(value){
 state=value;const c=value.connection,active=value.runs.find(r=>r.status==='running'),authBusy=active&&['login','auth-check'].includes(active.mode),logged=c.authenticated===true;
 $('booking-dashboard').hidden=!logged||authBusy||submittingLogin||editingLogin;
 $('credential-form').hidden=logged&&!editingLogin&&!authBusy;
 $('credential-form').querySelector('[type=submit]').disabled=value.busy||submittingLogin;
 $('today').textContent=new Intl.DateTimeFormat('ko-KR',{timeZone:'Asia/Seoul',month:'numeric',day:'numeric',weekday:'short'}).format(new Date(value.now));
 $('auth-panel').dataset.status=authBusy?'checking':c.auth_error?'error':logged?'logged-in':c.authenticated===false?'login-needed':'unknown';
 $('auth-title').textContent=authBusy?'CJ 프레시밀 로그인 확인 중':c.auth_error?'CJ 프레시밀 로그인 확인 필요':logged&&!editingLogin?'CJ 프레시밀 로그인됨':'CJ 프레시밀 로그인';
 $('auth-description').textContent=authBusy?(value.local_login_available&&active.mode==='login'?'열린 CJ 로그인 창에서 보안 인증을 완료해 주세요.':'CJ 프레시밀에서 로그인 상태를 확인하고 있어요.'):c.auth_error||(logged&&!editingLogin?'다음 주 요일을 선택하고 예약을 신청하세요.':'CJ 프레시밀 아이디와 비밀번호를 입력해 주세요.');
 $('open-local-login').hidden=!value.local_login_available;
 $('open-local-login').disabled=value.busy||submittingLogin;
 $('auth-time').textContent=c.auth_checked_at?'최근 확인 '+timeLabel(c.auth_checked_at):'';
 ['login','auth-check','check'].forEach(id=>$(id).disabled=value.busy||saving);
 $('schedule-status').textContent=value.settings.enabled?'켜짐':'꺼짐';$('schedule-caption').textContent=value.settings.enabled?'매주 월요일에 신청해요':'정기 신청은 꺼져 있어요';$('next-execution').textContent=value.next_retry?timeLabel(value.next_retry):value.next_execution?timeLabel(value.next_execution):'다음 정기 실행 없음';$('connection-status').textContent=value.busy?'작업 진행 중':c.connected?'최근 조회 완료':'조회 필요';$('connection-caption').textContent=c.checked_at?'최근 예약 조회 '+timeLabel(c.checked_at):'예약 새로고침으로 확인해 주세요';
 $('enabled').checked=value.settings.enabled;$('clear-credentials').disabled=!value.credentials_saved||value.busy||saving;
 if(!dirty){$('time').value=`${String(value.settings.hour).padStart(2,'0')}:${String(value.settings.minute).padStart(2,'0')}`;$('enabled').checked=value.settings.enabled;document.querySelectorAll('[name=weekday]').forEach(x=>x.checked=value.settings.weekdays.includes(Number(x.value)));}
 $('enabled').disabled=saving;$('settings-form').querySelector('button').disabled=value.busy||saving;
 drawDays();
 const outcome=value.runs[0];if(outcome&&outcome.status!=='running'&&['run','cancel'].includes(outcome.mode)&&outcome.id!==seenOutcome){seenOutcome=outcome.id;const messages=(outcome.result.days||[]).filter(d=>['uncertain','blocked','unavailable'].includes(d.status)||outcome.mode==='cancel').map(d=>d.message);flash(messages.length?messages.join(' '):outcome.message,outcome.status!=='ok');}
 $('progress').hidden=!active;$('progress').textContent=active?(active.mode==='cancel'?'예약 취소를 확인하고 있어요.':active.mode==='run'?'예약을 신청하고 있어요. 잠시만 기다려 주세요.':'예약 상태를 확인하고 있어요.') :'';
 $('runs').replaceChildren();if(!value.runs.length)$('runs').append(el('div','실행 기록이 없어요.','empty'));
 for(const run of value.runs){const row=el('div',undefined,'run-row');row.append(el('span',timeLabel(run.started),'run-time'),el('span',({login:'로그인 연결','auth-check':'로그인 확인',check:'전체 점검',status:'예약 조회',cancel:'예약 취소',run:'예약 신청'})[run.mode]),el('span',run.status==='running'?'처리 중이에요.':run.message,'run-message'),badge(run.status));$('runs').append(row);}
}
async function refresh(){try{const response=await fetch('/api/state');if(!response.ok)throw new Error();render(await response.json());}catch(error){flash('서비스에 연결하지 못했어요. 잠시 후 새로고침해 주세요.',true);}}
async function job(mode,body={},quiet=false){try{await api('/api/'+mode,body);if(!quiet)flash(mode==='login'?'열린 프레시밀 창에서 로그인해 주세요.':mode==='cancel'?'예약 취소 요청을 처리하고 있어요.':'처리하고 있어요. 결과가 자동으로 반영돼요.');await refresh();}catch(error){flash(error.message,true);}}
$('login').addEventListener('click',()=>{editingLogin=true;render(state);$('meal-user').focus();});$('auth-check').addEventListener('click',()=>job('auth-check',{},true));$('check').addEventListener('click',()=>job('status'));
$('open-local-login').addEventListener('click',async()=>{editingLogin=false;await job('login',{},true);});
$('run').addEventListener('click',()=>{confirmDates=[...selection].sort();$('confirm-text').textContent=`${confirmDates.join(', ')} 중식 샐러드를 각 1개, 오전 11시 픽업으로 실제 예약해요.`;$('confirm').returnValue='';$('confirm').showModal();});
$('confirm').addEventListener('close',()=>{if($('confirm').returnValue==='ok')job('run',{confirm:true,dates:confirmDates});});
$('cancel-confirm').addEventListener('close',()=>{if($('cancel-confirm').returnValue==='cancel-booking'&&cancelTarget)job('cancel',{confirm:true,...cancelTarget});});
$('settings-form').addEventListener('input',()=>dirty=true);$('settings-form').addEventListener('submit',async event=>{event.preventDefault();saving=true;try{const [hour,minute]=$('time').value.split(':').map(Number);await api('/api/settings',{enabled:$('enabled').checked,hour,minute,weekdays:[...document.querySelectorAll('[name=weekday]:checked')].map(x=>Number(x.value))});dirty=false;flash('정기 신청 설정을 저장했어요.');}catch(error){flash(error.message,true);}finally{saving=false;await refresh();}});
refresh();setInterval(refresh,1000);

$('enabled').addEventListener('change', async event => {
  const enabled = event.target.checked;
  saving = true;
  event.target.disabled = true;
  try {
    await api('/api/settings', {...state.settings, enabled});
    flash(enabled ? '주간 자동 신청을 켰어요.' : '주간 자동 신청을 껐어요.');
  } catch (error) {
    flash(error.message, true);
  } finally {
    saving = false;
    await refresh();
  }
});

$('credential-form').addEventListener('submit', async event => {
  event.preventDefault();
  if (!state || submittingLogin || state.busy) return;
  submittingLogin = true;
  $('notice').hidden = true;
  render(state);
  try {
    await api('/api/login', {
      username: $('meal-user').value,
      password: $('meal-password').value,
      remember: $('remember-login').checked,
    });
    editingLogin = false;
  } catch (error) {
    flash(error.message, true);
  } finally {
    $('meal-password').value = '';
    await refresh();
    submittingLogin = false;
    render(state);
  }
});

$('clear-credentials').addEventListener('click', async () => {
  try {
    await api('/api/credentials', {clear: true});
    $('credential-form').reset();
    flash('저장한 계정 정보를 삭제했어요.');
    await refresh();
  } catch (error) {
    flash(error.message, true);
  }
});
