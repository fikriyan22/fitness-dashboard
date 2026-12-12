'use strict';
// Real inline JS in a VM; isolated in-memory storage and mocked fetch only.
const fs = require('fs'), vm = require('vm'), assert = require('assert');
const html = fs.readFileSync(require('path').join(__dirname, '..', 'index.html'), 'utf8');
const blocks = [...html.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/gi)].map(m => m[1]);
for (const b of blocks) new vm.Script(b);
console.log('Inline Node syntax: PASS');
function setup(state, response) {
  const elements = {}, storage = new Map(); let saves = 0, questions = [], requests = [];
  const el = id => elements[id] || (elements[id] = {value: '', style: {}, classList: {add(){}, remove(){}, toggle(){}}, addEventListener(){}, querySelectorAll(){return [];}});
  const c = {console, Date, Math, JSON, AbortController, setTimeout(){return 1;}, clearTimeout(){}, setInterval(){return 1;}, clearInterval(){},
    document: {readyState: 'loading', getElementById: el, querySelectorAll(){return [];}, querySelector(){return null;}, addEventListener(){}},
    localStorage: {getItem(k){return storage.get(k) || null;}, setItem(k,v){storage.set(k,v);}},
    window: {addEventListener(){}, prompt(q){questions.push(q);return null;}, confirm(){return true;}},
    fetch: async (url, opts) => {requests.push(JSON.parse(opts.body));return {ok: response.ok !== false, json: async () => response};}};
  vm.createContext(c); for (const b of blocks) vm.runInContext(b, c);
  let data = JSON.parse(JSON.stringify(state));
  c.getData = () => JSON.parse(JSON.stringify(data)); c.saveData = d => {saves++;data=JSON.parse(JSON.stringify(d));};
  for (const f of ['bootApp','closeOnboardingModal','renderTracker','renderHeaderToday','closeEditModal']) c[f]=()=>{};
  c.showToast = msg => {c.lastToast=msg;};
  c.onboardIntake = {frequency:3, location:'home', equipmentDetail:'home_db_only', equipmentContext:{dumbbellKg:[2,4,6,8]}};
  el('onboardAge').value='35'; el('onboardHeight').value='170'; el('onboardWeight').value='60';
  return {c, el, get:()=>data, saves:()=>saves, questions, requests};
}
function rx() {
  const ex = n => ({name:n, equipment:'bodyweight', equipmentId:'bodyweight', load:'Bodyweight', note:'Keep a controlled range.', type:'compound', sets:3, reps:'8-12', rir:'2-3', restSeconds:90, selectionReason:'Develop pressing strength.'});
  const workouts = ['a','b','c'].map((s,i)=>({id:'full_body_'+s, name:'Full Body '+s.toUpperCase(), day:['Senin','Rabu','Jumat'][i], dayId:['Senin','Rabu','Jumat'][i], subtitle:'Pressing strength',rest:'Rest: 90s',exercises:[ex('Push-Up'),ex('Squat'),ex('Bridge')]}));
  const rotations={}; for (const w of workouts) w.exercises.forEach((e,i)=>{e.variants=[ex('Incline Push-Up'),ex('Wall Push-Up')];rotations[w.id+'_'+i]=[Object.fromEntries(Object.entries(e).filter(([k])=>k!=='variants')),...e.variants];});
  return {schemaVersion:2,title:'Foundation',splitName:'3-Day Full Body',workouts,rotations,rationale:'Program Focus\nStrength\n\nExercise Selection\nPush-Up\n\nProgression & Precautions\nProgress gradually.',rationaleSource:{focus:'balanced'}};
}
(async()=>{
  let starter=setup({onboarded:false},{ok:false});
  await starter.c.submitOnboardingAssessment(true); assert.equal(starter.requests.length,0); assert.equal(starter.get().onboarded,true); assert.equal(starter.get().stats.muscleKg,null);
  assert(starter.get().program.workouts.length);
  let t=setup({onboarded:false},{ok:false,error:'Provider unavailable'});
  await t.c.submitOnboardingAssessment(); assert.equal(t.saves(),0); assert.equal(t.get().onboarded,false); assert.match(t.el('onboardError3').textContent,/Provider unavailable/);
  t=setup({onboarded:false},{ok:false,status:'needs_clarification',questions:[{field:'equipmentContext',question:'Which dumbbell sizes are available?'}]});
  await t.c.submitOnboardingAssessment(); assert.equal(t.saves(),0); assert.equal(t.questions.length,1);
  t=setup({onboarded:false},{ok:true,prescription:rx()}); await t.c.submitOnboardingAssessment(); assert.equal(t.get().onboarded,true); assert.equal(t.get().program.schemaVersion,2);
  const old={onboarded:true,trainingLocation:'gym',program:{aiGenerated:true,intake:{location:'gym',frequency:3},workouts:[{id:'old',exercises:[]}],rationale:'Legacy rationale'},loads:{old_0:'17'},checks:{old_0:true},daily:{past:{loads:{old_0:'12'}}}};
  for (const res of [{ok:false,error:'Failed'}, {ok:false,status:'needs_clarification',questions:[{field:'equipmentContext',question:'List home equipment'}]}]) {
    t=setup(old,res); await t.c.setTrainingLocation('home'); assert.deepStrictEqual(t.get(),old); assert.equal(t.saves(),0);
  }
  t=setup(old,{ok:true,prescription:rx()}); const before=JSON.stringify(t.get()); t.c.getUserWorkouts(t.get()); t.c.getUserRotations(t.get()); assert.equal(JSON.stringify(t.get()),before); assert.equal(t.saves(),0);
  const p=rx(); p.intake={location:'home',frequency:3}; p.aiGenerated=true; p.startDate=new Date(Date.now()-57*86400000).toISOString();
  t=setup({program:p,trainingLocation:'home',loads:{full_body_a_0:'99'}},{ok:true,prescription:rx()});
  const resolved=t.c.getUserWorkouts(t.get()); assert.equal(resolved[0].exercises[0].name,'Incline Push-Up'); assert.equal(resolved[0].exercises[0].note,'Keep a controlled range.');
  const rationale=t.c.getProgramRationale(t.get()); assert.match(rationale,/Incline Push-Up/); assert.doesNotMatch(rationale,/Wall Push-Up/);
  assert.equal(t.c.getDisplayedActualLoad(t.get(),'full_body_a_0',resolved[0].exercises[0]),'');
  await t.c.setTrainingLocation('gym'); assert.equal(t.get().program.schemaVersion,2); assert.equal(t.get().program.aiCache.home.schemaVersion,2); assert.equal(t.get().loads.full_body_a_0,'99');
  // Old positional data stays intact; all new reads/writes use selected identity.
  t=setup({program:rx(),trainingLocation:'home',loads:{full_body_a_0:'99 / 77'},checks:{full_body_a_0:true},prs:{full_body_a_0:[{kg:99,date:'old'}]}},{ok:true});
  let selected=t.c.trackingKey(t.get(),'full_body_a_0');
  assert.equal(t.c.exerciseChecked(t.get(),'full_body_a_0'),false);
  t.c.adjustLoad('full_body_a_0',2); assert.equal(t.get().loads[selected],'2'); assert.equal(t.get().loads.full_body_a_0,'99 / 77');
  assert.equal(t.get().prs[selected][0].kg,2); assert.equal(t.get().prs.full_body_a_0[0].kg,99);
  t.c.toggleExercise('full_body_a_0'); assert.equal(t.c.exerciseChecked(t.get(),'full_body_a_0'),true);
  t=setup({program:rx(),trainingLocation:'home',loads:{full_body_a_0:'99 / 77'},checks:{},prs:{}},{ok:true});
  selected=t.c.trackingKey(t.get(),'full_body_a_0'); t.c.adjustSupersetLoad('full_body_a_0',1,2);
  assert.equal(t.get().loads[selected],'0 / 2'); assert.equal(t.get().loads.full_body_a_0,'99 / 77');
  t=setup(old,{ok:false}); let answers=['dumbbells','2, 4, 6'];
  t.c.window.prompt=q=>{assert.doesNotMatch(q,/JSON/);return answers.shift();};
  const originalIntake={location:'home'};
  assert.match(t.c.askEquipmentDetails({},originalIntake),/captured/);
  assert.deepStrictEqual(originalIntake,{location:'home'}); assert.equal(t.saves(),0);
  assert.equal(JSON.stringify(t.c.prescriptionIntake(originalIntake).equipmentContext.dumbbellKg),'[2,4,6]');
  answers=['dumbbells',null]; const captured=JSON.stringify(t.c.pendingEquipmentContext);
  assert.match(t.c.askEquipmentDetails({},originalIntake),/cancelled/); assert.equal(JSON.stringify(t.c.pendingEquipmentContext),captured);
  const full={age:63,gender:'female',height:160,weight:65,bf:30,activityLevel:'sedentary',diet:'vegetarian',budget:'medium',time:'evening',frequency:3,location:'home'};
  assert.equal(t.c.prescriptionIntake(full).weight,65);
  const local=t.c.generatePrescriptionProtocol(full);
  t.c.acceptPrescription(local,{response:{prescription:rx()},intake:full}); assert(local.nutritionTarget && local.meals);
  // Plan library: Beginner/HYROX use local templates and never call the AI provider.
  for (const plan of ['beginner','normal','hyrox']) for (const location of ['gym','home']) {
    const prog=t.c.buildPlanProgram(Object.assign({}, full, {plan, location, gym:location}));
    assert.equal(prog.planType, plan); assert(prog.workouts.length >= 3); assert(prog.nutritionTarget && prog.meals);
    for (const w of prog.workouts) { assert(w.dayId); for (const e of w.exercises) { assert(e.name && e.sets > 0 && e.reps); assert(t.c.FX_MOVES[t.c.fxMoveKey(e.name)]); } }
  }
  assert.equal(t.c.fxMoveKey('Bulgarian Split Squat (Dumbbell)'),'lunge'); assert.equal(t.c.fxMoveKey('Wall Ball'),'wallball');
  assert.equal(t.c.fxMoveKey('Floor Dumbbell Press (Neutral Grip)'),'bench'); assert.equal(t.c.fxMoveKey('Seated Cable Row'),'seatedrow');
  for (const key of Object.keys(t.c.FX_MOVES)) for (const ph of [0,0.3,0.7]) assert.match(t.c.fxSceneSvg(t.c.FX_MOVES[key],ph),/<circle/);
  let hy=setup({onboarded:false},{ok:true,prescription:rx()}); hy.c.onboardIntake.plan='hyrox';
  await hy.c.submitOnboardingAssessment(); assert.equal(hy.requests.length,0); assert.equal(hy.get().program.planType,'hyrox');
  hy.c.getData=()=>JSON.parse(JSON.stringify(hy.get()));
  await hy.c.setTrainingLocation('home'); assert.equal(hy.get().program.planType,'hyrox'); assert.equal(hy.get().trainingLocation,'home');
  console.log('VM integration: onboarding success/failure/clarification, location preservation/cache, variant cue/rationale/load identity, plan library/demos, legacy unchanged: PASS');
})().catch(e=>{console.error(e);process.exitCode=1;});
