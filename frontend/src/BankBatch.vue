<script setup>
import { computed,ref,watch } from "vue";
const p=defineProps({company:Number,month:String,people:Array,api:Function,editable:Boolean});
const ids=ref([]),term=ref(""),start=ref(p.month+"-01"),end=ref(p.month+"-01");
const plan=ref(null),receipt=ref(null),request=ref(null),reason=ref(""),replace=ref(false),busy=ref(false),status=ref("");
const members=computed(()=>p.people.filter(e=>e.name.toLocaleLowerCase("pt-BR").includes(term.value.trim().toLocaleLowerCase("pt-BR"))));
const send=(suffix,data)=>p.api("/companies/"+p.company+"/time-bank-batches"+suffix,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});
const selection=()=>({month:p.month,start:start.value,end:end.value,employees:[...ids.value]});
function clear(){plan.value=null;receipt.value=null;request.value=null;reason.value="";replace.value=false;}
watch([ids,start,end],clear,{deep:true});
function safely(fn){return async()=>{if(busy.value)return;busy.value=true;status.value="";
  try{await fn();}catch(e){status.value=e.message;}finally{busy.value=false;}
};}
const preview=safely(async()=>{clear();plan.value=await send("/preview",selection());});
const apply=safely(async()=>{
  if(!plan.value?.can_apply||!p.editable)return;
  if(!request.value){
    if(!window.confirm("Conciliar somente estes vínculos? Nenhum ajuste manual ou cartão fechado será alterado."))return;
    request.value={...selection(),expected_hash:plan.value.expected_hash,replace:replace.value,
                   reason:reason.value,request_id:crypto.randomUUID()};
  }
  receipt.value=await send("",request.value);
  status.value=receipt.value.changed_employees+" vínculo(s) atualizado(s) · "+receipt.value.changed_days+" dia(s).";
});
</script>
<template>
<section aria-label="Banco de horas por seleção" class="select-bank">
  <h2>Banco de horas por seleção</h2>
  <p>Concilie até 10 vínculos da empresa no mesmo recorte, sem alterar cartões nem lançar ajustes manuais. Se um vínculo tiver pendência, nada é gravado.</p>
  <form @submit.prevent="preview">
    <div class="scope"><label>Início do lote<input type="date" v-model="start" required :disabled="busy"></label>
      <label>Fim do lote<input type="date" v-model="end" required :min="start" :disabled="busy"></label>
      <label>Filtrar vínculos<input type="search" v-model="term"></label></div>
    <p>{{ids.length}} selecionado(s).</p>
    <fieldset v-if="members.length"><legend>Vínculos deste lote</legend>
      <label v-for="e in members" :key="e.id"><input type="checkbox" :value="e.id" v-model="ids" :disabled="busy||(ids.length>=10&&!ids.includes(e.id))">{{e.name}}</label>
    </fieldset>
    <p v-else>Nenhum vínculo encontrado neste filtro.</p>
    <button :disabled="busy||!ids.length">Conferir banco da seleção</button>
  </form>
  <div v-if="plan" class="table">
    <table><caption>Automáticos no recorte · minutos</caption><thead><tr><th>Vínculo</th><th>Situação</th><th>Saldo automático atual</th><th>Saldo automático proposto</th><th>Dias a alterar</th></tr></thead>
      <tbody><tr v-for="r in plan.rows" :key="r.employee_id"><th scope="row">{{r.employee}}</th><td>{{r.blocked_reason||(r.requires_replace?'Revisar automáticos divergentes':r.changed_days?'Pronto':'Já conciliado')}}</td><td>{{r.before.balance}}</td><td>{{r.planned.balance}}</td><td>{{r.changed_days}}</td></tr></tbody></table>
  </div>
  <form v-if="editable&&plan?.can_apply&&!receipt&&plan.rows.some(r=>r.changed_days)" @submit.prevent="apply">
    <label v-if="plan.requires_replace"><input v-model="replace" type="checkbox" :disabled="busy||!!request" required> Confirmo substituir automáticos divergentes, preservando a trilha</label>
    <label>Justificativa do lote<input v-model.trim="reason" required minlength="3" maxlength="300" :disabled="busy||!!request"></label>
    <button class="primary" :disabled="busy">{{request?'Repetir a mesma solicitação':'Conciliar vínculos selecionados'}}</button>
  </form>
  <p role="status">{{status||(busy?"Processando seleção…":"")}}</p>
  <small v-if="receipt">Recibo {{receipt.request_id}}</small>
</section>
</template>
<style scoped>
.select-bank form{display:grid;gap:.65rem;min-width:0}.select-bank form button{justify-self:start}.select-bank fieldset{display:grid;gap:.45rem;max-height:13rem;overflow:auto;min-width:0}.select-bank fieldset label{display:flex;align-items:center;gap:.55rem;overflow-wrap:anywhere}.select-bank caption{text-align:left}.select-bank th[scope=row],.select-bank td,.select-bank small{white-space:normal;overflow-wrap:anywhere}
</style>
