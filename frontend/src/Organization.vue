<script setup>
import { computed, onMounted, ref, watch } from "vue";
const p = defineProps({ company: Number, api: Function });
const base = "/companies/" + p.company + "/organization";
const group = {department:"Departamento",function:"Função",cost_center:"Centro de custo"};
const scopes = {global:"Global",company:"Empresa",department:"Departamento",operational:"Operacional"};
const fields = {department_id:"department",function_id:"function",cost_center_id:"cost_center"};
const section=ref("catalog"), state=ref(null), cats=computed(()=>state.value?.catalog || []);
const people=ref([]), employee=ref(""), history=ref([]), holidays=ref([]);
const now = new Date();
const month=ref(now.getFullYear()+"-"+String(now.getMonth()+1).padStart(2,"0"));
const catalogForm=ref({kind:"department",name:"",id:null,active:true});
const assignForm=ref({effective:"",department_id:null,function_id:null,cost_center_id:null});
const holidayForm=ref({scope:"company",day:"",name:"",department_id:null});
const busy=ref(false), error=ref(""), status=ref("");
const options = kind => cats.value.filter(row=>row.kind===kind && row.active);
const itemName = id => cats.value.find(row=>row.id===id)?.name || "—";
const send = (url, method, data) => p.api(url,{method,headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});
const deptAllowed = computed(()=>["department","operational"].includes(holidayForm.value.scope));
const optionsScope = computed(()=>Object.entries(scopes).filter(([k])=>k!=="global"||state.value?.can_write_global));
const assignPath = id=>base+"/people/"+id+"/assignments";
const holidayPath = scope => scope==="global"?"/organization/global-holidays":base+"/holidays";
async function loadCatalog(){state.value=await p.api(base);}
async function loadAssignments(){
  const id=employee.value;
  history.value=[];
  if(id){
    const rows=await p.api(assignPath(id));
    if(employee.value===id)history.value=rows;
  }
}
async function loadHolidays(){
  const selected=month.value;
  holidays.value=[];
  if(!selected)return;
  const rows=await p.api(base+"/holidays?month="+encodeURIComponent(selected));
  if(month.value===selected)holidays.value=rows;
}
function safe(fn){return async()=>{
  if(busy.value)return;
  busy.value=true;error.value=status.value="";
  try{await fn();}catch(e){error.value=e.message;}finally{busy.value=false;}
};}
function getAsync(fn){fn().catch(e=>error.value=e.message);}
onMounted(safe(async()=>{
  await loadCatalog();
  people.value=(await p.api("/companies/"+p.company+"/people")).people;
  employee.value=people.value[0]?.id||"";
  await loadHolidays();
}));
watch(employee,()=>getAsync(loadAssignments));
watch(month,()=>getAsync(loadHolidays));
watch(()=>holidayForm.value.scope,()=>holidayForm.value.department_id=null);
function startEdit(item){catalogForm.value={...item,active:!!item.active};}
function clearCatalog(){catalogForm.value={kind:catalogForm.value.kind,name:"",id:null,active:true};}
const saveCatalog=safe(async()=>{
  const f=catalogForm.value;
  await (f.id?send(base+"/catalog/"+f.id,"PATCH",{name:f.name,active:f.active}):
              send(base+"/catalog","POST",{name:f.name,kind:f.kind}));
  await loadCatalog();clearCatalog();status.value="Cadastro salvo.";
});
const saveAssign=safe(async()=>{
  await send(assignPath(employee.value),"POST",assignForm.value);
  assignForm.value.effective="";
  await loadAssignments();status.value="Lotação registrada.";
});
const saveHoliday=safe(async()=>{
  const f=holidayForm.value;
  if(f.scope==="global" && !confirm("Publicar feriado global para todas as empresas?"))return;
  await send(holidayPath(f.scope),"POST",{...f,department_id:deptAllowed.value?f.department_id:null});
  month.value=f.day.slice(0,7);
  await loadHolidays();f.name="";status.value="Feriado registrado.";
});
const toggleHoliday=row=>safe(async()=>{
  if(row.scope==="global" && !confirm("Alterar a situação deste feriado em todas as empresas?"))return;
  await send(holidayPath(row.scope)+"/"+row.id,"PATCH",{active:!row.active});
  await loadHolidays();status.value="Situação do feriado atualizada.";
})();
</script>
<template>
  <span class="eyebrow">PESSOAS · CONTEXTOS DE APURAÇÃO</span><h1>Organização</h1>
  <p>Cadastros da empresa ativa, histórico de lotação e feriados por contexto.</p>
  <div class="cardtabs"><button v-for="[key,text] in [['catalog','Cadastros'],['assign','Lotações'],['holidays','Feriados']]" :key="key" :disabled="busy" :aria-pressed="section===key" @click="section=key">{{text}}</button></div>
  <p v-if="status" role="status">{{status}}</p><p v-if="error" role="alert">{{error}}</p>
  <div v-if="state" class="content">
    <section v-if="section==='catalog'">
      <h2>Departamentos, funções e centros de custo</h2>
      <form v-if="state.can_write" class="scope" @submit.prevent="saveCatalog">
        <label>Tipo de cadastro<select v-model="catalogForm.kind" :disabled="!!catalogForm.id||busy"><option v-for="[key,text] in Object.entries(group)" :key="key" :value="key">{{text}}</option></select></label>
        <label>Nome do cadastro<input v-model="catalogForm.name" required maxlength="120" :disabled="busy"></label>
        <label v-if="catalogForm.id">Situação<select v-model="catalogForm.active" :disabled="busy"><option :value="true">Ativo</option><option :value="false">Inativo</option></select></label>
        <button class="primary" :disabled="busy">Salvar cadastro</button><button v-if="catalogForm.id" type="button" :disabled="busy" @click="clearCatalog">Cancelar edição</button>
      </form>
      <div class="table"><table><thead><tr><th>Tipo</th><th>Nome</th><th>Situação</th><th v-if="state.can_write">Ações</th></tr></thead>
        <tbody><tr v-for="row in cats" :key="row.id"><td>{{group[row.kind]}}</td><td>{{row.name}}</td><td>{{row.active?"Ativo":"Inativo"}}</td><td v-if="state.can_write"><button :disabled="busy" @click="startEdit(row)">Editar</button></td></tr></tbody></table></div>
    </section>
    <section v-else-if="section==='assign'">
      <h2>Lotação do colaborador</h2><p>A vigência vale até a próxima lotação registrada. O cartão já fechado não é reescrito.</p>
      <label>Colaborador da lotação<select v-model="employee" :disabled="busy"><option v-if="!people.length" value="">Nenhum colaborador cadastrado</option><option v-for="person in people" :key="person.id" :value="person.id">{{person.name}}</option></select></label>
      <form v-if="state.can_write && employee" class="scope" @submit.prevent="saveAssign">
        <label>Vigente a partir de<input type="date" v-model="assignForm.effective" required :disabled="busy"></label>
        <label v-for="[field,kind] in Object.entries(fields)" :key="field">{{group[kind]}}<select v-model="assignForm[field]" :aria-label="group[kind]" :disabled="busy"><option :value="null">Sem vínculo</option><option v-for="item in options(kind)" :key="item.id" :value="item.id">{{item.name}}</option></select></label>
        <button class="primary" :disabled="busy">Registrar lotação</button>
      </form>
      <div class="table"><table><thead><tr><th>Vigência</th><th>Departamento</th><th>Função</th><th>Centro de custo</th></tr></thead>
        <tbody><tr v-for="row in history" :key="row.id"><td>{{row.effective}}</td><td>{{itemName(row.department_id)}}</td><td>{{itemName(row.function_id)}}</td><td>{{itemName(row.cost_center_id)}}</td></tr></tbody></table></div>
    </section>
    <section v-else>
      <h2>Feriados por contexto</h2><p>A apuração prefere departamento, seguido de operacional, empresa e global.</p>
      <form v-if="state.can_write" class="scope" @submit.prevent="saveHoliday">
        <label>Escopo do feriado<select v-model="holidayForm.scope" :disabled="busy"><option v-for="[key,text] in optionsScope" :key="key" :value="key">{{text}}</option></select></label>
        <label v-if="deptAllowed">Departamento<select v-model="holidayForm.department_id" aria-label="Departamento do feriado" :required="holidayForm.scope==='department'" :disabled="busy"><option :value="null">{{holidayForm.scope==="department"?"Selecione":"Todos da empresa"}}</option><option v-for="item in options('department')" :key="item.id" :value="item.id">{{item.name}}</option></select></label>
        <label>Data do feriado<input type="date" v-model="holidayForm.day" required :disabled="busy"></label>
        <label>Nome do feriado<input v-model="holidayForm.name" maxlength="120" required :disabled="busy"></label>
        <button class="primary" :disabled="busy">Registrar feriado</button>
      </form>
      <label>Mês do calendário<input type="month" v-model="month" :disabled="busy"></label>
      <div class="table"><table><thead><tr><th>Data</th><th>Nome</th><th>Contexto</th><th>Departamento</th><th>Situação</th><th v-if="state.can_write">Ações</th></tr></thead>
        <tbody><tr v-for="row in holidays" :key="(row.legacy?'legacy-':'current-')+row.id"><td>{{row.day}}</td><td>{{row.name}}</td><td>{{scopes[row.scope]}}</td><td>{{itemName(row.department_id)}}</td><td>{{row.active?"Ativo":"Inativo"}}</td>
          <td v-if="state.can_write"><button v-if="!row.legacy && (row.scope!=='global'||state.can_write_global)" :disabled="busy" @click="toggleHoliday(row)">{{row.active?"Desativar":"Reativar"}}</button><span v-else-if="row.legacy">Feriado v1</span></td></tr></tbody></table></div>
    </section>
  </div>
</template>
