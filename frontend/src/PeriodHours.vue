<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from "vue";

const props=defineProps({company:{type:[Number,String],required:true},month:{type:String,required:true},api:{type:Function,required:true}});
const metrics={expected:"Previsto",worked:"Trabalhado",balance:"Saldo",extra:"Extra",late:"Atraso",early:"Saída antecipada"};
const title={all:"Todos os vínculos",active:"Ativos na data final",inactive:"Inativos na data final"};
const start=ref(props.month+"-01");
const end=ref(props.month+"-"+String(new Date(Number(props.month.slice(0,4)),Number(props.month.slice(5,7)),0).getDate()).padStart(2,"0"));
const employee=ref(""),status=ref("all"),people=ref([]),data=ref(null),message=ref(""),catalogError=ref(""),busy=ref(false);
const history=ref([]),cursor=ref(0);
const path=computed(()=>"/companies/"+props.company+"/period-hours");
const query=(after,selection)=>new URLSearchParams({...selection,after:String(after),limit:"10"}).toString();
const selected=ref(null);
const csv=computed(()=>data.value&&selected.value?"/api/v1"+path.value+"?"+query(data.value.after,selected.value)+"&format=csv":"");
const duration=(n)=>{const v=Math.abs(n);return (n<0?"−":"")+Math.floor(v/60)+":"+String(v%60).padStart(2,"0");};
let generation=0,alive=true;
onBeforeUnmount(()=>{alive=false;generation++;});
onMounted(async()=>{
  try {
    const r=await props.api("/companies/"+props.company+"/people");
    if(alive)people.value=r.people.map(({id,name})=>({id,name}));
  } catch{
    if(alive)catalogError.value="Não foi possível listar colaboradores para filtrar. Confira seu acesso.";
  }
});
async function load(){
  const id=++generation; data.value=null; message.value="";busy.value=true;
  try{
    const r=await props.api(path.value+"?"+query(cursor.value,selected.value));
    if(id===generation)data.value=r;
  }catch(e){if(id===generation)message.value=e.message;}
  finally{if(id===generation)busy.value=false;}
}
function submit(){
  selected.value={start:start.value,end:end.value,status:status.value,...(employee.value?{employee_id:employee.value}:{})};
  history.value=[];cursor.value=0;load();
}
function next(){
  if(data.value?.next_after==null)return;
  history.value.push(cursor.value);cursor.value=data.value.next_after;load();
}
function prev(){
  if(!history.value.length)return;
  cursor.value=history.value.pop();load();
}
function printNow(){window.print();}
</script>

<template>
<section aria-label="Horas por período" class="period-hours">
  <h2>Horas por período</h2>
  <p>Combine dias de até 62 dias corridos, inclusive entre competências. A consulta usa o cartão atual, não altera fechamentos nem lança no banco de horas.</p>
  <p v-if="catalogError" role="status">{{catalogError}}</p>
  <form class="scope print-hide" @submit.prevent="submit">
    <label>Início do período<input type="date" v-model="start" required></label>
    <label>Fim do período<input type="date" v-model="end" :min="start||undefined" required></label>
    <label>Vínculo na data final<select v-model="status"><option v-for="(label,key) in title" :key="key" :value="key">{{label}}</option></select></label>
    <label>Filtrar colaborador<select v-model="employee"><option value="">Todos</option><option v-for="p in people" :key="p.id" :value="String(p.id)">{{p.name}}</option></select></label>
    <button :disabled="busy">Consultar período</button>
  </form>
  <p v-if="message||busy" role="status">{{message || "Consultando período…"}}</p>
  <div v-if="data">
    <p>{{data.company}} · {{data.start}} a {{data.end}} · {{title[data.status_at_end]}} · Cartão atual</p>
    <p>Lote {{history.length+1}}: {{data.scanned}} vínculo(s) consultado(s). CSV e impressão incluem somente este lote.</p>
    <div v-if="data.rows.length" class="tools print-hide"><a :href="csv" download>Baixar CSV do período</a><button type="button" @click="printNow">Imprimir este período</button></div>
    <div v-if="data.rows.length" class="table">
      <table>
        <caption>Resumo por colaborador · durações em h:mm</caption>
        <thead><tr><th>Colaborador</th><th v-for="label in metrics" :key="label">{{label}}</th><th>Dias com pendência</th></tr></thead>
        <tbody><tr v-for="r in data.rows" :key="r.employee_id"><th scope="row">{{r.employee}}</th><td v-for="(_,key) in metrics" :key="key">{{duration(r.totals[key])}}</td><td>{{r.issue_days}}</td></tr></tbody>
        <tfoot><tr><th scope="row">Total deste lote</th><td v-for="(_,key) in metrics" :key="key">{{duration(data.page_totals[key])}}</td><td>{{data.rows.reduce((sum,r)=>sum+r.issue_days,0)}}</td></tr></tfoot>
      </table>
    </div>
    <p v-else>Nenhum resultado neste lote. {{data.next_after!==null?'Há outro lote disponível.':''}}</p>
    <nav class="tools print-hide" aria-label="Paginação de horas por período">
      <button :disabled="!history.length" @click="prev">Lote anterior</button>
      <button :disabled="data.next_after===null" @click="next">Próximo lote</button>
    </nav>
  </div>
</section>
</template>

<style scoped>
.period-hours{min-width:0}.tools{display:flex;gap:.8rem;align-items:center;flex-wrap:wrap}.period-hours caption{text-align:left;margin:.5rem 0}.period-hours th[scope=row]{white-space:normal;overflow-wrap:anywhere}
@media print{.print-hide{display:none!important}}
</style>
