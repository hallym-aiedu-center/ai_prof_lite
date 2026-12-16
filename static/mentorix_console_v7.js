
(()=>{
 const root=document.getElementById('local-studio');
 let course=root.dataset.course;const csrf=root.dataset.csrf;
 const status=document.getElementById('local-status');
 const el=id=>document.getElementById(id);
 const text=(tag,value)=>{const e=document.createElement(tag);e.textContent=String(value);return e;};
 const tabs=Array.from(root.querySelectorAll('.local-tab'));
 const panels=Array.from(root.querySelectorAll('.local-panel'));
 function pick(panel, focus=false){
  const activeTab=tabs.find(b=>b.dataset.panel===panel);
  if(!activeTab)return;
  panels.forEach(e=>{e.hidden=e.id!=='local-'+panel;});
  tabs.forEach(b=>{
   const active=b===activeTab;
   b.classList.toggle('is-active',active);
   b.setAttribute('aria-selected',String(active));
   b.tabIndex=active?0:-1;
  });
  if(focus)activeTab.focus();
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
   event.preventDefault();
   pick(tabs[next].dataset.panel,true);
  });
 });
 pick('videos');
 async function api(path,opts={}){const r=await fetch(path,{...opts,headers:{'X-CSRF-Token':csrf,...(opts.headers||{})}});if(!r.ok){const b=await r.json().catch(()=>({}));throw Error(b.detail||`HTTP ${r.status}`)}return r.json();}
 async function load(){if(!course)return;const d=await api('/studio/console/api/course/'+encodeURIComponent(course));
  el('local-video-list').replaceChildren(...d.videos.map(x=>text('div',x.title+' · '+x.source)));
  el('local-quiz-list').replaceChildren(...d.quizzes.map(x=>text('div',x.title+' · '+x.question_count+'문항')));
  el('local-student-list').replaceChildren(...d.learning.learners.map(x=>{const r=text('tr','');[x.display_name||x.platform_subject,x.viewed_count,x.completed_count,Math.floor(x.watched_seconds/60)].forEach(v=>r.append(text('td',v)));return r;}));
  el('local-grades').replaceChildren(...d.grades.map(x=>text('div',x.student+' · '+x.title+' · '+x.score+'점 · '+x.canvas_sync)));
 }
 async function loadLocalLectures(){const r=await api('/studio/console/api/local-lectures');
   const sel=el('local-lecture-select');sel.replaceChildren(...r.lectures.map(v=>{
      const o=document.createElement('option');o.value=v.id;o.textContent=v.title+' (#'+v.id+')';return o;
   }));
 }
 el('local-ai-publish').onclick=async()=>{
  const selected=el('local-lecture-select').value;if(!selected||!course)return;
  try{await api('/studio/console/api/course/'+course+'/publish-ai/'+encodeURIComponent(selected),{method:'POST'});
      status.textContent='AI 영상·퀴즈 등록 완료';await load();}
  catch(err){status.textContent=err.message;}
 };
 el('select-course').onchange=e=>{course=e.target.value;load().catch(e=>status.textContent=e.message);};
 el('local-upload-form').onsubmit=async e=>{e.preventDefault();try{await api('/studio/console/api/course/'+course+'/video',{method:'POST',body:new FormData(e.target)});status.textContent='영상 업로드 완료';e.target.reset();await load();}catch(err){status.textContent=err.message}};
 el('local-quiz-form').onsubmit=async e=>{e.preventDefault();try{const f=new FormData(e.target);await api('/studio/console/api/course/'+course+'/quiz',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({title:f.get('title'),questions:JSON.parse(f.get('questions'))})});status.textContent='퀴즈 저장 완료';e.target.reset();await load();}catch(err){status.textContent=err.message}};
 load().catch(e=>status.textContent=e.message);
 loadLocalLectures().catch(e=>status.textContent=e.message);
})();

