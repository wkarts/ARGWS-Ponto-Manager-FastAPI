<script setup>
import { computed,onBeforeUnmount,onMounted,ref,watch } from "vue";
const p=defineProps({company:Number,api:Function});
const base="/companies/"+p.company+"/rep-export";
const emptyCo=()=>({document:"",city:"",state:""});
const names={henry:"Henry",evo:"Evo",blue:"Blue",dimep:"Dimep",generic:"Genérico"};
const now=new Date(), today=[now.getFullYear(),String(now.getMonth()+1).padStart(2,"0"),String(now.getDate()).padStart(2,"0")].join("-");
const busy=ref(false), status=ref(""), access=ref(null), view=ref(null), companyForm=ref(emptyCo());
const brand=ref("henry"), reference=ref(today), id=ref(""), employee=ref(null);
let epoch=0, disposed=false;
onBeforeUnmount(()=>{disposed=true;++epoch;});
const listed=computed(()=> (view.value?.employees??[]).filter(r=>r.included&&reference.value&&r.admitted<=reference.value&&(!r.dismissed||r.dismissed>=reference.value)));
async function load(syncCompany=false){
 view.value=await p.api(base);
 if(syncCompany)companyForm.value=view.value.profile??emptyCo();
}
onMounted(async()=>{
 try{
   access.value=(await p.api("/companies/"+p.company+"/people")).can_write;
   if(access.value)await load(true);
 }catch(e){status.value=e.message;}
});
watch(id,async()=>{
 const stamp=++epoch;employee.value=null;status.value="";
 if(!id.value)return;
 try{const value=await p.api(base+"/employees/"+id.value);if(stamp===epoch)employee.value=value;}
 catch(e){if(stamp===epoch)status.value=e.message;}
});
function safe(fn){return async(...args)=>{
 if(busy.value)return;busy.value=true;status.value="";
 try{await fn(...args);}catch(e){status.value=e.message;}finally{busy.value=false;}
};}
const put=(path,body)=>p.api(base+path,{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
const saveCompany=safe(async()=>{await put("/company",companyForm.value);await load(true);status.value="Cadastro REP da empresa salvo.";});
const saveEmployee=safe(async()=>{if(!employee.value)return;await put("/employees/"+id.value,employee.value);await load();status.value="Cadastro REP do colaborador salvo.";});
const download=safe(async kind=>{
 const r=await fetch("/api/v1"+base+"/"+brand.value+"/"+kind,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(kind==="employees"?{reference_day:reference.value}:{})});
 if(!r.ok){
   const e=await r.json().catch(()=>null);
   throw new Error(typeof e?.detail==="string"?e.detail:"Não foi possível gerar o TXT ("+r.status+").");
 }
 if(disposed)return;
 const filename=r.headers.get("Content-Disposition")?.match(/filename="([a-z0-9_]+\.txt)"/)?.[1];
 if(!filename)throw new Error("Nome do arquivo não recebido.");
 const blob=await r.blob();if(disposed)return;
 const local=URL.createObjectURL(blob), link=document.createElement("a");link.href=local;link.download=filename;
 link.click();setTimeout(()=>URL.revokeObjectURL(local),1000);await load();
 status.value="TXT gerado: "+filename+" ("+r.headers.get("X-Record-Count")+" registro(s)).";
});
</script>

<template>
<span class="eyebrow">OPERAÇÃO · ARQUIVO LOCAL</span><h1>Exportação para REP</h1>
<p>Baixe os arquivos separados de empresa e colaboradores no formato do desktop legado. Não há envio ao relógio nem garantia de compatibilidade com um modelo ou firmware.</p>
<p role="status">{{status}}</p>
<p v-if="access===false">Apenas operadores autorizados podem cadastrar e exportar dados do REP.</p>
<template v-if="view">
<section class="content rep-section" aria-label="Gerar TXT">
<h2>Gerar TXT · {{view.company_name}}</h2>
<div class="scope"><label>Leiaute legado<select v-model="brand" :disabled="busy" aria-label="Leiaute legado"><option v-for="(name,key) in names" :key="key" :value="key">{{name}}</option></select></label>
<label>Data de referência dos vínculos<input type="date" v-model="reference" :disabled="busy" required></label></div>
<p>{{listed.length}} colaborador(es) marcado(s) para REP com vínculo vigente na data escolhida. {{brand==='henry'?'Henry exige matrícula numérica.':'Este leiaute exige PIS.'}}</p>
<p v-if="brand!=='henry'&&listed.some(row=>!row.has_pis)" role="note">Preencha o PIS de todos os colaboradores selecionados antes de exportar este leiaute.</p>
<div class="cardtabs"><button type="button" :disabled="busy||!view.profile" @click="download('company')">Baixar TXT da empresa</button>
<button type="button" class="primary" :disabled="busy||!listed.length||(brand!=='henry'&&listed.some(row=>!row.has_pis))" @click="download('employees')">Baixar TXT de colaboradores</button></div>
</section>
<section class="content rep-section" aria-label="Cadastro da empresa para REP">
<h2>Dados da empresa</h2><p>O arquivo usa o nome e o código interno da empresa ativa. Esse código não é o identificador do relógio.</p>
<form @submit.prevent="saveCompany"><label>CPF ou CNPJ da empresa<input v-model="companyForm.document" maxlength="30" inputmode="numeric" required></label>
<label>Município<input v-model="companyForm.city" maxlength="100" required></label><label>UF<input v-model="companyForm.state" minlength="2" maxlength="2" required></label>
<button class="primary" :disabled="busy">Salvar dados da empresa</button></form>
</section>
<section class="content rep-section" aria-label="Cadastro de colaboradores para REP">
<h2>Dados dos colaboradores</h2><p>Informe os dados de cadastro. O identificador do AFD não é usado para preencher CPF, PIS ou matrícula.</p>
<label class="rep-employee-picker">Colaborador<select v-model="id" :disabled="busy" aria-label="Colaborador"><option value="">Selecione</option>
<option v-for="row in view.employees" :key="row.id" :value="row.id">{{row.name}} · {{row.included?'Incluído':row.configured?'Não incluído':'Sem cadastro REP'}}</option></select></label>
<form v-if="employee" @submit.prevent="saveEmployee">
<label>CPF do colaborador<input v-model="employee.cpf" maxlength="30" inputmode="numeric" :required="employee.included"></label>
<label>PIS do colaborador<input v-model="employee.pis" maxlength="30" inputmode="numeric"></label>
<label>Matrícula para REP<input v-model="employee.registration" maxlength="60" :required="employee.included"></label>
<label class="rep-check"><input type="checkbox" v-model="employee.included">Incluir nos arquivos REP</label>
<button class="primary" :disabled="busy">Salvar dados do colaborador</button></form>
</section>
<section class="content rep-section" aria-label="Histórico de geração">
<h2>Histórico de geração</h2><p v-if="!view.history.length">Nenhum arquivo gerado.</p>
<ul v-else><li v-for="h in view.history" :key="h.id">{{h.created_at}} UTC · {{h.actor}} · {{names[h.brand]}} · {{h.kind==='company'?'Empresa':'Colaboradores'}} · {{h.total}} registro(s){{h.reference_day?' · Referência: '+h.reference_day:''}}</li></ul>
</section>
</template>
</template>

<style scoped>
.rep-section{margin-block:.8rem}.rep-employee-picker{grid-template-columns:minmax(0,1fr);width:min(100%,28rem)}.rep-employee-picker select{min-width:0;width:100%}.rep-check{display:flex;align-items:center;gap:.5rem;min-height:44px}.rep-check input{min-height:0}
</style>
