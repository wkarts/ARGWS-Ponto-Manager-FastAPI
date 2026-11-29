<script setup>
import { onMounted,ref } from "vue";
const p=defineProps({endpoint:String,api:Function,editable:Boolean}),emit=defineEmits(["changed"]);
const weekdays=["Segunda","Terça","Quarta","Quinta","Sexta","Sábado","Domingo"];
const names={fixed:"Fixa diurna",weekly:"Semana por dia",monthly_rest:"Folga mensal",day_worker:"Diarista",overnight:"Turno com virada",rotation_12x36:"Escala 12×36"};
const noticeNames={worked:"Trabalhado",paid_release:"Dispensa integral",reduce_start:"Empregador: redução de 2 h no início",reduce_end:"Empregador: redução de 2 h no fim"};
const form=ref({name:"",effective:"",mode:"weekly",tolerance_in:5,tolerance_out:5,rest_weekday:6,rests:2,alternate:true,weekly_limit:2,timezone:"America/Bahia",margin:60});
const days=ref(weekdays.map((_,i)=>({on:i<5,times:["08:00","12:00","13:00","17:00"],offsets:[0,0,0,0],nominal_minutes:""})));
const rotation=ref({anchor:"",times:["19:00","07:00"],offsets:[0,1]});
const notice=ref({start:"",end:"",work_through:"",arrangement:"worked",reason:""});
const history=ref(null),busy=ref(false),msg=ref(""),section=ref("schedule");
function toggleRotationBreak(){
 const r=rotation.value;
 if(r.times.length===4){r.times=[r.times[0],r.times[3]];r.offsets=[0,r.offsets[3]];return;}
 if(!r.times[0])return;
 const [h,m]=r.times[0].split(":").map(Number),mid=h*60+m+360;
 const face=n=>[Math.floor(n%1440/60),n%60].map(v=>String(v).padStart(2,"0")).join(":");
 r.times=[r.times[0],face(mid),face(mid+60),r.times[1]];
 r.offsets=[0,Math.floor(mid/1440),Math.floor((mid+60)/1440),r.offsets[1]];
}
async function refresh(){history.value=await p.api(p.endpoint+"/schedule-history");}
onMounted(()=>refresh().catch(e=>msg.value=e.message));
async function save(){
 if(busy.value)return;busy.value=true;msg.value="";
 try{
  let payload,path;
  if(section.value==="schedule"){
   const {name,effective,mode,tolerance_in,tolerance_out,rests,rest_weekday,alternate,weekly_limit,timezone,margin}=form.value;
   const pattern=days.value.flatMap((d,i)=>d.on?[{weekday:i+1,times:d.times,...(mode==="overnight"
    ? {offsets:d.offsets.slice(0,d.times.length)}
    : d.nominal_minutes!=="" ? {nominal_minutes:d.nominal_minutes} : {})}]:[]);
   if(mode!=="rotation_12x36" && !pattern.length)throw Error("Selecione ao menos um dia de trabalho.");
   if(mode==="monthly_rest" && !days.value[rest_weekday-1].on)throw Error("O dia da folga mensal precisa estar marcado na semana.");
   payload={name,effective,mode,tolerance_in,tolerance_out};
   if(mode==="rotation_12x36"){
    const {anchor,times,offsets}=rotation.value;
    Object.assign(payload,{anchor,rotation:{times,offsets},timezone,margin});
   }else Object.assign(payload,{days:pattern,...(mode==="monthly_rest"?{rests,rest_weekday,alternate}:{}),...(mode==="day_worker"?{weekly_limit}:{}),...(mode==="overnight"?{timezone,margin}:{})});
   path="/schedule-rules";
  }else{
   payload={...notice.value,work_through:notice.value.arrangement==="paid_release"?null:notice.value.work_through};
   if(!window.confirm("Registrar este aviso no vínculo? Após seu término a previsão será zero. Fechamentos anteriores não serão alterados."))return;
   path="/schedule-notice";
  }
  await p.api(p.endpoint+path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});
  emit("changed"); await refresh(); msg.value="Registro salvo no vínculo.";
 }catch(e){msg.value=e.message;}finally{busy.value=false;}
}
</script>
<template>
<h2>Jornadas e avisos</h2>
<p>Os horários seguem o dia local. O turno com virada usa o dia do início para a competência. A data de vigência preserva a regra das competências anteriores.</p>
<details :open="!editable"><summary>Consultar vigências e aviso</summary>
<p v-if="history && !history.schedules.length">Nenhuma jornada neste vínculo.</p>
<details v-for="r in history?.schedules" :key="r.id"><summary>{{r.effective}} · {{r.name}} · {{names[r.mode]}}</summary>
<p v-if="r.mode==='rotation_12x36'">Plantão de referência: {{r.anchor}} · {{r.rotation.times.map((h,i)=>h+(r.rotation.offsets[i]?" (D+1)":"")).join(" / ")}}</p>
<ul v-else><li v-for="d in r.days" :key="d.weekday">{{weekdays[d.weekday-1]}}: {{d.times.map((h,i)=>h+(d.offsets?.[i]?" (D+1)":"")).join(" / ")}}<span v-if="d.nominal_minutes"> · Carga nominal: {{d.nominal_minutes}} min</span></li></ul>
<p>Tolerância entrada/saída: {{r.tolerance_in}}/{{r.tolerance_out}} min.</p>
<p v-if="['overnight','rotation_12x36'].includes(r.mode)">Fuso {{r.timezone}} · Margem de registro {{r.margin}} min.</p>
<p v-if="r.mode==='day_worker'">Limite de {{r.weekly_limit}} dia(s) por semana.</p>
<p v-if="r.mode==='monthly_rest'">{{r.rests}} folga(s) · {{weekdays[r.rest_weekday-1]}} · {{r.alternate?'alternadas':'primeiras ocorrências'}}</p></details>
<p v-if="history?.notice">Aviso: {{noticeNames[history.notice.arrangement]}} · {{history.notice.start}} a {{history.notice.end}}. {{history.notice.reason}}</p>
<p v-else-if="history">Sem aviso registrado.</p></details>
<template v-if="editable"><div class="cardtabs"><button type="button" :aria-pressed="section==='schedule'" @click="section='schedule'">Nova vigência</button><button type="button" :aria-pressed="section==='notice'" @click="section='notice'">Aviso prévio</button></div>
<form v-if="section==='schedule'||!history?.notice" @submit.prevent="save"><template v-if="section==='schedule'">
<label>Nome da regra<input v-model="form.name" required maxlength="120"></label>
<label>Válida a partir de<input type="date" v-model="form.effective" required></label>
<label>Regime<select aria-label="Regime" v-model="form.mode"><option value="weekly">Semana por dia</option><option value="monthly_rest">Semana com folgas mensais</option><option value="day_worker">Diarista por limite semanal</option><option value="overnight">Turno com virada de dia</option><option value="rotation_12x36">Escala 12×36</option></select></label>
<template v-if="['overnight','rotation_12x36'].includes(form.mode)"><label>Fuso IANA do turno<input v-model="form.timezone" placeholder="America/Bahia" required maxlength="80"></label><label>Margem antes e depois do turno (min)<input type="number" min="0" max="180" required v-model.number="form.margin"></label><p>D é o dia em que o turno começa; D+1 é a madrugada/dia seguinte. Batidas fora da janela ou disputadas ficam pendentes.</p></template>
<fieldset v-if="form.mode==='rotation_12x36'"><legend>Plantão a cada dois dias</legend>
<label>Data do plantão de referência<input type="date" v-model="rotation.anchor" :max="form.effective||undefined" required></label>
<p>Use a data de um plantão conhecido, igual ou anterior à vigência. A escala continua entre semanas e meses. O primeiro e o último horário precisam abranger 12 horas; se houver dois períodos, o intervalo fica fora da carga prevista.</p>
<div class="day"><div class="point" v-for="(_,j) in rotation.times" :key="j"><label>{{j%2?'Saída':'Entrada'}} {{1+Math.floor(j/2)}}<input type="time" v-model="rotation.times[j]" required :aria-label="'Plantão '+(j%2?'saída':'entrada')+' '+(1+Math.floor(j/2))"></label><label v-if="j">Dia desse horário<select v-model.number="rotation.offsets[j]" :aria-label="'Plantão dia do horário '+(j+1)"><option :value="0">D</option><option :value="1">D+1</option></select></label></div>
<button type="button" @click="toggleRotationBreak">{{rotation.times.length===4?'Remover intervalo':'Informar intervalo'}}</button></div></fieldset>
<fieldset v-else><legend>Grade da semana</legend><div v-for="(d,i) in days" :key="i" class="day">
<label><input type="checkbox" v-model="d.on">{{weekdays[i]}}</label>
<template v-if="d.on"><div class="point" v-for="(_,j) in d.times" :key="j"><label>{{j%2?'Saída':'Entrada'}} {{1+Math.floor(j/2)}}<input type="time" v-model="d.times[j]" required :aria-label="weekdays[i]+' '+(j%2?'saída':'entrada')+' '+(1+Math.floor(j/2))"></label><label v-if="form.mode==='overnight' && j">Dia desse horário<select v-model.number="d.offsets[j]" :aria-label="weekdays[i]+' dia do horário '+(j+1)"><option :value="0">D</option><option :value="1">D+1</option></select></label></div>
<button type="button" @click="d.times=d.times.length===4?d.times.slice(0,2):[...d.times,'13:00','17:00']">{{d.times.length===4?'Remover 2º período':'Adicionar 2º período'}}</button></template></div></fieldset>
<details v-if="!['overnight','rotation_12x36'].includes(form.mode)">
<summary>Carga nominal por dia (opcional)</summary>
<p>Use só se a carga contratual for diferente da soma dos horários. Não modifica batidas, intervalo ou tolerância.</p>
<label v-for="(d,i) in days" v-show="d.on" :key="i">{{weekdays[i]}} · Minutos previstos<input type="number" min="0" max="1440" step="1" v-model.number="d.nominal_minutes" :disabled="!d.on" placeholder="Somar os horários"></label>
</details>
<template v-if="form.mode==='monthly_rest'"><label>Dia das folgas<select v-model.number="form.rest_weekday"><option v-for="(w,i) in weekdays" :value="i+1">{{w}}</option></select></label><label>Folgas por mês<input type="number" min="1" max="4" v-model.number="form.rests" required></label><label><input type="checkbox" v-model="form.alternate">Alternar ocorrências no mês</label><p>A folga mensal só se aplica na ausência de batidas.</p></template>
<template v-if="form.mode==='day_worker'"><label>Limite de dias por semana<input type="number" min="1" max="7" required v-model.number="form.weekly_limit"></label><p>Se houver mais dias candidatos do que o limite, a semana completa (segunda a domingo) define as folgas sem batidas.</p></template>
<label>Tolerância de entrada (min)<input type="number" min="0" max="120" required v-model.number="form.tolerance_in"></label><label>Tolerância de saída (min)<input type="number" min="0" max="120" required v-model.number="form.tolerance_out"></label>
</template><template v-else>
<p>Informe o aviso já definido pela empresa. As datas e a modalidade não são calculadas automaticamente.</p>
<label>Modalidade<select v-model="notice.arrangement"><option v-for="(label,k) in noticeNames" :value="k">{{label}}</option></select></label>
<label>Início<input type="date" required v-model="notice.start"></label><label>Término do vínculo previsto no aviso<input type="date" required :min="notice.start" v-model="notice.end"></label><label v-if="notice.arrangement!=='paid_release'">Cumprir até (inclusive)<input type="date" required :min="notice.start" :max="notice.end" v-model="notice.work_through"></label>
<label>Fundamento do lançamento<input required maxlength="120" v-model="notice.reason"></label></template>
<button class="primary" :disabled="busy||!history">{{section==='schedule'?'Salvar vigência':'Registrar aviso'}}</button></form><p v-else>O aviso registrado está disponível na consulta acima. Não é substituído automaticamente.</p></template>
<p role="status">{{msg}}</p>
</template>
<style scoped>
.day{display:flex;align-items:end;flex-wrap:wrap;gap:.6rem;border-bottom:1px solid #ccd5dc;padding:.65rem 0}.point{display:grid;gap:.25rem}.day label{min-width:0}.day button{align-self:center}details{margin:.7rem 0}summary{cursor:pointer}fieldset{min-width:0}
</style>
