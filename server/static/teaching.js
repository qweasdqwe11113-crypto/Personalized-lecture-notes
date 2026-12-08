const teachingDefaults = {duration:45,lesson_type:'new',detail:'standard',examples:2,exercises:3,requirements:''};
const teachingFields = {duration:'lesson-duration',lesson_type:'lesson-type',detail:'lesson-detail',examples:'lesson-examples',exercises:'lesson-exercises',requirements:'teaching-requirements'};
const numberFields = ['duration','examples','exercises'];
// The length follows the time and the level of detail; the teacher is not asked for a word count.
// target_characters stays in the request as 0 (automatic), which the server has always accepted.
function readTeachingOptions(){return {...Object.fromEntries(Object.entries(teachingFields).map(([key,id])=>[key,numberFields.includes(key)?Number($(id).value):$(id).value])),target_characters:0,length_policy:'duration-v2'};}
function restoreTeachingOptions(options){const values={...teachingDefaults,...options};for(const [key,id] of Object.entries(teachingFields))$(id).value=values[key]??'';updateLengthNote();if(typeof updateTeachingSummary==='function')updateTeachingSummary();}
function setTeachingBusy(value){for(const id of Object.values(teachingFields))$(id).disabled=value;$('adjust-section').disabled=value||!lastResult;}

// Said the way a teacher plans a lesson: how long it runs and how much of it is worked examples.
function updateLengthNote(){
  const o=readTeachingOptions();
  const pace={brief:'只写要点，讲的时候自己展开',standard:'按 {d} 分钟讲完来安排篇幅',detailed:'内容写得足，{d} 分钟里可能讲不完全部，可挑着用'}[o.detail]||'';
  $('lesson-length-note').textContent=pace.replace('{d}',o.duration||45)+'。';
  markDuration();
}
for(const id of ['lesson-duration','lesson-detail'])$(id).addEventListener('input',updateLengthNote);
$('lesson-detail').addEventListener('change',updateLengthNote);
// − / + beside a number, and the usual lesson lengths as one click.
function nudge(input,delta){
  const min=Number(input.min||0),max=Number(input.max||999),now=Number(input.value)||0;
  input.value=String(Math.min(max,Math.max(min,now+delta)));
  input.dispatchEvent(new Event('input',{bubbles:true}));input.dispatchEvent(new Event('change',{bubbles:true}));
}
for(const button of document.querySelectorAll?.('.stepper-button')||[])button.addEventListener('click',()=>nudge(button.closest('.stepper').querySelector('input'),Number(button.dataset.step)));
for(const button of document.querySelectorAll?.('[data-duration]')||[])button.addEventListener('click',()=>{const input=$('lesson-duration');input.value=button.dataset.duration;nudge(input,0);});
function markDuration(){for(const b of document.querySelectorAll?.('[data-duration]')||[])b.setAttribute('aria-pressed',String(b.dataset.duration===String($('lesson-duration').value)));}
updateLengthNote();
