/* Run the real LTI script with DOM events and course-scoped API responses. */
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const flush=()=>new Promise(setImmediate);
function setup(options={}){
 const nodes=new Map(),requests=[],warnings=[];
 let confirmed=true,failGrades=false,releaseGrades;
 class Element{
  constructor(tag='div',id=''){
   this.tagName=tag.toUpperCase();this.id=id;this.dataset={};this.attrs={};this.events={};this.children=[];
   this.hidden=false;this.disabled=false;this.value='';this.paused=true;this.currentTime=0;this.duration=0;this._text='';
   this.style={setProperty(){}};this.classes=new Set();
   this.classList={add:name=>this.classes.add(name),remove:name=>this.classes.delete(name),
    contains:name=>this.classes.has(name),toggle:(name,on)=>on?this.classes.add(name):this.classes.delete(name)};
  }
  set className(value){this.classes=new Set(value.split(/\s+/))}get className(){return [...this.classes].join(' ')}
  set textContent(value){this._text=String(value);this.children=[]}get textContent(){return this._text+this.children.map(child=>child.textContent).join('')}
  append(...children){this.children.push(...children)}replaceChildren(...children){this._text='';this.children=[];this.append(...children)}
  add(child){this.append(child)}get options(){return this.children}
  addEventListener(name,fn){(this.events[name]||=[]).push(fn)}
  emit(name,extra={}){return Promise.all((this.events[name]||[]).map(fn=>fn({target:this,currentTarget:this,preventDefault(){},...extra})))}
  click(){return this.disabled?Promise.resolve():this.emit('click')}
  setAttribute(name,value){this.attrs[name]=String(value)}removeAttribute(name){delete this.attrs[name]}
  focus(){document.activeElement=this}scrollIntoView(){}reset(){this.formData={}}
  querySelector(selector){return this.querySelectorAll(selector)[0]||null}
  querySelectorAll(selector){
   const found=[];const walk=node=>node.children.forEach(child=>{
    if(selector.startsWith('.')&&child.classList.contains(selector.slice(1))||
     selector==='button[type="submit"]'&&child.tagName==='BUTTON'&&child.type==='submit')found.push(child);
    walk(child);
   });walk(this);return found;
  }
  pause(){this.paused=true}play(){this.paused=false;return Promise.resolve()}load(){}
 }
 const el=id=>nodes.get(id)||(()=>{const element=new Element('div',id);nodes.set(id,element);return element})();
 const document={getElementById:id=>nodes.get(id),createElement:tag=>new Element(tag),createTextNode:value=>{
  const node=new Element('span');node.textContent=value;return node;
 },addEventListener(){},body:new Element('body'),documentElement:new Element('html')};
 for(const match of fs.readFileSync('modules/mentorix_studio/templates/studio.html','utf8').matchAll(/id="([^"]+)"/g))el(match[1]);
 const root=el('studio');root.dataset={token:'signed-course-token',instructor:'true',mode:options.mode||'quiz',context:'course-context',
  launchQuiz:options.launchQuiz||'',launchVideo:'',videoModule:'false',parentOrigin:'',resourceLinkId:'resource-link-1'};
 const nav=new Element('nav');nav.className='tabs';root.append(nav);
 for(const name of ['watch','history','quiz','attendance','quizadmin','grades','manage']){
  nav.append(el('tab-'+name));el(name+'-panel').className='tab-panel';root.append(el(name+'-panel'));
  const allowed=root.dataset.mode==='quiz'?['quiz','quizadmin','grades']:['watch','history','attendance','manage'];
  el('tab-'+name).hidden=!allowed.includes(name);
  el(name+'-panel').hidden=name!==(root.dataset.mode==='quiz'?'quiz':'watch');
 }
 const submit=new Element('button');submit.type='submit';el('quiz-answer-form').append(submit);
 el('quiz-edit-form').hidden=true;el('legacy-reconcile-panel').hidden=true;
 const question={question:'Question?',choices:['A','B','C','D'],answer_index:0};
 const quiz=id=>({id,title:'매우 긴 퀴즈 제목 '+id+' '.repeat(2)+'자세한 학습 내용 '.repeat(15),question_count:1,
  questions:[question],linked_count:2,lineitem_url:'https://canvas.example.test/lineitem',module_key:'quiz:'+id});
 const data={quizzes:[quiz('quiz1'),quiz('quiz2')],grades:options.empty?[]:[
  {student:'학생',title:'퀴즈 1',module_title:'모듈 1',resource_link_id:'resource-link-1',status:'응시 완료',score:0,graded_at:'2026-10-11 10:30:00'},
  {student:'이름 미제공',title:'퀴즈 1',module_title:'모듈 1',resource_link_id:'resource-link-1',status:'미응시',score:null,graded_at:null}
 ],legacy:options.legacy?[{student_name:'학생',quiz_title:'퀴즈 1',score:85,graded_at:'2026-10-10',quiz_id:'quiz1',platform_subject:'student',
  modules:[{module_title:'모듈 1',resource_link_id:'resource-link-1'}]}]:[]};
 const window={addEventListener(){},matchMedia(){return{matches:false}}};window.parent=window;
 vm.runInNewContext(fs.readFileSync('modules/mentorix_studio/static/app.js','utf8'),{
  document,window,setInterval(){},setTimeout,clearTimeout,
  confirm:value=>{warnings.push(value);return confirmed},
  Option:function(label,value){const option=new Element('option');option.textContent=label;option.value=value;return option},
  FormData:class{constructor(form){this.data=form.formData||{}}get(key){return this.data[key]}},
  fetch:async(url,config)=>{
   requests.push({url,config});const method=config.method||'GET';
   if(url==='/studio/api/instructor/grades'){
    if(options.delayGrades)await new Promise(resolve=>{releaseGrades=resolve});
    if(failGrades)return{ok:false,status:500,json:async()=>({detail:'성적 조회 실패'})};
   }
   let result={};
   if(url==='/studio/api/quizzes'&&method==='GET')result={quizzes:data.quizzes};
   else if(url==='/studio/api/quizzes'&&method==='POST'){
    const payload=JSON.parse(config.body);data.quizzes.push({...quiz('new'),title:payload.title});
   }
   else if(url==='/studio/api/quizzes/attempts/me')result={attempts:[]};
   else if(url==='/studio/api/quiz-module-options')result={videos:[{title:'Video',id:'video1'}]};
   else if(url==='/studio/api/instructor/grades')result={grades:data.grades};
   else if(url==='/studio/api/instructor/quizzes/legacy-unassigned')result={attempts:data.legacy};
   else if(url.endsWith('/resync'))result={synced:1,failed_or_pending:0};
   else if(url.endsWith('/roster-sync'))result={message:'명단 동기화 완료'};
   else if(url.endsWith('/legacy-reconcile')){data.legacy=[];result={ok:true};}
   else if(method==='PUT'){
    const id=url.split('/').at(-1);Object.assign(data.quizzes.find(q=>q.id===id),JSON.parse(config.body));
   }else if(method==='DELETE')data.quizzes=data.quizzes.filter(q=>q.id!==url.split('/').at(-1));
   else if(url==='/studio/api/videos')result={videos:[]};
   else if(url==='/studio/api/keys')result={keys:[]};
   else if(url==='/studio/api/ai-jobs')result={jobs:[]};
   return{ok:true,status:200,json:async()=>result};
  }
 });
 return{el,root,requests,warnings,data,confirm(value){confirmed=value},failGrades(){failGrades=true},releaseGrades(){releaseGrades()},
  count(url){return requests.filter(request=>request.url===url&&(request.config.method||'GET')==='GET').length}};
}
(async()=>{
 const s=setup();await flush();
 assert.equal(s.el('tab-grades').hidden,false);assert.equal(s.el('grades-panel').hidden,true);
 assert.equal(s.count('/studio/api/instructor/grades'),0);
 await s.el('tab-quizadmin').click();await flush();
 const card=s.el('quiz-admin-list').children[0];
 assert(card.classList.contains('quiz-admin-card'));assert.equal(card.children[0].children[0].textContent,s.data.quizzes[0].title);
 assert.equal(card.children[0].children[2].children[0].textContent,'Canvas 과제 연결 2건');
 assert.equal(card.children[0].children[2].children[1].textContent,'Canvas 성적부 연결됨');
 assert.deepEqual(card.children[1].children.map(button=>button.textContent),['수정','삭제','Canvas 점수 재전송']);
 assert.equal(s.count('/studio/api/instructor/grades'),0); // Management loads only its own data.
 s.el('quiz-module-video').value='video1';
 await card.children[1].children[0].click();s.el('quiz-edit-title').value='작성 중인 제목';
 await s.el('tab-grades').click();await flush();
 assert.equal(s.el('grades-panel').hidden,false);assert.equal(s.el('quizadmin-panel').hidden,true);
 assert.equal(s.el('quiz-grade-total').textContent,'2건');assert.equal(s.el('quiz-grade-submitted').textContent,'1건');
 assert.equal(s.el('quiz-grade-pending').textContent,'1건');
 const rows=s.el('quiz-grade-rows').children;assert.equal(rows.length,2);assert.equal(rows[0].children.length,6);
 assert.equal(rows[0].children[4].textContent,'0점');assert.equal(rows[1].children[4].textContent,'—');
 assert.equal(rows[0].children[5].textContent,'2026-10-11 10:30:00');
 assert.equal(rows[0].children[2].title,'resource-link-1');
 const initialRequests=s.requests.length;
 await s.el('tab-quizadmin').click();await s.el('tab-grades').click();await flush();
 assert.equal(s.requests.length,initialRequests);assert.equal(s.el('quiz-edit-title').value,'작성 중인 제목');
 assert.equal(s.el('quiz-module-video').value,'video1');assert.equal(s.el('quiz-edit-form').hidden,false);
 assert.equal(s.el('quiz-grade-rows').children[0],rows[0]); // Tabs preserve the loaded DOM.
 assert(!s.root.dataset.token&&!s.root.dataset.context); // Existing token scrubbing remains.
 await s.el('tab-grades').emit('keydown',{key:'ArrowLeft'});assert.equal(s.el('quizadmin-panel').hidden,false);
 await s.el('quiz-edit-form').emit('submit');
 const edit=s.requests.find(request=>request.config.method==='PUT');
 assert.equal(edit.url,'/studio/api/instructor/quizzes/quiz1');assert.equal(JSON.parse(edit.config.body).title,'작성 중인 제목');
 assert.equal(edit.config.headers.Authorization,'Bearer signed-course-token');
 assert.equal(s.el('quiz-module-video').value,'video1');
 await s.el('tab-grades').click();await flush();assert.equal(s.count('/studio/api/instructor/grades'),2);
 await s.el('sync-quiz-roster').click();assert(s.requests.some(request=>request.url.endsWith('/roster-sync')&&request.config.method==='POST'));
 assert.equal(s.count('/studio/api/instructor/grades'),3);
 await s.el('tab-quizadmin').click();
 await s.el('quiz-admin-list').children[0].children[1].children[2].click();
 assert(s.requests.some(request=>request.url.endsWith('/quiz1/resync')&&request.config.method==='POST'));
 s.confirm(false);const beforeDelete=s.requests.length;
 await s.el('quiz-admin-list').children[1].children[1].children[1].click();assert.equal(s.requests.length,beforeDelete);
 s.confirm(true);await s.el('quiz-admin-list').children[1].children[1].children[1].click();
 assert.equal(s.data.quizzes.length,1);assert(s.requests.some(request=>request.url.endsWith('/quiz2')&&request.config.method==='DELETE'));
 s.el('quiz-create-form').formData={title:'수동 퀴즈',video_id:'video1',questions:JSON.stringify([{question:'Q',choices:['A','B','C','D'],answer_index:0}])};
 await s.el('quiz-create-form').emit('submit');assert.equal(s.data.quizzes.at(-1).title,'수동 퀴즈');
 const create=s.requests.find(request=>request.url==='/studio/api/quizzes'&&request.config.method==='POST');
 assert.equal(JSON.parse(create.config.body).video_id,'video1');
 const legacy=setup({legacy:true});await flush();await legacy.el('tab-grades').click();await flush();
 assert.equal(legacy.el('legacy-reconcile-panel').hidden,false);
 const legacyRow=legacy.el('legacy-reconcile-list').children[0];legacyRow.children[2].value='resource-link-1';
 await legacyRow.children[3].click();assert.equal(legacy.el('legacy-reconcile-panel').hidden,true);
 const reconcile=legacy.requests.find(request=>request.url.endsWith('/legacy-reconcile'));
 assert.equal(JSON.parse(reconcile.config.body).resource_link_id,'resource-link-1');
 const delayed=setup({delayGrades:true});await flush();await delayed.el('tab-grades').click();
 assert.equal(delayed.el('grades-panel').attrs['aria-busy'],'true');
 await delayed.el('tab-quizadmin').click();await delayed.el('tab-grades').click();
 assert.equal(delayed.count('/studio/api/instructor/grades'),1);delayed.releaseGrades();await flush();
 assert.equal(delayed.el('grades-panel').attrs['aria-busy'],'false');
 const failed=setup();await flush();failed.failGrades();await failed.el('tab-grades').click();await flush();
 assert.equal(failed.el('message').textContent,'성적 조회 실패');assert.equal(failed.el('quiz-grade-rows').children[0].children[0].colSpan,6);
 const empty=setup({empty:true});await flush();await empty.el('tab-grades').click();await flush();
 assert.equal(empty.el('quiz-grade-total').textContent,'0건');assert.equal(empty.el('quiz-grade-rows').children[0].children[0].colSpan,6);
 const video=setup({mode:'video'});await flush();assert.equal(video.el('tab-grades').hidden,true);
 assert.equal(video.el('tab-manage').hidden,false);assert.equal(video.el('tab-attendance').hidden,false);
 console.log('LTI quiz checks passed: independent tabs, preserved edit/selection state, grades/statistics, edit/delete/resync/JSON/roster/legacy APIs, authorization, caching, empty/loading/errors, and mode isolation.');
})().catch(error=>{console.error(error);process.exitCode=1});
