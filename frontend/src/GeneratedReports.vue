<script setup>
import { onBeforeUnmount, ref, watch } from "vue";

const p=defineProps({company:[Number,String],month:String,api:Function});
const kinds={hours:"Horas",issues:"Pendências",closings:"Arquivo de fechamentos"};
const kind=ref(""),data=ref(null),busy=ref(false),message=ref(""),stack=ref([]),cursor=ref(null);
let epoch=0;
const root=()=>"/companies/"+p.company+"/reports/generated";
async function load(){
  const ticket=++epoch;busy.value=true;data.value=null;message.value="";
  const q=new URLSearchParams({month:p.month,...(kind.value?{kind:kind.value}:{}),...(cursor.value?{before:cursor.value}:{})});
  try{
    const reply=await p.api(root()+"?"+q.toString());
    if(ticket===epoch)data.value=reply;
  }catch(e){if(ticket===epoch)message.value=e.message;}
  finally{if(ticket===epoch)busy.value=false;}
}
function reset(){stack.value=[];cursor.value=null;load();}
function next(){const k=data.value?.next_before;if(k==null)return;stack.value.push(cursor.value);cursor.value=k;load();}
function prev(){if(stack.value.length){cursor.value=stack.value.pop();load();}}
onBeforeUnmount(()=>epoch++);
watch(()=>[p.company,p.month,kind.value],reset,{immediate:true,flush:"sync"});
</script>
<template>
<section aria-label="Relatórios gerados" class="content generated">
  <h2>Relatórios gerados</h2>
  <p>Recupere o mesmo CSV arquivado, sem recalcular a apuração. São arquivos de conferência, não documentos de folha ou do REP.</p>
  <label>Tipo arquivado<select v-model="kind"><option value="">Todos</option><option v-for="(value,id) in kinds" :key="id" :value="id">{{value}}</option></select></label>
  <p role="status">{{message||(busy?"Consultando arquivos…":"")}}</p>
  <template v-if="data">
   <p>{{data.company}} · {{data.month}}</p>
   <div v-if="data.rows.length" class="table">
    <table><thead><tr><th>Arquivo</th><th>Gerado por</th><th>Registro (UTC)</th><th>Integridade</th></tr></thead>
     <tbody><tr v-for="r in data.rows" :key="r.id"><th scope="row"><a :href="'/api/v1'+root()+'/'+r.id+'/download'" download>{{kinds[r.kind]}} · {{r.origin==='detail'?'Detalhe':'Lote'}} #{{r.id}}</a><small>{{r.filename}} · {{r.size}} bytes</small></th><td>{{r.author}}</td><td>{{r.created_at}}</td><td><details><summary>SHA-256</summary><code>{{r.sha256}}</code></details></td></tr></tbody>
    </table>
   </div>
   <p v-else>Nenhum relatório arquivado neste filtro.</p>
   <nav v-if="stack.length||data.next_before!==null" aria-label="Paginação dos arquivos">
    <button type="button" :disabled="!stack.length" @click="prev">Página anterior</button>
    <button type="button" :disabled="data.next_before===null" @click="next">Próxima página</button>
   </nav>
  </template>
</section>
</template>
<style scoped>
.generated{min-width:0}.generated nav{display:flex;gap:.55rem;flex-wrap:wrap}.generated small{display:block}.generated code{white-space:normal;overflow-wrap:anywhere}
</style>
