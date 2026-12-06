const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const {createHash,webcrypto}=require('node:crypto');
const source=fs.readFileSync(path.join(__dirname,'../products/app/frontend/ui/artifact-export.js'),'utf8');
function receipt(bytes,format,filename,mime){
 return {format,filename,mime,content_base64:bytes.toString('base64'),sha256:createHash('sha256').update(bytes).digest('hex')};
}
function fixture(native=true,windows=false,receiptQuery=null,windowsReceipts=false){
 const listeners={},hostListeners={},messages=[],notices=[],downloads=[],buttons=[{disabled:false,setAttribute(){},removeAttribute(){}}];
 const queries=[],windowsPosts=[],timers=new Map();let timerId=0,now=0,focused=true;
 let post;
 const posted=new Promise(resolve=>post=resolve);
 const window={addEventListener:(name,fn)=>listeners[name]=fn};
 if(native)window.webkit={messageHandlers:{researchhelper:{postMessage:msg=>{messages.push(msg);post(msg)}}}};
 if(native&&receiptQuery)window.webkit.messageHandlers.researchhelperArtifactReceipt={postMessage:id=>{
  queries.push(id);return receiptQuery(id,queries.length);
 }};
 if(windows){
  window.chrome={webview:{addEventListener:(name,fn)=>hostListeners[name]=fn,postMessage:msg=>windowsPosts.push(msg)}};
  if(windowsReceipts)window.ResearchHelperWindowsArtifactReceipt=true;
 }
 const schedule=(fn,delay)=>{const id=++timerId;timers.set(id,{fn,time:now+delay});return id};
 async function tick(){
  await new Promise(setImmediate);
  const [id,{fn,time}]=[...timers].sort((a,b)=>a[1].time-b[1].time)[0];
  timers.delete(id);now=time;fn();await new Promise(setImmediate);
 }
 vm.runInNewContext(source,{window,document:{hasFocus:()=>focused,querySelectorAll:()=>buttons,createElement:()=>({click(){downloads.push(this.download)}})},URL:{createObjectURL:()=> 'blob:local',revokeObjectURL(){}},Blob,TextDecoder,Uint8Array,AbortController,atob,Date,Map,crypto:webcrypto,setTimeout:schedule,clearTimeout:id=>timers.delete(id)});
 const api=window.RHArtifactExport.create({notify:msg=>notices.push(msg)});
 return {api,messages,notices,downloads,buttons,posted,queries,windowsPosts,timers,tick,focus:value=>{focused=value},emit:detail=>listeners['researchhelper:artifact-saved']({detail}),
  emitWindows:data=>hostListeners.message({data})};
}
for(const status of ['saved','cancelled','failed','rejected'])test('native '+status+' settles only after matching completion',async()=>{
 const f=fixture();let settled=false;
 const promise=f.api.saveText('研究.html','正文').then(result=>{settled=true;return result});
 assert.equal(f.messages[0].action,'save');assert.ok(f.messages[0].operation_id);
 await Promise.resolve();assert.equal(settled,false);
 f.emit({operation_id:'foreign',status});await Promise.resolve();assert.equal(settled,false);
 f.emit({operation_id:f.messages[0].operation_id,status,name:'研究.html'});
 assert.equal((await promise).status,status);assert.equal(f.notices.length,1);
 if(status!=='saved')assert.doesNotMatch(f.notices[0],/^已保存/);
});
test('run prevents duplicate export and restores buttons after cancellation',async()=>{
 const f=fixture();let calls=0;
 const first=f.api.run(()=>{calls++;return f.api.saveText('a.html','a')});
 assert.equal(f.buttons[0].disabled,true);
 await f.api.run(()=>{calls++;return f.api.saveText('b.html','b')});assert.equal(calls,1);
 f.emit({operation_id:f.messages[0].operation_id,status:'cancelled'});await first;
 assert.equal(f.buttons[0].disabled,false);
 await f.api.run(()=>{calls++;return Promise.resolve()});assert.equal(calls,2);
});
test('UTF8 HTML preserves its BOM and Chinese after verification',async()=>{
 const f=fixture(),html='\uFEFF<h1>研究报告：现金流</h1>';
 const done=f.api.saveReport(receipt(Buffer.from(html),'html','研究.html','text/html'),'html',()=>{});
 const message=await Promise.race([f.posted,done]);
 assert.equal(message.text,html);assert.equal(message.action,'save');
 f.emit({operation_id:message.operation_id,status:'saved'});await done;
});
test('binary export preserves bytes and native action',async()=>{
 const f=fixture(),exported=receipt(Buffer.from([0,255,128,1]),'pdf','a.pdf','application/pdf');
 const done=f.api.saveReport(exported,'pdf',()=>{});
 const message=await Promise.race([f.posted,done]);
 assert.equal(message.action,'save_binary');assert.equal(message.base64,exported.content_base64);
 f.emit({operation_id:message.operation_id,status:'saved'});await done;
});
test('a wrong artifact or expired selection never reaches the native panel',async()=>{
 const f=fixture(),exported=receipt(Buffer.from('good'),'html','a.html','text/html');
 await assert.rejects(f.api.saveReport({...exported,content_base64:Buffer.from('bad!').toString('base64')},'html',()=>{}),/指纹校验失败/);
 await assert.rejects(f.api.saveReport(exported,'pdf',()=>{}),/文件信息不匹配/);
 await assert.rejects(f.api.saveReport(exported,'html',()=>{throw Error('已切换')}),/已切换/);
 assert.equal(f.messages.length,0);
});
test('original recovery uses the byte-preserving native action',async()=>{
 const f=fixture(),bytes=Buffer.from([239,187,191,0,255]);
 const promise=f.api.saveOriginal({filename:'原件.md',content_base64:bytes.toString('base64')},bytes);
 assert.equal(f.messages[0].action,'save_original');
 assert.deepEqual(Buffer.from(f.messages[0].base64,'base64'),bytes);
 f.emit({operation_id:f.messages[0].operation_id,status:'saved'});
 assert.equal((await promise).status,'saved');
});
test('browser reports download start without claiming disk save',async()=>{
 const f=fixture(false),result=await f.api.saveText('研究.html','正文');
 assert.equal(result.status,'download_started');assert.deepEqual(f.downloads,['研究.html']);
 assert.match(f.notices[0],/已开始下载/);assert.doesNotMatch(f.notices[0],/已保存/);
});
test('run restores controls after work throws',async()=>{
 const f=fixture();await assert.rejects(f.api.run(()=>{throw Error('failure')}),/failure/);
 assert.equal(f.buttons[0].disabled,false);
});
test('a cancelled preparation releases controls without unlocking a newer export',async()=>{
 const f=fixture(false);let current=true,staleSignal,releaseStale,releaseCurrent;
 const stale=f.api.run(signal=>{
  staleSignal=signal;
  return new Promise(resolve=>releaseStale=resolve);
 },()=>current);
 current=false;f.api.updated();
 assert.equal(staleSignal.aborted,true);
 assert.equal(f.buttons[0].disabled,false);
 const fresh=f.api.run(()=>new Promise(resolve=>releaseCurrent=resolve));
 releaseStale();await stale;
 assert.equal(f.buttons[0].disabled,true);
 releaseCurrent();await fresh;
 assert.equal(f.buttons[0].disabled,false);
});
test('a replacement toolbar stays busy until a handed-off native save is settled',async()=>{
 const f=fixture();let current=true;
 const operation=f.api.run((_,handOff)=>{handOff();return f.api.saveText('a.html','报告')},()=>current);
 const original=f.buttons[0],replacement={disabled:false,setAttribute(){},removeAttribute(){}};
 current=false;original.isConnected=false;f.buttons.splice(0,1,replacement);
 f.api.updated();f.api.cancelPreparation();
 assert.equal(replacement.disabled,true);
 f.emit({operation_id:f.messages[0].operation_id,status:'cancelled'});
 assert.equal((await operation).status,'cancelled');
 assert.equal(replacement.disabled,false);
});

test('macOS recovers a dropped terminal event after a long live panel or write',async()=>{
 const f=fixture(true,false,(id,checks)=>Promise.resolve({operation_id:id,
  status:checks<7?'pending':'saved',name:'选定报告.html'}));
 const done=f.api.run((_,handOff)=>{handOff();return f.api.saveText('报告.html','正文')});
 for(let check=0;check<6;check++){
  await f.tick();assert.equal(f.buttons[0].disabled,true);
  assert.equal(f.notices.length,0);
 }
 await f.tick();assert.equal((await done).status,'saved');
 assert.equal(f.messages.length,1);assert.equal(f.queries.length,7);
 assert.ok(f.queries.every(id=>id===f.messages[0].operation_id));
 assert.equal(f.buttons[0].disabled,false);assert.equal(f.timers.size,0);
 assert.deepEqual(f.notices,['已保存：选定报告.html']);
});

test('macOS releases an unknown save without claiming success or retrying the write',async()=>{
 const f=fixture(true,false,id=>Promise.resolve({operation_id:id,status:'unknown'}));
 const old=f.api.run(()=>f.api.saveText('报告.html','正文'));
 for(let check=0;check<3;check++)await f.tick();
 assert.equal((await old).status,'unknown');assert.equal(f.buttons[0].disabled,false);
 assert.equal(f.messages.length,1);assert.match(f.notices[0],/^无法确认是否已保存/);
 const fresh=f.api.run(()=>f.api.saveText('另一版.html','正文'));
 f.emit({operation_id:f.messages[0].operation_id,status:'saved'});
 f.emit({status:'saved'});
 f.emit({operation_id:f.messages[1].operation_id,status:'pending'});
 assert.equal(f.buttons[0].disabled,true);assert.equal(f.notices.length,1);
 f.emit({operation_id:f.messages[1].operation_id,status:'cancelled'});
 assert.equal((await fresh).status,'cancelled');assert.equal(f.buttons[0].disabled,false);
 assert.equal(f.timers.size,0);
});

test('macOS can recover controls if the query channel never replies',async()=>{
 const f=fixture(true,false,()=>new Promise(()=>{}));
 const done=f.api.run(()=>f.api.saveText('报告.html','正文'));
 for(let timer=0;timer<6;timer++)await f.tick();
 assert.equal((await done).status,'unknown');assert.equal(f.buttons[0].disabled,false);
 assert.equal(f.messages.length,1);assert.equal(f.queries.length,3);assert.equal(f.timers.size,0);
});

test('automatic invalidation notifies once and explicit preparation cancellation stays silent',async()=>{
 const f=fixture(false);let current=true,resolveFirst,resolveSecond,notified=0;
 const invalidated={onInvalidated(){assert.equal(f.buttons[0].disabled,false);notified++}};
 const first=f.api.run(()=>new Promise(resolve=>resolveFirst=resolve),()=>current,invalidated);
 current=false;f.api.updated();f.api.updated();resolveFirst();await first;
 assert.equal(notified,1);
 const second=f.api.run(()=>new Promise(resolve=>resolveSecond=resolve),()=>true,invalidated);
 f.api.cancelPreparation();f.api.updated();resolveSecond();await second;
 assert.equal(notified,1);
});

test('native completion displays the filename selected in the save panel',async()=>{
 const f=fixture();const promise=f.api.saveText('default.html','正文');
 f.emit({operation_id:f.messages[0].operation_id,status:'saved',name:'客户报告.html'});
 assert.equal((await promise).name,'客户报告.html');assert.equal(f.notices[0],'已保存：客户报告.html');
});

test('Windows save completion unlocks controls and ignores unrelated or stale messages',async()=>{
 const f=fixture(true,true),type='researchhelper_artifact_saved';
 for(const status of ['cancelled','failed','rejected','saved']){
  const done=f.api.run(()=>f.api.saveText('研究.html','正文'));
  const operation_id=f.messages.at(-1).operation_id;
  f.emitWindows({type:'another_message',operation_id,status:'saved'});
  f.emitWindows({type,status:'saved'});
  f.emitWindows({type,operation_id:'old-export',status:'saved'});
  await Promise.resolve();
  assert.equal(f.buttons[0].disabled,true);
  f.emitWindows({type,operation_id,status,name:'选定报告.html'});
  assert.equal((await done).status,status);
  assert.equal(f.buttons[0].disabled,false);
  assert.equal(f.timers.size,0);
 }
 assert.deepEqual(f.notices.map(message=>message.split('：')[0]),['已取消保存','保存失败','无法保存','已保存']);
});

test('Windows recovers a dropped completion only from the exact operation and query IDs',async()=>{
 const f=fixture(true,true,null,true),type='researchhelper_artifact_receipt';
 const done=f.api.run((_,handOff)=>{handOff();return f.api.saveText('报告.html','正文')});
 const operation_id=f.messages[0].operation_id;
 for(let check=0;check<6;check++){
  await f.tick();
  const query=f.windowsPosts.at(-1);
  assert.equal(query.action,'artifact-save-status');assert.equal(query.operation_id,operation_id);
  f.emitWindows({type,operation_id,query_id:query.query_id,status:'pending'});
  assert.equal(f.buttons[0].disabled,true);
 }
 await f.tick();
 const query_id=f.windowsPosts.at(-1).query_id;
 f.emitWindows({type,operation_id:'previous',query_id,status:'saved'});
 f.emitWindows({type,operation_id,query_id:f.windowsPosts[0].query_id,status:'saved'});
 await Promise.resolve();assert.equal(f.buttons[0].disabled,true);assert.equal(f.notices.length,0);
 f.emitWindows({type,operation_id,query_id,status:'saved',name:'选定文件.html'});
 assert.equal((await done).status,'saved');assert.equal(f.buttons[0].disabled,false);
 assert.equal(f.messages.length,1);assert.equal(f.timers.size,0);
 assert.deepEqual(f.notices,['已保存：选定文件.html']);
});

test('Windows modal silence keeps waiting and an unknown result permits another export',async()=>{
 const f=fixture(true,true,null,true),type='researchhelper_artifact_receipt';
 f.focus(false);
 const old=f.api.run(()=>f.api.saveText('第一版.html','正文'));
 for(let timer=0;timer<8;timer++)await f.tick();
 assert.equal(f.buttons[0].disabled,true);assert.equal(f.notices.length,0);
 f.focus(true);
 for(let check=0;check<3;check++){
  await f.tick();
  const {operation_id,query_id}=f.windowsPosts.at(-1);
  f.emitWindows({type,operation_id,query_id,status:'unknown'});
 }
 assert.equal((await old).status,'unknown');assert.equal(f.buttons[0].disabled,false);
 assert.equal(f.messages.length,1);assert.match(f.notices[0],/^无法确认是否已保存/);
 const fresh=f.api.run(()=>f.api.saveText('第二版.html','正文'));
 f.emitWindows({type:'researchhelper_artifact_saved',operation_id:f.messages[0].operation_id,status:'saved'});
 assert.equal(f.buttons[0].disabled,true);
 f.emitWindows({type:'researchhelper_artifact_saved',operation_id:f.messages[1].operation_id,status:'cancelled'});
 assert.equal((await fresh).status,'cancelled');assert.equal(f.timers.size,0);
});
