<script setup>
import {computed,onMounted,ref,watch} from "vue";
const p=defineProps({company:[Number,String],month:String,api:Function});
const all=ref([]),editing=ref(false),ids=ref([]),term=ref(""),plan=ref(null),busy=ref(false),message=ref("");
const base=computed(()=>"/companies/"+p.company);
const states={pronto:"Pronto",fechado:"Fechado",pendencias:"Com pendências",sem_dados:"Sem dados",em_andamento:"Competência em andamento",divergente:"Retrato anterior difere",integridade:"Integridade do retrato divergente"};
const visible=computed(()=>all.value.filter(e=>e.name.toLocaleLowerCase("pt-BR").includes(term.value.trim().toLocaleLowerCase("pt-BR"))));
function safe(fn){return async()=>{if(busy.value)return;busy.value=true;message.value="";
 try{await fn();}catch(e){message.value=e.message;}finally{busy.value=false;}
};}
const post=(path,data)=>p.api(base.value+path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});
const load=safe(async()=>{const result=await p.api(base.value+"/people");all.value=result.people;editing.value=result.operational_permissions?.["fechamentos:manage"]===true;});
const selection=()=>({month:p.month,employees:ids.value.slice()});
const inspect=safe(async()=>{plan.value=null;plan.value=await post("/closing-batches/preview",selection());});
const commit=safe(async()=>{
 if(!plan.value?.can_close||!plan.value?.may_write||!editing.value||!window.confirm("Fechar todos os cartões válidos desta seleção? Fechamentos anteriores não serão substituídos."))return;
 const result=await post("/closing-batches",{...selection(),expected_hash:plan.value.expected_hash});
 plan.value=result;message.value=result.created+" novo(s) fechamento(s). Os demais já estavam fechados.";
});
watch(ids,()=>{plan.value=null;message.value="";});
onMounted(load);
</script>
<template>
<article class="content" aria-label="Fechamento em lote">
 <h2>Fechamento em lote</h2>
 <p>Selecione até 25 colaboradores e confira a competência {{month}}. O lote só grava se todos os cartões selecionados estiverem prontos ou já fechados sem divergência. Não substitui o fechamento do banco ou da folha.</p>
 <div class="selection"><label>Filtrar colaboradores<input type="search" v-model="term"></label>
 <p>{{ids.length}} selecionado(s).</p>
 <p v-if="!visible.length && !busy">Nenhum colaborador encontrado.</p>
 <fieldset v-else><legend>Colaboradores deste lote</legend><label v-for="e in visible" :key="e.id"><input type="checkbox" :value="e.id" v-model="ids" :disabled="busy||ids.length>=25&&!ids.includes(e.id)">{{e.name}}</label></fieldset>
 <div class="actions"><button type="button" :disabled="busy||!ids.length" @click="inspect">Conferir lote</button>
 <button type="button" v-if="editing && plan?.may_write" class="primary" :disabled="busy||!plan.can_close||!plan.rows.some(r=>r.status==='pronto')" @click="commit">Confirmar fechamento do lote</button></div></div>
 <p role="status">{{message||(busy?"Processando seleção…":"")}}</p>
 <div class="table" v-if="plan"><table><caption>Conferência individual antes do fechamento</caption><thead><tr><th>Colaborador</th><th>Situação</th><th>Pendências</th><th>Retrato</th></tr></thead>
 <tbody><tr v-for="r in plan.rows" :key="r.employee_id"><th scope="row">{{r.employee}}</th><td>{{states[r.status]}}</td><td>{{r.issues}}</td><td>{{r.closing_id?'#'+r.closing_id:'—'}}</td></tr></tbody></table></div>
</article>
</template>
<style scoped>
.selection,.selection fieldset{display:grid;gap:.55rem;min-width:0}
.selection fieldset{max-height:16rem;overflow:auto}
.selection fieldset label{display:flex;align-items:center;gap:.5rem;overflow-wrap:anywhere}
.selection fieldset input{width:auto}
.actions{display:flex;gap:.65rem;flex-wrap:wrap}.table caption{text-align:left}
</style>
