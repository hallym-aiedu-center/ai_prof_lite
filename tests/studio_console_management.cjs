/* Exercise the actual console script with DOM events and a fake API. */
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const flush=()=>new Promise(setImmediate);
function setup(cachedImages=false,options={}){
 const nodes=new Map(),requests=[],warnings=[],revoked=[],copied=[];
 let confirmed=false,failId='',delayId='',release;
 class Element{
  constructor(tag='div',id=''){
   this.tagName=tag.toUpperCase();this.dataset={};this.attrs={};this.events={};this.style={};this.value='';
   this.hidden=false;this.disabled=false;this.checked=false;this.children=[];this.parent=null;this.textContent='';this.files=[];
   if(this.tagName==='IMG'&&cachedImages){this.complete=true;this.naturalWidth=480;}
   this.id=id;const classes=new Set();
   this.classList={toggle(name,on){on?classes.add(name):classes.delete(name)},add(name){classes.add(name)},remove(name){classes.delete(name)},contains(name){return classes.has(name)}};
  }
  set id(id){this._id=id;if(id)nodes.set(id,this)}get id(){return this._id}
  addEventListener(name,fn){(this.events[name]||=[]).push(fn)}
  emit(name,props={}){return Promise.all((this.events[name]||[]).map(fn=>fn({target:this,preventDefault(){},isComposing:false,...props})))}
  click(){return this.disabled?Promise.resolve():this.emit('click')}
  focus(){if(document.activeElement!==this){document.activeElement=this;this.emit('focus')}}
  setAttribute(name,value){this.attrs[name]=String(value)}removeAttribute(name){delete this.attrs[name]}
  append(...children){children.forEach(child=>{child.parent=this;this.children.push(child)})}
  replaceChildren(...children){this.children=[];this.append(...children)}
  contains(node){for(let item=node;item;item=item.parent)if(item===this)return true;return false}
  closest(selector){for(let item=this;item;item=item.parent){
   if(selector==='article'&&item.tagName==='ARTICLE')return item;
   if(selector==='[data-library-option]'&&item.dataset.libraryOption)return item;
   if(selector==='[data-course-option]'&&item.dataset.courseOption)return item;
  }return null}
  querySelectorAll(selector){
   const result=[];const walk=node=>node.children.forEach(child=>{
    if(selector==='[name="file"]'&&child.name==='file'||selector==='[type="submit"]'&&child.type==='submit'||
     selector==='[data-course-option]'&&child.dataset.courseOption||
     selector==='[data-library-check="video"]'&&child.dataset.libraryCheck==='video'||
     selector==='[data-library-check="quiz"]'&&child.dataset.libraryCheck==='quiz')result.push(child);
    walk(child);
   });walk(this);return result;
  }
  querySelector(selector){return this.querySelectorAll(selector)[0]||null}
  scrollIntoView(){}reset(){this.children.forEach(child=>{child.value='';child.files=[]})}
  showModal(){this.open=true}close(){this.open=false;this.emit('close')}
  select(){document.activeElement=this}
  remove(){if(this.parent)this.parent.children=this.parent.children.filter(child=>child!==this)}
 }
 const el=id=>nodes.get(id)||new Element('div',id);
 const document={activeElement:null,getElementById:id=>nodes.get(id),createElement:tag=>new Element(tag),addEventListener(){},
  execCommand(command){assert.equal(command,'copy');copied.push(document.activeElement.value);return options.copyFailed!==true}};
 const markup=fs.readFileSync('templates/studio/console.html','utf8');
 for(const match of markup.matchAll(/id="([^"]+)"/g))if(!match[1].includes('{{'))el(match[1]);
 const root=el('local-studio');
 root.dataset={course:options.course??'7',csrf:'csrf-test',mode:options.mode,i18n:JSON.stringify({
  current:'Current: ',choose:'Choose',required:'Required',applied:'Applied',invalid_course:'Invalid',error:'Error',
  selected_count:'{count} selected',select_item:'Select {title}',questions_suffix:' questions',
  video_delete_confirm:'Delete {count} videos? No longer available in Canvas. Continue?',
  quiz_delete_confirm:'Delete {count} quizzes? No longer available in Canvas. Continue?',
  delete_done:'Deleted {count}',delete_failed:'Failed {count}: {message}'
 })};
 const tabs=['videos','publish','quiz-library','quizzes','students'].map(name=>{const tab=el('local-tab-'+name);tab.dataset.panel=name;return tab});
 const panels=tabs.map(tab=>el('local-'+tab.dataset.panel));
 root.append(...panels);
 el('local-videos').append(el('local-video-list'));
 el('local-quiz-library').append(el('local-quiz-list'));
 for(const kind of ['video','quiz']){
  const prefix='local-'+kind;
  el(prefix+'-manager').dataset.listI18n=JSON.stringify({results:'{count} results',page_of:'{page}/{pages}',page:'Page {page}'});
  for(const suffix of ['empty','no-results','clear','pagination','page-label','previous','next','pages'])el(prefix+'-'+suffix);
 }
 const records=[['7','Canvas 101','101'],['8','Canvas 202','202']].map(([id,title,context])=>({dataset:{courseId:id,courseTitle:title,contextId:context,courseLabel:title+' ('+context+')'}}));
 const search=root.querySelectorAll.bind(root);
 root.querySelectorAll=selector=>selector==='.local-tab'?tabs:selector==='.local-panel'?panels:selector==='[data-course-label]'?records:search(selector);
 for(const [prefix,input] of [['local-course','select-course'],['local-lecture','local-lecture-select'],['local-quiz','local-generated-quiz-select']]){
  el(prefix+'-dropdown').hidden=true;el(prefix+'-picker').append(el(input),el(prefix+'-toggle'),el(prefix+'-clear'),el(prefix+'-dropdown'));
  el(prefix+'-dropdown').append(el(prefix+'-options'));el(prefix+'-clear').hidden=true;
 }
 for(const record of records){const option=new Element('li','local-course-option-'+record.dataset.courseId);option.dataset.courseOption=record.dataset.courseId;el('local-course-options').append(option)}
 for(const formId of ['local-upload-form','local-quiz-form','local-quiz-edit-form']){
  const submit=new Element('button');submit.type='submit';el(formId).append(submit);
 }
 const fileInput=new Element('input');fileInput.name='file';el('local-upload-form').append(fileInput);
 const item=id=>({id,title:'Video '+id,source:'upload',bytes:1024,created_at:'2026-10-11'});
 const quiz=id=>({id,title:'Quiz '+id,questions:[{question:'Q?',choices:['A','B'],answer_index:1}],question_count:1});
 const data={
  '7':{videos:options.videos||[item('v1'),item('v2')],quizzes:[quiz('q1'),{...quiz('q2'),canvas_gradebook:true}],learning:options.learning||{learners:[]},grades:options.grades||[]},
  '8':{videos:[item('v8')],quizzes:[quiz('q8')],learning:{learners:[]},grades:[]}
 };
 el('local-students').dataset.i18n=JSON.stringify({
  students_count:'학생 {count}명',records_count:'기록 {count}건',minute_unit:'분',copy:'복사',copy_id:'학생 ID 복사: {id}',
  copied:'학생 ID를 복사했습니다.',copy_failed:'복사 실패',name_missing:'이름 미제공',points_unit:'점',
  not_submitted:'미응시',submitted:'응시 완료',legacy_submitted:'응시 완료 · 기존 기록',legacy_record:'기존 퀴즈 기록',
  sync_pending:'Canvas 전송 대기',sync_synced:'Canvas 전송 완료',sync_failed:'Canvas 전송 실패',sync_unknown:'Canvas 전송 상태 미확인',
  video_empty:'학생 없음',grades_empty:'성적 기록 없음',load_failed:'학습 현황 조회 실패',loading:'조회 중',choose_course:'강좌를 적용하세요'
 });
 let failReport=false,reportRelease;
 const context={
  document,location:{hash:options.hash||'#videos',assign(){}},history:{replaceState(){}},
  navigator:options.fallbackCopy?{}:{clipboard:{async writeText(value){if(options.copyFailed)throw Error('Copy blocked');copied.push(value)}}},
  confirm:warning=>{warnings.push(warning);return confirmed},
  URL:{createObjectURL:()=> 'blob:preview',revokeObjectURL:value=>revoked.push(value)},
  FormData:class{},
  fetch:async(path,settings)=>{
   requests.push({path,settings});
   const match=path.match(/course\/(\d+)(?:\/(video|quiz)\/([^/]+))?/),method=settings.method||'GET';
   if(match&&!match[2]&&method==='GET'){
    if(options.delayReport===match[1])await new Promise(resolve=>{reportRelease=resolve});
    if(failReport||options.failReport)return{ok:false,status:500,json:async()=>({detail:'Report unavailable'})};
   }
   if(method==='DELETE'){
    const [,course,kind,id]=match;
    if(delayId===id)await new Promise(resolve=>{release=resolve});
    if(failId===id)return{ok:false,status:409,json:async()=>({detail:'Canvas connection protected'})};
    data[course][kind==='video'?'videos':'quizzes']=data[course][kind==='video'?'videos':'quizzes'].filter(item=>item.id!==id);
    return{ok:true,status:204};
   }
   if(method==='PUT')return{ok:true,status:200,json:async()=>({id:match[3]})};
   return{ok:true,status:200,json:async()=>{
    if(path.endsWith('local-lectures'))return{lectures:[{id:11,title:'AI Lecture'},{id:12,title:'Writing'}]};
    if(path.endsWith('local-quizzes'))return{quizzes:[]};
    return data[match[1]];
   }};
  }
 };
 vm.createContext(context);
 vm.runInContext(fs.readFileSync('static/management-list.js','utf8'),context);
 vm.runInContext(fs.readFileSync('static/mentorix_console_v8.js','utf8'),context);
 return{el,root,requests,warnings,revoked,fileInput,data,copied,
  focused(){return document.activeElement},
  failReport(){failReport=true},releaseReport(){reportRelease()},
  confirm(value){confirmed=value},fail(id){failId=id},delay(id){delayId=id},release(){release()},
  checks(kind){return root.querySelectorAll('[data-library-check="'+kind+'"]')},
  async changeCourse(){el('select-course').value='202';await el('select-course').emit('input');await el('local-course-apply').click();await flush()}
 };
}
(async()=>{
 for(const mode of [undefined,'video','quiz']){
  const allowed=mode==='quiz'?['quiz-library','quizzes','students']:['videos','publish','students'];
  const excluded=mode==='quiz'?['videos','publish']:['quiz-library','quizzes'];
  const state=setup(false,{mode,hash:'#'+excluded[0]});await flush();
  for(const name of allowed)assert.equal(state.el('local-tab-'+name).hidden,false);
  for(const name of excluded){
   assert.equal(state.el('local-tab-'+name).hidden,true);
   assert.equal(state.el('local-tab-'+name).attrs['aria-selected'],'false');
   assert.equal(state.el('local-tab-'+name).tabIndex,-1);
   await state.el('local-tab-'+name).click();
   assert.equal(state.el('local-'+name).hidden,true);
  }
  assert.equal(state.el('local-'+allowed[0]).hidden,false);
  await state.el('local-tab-'+allowed[0]).emit('keydown',{key:'ArrowRight'});
  assert.equal(state.el('local-'+allowed[1]).hidden,false);
  await state.el('local-tab-'+allowed[1]).emit('keydown',{key:'End'});
  assert.equal(state.el('local-students').hidden,false);
  await state.el('local-tab-students').emit('keydown',{key:'ArrowRight'});
  assert.equal(state.el('local-'+allowed[0]).hidden,false);
  assert.equal(state.requests.some(r=>r.path.endsWith('local-quizzes')),mode==='quiz');
  assert.equal(state.requests.some(r=>r.path.endsWith('local-lectures')),mode!=='quiz');
 }
 const quizTabs=setup(false,{mode:'quiz',hash:'#quizzes'});await flush();
 assert.equal(quizTabs.el('local-quizzes').hidden,false);
 await quizTabs.el('local-tab-quiz-library').click();assert.equal(quizTabs.el('local-quiz-library').hidden,false);
 const paged=setup(false,{videos:Array.from({length:23},(_,i)=>({id:'v'+i,title:'Video '+i,source:i%2?'ai':'upload',created_at:'2026-10-13 07:30:25'}))});await flush();
 assert.equal(paged.el('local-video-list').children.length,10);
 assert.equal(paged.el('local-video-page-label').textContent,'1/3');
 assert.equal(paged.el('local-summary-videos').textContent,'23');
 assert.equal(paged.el('local-summary-linked').textContent,'1');
 assert.equal(paged.el('local-video-list').children[0].children[1].children[2].children[1].textContent,'2026-10-13 16:30:25');
 paged.el('local-video-select-all').checked=true;await paged.el('local-video-select-all').emit('change');
 assert.equal(paged.el('local-video-selected-count').textContent,'10 selected');
 await paged.el('local-video-next').click();
 assert.equal(paged.el('local-video-page-label').textContent,'2/3');
 assert.equal(paged.el('local-video-list').children.length,10);
 assert.equal(paged.el('local-video-select-all').checked,false);
 assert.equal(paged.el('local-video-selected-count').textContent,'10 selected');
 paged.el('local-video-filter').value='ai';await paged.el('local-video-filter').emit('change');
 assert.equal(paged.el('local-video-page-label').textContent,'1/2');
 assert.equal(paged.el('local-video-results').textContent,'11 results');
 paged.el('local-video-search').value='Video 21';await paged.el('local-video-search').emit('input');
 assert.equal(paged.el('local-video-list').children.length,1);
 paged.el('local-video-search').value='Missing';await paged.el('local-video-search').emit('input');
 assert.equal(paged.el('local-video-list').children.length,0);
 assert.equal(paged.el('local-video-no-results').hidden,false);
 assert.equal(paged.el('local-video-empty').hidden,true);
 await paged.el('local-video-clear').click();assert.equal(paged.el('local-video-list').children.length,10);
 await paged.changeCourse();assert.equal(paged.el('local-video-selected-count').textContent,'0 selected');
 assert.equal(paged.el('local-summary-videos').textContent,'1');
 const s=setup();await flush();
 assert.equal(s.el('local-video-list').children.length,2);
 const thumbnail=s.el('local-video-list').children[0].children[0].children[1],image=thumbnail.children[1];
 assert.equal(image.src,'/studio/console/api/course/7/video/v1/thumbnail');
 image.naturalWidth=480;await image.emit('load');assert(thumbnail.classList.contains('is-loaded'));
 await image.emit('error');assert(image.hidden);assert(!thumbnail.classList.contains('is-loaded'));
 await image.emit('load');assert(!image.hidden);assert(thumbnail.classList.contains('is-loaded'));
 await s.el('local-tab-quiz-library').click();assert.equal(s.el('local-quiz-library').hidden,true);assert.equal(s.el('local-videos').hidden,false);
 assert.equal(s.el('local-selected-course').textContent,'Current: Canvas 101 · Canvas ID: 101');
 s.el('local-video-select-all').checked=true;await s.el('local-video-select-all').emit('change');
 assert.equal(s.el('local-video-selected-count').textContent,'2 selected');
 await s.el('local-video-delete').click();
 assert(s.warnings[0].includes('Canvas')&&s.warnings[0].includes('2'));
 assert.equal(s.requests.filter(r=>r.settings.method==='DELETE').length,0);
 s.confirm(true);s.fail('v2');await s.el('local-video-delete').click();
 const deletes=s.requests.filter(r=>r.settings.method==='DELETE');
 assert.equal(deletes.length,2);assert(deletes.every(r=>r.path.startsWith('/studio/console/api/course/7/video/')&&r.settings.headers['X-CSRF-Token']==='csrf-test'));
 assert.equal(s.el('local-video-selected-count').textContent,'1 selected');
 assert(s.el('local-status').textContent.includes('Failed 1'));
 assert.equal(s.checks('quiz').find(input=>input.dataset.itemId==='q2').disabled,true);
 s.el('local-quiz-select-all').checked=true;await s.el('local-quiz-select-all').emit('change');
 assert.equal(s.el('local-quiz-selected-count').textContent,'1 selected');
 s.confirm(false);await s.el('local-quiz-delete').click();assert(s.warnings.at(-1).includes('Canvas'));
 const lecture=s.el('local-lecture-select');lecture.value='11';await lecture.emit('input');
 assert.equal(s.el('local-lecture-preview').hidden,false);
 assert.equal(s.el('local-lecture-preview').children[0].children[1].src,'/lectures/11/slides/1.png');
 await s.el('local-lecture-clear').click();assert(s.el('local-lecture-preview').hidden);assert.equal(lecture.value,'');
 s.fileInput.files=[{name:'local.mp4'}];await s.fileInput.emit('change');
 assert.equal(s.el('local-upload-preview').children[0].src,'blob:preview');
 s.fileInput.files=[];await s.fileInput.emit('change');assert(s.el('local-upload-preview').hidden);assert.deepEqual(s.revoked,['blob:preview']);
 const q1=s.el('local-quiz-list').children[0];
 await q1.children[3].children[0].click();assert(s.el('local-quiz-editor').open);
 s.el('local-quiz-edit-title').value='Updated';await s.el('local-quiz-edit-form').emit('submit');
 assert.equal(s.el('local-quiz-editor').open,false);
 const update=s.requests.find(r=>r.settings.method==='PUT');assert.equal(update.path,'/studio/console/api/course/7/quiz/q1');assert.equal(JSON.parse(update.settings.body).title,'Updated');
 const moving=setup();await flush();moving.confirm(true);moving.delay('v1');
 moving.checks('video')[0].checked=true;await moving.checks('video')[0].emit('change');
 const pending=moving.el('local-video-delete').click();assert(moving.el('local-video-delete').disabled);
 await moving.changeCourse();moving.release();await pending;
 assert.equal(moving.data['8'].videos.length,1);assert.equal(moving.el('local-video-selected-count').textContent,'0 selected');
 assert(moving.el('local-selected-course').textContent.includes('Canvas 202'));
 assert.equal(moving.el('local-video-list').children.length,1);
 const cached=setup(true);await flush();
 const cachedThumbnail=cached.el('local-video-list').children[0].children[0].children[1];
 assert(cachedThumbnail.classList.contains('is-loaded'));
 const firstId='aad9a10401234567890123456789b999',secondId='e0ced42a01234567890123456789681a';
 const first={platform_subject:firstId,display_name:'Real name',viewed_count:2,completed_count:1,watched_seconds:58};
 const learning={learners:[first,{platform_subject:secondId,viewed_count:1,completed_count:0,watched_seconds:58},
  {platform_subject:'no-activity',viewed_count:0,completed_count:0,watched_seconds:0},first],
  details:[{platform_subject:firstId,video_id:'v1',watched_seconds:58},{platform_subject:secondId,video_id:'v2',watched_seconds:58}]};
 const grades=[
  {platform_subject:firstId,student:'학생',title:'퀴즈',module_title:'다른 모듈명',resource_link_id:'module1',score:100,canvas_sync:'synced'},
  {platform_subject:'quiz-only',student:'',title:'<script>untrusted</script>',resource_link_id:'module1',score:0,canvas_sync:'pending'},
  {platform_subject:'quiz-only',student:'이름 미제공',title:'퀴즈',resource_link_id:'module2',score:33.33,canvas_sync:'failed'},
  {platform_subject:'quiz-only',student:null,title:'퀴즈',score:67,status:'응시 완료 (기존 기록)',canvas_sync:'future'},
  {platform_subject:'no-activity',student:'',title:'퀴즈',score:null,status:'미응시',canvas_sync:null}
 ];
 const report=setup(false,{learning,grades});await flush();
 await report.el('local-tab-students').click();assert.equal(report.el('local-students').hidden,false);
 assert.equal(report.el('local-learning-participants').textContent,'3'); // Two video learners and one quiz-only student.
 assert.equal(report.el('local-learning-views').textContent,'3'); // Do not add details or duplicate learner rows.
 assert.equal(report.el('local-learning-completed').textContent,'1');
 assert.equal(report.el('local-learning-minutes').textContent,'1.9'); // Sum seconds before converting to minutes.
 assert.equal(report.el('local-learning-student-count').textContent,'학생 3명');
 assert.equal(report.el('local-learning-grade-count').textContent,'기록 5건'); // Distinct modules remain separate.
 const studentRow=report.el('local-student-list').children[0],identity=studentRow.children[0].children[0];
 assert.equal(identity.children[0].textContent,'aad9a104…b999');assert.equal(identity.children[0].title,firstId);
 assert.equal(identity.children[1].attrs['aria-label'],'학생 ID 복사: '+firstId);
 assert.equal(studentRow.children[3].textContent,'1 분');
 await identity.children[1].click();assert.deepEqual(report.copied,[firstId]);
 assert.equal(report.el('local-learning-feedback').textContent,'학생 ID를 복사했습니다.');
 const gradeRows=report.el('local-grades').children;
 assert.equal(gradeRows[0].children[2].children[0].textContent,'100');
 assert.equal(gradeRows[0].children[2].children[1].textContent,' / 100 점');
 assert.equal(gradeRows[0].children[0].children[1].textContent,'다른 모듈명');
 assert.equal(gradeRows[0].children[3].children[1].textContent,'Canvas 전송 완료');
 assert.equal(gradeRows[1].children[0].children[0].textContent,'<script>untrusted</script>');
 assert.equal(gradeRows[1].children[1].textContent,'이름 미제공');
 assert.equal(gradeRows[1].children[2].children[0].textContent,'0');
 assert.equal(gradeRows[1].children[3].children[0].textContent,'응시 완료');
 assert.equal(gradeRows[1].children[3].children[1].textContent,'Canvas 전송 대기');
 assert.equal(gradeRows[2].children[2].children[0].textContent,'33.33');
 assert.equal(gradeRows[2].children[3].children[1].textContent,'Canvas 전송 실패');
 assert.equal(gradeRows[3].children[3].children[0].textContent,'응시 완료 · 기존 기록');
 assert.equal(gradeRows[3].children[3].children[1].textContent,'Canvas 전송 상태 미확인');
 assert.equal(gradeRows[4].children[2].textContent,'—');
 assert.equal(gradeRows[4].children[3].children[0].textContent,'미응시');
 assert.equal(gradeRows[4].children[3].children.length,1);
 assert.equal(report.el('local-students').attrs['aria-busy'],'false');
 const fallback=setup(false,{learning,fallbackCopy:true});await flush();
 const fallbackButton=fallback.el('local-student-list').children[0].children[0].children[0].children[1];
 fallbackButton.focus();await fallbackButton.click();assert.deepEqual(fallback.copied,[firstId]);
 assert.equal(fallback.focused(),fallbackButton);
 assert(!fallback.el('local-students').children.some(child=>child.tagName==='TEXTAREA'));
 assert.equal(fallback.el('local-learning-feedback').textContent,'학생 ID를 복사했습니다.');
 const failedCopy=setup(false,{learning,copyFailed:true});await flush();
 await failedCopy.el('local-student-list').children[0].children[0].children[0].children[1].click();
 assert.equal(failedCopy.el('local-learning-feedback').textContent,'복사 실패');
 assert(failedCopy.el('local-learning-feedback').classList.contains('is-error'));
 const delayedReport=setup(false,{learning,grades,delayReport:'7'});
 assert.equal(delayedReport.el('local-students').attrs['aria-busy'],'true');
 assert.equal(delayedReport.el('local-student-list').children[0].children[0].textContent,'조회 중');
 assert.equal(delayedReport.el('local-learning-participants').textContent,'—');
 await delayedReport.changeCourse();delayedReport.releaseReport();await flush();
 assert.equal(delayedReport.el('local-learning-participants').textContent,'0');
 assert.equal(delayedReport.el('local-learning-student-count').textContent,'학생 0명');
 assert.equal(delayedReport.el('local-student-list').children[0].children[0].textContent,'학생 없음');
 assert.equal(delayedReport.el('local-grades').children[0].children[0].textContent,'성적 기록 없음');
 const failure=setup(false,{learning,grades});await flush();failure.failReport();await failure.changeCourse();
 assert.equal(failure.el('local-learning-participants').textContent,'—');
 assert.equal(failure.el('local-grades').children[0].children[0].colSpan,4);
 assert.equal(failure.el('local-grades').children[0].children[0].textContent,'학습 현황 조회 실패');
 assert.equal(failure.el('local-students').attrs['aria-busy'],'false');
 assert.equal(failure.el('local-status').textContent,'Report unavailable'); // Existing error reporting remains.
 const noCourse=setup(false,{course:''});await flush();
 assert.equal(noCourse.el('local-student-list').children[0].children[0].textContent,'강좌를 적용하세요');
 assert(!noCourse.requests.some(request=>request.path.includes('/api/course/')));
 console.log('Console checks passed: library controls and student dashboard aggregation, scores/states, ID copying, loading/empty/errors, and stale course responses.');
})().catch(error=>{console.error(error);process.exitCode=1});
