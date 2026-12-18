const $=id=>document.getElementById(id), all=s=>[...document.querySelectorAll(s)];
const icons={
grid:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
check:'M12 2 3 6v6q0 6 9 10 9-4 9-10V6z M8 12l3 3 5-6',
chat:'M5 4h14q2 0 2 2v10q0 2-2 2H9l-6 4V6q0-2 2-2Z M8 9h8 M8 13h5',
book:'M12 6Q8 3 2 5v15q6-2 10 1 4-3 10-1V5q-6-2-10 1v15',
folder:'M2 6q0-2 2-2h5l2 3h9q2 0 2 2v9q0 2-2 2H4q-2 0-2-2Z M12 10v7m-3-3 3 3 3-3',
help:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0 M9 9a3 3 0 1 1 4 3q-1 .4-1 2m0 3h.01',
play:'M6 4l14 8-14 8Z',right:'M9 6l6 6-6 6',arrow:'M4 12h16m-7-7 7 7-7 7',
exit:'M8 5a9 9 0 1 0 8 0m-4-3v10',save:'M12 2v13m-5-5 5 5 5-5M3 15v5h18v-5'
};
for(const i of all('[data-i]'))i.innerHTML='<svg viewBox="0 0 24 24" fill="'+(i.dataset.i==='play'?'currentColor':'none')+'" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round"><path d="'+icons[i.dataset.i]+'"/></svg>';
const native=location.hostname==='127.0.0.1' && /^\/[0-9a-f]{48}\/$/.test(location.pathname);
const KEY='pokerlab-r02-04',state={feedback:'',source:'',date:'',report:null};
let running=false,asking=false,timer,dirty=false;
function toast(s){$('toast').hidden=false;$('toast').textContent=s;clearTimeout(timer);timer=setTimeout(()=>$('toast').hidden=true,4200)}
function dialog(title,msg,confirm,callback){
 $('infoTitle').textContent=title;$('infoText').textContent=msg;$('cancel').hidden=!confirm;
 $('cancel').onclick=()=>$('info').close();$('ok').textContent=confirm||'知道了';
 $('ok').onclick=()=>{$('info').close();if(callback)callback()};$('info').showModal()
}
function show(k){
 all('section').forEach((s,j)=>s.hidden=j!==k);
 all('nav button').forEach((b,j)=>b.classList.toggle('sel',j===k));
 $('title').textContent=['项目工作台','本地验证','研究文档','Claude 协作'][k];
 window.scrollTo(0,0)
}
for(const b of all('[data-tab]'))b.onclick=()=>show(+b.dataset.tab);
function download(name,data,mime='text/plain'){
 const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([data],{type:mime}));a.download=name;
 document.body.appendChild(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(a.href),10000)
}
$('project').onclick=()=>download('Texas-Holdem-Source.zip',Uint8Array.from(atob(DATA.zip),c=>c.charCodeAt(0)),'application/zip');
$('doc').onchange=()=>{$('paper').innerHTML=DATA.docs[$('doc').selectedIndex]};$('doc').onchange();
$('saveDoc').onclick=()=>download($('doc').value+'.txt',$('paper').innerText);
$('path').innerHTML=['单手引擎与基准测试','竞赛规则审查','评测方法与成本','开发宪章定稿','独立裁判与信息隔离','现金局与锦标赛模拟','训练与晋级赛'].map((v,i)=>'<div class="step '+(i===0?'done':i===1?'current':'')+'"><span class="num">'+(i===0?'✓':i+1)+'</span><strong>'+v+'</strong><small>'+(i===0?'已验证':i===1?'进行中':'待开始')+'</small></div>').join('');
async function api(route,data){
 const res=await fetch('./'+route,{method:'POST',headers:{'Content-Type':'application/json','X-Lab':'R02'},body:JSON.stringify(data||{}),cache:'no-store'});
 if(!res.ok)throw Error((await res.text()).slice(0,180)||'工作台服务不可用');return res.json()
}
function update(){
 const r=state.report;
 $('stats').innerHTML='<div class="metrics"><div><b>'+(r?Number(r.matches).toLocaleString('en-US'):'1,002')+'</b><span>摊牌判定一致</span></div><div><b>'+(r?Number(r.ties):74)+'</b><span>平分牌局</span></div></div><div class="note"></div>';
 $('stats').lastChild.textContent=r?'本机验证'+(r.pass?'通过':'未通过')+' · '+new Date(r.time).toLocaleString():'开发环境记录 · 本机尚未运行';
 $('status').textContent=state.feedback?'已留存意见':'待审查';
 $('summary').textContent=state.feedback?'意见已记录，下一步由 Codex 复核分歧。':'审查晋级门槛、样本量和策略淘汰规则，记录需复核的意见。';
 $('saved').textContent=state.feedback?state.source+' · '+new Date(state.date).toLocaleString():'';
 $('report').disabled=!r;
 if(r){
  $('showResult').textContent=r.matches+' / 1002';$('evResult').textContent=Number(r.ev).toFixed(8);
  $('gapResult').textContent=Number(r.exploitability).toFixed(8);
  if(!running){$('bar').value=100;$('runmsg').textContent=(r.pass?'验证通过':'验证未通过')+' · '+new Date(r.time).toLocaleString()+' · 10,000 轮 CFR+'}
 }
}
async function persist(){
 update();
 try{if(native)await api('save',state);else localStorage.setItem(KEY,JSON.stringify(state));return true}
 catch{toast('本机保存失败，请用导出功能备份');return false}
}
$('help').onclick=()=>dialog('使用帮助','① 运行本地验证，可导出本机计算结果。\n② 在研究文档中查看进度与规则。\n③ 在协作区保存或导出审查记录。\n\n'+(native?'记录保存在 %LOCALAPPDATA%\\PokerAILab。窗口关闭后，本地服务在约 10 分钟无活动时退出。':'记录保存在当前浏览器。移动文件、清除缓存或使用隐私窗口可能导致记录丢失，请定期导出。')+'\n\n协作记录不会自动上传到 GitHub 或 Codex。');
const card=c=>'<span class="card '+('hd'.includes(c[1])?'red':'')+'">'+(c[0]==='T'?'10':c[0])+'<span>'+SUIT_SYMBOLS[c[1]]+'</span></span>';
function showdown(board,hands){
 const cards=[...board,...hands.flat()];
 if(board.length!==5||hands.some(h=>h.length!==2)||new Set(cards).size!==cards.length)throw Error('牌局存在重复牌或张数不符');
 return determineWinners(hands.map((hole,id)=>({id,hole})),board)
}
function draw(){
 const n=Math.min(1002,Math.max(1,Math.floor(+$('idx').value)||1));$('idx').value=n;
 const [board,hands]=DATA.fixtures[n-1],{winners,results}=showdown(board,hands);
 $('board').innerHTML=board.map(card).join('');
 $('hands').innerHTML=results.map(({id,name})=>'<div class="hand '+(winners.includes(id)?'win':'')+'">座位 '+(id+1)+hands[id].map(card).join('')+'<strong>'+name+(winners.includes(id)?(winners.length>1?' · 平分':' · 胜'):'')+'</strong></div>').join('')
}
$('idx').onchange=draw;$('prev').onclick=()=>{$('idx').value=+$('idx').value===1?1002:+$('idx').value-1;draw()};
$('next').onclick=()=>{$('idx').value=+$('idx').value%1002+1;draw()};draw();

// Kuhn Poker. The four groups of three information sets are:
// first bet, second bet after check, first call, second call.
function kuhn(rounds){
 const prob=new Float64Array(12).fill(.5),sum=new Float64Array(12),weight=new Float64Array(12);
 const delta=new Float64Array(12),yes=new Float64Array(12),no=new Float64Array(12);
 for(let t=1;t<=rounds;t++)for(let who=0;who<2;who++){
  delta.fill(0);
  for(let i=0;i<3;i++)for(let j=0;j<3;j++)if(i!==j){
   const d=i>j?1:-1,p=prob[i],q=prob[3+j],s=prob[6+i],r=prob[9+j];
   const afterBet=-1+s*(2*d+1),check=d+q*(afterBet-d),bet=1+r*(2*d-1);
   if(who===0){delta[i]+=bet-check;delta[6+i]+=q*(2*d+1)}
   else{delta[3+j]+=(1-p)*(d-afterBet);delta[9+j]+=p*(1-2*d)}
  }
  for(let k=11;k>=0;k--)if(Math.floor(k/3)%2===who){
   const wt=t*(k>=6&&k<9?1-prob[k-6]:1);
   sum[k]+=wt*prob[k];weight[k]+=wt;
   yes[k]=Math.max(0,yes[k]+delta[k]*(1-prob[k]));no[k]=Math.max(0,no[k]-delta[k]*prob[k]);
   prob[k]=yes[k]+no[k]?yes[k]/(yes[k]+no[k]):.5
  }
 }
 const avg=sum.map((s,k)=>weight[k]?s/weight[k]:.5);
 function score(a,b){
  let ev=0;
  for(let i=0;i<3;i++)for(let j=0;j<3;j++)if(i!==j){
   const d=i>j?1:-1;
   ev+=(1-a[i])*((1-b[3+j])*d+b[3+j]*(-1+a[6+i]*(2*d+1)))+a[i]*(1+b[9+j]*(2*d-1))
  }
  return ev/6
 }
 let upper=-Infinity,lower=Infinity;
 for(let bits=0;bits<64;bits++){
  const pure=avg.map((_,k)=>(bits>>(3*(k>=6)+k%3))&1);
  upper=Math.max(upper,score(pure,avg));lower=Math.min(lower,score(avg,pure))
 }
 return {ev:score(avg,avg),exploitability:(upper-lower)/2,rounds}
}
const pause=()=>new Promise(resolve=>setTimeout(resolve,0));
async function verify(){
 show(1);if(running)return;
 running=true;$('run').disabled=true;$('report').disabled=true;$('bar').value=0;
 for(const k of ['showResult','evResult','gapResult'])$(k).textContent='…';
 try{
  let matches=0,ties=0;const mismatches=[];
  for(const [i,[board,hands,expected]] of DATA.fixtures.entries()){
   if(i%25===0){$('runmsg').textContent='正在核对第 '+(i+1)+' 局';$('bar').value=i/12;await pause()}
   const ids=showdown(board,hands).winners;if(ids.length>1)ties++;
   if(ids.join()===expected.join())matches++;else mismatches.push(i+1)
  }
  $('runmsg').textContent='计算 Kuhn 平均策略与最佳响应…';$('bar').value=90;await pause();
  const stats=kuhn(10000);
  const pass=matches===1002&&Math.abs(stats.ev+1/18)<1e-5&&stats.exploitability>=0&&stats.exploitability<1e-4;
  state.report={time:new Date().toISOString(),matches,ties,mismatches,...stats,pass};
  running=false;await persist()
 }catch(e){$('runmsg').textContent='验证中断 · '+e.message}
 finally{running=false;$('run').disabled=false;$('report').disabled=!state.report}
}
$('start').onclick=verify;$('run').onclick=verify;
$('report').onclick=()=>download('poker-lab-validation.json',JSON.stringify(state.report,null,2),'application/json');
$('task').textContent=DATA.prompt;
$('sendFile').onclick=()=>download('Claude-R02.md',DATA.prompt);
$('copy').onclick=async()=>{
 try{await navigator.clipboard.writeText(DATA.prompt);toast('任务书和竞赛规则已复制')}
 catch{const a=$('task');a.parentNode.open=true;window.getSelection().selectAllChildren(a);toast('已选中任务书，请按 Ctrl+C 复制')}
};
$('feedback').oninput=()=>{dirty=true;$('saved').textContent='尚未保存'};
$('import').onclick=()=>$('upload').click();
$('upload').onchange=async e=>{
 const f=e.target.files[0];e.target.value='';if(!f)return;
 if(f.size>600000||!/[.](txt|md)$/i.test(f.name))return toast('请选择不超过 600 KB 的 TXT 或 MD 文件');
 const s=await f.text();if(!s.trim()||s.length>150000)return toast('文件为空或超过 15 万字');
 const apply=()=>{$('feedback').value=s;$('feedback').oninput()};
 if($('feedback').value)dialog('替换当前内容？','请先导出需要保留的意见。','替换',apply);else apply()
};
async function saveFeedback(source){
 const f=$('feedback').value.trim();if(!f)return toast('请先填写意见');
 state.feedback=f;state.source=source;state.date=new Date().toISOString();
 if(await persist()){dirty=false;toast('已保存到本机')}
}
$('keep').onclick=()=>saveFeedback('手动记录');
$('export').onclick=()=>download('Poker-Lab-R02.md','# R02 协作记录\n\n'+(dirty?'手动草稿':state.source)+'\n\n'+($('feedback').value||'尚无反馈')+'\n\n## 本机验证\n\n'+JSON.stringify(state.report||'尚未验证',null,2)+'\n\n## 任务与规则\n\n'+DATA.prompt);
$('ask').onclick=()=>dialog('发送给本机 Claude Code？','将通过你已登录的 Claude Code 向 Anthropic 发送上方预览的任务与规则，使用你的 Claude 配额。不会发送个人笔记或验证记录。'+($('feedback').value?'成功后会替换当前意见，请先导出需要保留的内容。':''),'发送并审查',async()=>{
 asking=true;for(const k of ['ask','feedback','import','keep'])$(k).disabled=true;
 $('replyState').textContent='等待 Claude Code 返回，请保持工作台打开…';
 try{
  const r=await api('review');$('feedback').value=r.text;dirty=true;await saveFeedback('Claude Code');$('replyState').textContent='已收到 Claude Code 回复。'
 }catch(e){$('replyState').textContent='未收到审查意见。'+e.message+' 可用复制任务的方式接续。'}
 finally{asking=false;for(const k of ['ask','feedback','import','keep'])$(k).disabled=false}
});
window.addEventListener('beforeunload',e=>{if(dirty||asking){e.preventDefault();e.returnValue=''}});
async function init(){
 let ready=false;
 try{
  let old;
  if(native){
   $('mode').textContent='本地工作台';$('exit').hidden=false;
   $('exit').onclick=()=>{if(asking||dirty||running)return toast('请先保存意见并等待任务完成');
    dialog('退出工作台？','退出后再次双击程序即可启动。','退出',async()=>{await api('quit');document.body.textContent='工作台已退出，可以关闭此标签页。'})};
   const res=await api('open');old=res.state;ready=res.claude;
   setInterval(()=>api('ping').catch(()=>toast('本地服务已关闭，请重新打开程序')),60000)
  }else old=JSON.parse(localStorage.getItem(KEY)||'null');
  if(old){state.report=old.report||null;state.feedback=old.feedback||'';state.source=old.source||'';state.date=old.date||''}
 }catch{toast('没有读取到本地存档，建议使用导出功能')}
 $('feedback').value=state.feedback;update();
 $('availability').textContent=ready?'已检测到 Claude Code':native?'未检测到 Claude Code':'文件协作';
 $('ask').hidden=!ready;
 $('intro').textContent=ready?'点击审查前请确认已登录 Claude Code。你也可以复制任务到 Claude，再将回复保存到下方。':'复制完整任务给 Claude，或把任务书交给能打开文件的 Claude。收到回复后粘贴或导入本页。'+(native?'如已安装官方 Claude Code，请确认 claude.exe 可用后重启工作台。':'单文件版不会直接调用其他程序。');
}
init();
