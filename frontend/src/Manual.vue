<script setup>
import { computed, onMounted, ref, watch } from "vue";
import PunchGrid from "./PunchGrid.vue";
const p=defineProps({ endpoint:String, month:String, api:Function, editable:Boolean, employeeName:String });
const emit=defineEmits(["changed"]);
const today=new Date(), localToday=[today.getFullYear(),String(today.getMonth()+1).padStart(2,"0"),String(today.getDate()).padStart(2,"0")].join("-");
const day=ref(localToday.startsWith(p.month+"-")?localToday:p.month+"-01");
const maxDay=computed(()=>p.month+"-"+(new Date(Number(p.month.slice(0,4)),Number(p.month.slice(5,7)),0)).getDate());
const tab=ref("day"),grid=ref(null);
function openTab(next){
 if(tab.value==="grid"&&next!=="grid"&&grid.value?.hasDraft()&&!window.confirm("Sair da grade e descartar o rascunho?"))return;
 tab.value=next;
}
const data=ref(null), action=ref("add"), target=ref(""), time=ref(""), reason=ref("");
const canEdit=computed(()=>p.editable&&data.value?.can_write===true);
const zone=ref(Intl.DateTimeFormat().resolvedOptions().timeZone || "");
const queue=ref([]), requestKey=ref(""), message=ref(""), busy=ref(false), history=ref([]), before=ref(null);
let seq=0;
const names={add:"Incluir manual",void:"Anular manual",ignore:"Desconsiderar AFD",accept:"Voltar a considerar AFD"};
const options=computed(()=>{
 const d=data.value;if(!d)return [];
 if(action.value==="void")return d.manual.map(m=>({key:String(m.id),label:m.time+" · Manual #"+m.id,fields:{manual_id:m.id}}));
 return d.afd.filter(m=>action.value==="ignore"?m.decision!=="ignore":m.decision==="ignore")
   .map(m=>({key:m.device_id+":"+m.nsr,label:m.time+" · "+m.device_name+" / NSR "+m.nsr,fields:{device_id:m.device_id,nsr:m.nsr}}));
});
const endpoint=()=>p.endpoint+"/punch-amendments";
async function load(append=false){
 const stamp=++seq;message.value="";
 if(!append){data.value=null;target.value="";before.value=null;history.value=[];}
 if(!day.value || !day.value.startsWith(p.month+"-"))return;
 try{
   const result=await p.api(endpoint()+"?"+new URLSearchParams({month:p.month,day:day.value,...(append?{before:String(before.value)}:{})}));
   if(stamp!==seq)return;
   data.value=result;before.value=result.next_before;history.value=append?[...history.value,...result.history]:result.history;
 }catch(e){if(stamp===seq)message.value=e.message;}
}
watch(tab,v=>{if(v==="day")load();});watch(day,()=>load());watch(action,()=>{target.value="";});onMounted(()=>load());
function stage(){
 if(!canEdit.value||!data.value||data.value.closed||busy.value||requestKey.value||queue.value.length>=100)return;
 const why=reason.value.trim(), a=action.value; if(why.length<3){message.value="Descreva o motivo em pelo menos três caracteres.";return;}
 const choice=options.value.find(x=>x.key===target.value);
 if(a!=="add"&&!choice)return;
 const changes={action:a,...(a==="add"?{day:day.value,time:time.value,timezone:zone.value.trim()}:choice.fields),reason:why};
 queue.value.push({changes,day:day.value,label:a==="add"?time.value+" · "+zone.value:choice.label});
 reason.value="";target.value="";time.value="";message.value="Alteração na lista. Confira antes de aplicar.";
}
async function submit(){
 if(!canEdit.value||busy.value||!data.value||data.value.closed||!queue.value.length)return;
 busy.value=true;message.value="";
 try{
  if(!requestKey.value)requestKey.value=Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,"0")).join("");
  const r=await p.api(endpoint(),{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({month:p.month,request_key:requestKey.value,changes:queue.value.map(x=>x.changes)})});
  requestKey.value="";queue.value=[];await load();emit("changed");message.value="Lote #"+r.batch_id+" aplicado: "+r.count+" alteração(ões).";
 }catch(e){message.value=e.message+" Consulte o histórico ou reenvie o mesmo lote. Para editar, desbloqueie a lista.";}
 finally{busy.value=false;}
}
function describe(h){return h.manual_id?"Manual #"+h.manual_id:"Equipamento #"+h.device_id+" / NSR "+h.nsr;}
</script>
<template>
<section aria-label="Ajustes de marcações"><header><span class="eyebrow">TRATAMENTO AUDITADO</span><h2>Ajustes de marcações</h2>
<p>{{employeeName}} · {{month}}. Prepare uma alteração ou um lote. Os originais do AFD não são modificados.</p></header>

<div class="cardtabs" aria-label="Forma de tratamento"><button type="button" :aria-pressed="tab==='day'" @click="openTab('day')">Dia e lote</button><button type="button" :aria-pressed="tab==='grid'" @click="openTab('grid')">Grade mensal</button></div>
<PunchGrid v-if="tab==='grid'" ref="grid" :key="month" :endpoint="p.endpoint" :month="month" :api="api" :editable="editable" @changed="emit('changed')"/>
<template v-else><label>Consultar dia <input v-model="day" type="date" :min="month+'-01'" :max="maxDay" :disabled="busy" required></label>
<p role="status">{{message}}</p>
<template v-if="data">
<p v-if="data.closed" role="note">Competência fechada. Os ajustes deste mês estão bloqueados.</p>
<form v-if="canEdit && !data.closed && !requestKey" @submit.prevent="stage">
<label>Operação<select v-model="action" aria-label="Operação"><option v-for="(name,a) in names" :key="a" :value="a">{{name}}</option></select></label>
<template v-if="action==='add'"><label>Horário local<input v-model="time" type="time" required></label>
<label>Fuso horário (IANA)<input v-model="zone" list="manual-zones" maxlength="80" required></label><datalist id="manual-zones"><option>America/Bahia</option><option>America/Sao_Paulo</option><option>America/Manaus</option><option>America/Rio_Branco</option></datalist></template>
<label v-else>Batida do dia<select v-model="target" aria-label="Batida do dia" required><option value="" disabled>{{options.length?'Selecione a batida':'Nenhuma disponível'}}</option><option v-for="o in options" :key="o.key" :value="o.key">{{o.label}}</option></select></label>
<label>Justificativa<input v-model="reason" required minlength="3" maxlength="500"></label>
<button :disabled="busy || queue.length>=100">Adicionar à lista</button></form>
<template v-if="canEdit && queue.length"><h3>Conferir lote ({{queue.length}}/100)</h3>
<ol><li v-for="(entry,i) in queue" :key="i">{{names[entry.changes.action]}} · {{entry.day}} · {{entry.label}} · {{entry.changes.reason}}
<button v-if="!requestKey" :disabled="busy" @click="queue.splice(i,1)">Retirar da lista</button></li></ol>
<div class="cardtabs"><button class="primary" :disabled="busy||data.closed" @click="submit">{{requestKey?'Reenviar mesmo lote':'Aplicar lote'}}</button>
<button v-if="requestKey" :disabled="busy" @click="requestKey='';message='Confira o histórico antes de editar ou enviar outro lote.'">Desbloquear lista</button></div></template>
<h3>Batidas de {{day}}</h3>
<ul><li v-for="m in data.afd" :key="'afd'+m.device_id+':'+m.nsr">{{m.time}} · {{m.device_name}} / NSR {{m.nsr}} · {{m.decision==='ignore'?'Desconsiderada':'Considerada'}}</li>
<li v-for="m in data.manual" :key="'manual'+m.id">{{m.time}} · Manual #{{m.id}} · {{m.timezone}}</li></ul>
<p v-if="!data.afd.length && !data.manual.length">Sem batidas neste dia.</p>
<h3>Histórico de lotes da competência</h3>
<p v-if="!history.length">Nenhum lote registrado.</p>
<details v-for="h in history" :key="h.id"><summary>Lote #{{h.id}} · {{h.actor}} · {{h.created_at}} UTC · {{h.changes.length}} alteração(ões)</summary>
<ol><li v-for="row in h.changes" :key="row.position">{{names[row.action]}} · {{row.day}} {{row.time}} · {{describe(row)}} · {{row.reason}}</li></ol></details>
<button v-if="before" :disabled="busy" @click="load(true)">Ver lotes anteriores</button>
</template></template></section>
</template>
