(()=>{
 'use strict';
 const root=document.getElementById('local-studio');
 if(!root)return;
 const el=id=>document.getElementById(id);
 const csrf=root.dataset.csrf;
 const i18n=JSON.parse(root.dataset.i18n||'{}');
 const tr=(key,values={})=>Object.entries(values).reduce((value,[name,replacement])=>value.replaceAll('{'+name+'}',String(replacement)),i18n[key]||key);
 const mode=root.dataset.mode==='quiz'?'quiz':'video';
 let course=root.dataset.course;
 const status=el('local-status');
 const allowedPanels=mode==='quiz'?['quiz-library','quizzes','students']:['videos','publish','students'];
 const allTabs=Array.from(root.querySelectorAll('.local-tab'));
 allTabs.forEach(tab=>{
  tab.hidden=!allowedPanels.includes(tab.dataset.panel);
  if(tab.hidden){tab.classList.remove('is-active');tab.setAttribute('aria-selected','false');tab.tabIndex=-1;}
 });
 const tabs=allTabs.filter(tab=>!tab.hidden);
 const panels=Array.from(root.querySelectorAll('.local-panel'));
 const courseItems=Array.from(root.querySelectorAll('[data-course-label]')).map(e=>({
  id:e.dataset.courseId,title:e.dataset.courseTitle,context:e.dataset.contextId,label:e.dataset.courseLabel
 }));
 const courseInput=el('select-course');
 const coursePicker=el('local-course-picker');
 const courseDropdown=el('local-course-dropdown');
 const courseList=el('local-course-options');
 const courseToggle=el('local-course-toggle');
 const courseClear=el('local-course-clear');
 const courseOptions=Array.from(courseList.querySelectorAll('[data-course-option]'));
 let chosenCourse=courseItems.find(x=>x.id===String(course))||null;
 let visibleCourses=courseItems;
 let activeCourseIndex=-1;
 function highlightCourse(index){
  activeCourseIndex=index;
  const active=visibleCourses[index];
  courseOptions.forEach(option=>{
   option.classList.toggle('is-active',option.dataset.courseOption===active?.id);
   option.setAttribute('aria-selected',String(option.dataset.courseOption===chosenCourse?.id));
  });
  if(active){
   const id='local-course-option-'+active.id;
   courseInput.setAttribute('aria-activedescendant',id);
   el(id).scrollIntoView({block:'nearest'});
  }else courseInput.removeAttribute('aria-activedescendant');
 }
 function showCourses(query=courseInput.value){
  courseClear.hidden=!courseInput.value;
  const term=query.trim().toLocaleLowerCase();
  visibleCourses=courseItems.filter(x=>x.label.toLocaleLowerCase().includes(term));
  const ids=new Set(visibleCourses.map(x=>x.id));
  courseOptions.forEach(option=>{option.hidden=!ids.has(option.dataset.courseOption);});
  el('local-course-no-results').hidden=visibleCourses.length!==0;
  courseDropdown.hidden=false;
  courseInput.setAttribute('aria-expanded','true');
  courseToggle.setAttribute('aria-expanded','true');
  highlightCourse(-1);
 }
 function closeCourses(){
  courseDropdown.hidden=true;
  courseInput.setAttribute('aria-expanded','false');
  courseToggle.setAttribute('aria-expanded','false');
  highlightCourse(-1);
 }
 function chooseCourse(item,focus=false){
  chosenCourse=item;courseInput.value=item.label;
  courseClear.hidden=false;
  if(focus)courseInput.focus();
  closeCourses();
 }
 courseInput.addEventListener('focus',()=>showCourses());
 courseInput.addEventListener('click',()=>{if(courseDropdown.hidden)showCourses();});
 courseInput.addEventListener('input',()=>{chosenCourse=null;showCourses(courseInput.value);});
 courseClear.addEventListener('mousedown',event=>event.preventDefault());
 courseClear.addEventListener('click',()=>{
  courseInput.value='';chosenCourse=null;
  courseInput.focus();showCourses();
 });
 courseInput.addEventListener('keydown',event=>{
  if(event.isComposing)return;
  if(event.key==='ArrowDown'||event.key==='ArrowUp'){
   event.preventDefault();
   if(courseDropdown.hidden)showCourses();
   if(!visibleCourses.length)return;
   highlightCourse(event.key==='ArrowDown'?(activeCourseIndex+1)%visibleCourses.length
    :(activeCourseIndex<=0?visibleCourses.length-1:activeCourseIndex-1));
  }else if(event.key==='Enter'){
   event.preventDefault();
   if(!courseDropdown.hidden){
    const item=activeCourseIndex>=0?visibleCourses[activeCourseIndex]:visibleCourses.length===1?visibleCourses[0]:null;
    if(item)chooseCourse(item);
   }
   el('local-course-apply').click();
  }else if(event.key==='Escape'){
   event.preventDefault();closeCourses();
  }else if(event.key==='Tab')closeCourses();
 });
 courseToggle.addEventListener('mousedown',event=>event.preventDefault());
 courseToggle.addEventListener('click',()=>{
  const wasOpen=!courseDropdown.hidden;
  courseInput.focus();
  if(wasOpen)closeCourses();else showCourses();
 });
 courseList.addEventListener('pointerdown',event=>event.preventDefault());
 courseList.addEventListener('click',event=>{
  const option=event.target.closest('[data-course-option]');
  if(!option||!courseList.contains(option))return;
  const item=courseItems.find(x=>x.id===option.dataset.courseOption);
  if(item)chooseCourse(item,true);
 });
 coursePicker.addEventListener('focusout',event=>{if(!coursePicker.contains(event.relatedTarget))closeCourses();});
 document.addEventListener('pointerdown',event=>{if(!coursePicker.contains(event.target))closeCourses();});
 function message(value,isError=false){status.textContent=value;status.style.color=isError?'#be123c':'#07518d';status.dataset.state=isError?'error':'success';}
 function pick(panel,focus=false){
  const tab=tabs.find(b=>b.dataset.panel===panel);
  if(!tab)return;
  panels.forEach(p=>{p.hidden=p.id!=='local-'+panel;});
  tabs.forEach(b=>{const active=b===tab;b.classList.toggle('is-active',active);b.setAttribute('aria-selected',String(active));b.tabIndex=active?0:-1;});
  history.replaceState(null,'','#'+panel);
  if(focus)tab.focus();
 }
 tabs.forEach((b,index)=>{
  b.addEventListener('click',()=>pick(b.dataset.panel));
  b.addEventListener('keydown',event=>{
   let next=index;
   if(event.key==='ArrowRight')next=(index+1)%tabs.length;
   else if(event.key==='ArrowLeft')next=(index+tabs.length-1)%tabs.length;
   else if(event.key==='Home')next=0;
   else if(event.key==='End')next=tabs.length-1;
   else return;
   event.preventDefault();pick(tabs[next].dataset.panel,true);
  });
 });
 const initial=location.hash.replace('#','');
 pick(tabs.some(t=>t.dataset.panel===initial)?initial:tabs[0].dataset.panel);
 root.querySelectorAll('[data-console-open]').forEach(button=>button.addEventListener('click',()=>{
  if(!allowedPanels.includes(button.dataset.consoleOpen))return;
  pick(button.dataset.consoleOpen);
  const panel=el('local-'+button.dataset.consoleOpen);
  panel.scrollIntoView({block:'start',behavior:'smooth'});panel.focus();
 }));
 root.querySelectorAll('[data-console-refresh]').forEach(button=>button.addEventListener('click',async()=>{
  if(button.disabled)return;button.disabled=true;
  try{await load();}catch(error){message(error.message,true);}finally{button.disabled=false;}
 }));
 function selectedCourse(){
  const value=courseInput.value.trim().toLocaleLowerCase();
  if(chosenCourse&&chosenCourse.label.toLocaleLowerCase()===value)return chosenCourse;
  if(!value)return null;
  const matches=courseItems.filter(x=>[x.label,x.context,x.title].some(v=>v.toLocaleLowerCase()===value));
  return matches.length===1?matches[0]:null;
 }
 function updateCourse(){
  const item=courseItems.find(x=>x.id===String(course));
  const selected=el('local-selected-course');
  selected.textContent=item?tr('current')+item.title+' · Canvas ID: '+item.context:tr('choose');
  selected.dataset.selected=String(!!item);
  el('local-course-hide').disabled=!item;
 }
 async function api(path,opts={}){
  const r=await fetch(path,{credentials:'same-origin',...opts,headers:{'X-CSRF-Token':csrf,...(opts.headers||{})}});
  if(!r.ok){const b=await r.json().catch(()=>({}));throw Error(typeof b.detail==='string'?b.detail:tr('error')+' (HTTP '+r.status+')');}
  if(r.status===204)return null;
  return r.json();
 }
 const text=(tag,value)=>{const e=document.createElement(tag);e.textContent=String(value);return e;};
 function requireCourse(){if(!course){message(tr('required'),true);return false;}return true;}
 function createLibraryPicker(prefix,inputId,buttonId,onChange=()=>{}){
  const input=el(inputId);
  const picker=el(prefix+'-picker');
  const dropdown=el(prefix+'-dropdown');
  const list=el(prefix+'-options');
  const toggle=el(prefix+'-toggle');
  const clear=el(prefix+'-clear');
  const button=el(buttonId);
  let items=[],options=[],visible=[],chosen=null,activeIndex=-1,busy=false;
  function selected(){
   const value=input.value.trim().toLocaleLowerCase();
   if(!value)return null;
   if(chosen&&chosen.label.toLocaleLowerCase()===value)return chosen;
   const matches=items.filter(x=>[x.label,x.title,x.id].some(v=>v.toLocaleLowerCase()===value));
   return matches.length===1?matches[0]:null;
  }
  function updateButton(){const item=selected();button.disabled=busy||!item;onChange(item);}
  function highlight(index){
   activeIndex=index;
   const active=visible[index];
   options.forEach(option=>{
    option.classList.toggle('is-active',option.dataset.libraryOption===active?.id);
    option.setAttribute('aria-selected',String(option.dataset.libraryOption===chosen?.id));
   });
   if(active){
    const id=prefix+'-option-'+active.id;
    input.setAttribute('aria-activedescendant',id);
    el(id).scrollIntoView({block:'nearest'});
   }else input.removeAttribute('aria-activedescendant');
  }
  function show(){
   clear.hidden=!input.value;
   const term=input.value.trim().toLocaleLowerCase();
   visible=items.filter(x=>x.label.toLocaleLowerCase().includes(term));
   const ids=new Set(visible.map(x=>x.id));
   options.forEach(option=>{option.hidden=!ids.has(option.dataset.libraryOption);});
   el(prefix+'-no-results').hidden=visible.length!==0;
   dropdown.hidden=false;
   input.setAttribute('aria-expanded','true');
   toggle.setAttribute('aria-expanded','true');
   highlight(-1);
  }
  function close(){
   dropdown.hidden=true;
   input.setAttribute('aria-expanded','false');
   toggle.setAttribute('aria-expanded','false');
   highlight(-1);
  }
  function choose(item,focus=false){
   chosen=item;input.value=item.label;clear.hidden=false;
   updateButton();
   if(focus)input.focus();
   close();
  }
  input.addEventListener('focus',()=>show());
  input.addEventListener('click',()=>{if(dropdown.hidden)show();});
  input.addEventListener('input',()=>{chosen=null;updateButton();show();});
  clear.addEventListener('mousedown',event=>event.preventDefault());
  clear.addEventListener('click',()=>{
   input.value='';chosen=null;updateButton();
   input.focus();show();
  });
  input.addEventListener('keydown',event=>{
   if(event.isComposing)return;
   if(event.key==='ArrowDown'||event.key==='ArrowUp'){
    event.preventDefault();
    if(dropdown.hidden)show();
    if(!visible.length)return;
    highlight(event.key==='ArrowDown'?(activeIndex+1)%visible.length
     :(activeIndex<=0?visible.length-1:activeIndex-1));
   }else if(event.key==='Enter'){
    event.preventDefault();
    const item=!dropdown.hidden&&activeIndex>=0?visible[activeIndex]
     :!dropdown.hidden&&visible.length===1?visible[0]:selected();
    if(item)choose(item);
   }else if(event.key==='Escape'){
    event.preventDefault();close();
   }else if(event.key==='Tab')close();
  });
  toggle.addEventListener('mousedown',event=>event.preventDefault());
  toggle.addEventListener('click',()=>{
   const wasOpen=!dropdown.hidden;
   input.focus();
   if(wasOpen)close();else show();
  });
  list.addEventListener('pointerdown',event=>event.preventDefault());
  list.addEventListener('click',event=>{
   const option=event.target.closest('[data-library-option]');
   if(!option||!list.contains(option))return;
   const item=items.find(x=>x.id===option.dataset.libraryOption);
   if(item)choose(item,true);
  });
  picker.addEventListener('focusout',event=>{if(!picker.contains(event.relatedTarget))close();});
  document.addEventListener('pointerdown',event=>{if(!picker.contains(event.target))close();});
  return {selected,close,get busy(){return busy;},setWorking(value){busy=value;updateButton();},setItems(values){
   items=values;
   options=items.map(item=>{
    const option=document.createElement('li');
    option.id=prefix+'-option-'+item.id;option.className='studio-course-option';
    option.dataset.libraryOption=item.id;option.setAttribute('role','option');option.setAttribute('aria-selected','false');
    const title=text('span',item.title);title.className='studio-course-title';
    const detail=text('span',item.detail);detail.className='studio-course-id';
    option.append(title,detail);return option;
   });
   list.replaceChildren(...options);updateButton();
   if(!dropdown.hidden)show();
  }};
 }
 let previewLectureId='',uploadObjectUrl=null;
 let libraryData={videos:[],quizzes:[]},libraryCourse=null,loadedCourse=null;
 const selections={video:new Set(),quiz:new Set()};
 const deleting={video:false,quiz:false};
 const libraryViews={};
 const quizEditor=el('local-quiz-editor');
 let editingQuiz=null;
 function makeThumbnail(src,title){
  const frame=text('span','');frame.className='studio-thumbnail';
  const fallback=text('span',tr('preview_unavailable'));fallback.className='studio-thumbnail-fallback';fallback.setAttribute('aria-hidden','true');
  const image=document.createElement('img');image.alt=title;image.width=480;image.height=270;image.loading='lazy';image.decoding='async';
  const showImage=()=>{if(image.naturalWidth>0){image.hidden=false;frame.classList.add('is-loaded');}};
  image.addEventListener('load',showImage);
  image.addEventListener('error',()=>{image.hidden=true;frame.classList.remove('is-loaded');});
  image.src=src;frame.append(fallback,image);
  if(image.complete&&image.naturalWidth>0)showImage();
  return frame;
 }
 function renderLecturePreview(item){
  const id=item?.id||'';
  if(id===previewLectureId)return;
  previewLectureId=id;
  const preview=el('local-lecture-preview');preview.hidden=!item;preview.replaceChildren();
  if(item){
   const caption=text('div',item.label);caption.className='studio-preview-caption';
   preview.append(makeThumbnail('/lectures/'+encodeURIComponent(item.id)+'/slides/1.png',item.title),caption);
  }
 }
 function clearUploadPreview(){
  if(uploadObjectUrl)URL.revokeObjectURL(uploadObjectUrl);
  uploadObjectUrl=null;
  const preview=el('local-upload-preview');preview.hidden=true;preview.replaceChildren();
 }
 el('local-upload-form').querySelector('[name="file"]').addEventListener('change',event=>{
  clearUploadPreview();
  const file=event.target.files[0];if(!file)return;
  uploadObjectUrl=URL.createObjectURL(file);
  const preview=el('local-upload-preview'),video=document.createElement('video');
  video.controls=true;video.muted=true;video.playsInline=true;video.preload='metadata';video.src=uploadObjectUrl;
  video.addEventListener('loadedmetadata',()=>{if(video.duration>0&&Number.isFinite(video.duration))video.currentTime=Math.min(.15,video.duration/2);});
  video.addEventListener('error',()=>{video.hidden=true;preview.replaceChildren(text('p',tr('preview_unavailable')));});
  const caption=text('div',file.name);caption.className='studio-preview-caption';
  preview.append(video,caption);preview.hidden=false;
 });
 function protectedQuiz(item){return !!(item.canvas_gradebook||item.lineitem_url);}
 function libraryItems(kind){return kind==='video'?libraryData.videos:libraryData.quizzes;}
 function updateToolbar(kind){
  const items=libraryItems(kind).filter(item=>kind==='video'||!protectedQuiz(item));
  const ids=new Set(items.map(item=>String(item.id))),selected=selections[kind];
  for(const id of selected)if(!ids.has(id))selected.delete(id);
  const visible=(libraryViews[kind]?.visible||items).filter(item=>kind==='video'||!protectedQuiz(item));
  const visibleSelected=visible.filter(item=>selected.has(String(item.id))).length;
  const all=el('local-'+kind+'-select-all');
  all.disabled=deleting[kind]||!visible.length||loadedCourse!==course;
  all.checked=visible.length>0&&visibleSelected===visible.length;
  all.indeterminate=visibleSelected>0&&visibleSelected<visible.length;
  el('local-'+kind+'-selected-count').textContent=tr('selected_count',{count:selected.size});
  el('local-'+kind+'-delete').disabled=deleting[kind]||!selected.size||loadedCourse!==course;
  root.querySelectorAll('[data-library-check="'+kind+'"]').forEach(input=>{
   const item=items.find(item=>String(item.id)===input.dataset.itemId);
   input.disabled=deleting[kind]||!item||loadedCourse!==course;
   input.checked=selected.has(input.dataset.itemId);
   input.closest('article').dataset.selected=String(input.checked);
  });
 }
 function makeCheck(kind,item){
  const input=document.createElement('input');input.type='checkbox';input.className='studio-library-check';
  input.dataset.libraryCheck=kind;input.dataset.itemId=String(item.id);
  input.setAttribute('aria-label',tr('select_item',{title:item.title}));
  input.addEventListener('change',()=>{
   if(loadedCourse!==course||deleting[kind])return;
   if(input.checked)selections[kind].add(String(item.id));else selections[kind].delete(String(item.id));
   updateToolbar(kind);
  });
  return input;
 }
 function videoCard(item){
  const card=text('article','');card.className='studio-video-card';
  const select=text('label','');select.className='studio-video-select';
  select.append(makeCheck('video',item),makeThumbnail('/studio/console/api/course/'+encodeURIComponent(course)+'/video/'+encodeURIComponent(item.id)+'/thumbnail',item.title));
  const body=text('div','');body.className='studio-video-body';
  const source=text('span',tr('source_'+(item.source==='ai'?'ai':item.source==='api'?'api':'upload')));source.className='studio-source-badge';
  const title=text('h3',item.title);title.className='studio-video-title';title.title=item.title;
  const meta=text('div','');meta.className='studio-card-meta';
  const created=text('time',ManagementLists.kst(item.created_at));created.setAttribute('datetime',item.created_at||'');
  meta.append(text('span',(Number(item.bytes||0)/1024/1024).toFixed(1)+' MB'),created);
  body.append(source,title,meta);card.append(select,body);return card;
 }
 function openQuizEditor(item){
  if(loadedCourse!==course)return;
  editingQuiz={id:item.id,course};
  el('local-quiz-edit-title').value=item.title;
  el('local-quiz-edit-questions').value=JSON.stringify(item.questions,null,2);
  el('local-quiz-edit-error').textContent='';quizEditor.showModal();
 }
 function quizCard(item){
  const card=text('article','');card.className='studio-quiz-card';
  const heading=text('div','');heading.className='studio-quiz-heading';
  const title=text('h3',item.title);title.title=item.title;
  heading.append(makeCheck('quiz',item),title);
  const meta=text('div','');meta.className='studio-card-meta';
  const created=text('time',ManagementLists.kst(item.created_at));created.setAttribute('datetime',item.created_at||'');
  meta.append(text('span',item.question_count+tr('questions_suffix')),created);
  const details=text('details','');details.className='studio-quiz-details';details.append(text('summary',tr('quiz_details')));
  const questions=text('ol','');
  (item.questions||[]).forEach(question=>{
   const row=text('li',question.question);
   (question.choices||[]).forEach((choice,index)=>row.append(text('p',String.fromCharCode(65+index)+'. '+choice)));
   row.append(text('p',tr('answer',{answer:String.fromCharCode(65+Number(question.answer_index))})));
   if(question.explanation)row.append(text('p',question.explanation));questions.append(row);
  });
  details.append(questions);
  const actions=text('div','');actions.className='studio-quiz-actions';
  const edit=text('button',tr('edit_quiz'));edit.type='button';edit.className='studio-action studio-action-secondary';edit.disabled=protectedQuiz(item);
  edit.addEventListener('click',()=>openQuizEditor(item));actions.append(edit);
  const linked=text('span',tr(protectedQuiz(item)?'linked_quiz':'editable_quiz'));linked.className='studio-source-badge';actions.append(linked);
  card.append(heading,meta,details,actions);return card;
 }
 function emptyLibrary(key){const node=text('p',tr(key));node.className='studio-library-empty';return node;}
 function renderLibraries(){
  el('local-video-count').textContent=String(libraryData.videos.length);
  el('local-quiz-count').textContent=String(libraryData.quizzes.length);
  libraryViews.video.setItems(libraryData.videos);libraryViews.quiz.setItems(libraryData.quizzes);
  const totals={videos:libraryData.videos.length,quizzes:libraryData.quizzes.length,
   questions:libraryData.quizzes.reduce((sum,item)=>sum+Number(item.question_count||0),0),
   linked:libraryData.quizzes.filter(protectedQuiz).length};
  Object.entries(totals).forEach(([key,value])=>{el('local-summary-'+key).textContent=String(value);});
  updateToolbar('video');updateToolbar('quiz');
 }
 ['video','quiz'].forEach(kind=>{
  libraryViews[kind]=new ManagementLists.List({prefix:'local-'+kind,
   renderItem:kind==='video'?videoCard:quizCard,
   filterValue:kind==='video'?item=>item.source:item=>protectedQuiz(item)?'linked':'editable',
   onRender:()=>updateToolbar(kind)});
 });
 ['video','quiz'].forEach(kind=>{
  el('local-'+kind+'-select-all').addEventListener('change',event=>{
   if(loadedCourse!==course||deleting[kind])return;
   libraryViews[kind].visible.filter(item=>kind==='video'||!protectedQuiz(item)).forEach(item=>{
    if(event.target.checked)selections[kind].add(String(item.id));else selections[kind].delete(String(item.id));
   });
   updateToolbar(kind);
  });
  el('local-'+kind+'-delete').addEventListener('click',async()=>{
   if(!requireCourse()||loadedCourse!==course||deleting[kind])return;
   const ids=Array.from(selections[kind]);if(!ids.length||!confirm(tr(kind+'_delete_confirm',{count:ids.length})))return;
   const targetCourse=course;deleting[kind]=true;updateToolbar(kind);
   let count=0;const failures=[];
   try{
    for(const id of ids){
     try{await api('/studio/console/api/course/'+encodeURIComponent(targetCourse)+'/'+kind+'/'+encodeURIComponent(id),{method:'DELETE'});count++;if(course===targetCourse)selections[kind].delete(id);}
     catch(error){failures.push(error.message);}
    }
    if(course===targetCourse){
     await load();
     message(tr('delete_done',{count})+(failures.length?' '+tr('delete_failed',{count:failures.length,message:failures[0]}):''),failures.length>0);
    }
   }catch(error){if(course===targetCourse)message(error.message,true);}
   finally{deleting[kind]=false;updateToolbar(kind);}
  });
 });
 el('local-quiz-edit-close').addEventListener('click',()=>quizEditor.close());
 quizEditor.addEventListener('close',()=>{editingQuiz=null;});
 el('local-quiz-edit-form').addEventListener('submit',async event=>{
  event.preventDefault();const editing=editingQuiz;if(!editing)return;
  const button=event.target.querySelector('[type="submit"]');if(button.disabled)return;button.disabled=true;
  try{
   await api('/studio/console/api/course/'+encodeURIComponent(editing.course)+'/quiz/'+encodeURIComponent(editing.id),{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({title:el('local-quiz-edit-title').value,questions:JSON.parse(el('local-quiz-edit-questions').value)})});
   if(course===editing.course){quizEditor.close();await load();message(tr('saved'));}
  }catch(error){if(editingQuiz===editing)el('local-quiz-edit-error').textContent=error.message;}
  finally{button.disabled=false;}
 });
 const lectureSearch=createLibraryPicker('local-lecture','local-lecture-select','local-ai-publish',renderLecturePreview);
 const quizSearch=createLibraryPicker('local-quiz','local-generated-quiz-select','local-import-quiz');
 let loadVersion=0;
 const learningPanel=el('local-students');
 const learningI18n=JSON.parse(learningPanel.dataset.i18n||'{}');
 const learningTr=(key,values={})=>Object.entries(values).reduce((value,[name,replacement])=>value.replaceAll('{'+name+'}',String(replacement)),learningI18n[key]||key);
 const learningNumber=new Intl.NumberFormat(document.documentElement?.lang||'ko',{maximumFractionDigits:2});
 const learningTime=new Intl.NumberFormat(document.documentElement?.lang||'ko',{maximumFractionDigits:1});
 const learningStats=['participants','views','completed','minutes'];
 const nonnegative=value=>Number.isFinite(Number(value))?Math.max(0,Number(value)):0;
 const hasGrade=record=>record.score!==null&&record.score!==undefined&&record.score!==''&&Number.isFinite(Number(record.score));
 function learningEmpty(key){
  const row=text('tr',''),cell=text('td',learningTr(key));
  cell.colSpan=4;cell.className='studio-learning-empty';
  if(key==='load_failed')cell.classList.add('is-error');
  row.append(cell);return row;
 }
 function learningState(state){
  learningPanel.setAttribute('aria-busy',String(state==='loading'));
  learningStats.forEach(key=>{el('local-learning-'+key).textContent='—';});
  ['local-learning-student-count','local-learning-grade-count'].forEach(id=>{el(id).textContent='—';});
  ['local-student-list','local-grades'].forEach(id=>{el(id).replaceChildren(learningEmpty(state));});
  el('local-learning-feedback').textContent='';
 }
 async function copyStudentId(id,button){
  const targetCourse=course,feedback=el('local-learning-feedback'),previousFocus=document.activeElement;
  feedback.textContent='';button.disabled=true;
  let copied=false,restoreFocus=false;
  try{
   if(globalThis.navigator?.clipboard?.writeText){
    try{await navigator.clipboard.writeText(id);copied=true;}catch(_error){/* Try the local fallback below. */}
   }
   if(!copied){
    const buffer=document.createElement('textarea');
    buffer.className='studio-learning-copy-buffer';buffer.value=id;buffer.setAttribute('readonly','');
    learningPanel.append(buffer);
    try{buffer.select();copied=Boolean(document.execCommand?.('copy'));}
    finally{buffer.remove();restoreFocus=true;}
   }
  }catch(_error){copied=false;}
  finally{button.disabled=false;if(restoreFocus&&course===targetCourse)previousFocus?.focus();}
  if(course===targetCourse){
   feedback.textContent=learningTr(copied?'copied':'copy_failed');
   feedback.classList.toggle('is-error',!copied);
  }
 }
 function learningStudentRow(student){
  const row=text('tr',''),idCell=text('td',''),id=String(student.platform_subject);
  const identity=text('div','');identity.className='studio-learning-identity';
  const label=text('code',id.length>16?id.slice(0,8)+'…'+id.slice(-4):id);label.title=id;
  const copy=text('button',learningTr('copy'));
  copy.type='button';copy.className='studio-learning-copy';copy.title=learningTr('copy_id',{id});
  copy.setAttribute('aria-label',learningTr('copy_id',{id}));
  copy.addEventListener('click',()=>copyStudentId(id,copy));
  identity.append(label,copy);idCell.append(identity);row.append(idCell);
  [learningNumber.format(nonnegative(student.viewed_count)),learningNumber.format(nonnegative(student.completed_count)),
   learningTime.format(nonnegative(student.watched_seconds)/60)+' '+learningTr('minute_unit')].forEach(value=>{
   const cell=text('td',value);cell.className='studio-learning-numeric';row.append(cell);
  });
  return row;
 }
 function learningGradeRow(grade){
  const row=text('tr',''),quizCell=text('td','');
  const title=text('span',grade.title);title.className='studio-learning-quiz-name';title.title=grade.title;
  quizCell.append(title);
  const legacy=grade.status==='응시 완료 (기존 기록)';
  if(legacy||grade.module_title&&grade.module_title!==grade.title){
   const module=text('span',legacy?learningTr('legacy_record'):grade.module_title);
   module.className='studio-learning-module';quizCell.append(module);
  }
  const name=String(grade.student||'').trim();
  const studentCell=text('td',!name||name==='이름 미제공'?learningTr('name_missing'):name);
  studentCell.title=grade.platform_subject||'';
  const scoreCell=text('td','');scoreCell.className='studio-learning-numeric studio-learning-score';
  if(hasGrade(grade)){
   scoreCell.append(text('strong',learningNumber.format(Number(grade.score))),text('span',' / 100 '+learningTr('points_unit')));
  }else scoreCell.textContent='—';
  const stateCell=text('td',''),submitted=hasGrade(grade)||Boolean(grade.graded_at);
  const badge=text('span',learningTr(submitted?(legacy?'legacy_submitted':'submitted'):'not_submitted'));
  badge.className='studio-learning-badge';if(submitted)badge.classList.add('is-complete');
  stateCell.append(badge);
  if(submitted){
   const sync=['pending','synced','failed'].includes(grade.canvas_sync)?grade.canvas_sync:'unknown';
   const syncLabel=text('span',learningTr('sync_'+sync));syncLabel.className='studio-learning-sync';
   syncLabel.classList.add('is-'+sync);stateCell.append(syncLabel);
  }
  row.append(quizCell,studentCell,scoreCell,stateCell);return row;
 }
 function renderLearning(data){
  // The API already aggregates the unique (course, student, video) progress rows.
  // Its details are the same records: adding them again would double the totals.
  const students=Array.from(new Map((data.learning?.learners||[]).map(student=>[student.platform_subject,student])).values());
  const grades=data.grades||[],participants=new Set();
  let views=0,completed=0,seconds=0;
  students.forEach(student=>{
   const watched=nonnegative(student.viewed_count),finished=nonnegative(student.completed_count),time=nonnegative(student.watched_seconds);
   views+=watched;completed+=finished;seconds+=time;
   if(watched||finished||time)participants.add(student.platform_subject);
  });
  // Grade rows include the unsubmitted student × Canvas module matrix.
  grades.forEach(grade=>{if(grade.platform_subject&&(hasGrade(grade)||grade.graded_at))participants.add(grade.platform_subject);});
  const totals={participants:participants.size,views,completed,minutes:seconds/60};
  learningStats.forEach(key=>{el('local-learning-'+key).textContent=(key==='minutes'?learningTime:learningNumber).format(totals[key]);});
  el('local-learning-student-count').textContent=learningTr('students_count',{count:learningNumber.format(students.length)});
  el('local-learning-grade-count').textContent=learningTr('records_count',{count:learningNumber.format(grades.length)});
  el('local-student-list').replaceChildren(...(students.length?students.map(learningStudentRow):[learningEmpty('video_empty')]));
  el('local-grades').replaceChildren(...(grades.length?grades.map(learningGradeRow):[learningEmpty('grades_empty')]));
  learningPanel.setAttribute('aria-busy','false');
 }
 async function load(){
  const version=++loadVersion;
  const targetCourse=course;
  if(libraryCourse!==targetCourse){
   selections.video.clear();selections.quiz.clear();libraryData={videos:[],quizzes:[]};
   libraryViews.video.page=1;libraryViews.quiz.page=1;
   libraryViews.video.setItems([]);libraryViews.quiz.setItems([]);
   ['local-video-count','local-quiz-count'].forEach(id=>el(id).textContent='0');
  }
  libraryCourse=targetCourse;loadedCourse=null;
  if(!targetCourse){renderLibraries();learningState('choose_course');return;}
  learningState('loading');
  libraryViews.video.setLoading(true);libraryViews.quiz.setLoading(true);
  ['videos','quizzes','questions','linked'].forEach(key=>{el('local-summary-'+key).textContent='—';});
  updateToolbar('video');updateToolbar('quiz');
  let d;
  try{d=await api('/studio/console/api/course/'+encodeURIComponent(targetCourse));}
  catch(error){
   if(version!==loadVersion)return;
   libraryViews.video.setLoading(false);libraryViews.quiz.setLoading(false);
   ['local-video-list','local-quiz-list'].forEach(id=>el(id).replaceChildren(emptyLibrary('error')));
   ['local-video-count','local-quiz-count'].forEach(id=>el(id).textContent='—');
   learningState('load_failed');
   throw error;
  }
  if(version!==loadVersion)return;
  loadedCourse=targetCourse;libraryData={videos:ManagementLists.selectPage(d.videos).all,quizzes:ManagementLists.selectPage(d.quizzes).all};renderLibraries();
  renderLearning(d);
 }
 async function loadLocalLectures(){
  const r=await api('/studio/console/api/local-lectures');
  lectureSearch.setItems(r.lectures.map(v=>({id:String(v.id),title:v.title,label:v.title+' (#'+v.id+')',detail:'#'+v.id})));
 }
 async function loadLocalQuizzes(){
  const r=await api('/studio/console/api/local-quizzes');
  quizSearch.setItems(r.quizzes.map(v=>({id:String(v.lecture_id),title:v.title,label:v.title+' (#'+v.lecture_id+')',
   detail:'#'+v.lecture_id+' · '+v.question_count+tr('questions_suffix')})));
 }
 el('local-course-apply').addEventListener('click',()=>{
  const item=selectedCourse();
  if(!item){message(tr('invalid_course'),true);return;}
  if(quizEditor.open)quizEditor.close();
  course=item.id;chooseCourse(item);updateCourse();
  history.replaceState(null,'','/studio/console?course_id='+encodeURIComponent(course));
  message(tr('applied'));load().catch(e=>message(e.message,true));
 });
 el('local-course-hide').addEventListener('click',async()=>{
  if(!requireCourse())return;
  const item=courseItems.find(x=>x.id===String(course));
  if(!item||!confirm('“'+item.title+'” '+tr('hide_confirm')))return;
  try{await api('/studio/console/api/course/'+course+'/hide',{method:'POST'});location.assign('/studio/console');}
  catch(e){message(e.message,true);}
 });
 root.querySelectorAll('.local-course-restore').forEach(button=>button.addEventListener('click',async()=>{
  try{await api('/studio/console/api/course/'+encodeURIComponent(button.dataset.courseId)+'/restore',{method:'POST'});location.assign('/studio/console?course_id='+encodeURIComponent(button.dataset.courseId));}
  catch(e){message(e.message,true);}
 }));
 el('local-ai-publish').addEventListener('click',async()=>{
  const selected=lectureSearch.selected()?.id;
  if(!requireCourse()||!selected)return;
  if(lectureSearch.busy)return;
  const targetCourse=course;
  lectureSearch.setWorking(true);lectureSearch.close();
  try{await api('/studio/console/api/course/'+targetCourse+'/publish-ai/'+encodeURIComponent(selected),{method:'POST'});if(course===targetCourse){message(tr('published'));await load();pick('videos');}}
  catch(e){if(course===targetCourse)message(e.message,true);}finally{lectureSearch.setWorking(false);}
 });
 el('local-import-quiz').addEventListener('click',async()=>{
  const selected=quizSearch.selected()?.id;
  if(!requireCourse()||!selected)return;
  if(quizSearch.busy)return;
  const targetCourse=course;
  quizSearch.setWorking(true);quizSearch.close();
  try{await api('/studio/console/api/course/'+targetCourse+'/import-quiz/'+encodeURIComponent(selected),{method:'POST'});if(course===targetCourse){message(tr('quiz_imported'));await load();pick('quiz-library');}}
  catch(e){if(course===targetCourse)message(e.message,true);}finally{quizSearch.setWorking(false);}
 });
 el('local-upload-form').addEventListener('submit',async e=>{
  e.preventDefault();if(!requireCourse())return;
  const targetCourse=course;
  const button=e.target.querySelector('[type="submit"]');button.disabled=true;
  try{await api('/studio/console/api/course/'+targetCourse+'/video',{method:'POST',body:new FormData(e.target)});e.target.reset();clearUploadPreview();if(course===targetCourse){message(tr('uploaded'));await load();pick('videos');}}
  catch(err){if(course===targetCourse)message(err.message,true);}finally{button.disabled=false;}
 });
 el('local-quiz-form').addEventListener('submit',async e=>{
  e.preventDefault();if(!requireCourse())return;
  const targetCourse=course;
  const button=e.target.querySelector('[type="submit"]');button.disabled=true;
  try{const f=new FormData(e.target);await api('/studio/console/api/course/'+targetCourse+'/quiz',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({title:f.get('title'),questions:JSON.parse(f.get('questions'))})});e.target.reset();if(course===targetCourse){message(tr('saved'));await load();pick('quiz-library');}}
  catch(err){if(course===targetCourse)message(err.message,true);}finally{button.disabled=false;}
 });
 updateCourse();
 load().catch(e=>message(e.message,true));
 if(mode==='quiz')loadLocalQuizzes().catch(e=>message(e.message,true));
 else loadLocalLectures().catch(e=>message(e.message,true));
})();
