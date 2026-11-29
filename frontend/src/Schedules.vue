<script setup>
import { onMounted,ref } from "vue";
const p=defineProps({endpoint:String,api:Function,editable:Boolean}),emit=defineEmits(["changed"]);
const weekdays=["Segunda","Terça","Quarta","Quinta","Sexta","Sábado","Domingo"];
const names={fixed:"Fixa diurna",weekly:"Semana por dia",monthly_rest:"Folga mensal",day_worker:"Diarista",overnight:"Turno com virada"};
const noticeNames={worked:"Trabalhado",paid_release:"Dispensa integral",reduce_start:"Empregador: redução de 2 h no início",reduce_end:"Empregador: redução de 2 h no fim"};
const form=ref({name:"",effective:"",mode:"weekly",tolerance_in:5,tolerance_out:5,rest_weekday:6,rests:2,alternate:true,weekly_limit:2,timezone:"America/Bahia",margin:60});
const days=ref(weekdays.map((_,i)=>({on:i<5,times:["08:00","12:00","13:00","17:00"],offsets:[0,0,0,0]})));
const notice=ref({start:"",end:"",work_through:"",arrangement:"worked",reason:""});
const history=ref(null),busy=ref(false),msg=ref(""),section=ref("schedule");
async function refresh(){history.value=await p.api(p.endpoint+"/schedule-history");}
onMounted(()=>refresh().catch(e=>msg.value=e.message));
async function save(){
 if(busy.value)return;busy.value=true;msg.value="";
 try{
  let payload,path;
  if(section.value==="schedule"){
   const {name,effective,mode,tolerance_in,tolerance_out,rests,rest_weekday,alternate,weekly_limit,timezone,margin}=form.value;
   const pattern=days.value.flatMap((d,i)=>d.on?[{weekday:i+1,times:d.times,...(mode==="overnight"?{offsets:d.offsets.slice(0,d.times.length)}:{})}]:[]);
   if(!pattern.length)throw Error("Selecione ao menos um dia de trabalho.");
   if(mode==="monthly_rest" && !days.value[rest_weekday-1].on)throw Error("O dia da folga mensal precisa estar marcado na semana.");
   payload={name,effective,mode,tolerance_in,tolerance_out,days:pattern,...(mode==="monthly_rest"?{rests,rest_weekday,alternate}:{}),...(mode==="day_worker"?{weekly_limit}:{}),...(mode==="overnight"?{timezone,margin}:{})};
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
<ul><li v-for="d in r.days" :key="d.weekday">{{weekdays[d.weekday-1]}}: {{d.times.map((h,i)=>h+(d.offsets?.[i]?" (D+1)":"")).join(" / ")}}</li></ul>
<p>Tolerância entrada/saída: {{r.tolerance_in}}/{{r.tolerance_out}} min.</p>
<p v-if="r.mode==='overnight'">Fuso {{r.timezone}} · Margem de registro {{r.margin}} min.</p>
<p v-if="r.mode==='day_worker'">Limite de {{r.weekly_limit}} dia(s) por semana.</p>
<p v-if="r.mode==='monthly_rest'">{{r.rests}} folga(s) · {{weekdays[r.rest_weekday-1]}} · {{r.alternate?'alternadas':'primeiras ocorrências'}}</p></details>
<p v-if="history?.notice">Aviso: {{noticeNames[history.notice.arrangement]}} · {{history.notice.start}} a {{history.notice.end}}. {{history.notice.reason}}</p>
<p v-else-if="history">Sem aviso registrado.</p></details>
<template v-if="editable"><div class="cardtabs"><button type="button" :aria-pressed="section==='schedule'" @click="section='schedule'">Nova vigência</button><button type="button" :aria-pressed="section==='notice'" @click="section='notice'">Aviso prévio</button></div>
<form v-if="section==='schedule'||!history?.notice" @submit.prevent="save"><template v-if="section==='schedule'">
<label>Nome da regra<input v-model="form.name" required maxlength="120"></label>
<label>Válida a partir de<input type="date" v-model="form.effective" required></label>
<label>Regime<select aria-label="Regime" v-model="form.mode"><option value="weekly">Semana por dia</option><option value="monthly_rest">Semana com folgas mensais</option><option value="day_worker">Diarista por limite semanal</option><option value="overnight">Turno com virada de dia</option></select></label>
<template v-if="form.mode==='overnight'"><label>Fuso IANA do turno<input v-model="form.timezone" placeholder="America/Bahia" required maxlength="80"></label><label>Margem antes e depois do turno (min)<input type="number" min="0" max="180" required v-model.number="form.margin"></label><p>D é o dia em que o turno começa; D+1 é a madrugada/dia seguinte. Batidas fora da janela ou disputadas ficam pendentes.</p></template>
<fieldset><legend>Grade da semana</legend><div v-for="(d,i) in days" :key="i" class="day">
<label><input type="checkbox" v-model="d.on">{{weekdays[i]}}</label>
<template v-if="d.on"><div class="point" v-for="(_,j) in d.times" :key="j"><label>{{j%2?'Saída':'Entrada'}} {{1+Math.floor(j/2)}}<input type="time" v-model="d.times[j]" required :aria-label="weekdays[i]+' '+(j%2?'saída':'entrada')+' '+(1+Math.floor(j/2))"></label><label v-if="form.mode==='overnight' && j">Dia desse horário<select v-model.number="d.offsets[j]" :aria-label="weekdays[i]+' dia do horário '+(j+1)"><option :value="0">D</option><option :value="1">D+1</option></select></label></div>
<button type="button" @click="d.times=d.times.length===4?d.times.slice(0,2):[...d.times,'13:00','17:00']">{{d.times.length===4?'Remover 2º período':'Adicionar 2º período'}}</button></template></div></fieldset>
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
