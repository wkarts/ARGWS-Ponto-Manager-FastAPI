<script setup>
import {computed,onMounted,reactive,ref} from "vue";
const p=defineProps({endpoint:String,month:String,api:Function,editable:Boolean});
const emit=defineEmits(["changed"]);
const data=ref(null),draft=reactive({}),reason=ref(""),msg=ref(""),busy=ref(false),key=ref(null);
const zone=ref(Intl.DateTimeFormat().resolvedOptions().timeZone||"");
const inputs=new Map();
const columns=[1,2,3,4,5,6], pattern=/^([01]\d|2[0-3]):[0-5]\d$/;
const endpoint=()=>p.endpoint+"/punch-grid";
const id=(row,slot)=>row.day+":"+slot;
const actual=(row,slot)=>row.marks[slot-1]?.time||"";
const value=(row,slot)=>draft[id(row,slot)]??actual(row,slot);
const write=computed(()=>p.editable&&data.value?.can_write&&!data.value.closed);
const changes=computed(()=>Object.entries(draft).map(([k,t])=>({day:k.slice(0,10),slot:Number(k.slice(11)),time:t||null})));
const valid=computed(()=>changes.value.length>0&&changes.value.length<=50&&changes.value.every(e=>e.time===null||pattern.test(e.time))&&reason.value.trim().length>=3&&zone.value.trim());
function edit(row,slot,v){
 if(!write.value||!row.active||row.overflow||busy.value||key.value)return;
 const normalized=v.trim();
 if(normalized===actual(row,slot))delete draft[id(row,slot)];
 else draft[id(row,slot)]=normalized;
}
function bind(row,slot,el){
 if(el)inputs.set(id(row,slot),el);else inputs.delete(id(row,slot));
}
function navigate(event,row,slot,index){
 if(event.key==="Delete"){
  event.preventDefault();edit(row,slot,"");return;
 }
 if(event.key==="Escape"){
  event.preventDefault();edit(row,slot,actual(row,slot));return;
 }
 const offsets={ArrowLeft:[0,-1],ArrowRight:[0,1],ArrowUp:[-1,0],ArrowDown:[1,0],Enter:[event.shiftKey?-1:1,0]};
 const d=offsets[event.key];
 if(!d||event.altKey||event.ctrlKey||event.metaKey)return;
 event.preventDefault();
 let n=index+d[0],col=slot+d[1];
 if(!d[0]&&col===0){n--;col=6;}
 if(!d[0]&&col===7){n++;col=1;}
 while(n>=0&&n<data.value.rows.length){
  const target=inputs.get(id(data.value.rows[n],col));
  if(target&&!target.disabled){target.focus();target.select();return;}
  if(!d[0])return;
  n+=d[0];
 }
}
async function load(){
 data.value=await p.api(endpoint()+"?month="+encodeURIComponent(p.month));
}
function clear(){
 Object.keys(draft).forEach(k=>delete draft[k]);key.value=null;reason.value="";
}
async function reset(){
 if(busy.value)return;
 if(changes.value.length&&!window.confirm("Descartar o rascunho e atualizar a grade? Se já enviou, confira o histórico antes de repetir."))return;
 clear();msg.value="";try{await load();}catch(e){msg.value=e.message;}
}
async function submit(){
 if(busy.value||!write.value||!valid.value)return;
 busy.value=true;msg.value="";
 if(!key.value)key.value=crypto.randomUUID();
 try{
  const response=await p.api(endpoint(),{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({
      month:p.month,request_key:key.value,expected_hash:data.value.expected_hash,timezone:zone.value,reason:reason.value,edits:changes.value,
  })});
  clear();await load();emit("changed");msg.value="Grade salva no lote #"+response.batch_id+" ("+response.count+" operações auditadas).";
 }catch(e){msg.value=e.message+" Você pode reenviar o mesmo lote ou atualizar para conferir o estado."; }
 finally{busy.value=false;}
}
defineExpose({hasDraft:()=>changes.value.length>0});
onMounted(()=>load().catch(e=>msg.value=e.message));
</script>
<template>
<section aria-label="Grade mensal de marcações">
 <h3>Grade mensal de marcações</h3>
 <p>Edite a hora na célula. Setas e Enter movem o foco; Delete limpa a hora no rascunho. O sistema mantém AFD e manuais originais na trilha e só aplica após confirmar.</p>
 <p>Use a <strong>data civil da batida</strong>; a saída após meia-noite não é editada na data em que o plantão começou.</p>
 <div class="tools">
  <button type="button" :disabled="busy" @click="reset">{{changes.length?'Descartar rascunho e atualizar':'Atualizar grade'}}</button>
  <span>{{changes.length}} de 50 células alteradas</span>
 </div>
 <p v-if="data?.closed" role="note">Competência fechada; grade somente leitura. O retrato original permanece.</p>
 <p role="status">{{msg}}</p>
 <div v-if="data" class="table grid-scroll" tabindex="0" aria-label="Horas da competência, tabela com rolagem">
  <table><thead><tr><th scope="col">Data civil</th><th v-for="slot in columns" :key="slot" scope="col">Batida {{slot}}</th><th scope="col">Situação</th></tr></thead>
  <tbody><tr v-for="(row,index) in data.rows" :key="row.day"><th scope="row">{{row.day}}</th>
   <td v-for="slot in columns" :key="slot">
    <input v-if="write&&row.active&&!row.overflow" type="text" inputmode="numeric" placeholder="HH:mm" maxlength="5"
     :ref="el=>bind(row,slot,el)" :aria-label="row.day+' · Batida '+slot" :aria-invalid="value(row,slot)&&!pattern.test(value(row,slot))?true:undefined"
     :disabled="busy||!!key" :value="value(row,slot)" @input="edit(row,slot,$event.target.value)" @keydown="navigate($event,row,slot,index)">
    <span v-else>{{actual(row,slot)||"—"}}</span>
    <small v-if="id(row,slot) in draft">Rascunho</small><small v-else-if="row.marks[slot-1]">{{row.marks[slot-1].source==="afd"?"AFD":"Manual"}}</small>
   </td>
   <td>{{row.overflow?row.overflow+" além das seis; abra a consulta por dia":!row.active?"Fora do vínculo":"—"}}</td>
  </tr></tbody></table>
 </div>
 <form v-if="write&&changes.length" @submit.prevent="submit">
  <label>Fuso horário da inclusão (IANA)<input v-model.trim="zone" maxlength="80" :disabled="!!key||busy" required></label>
  <label>Justificativa do lote na grade<input v-model="reason" minlength="3" maxlength="500" :disabled="!!key||busy" required></label>
  <button class="primary" :disabled="busy||!valid">{{key?'Reenviar mesmo lote da grade':'Aplicar ajustes da grade'}}</button>
 </form>
</section>
</template>
<style scoped>
.grid-scroll{max-height:36rem;overflow:auto;margin:.75rem 0}
table{min-width:49rem}thead th{position:sticky;top:0;z-index:1;background:#f5f8fd}
input[aria-invalid=true]{outline:2px solid #b23d2b}td input[type=text]{width:4.4rem;padding:.35rem}
td small{display:block;font-size:.7rem;color:#486581}.tools{display:flex;flex-wrap:wrap;align-items:center;gap:.7rem}
</style>
