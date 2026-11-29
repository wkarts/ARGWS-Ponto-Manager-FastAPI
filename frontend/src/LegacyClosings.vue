<script setup>
import {ref,watch} from "vue";
const p=defineProps({company:[Number,String],month:String,api:Function});
const data=ref(null),detail=ref(null),status=ref(""),busy=ref(false),current=ref(0);
const stack=ref([]);
let request=0,inspection=0;
const base=()=>"/companies/"+p.company+"/reports/legacy-closings";
const query=()=>"?month="+encodeURIComponent(p.month);
const link=(id,suffix)=>"/api/v1"+base()+"/"+id+suffix+query();
const fields={expected:"Previsto",worked:"Trabalhado",balance:"Saldo",late:"Atraso",extra:"Extra",time_bank:"Banco no desktop"};
function duration(n){const v=Math.abs(n);return (n<0?"−":"")+Math.floor(v/60)+":"+String(v%60).padStart(2,"0");}
async function load(){
 const seq=++request;++inspection;data.value=null;detail.value=null;status.value="";busy.value=true;
 try{
  if(!/^[1-9]\d{3}-(0[1-9]|1[0-2])$/.test(p.month)){status.value="Selecione uma competência.";return;}
  const r=await p.api(base()+query()+"&after="+current.value);
  if(seq===request)data.value=r;
 }catch(e){if(seq===request)status.value=e.message;}finally{if(seq===request)busy.value=false;}
}
async function show(row){
 const id=++inspection,seq=request;status.value="";detail.value=null;
 try{
  const r=await p.api(base()+"/"+row.id+query());
  if(seq===request&&id===inspection)detail.value=r;
 }catch(e){if(seq===request&&id===inspection)status.value=e.message;}
}
async function download(id,suffix){
 const seq=request;
 status.value="";
 try{
  const r=await fetch(link(id,suffix));
  if(!r.ok){
   const payload=await r.json().catch(()=>null);
   throw new Error(typeof payload?.detail==="string"?payload.detail:"Não foi possível baixar o arquivo.");
  }
  const filename=r.headers.get("Content-Disposition")?.match(/filename="([a-z0-9-]+\.json)"/)?.[1];
  if(!filename)throw new Error("O servidor não identificou o arquivo.");
  const blob=await r.blob();if(seq!==request)return;
  const url=URL.createObjectURL(blob), a=document.createElement("a");
  a.href=url;a.download=filename;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
 }catch(e){if(seq===request)status.value=e.message;}
}
function reset(){stack.value=[];current.value=0;load();}
function next(){if(data.value?.next_after!=null){stack.value.push(current.value);current.value=data.value.next_after;load();}}
function prev(){if(stack.value.length){current.value=stack.value.pop();load();}}
watch(()=>[p.company,p.month],reset,{immediate:true});
</script>

<template>
<section class="content legacy-closing" aria-label="Histórico do desktop">
<span class="eyebrow">ARQUIVO DE CONFERÊNCIA</span><h2>Histórico do desktop</h2>
<p>Retratos arquivados como estavam no backup do desktop. Não substituem o fechamento deste Gestor nem comprovam fechamento legal. O HTML original não é importado ou executado.</p>
<p role="status">{{status||(busy?'Consultando histórico…':'')}}</p>
<template v-if="data">
<p v-if="!data.rows.length">Não há retratos históricos arquivados nesta competência.</p>
<div v-else class="table"><table><caption>Durações do desktop em horas e minutos</caption>
<thead><tr><th>Colaborador no Gestor</th><th>Dias</th><th v-for="(label,key) in fields" :key="key">{{label}}</th><th>Arquivo</th></tr></thead>
<tbody><tr v-for="row in data.rows" :key="row.id"><th scope="row">{{row.employee}}</th><td>{{row.days}}</td>
<td v-for="(_,key) in fields" :key="key">{{duration(row.totals[key])}}</td>
<td><p>Última atualização no desktop: {{row.source_updated_at}}</p>
<details><summary>SHA-256 do retrato</summary><code>{{row.sha256}}</code></details>
<div v-if="data.can_download" class="cardtabs"><a :href="link(row.id,'/snapshot')" @click.prevent="download(row.id,'/snapshot')">Baixar retrato JSON</a><button type="button" @click="show(row)">Conferir trilha</button></div>
</td></tr></tbody></table></div>
<nav class="cardtabs" aria-label="Paginação do histórico"><button type="button" :disabled="!stack.length" @click="prev">Lote anterior</button><button type="button" :disabled="data.next_after==null" @click="next">Próximo lote</button></nav>
<section v-if="detail" aria-label="Trilha preservada">
<h3>Trilha preservada do retrato #{{detail.id}}</h3>
<p v-if="!detail.audit.length">O backup não continha eventos de auditoria para este retrato.</p>
<p>O desktop não identificava o ator nesses eventos. Os arquivos são baixados sem abrir o conteúdo na tela.</p>
<details><summary>SHA-256 da trilha</summary><code>{{detail.audit_sha256}}</code></details>
<ul><li v-for="event in detail.audit" :key="event.source_id"><a :href="link(detail.id,'/audit/'+event.source_id)" @click.prevent="download(detail.id,'/audit/'+event.source_id)">Baixar evento #{{event.source_id}}</a> · {{event.at}} · Geração</li></ul>
</section>
</template>
</section>
</template>
<style scoped>
.legacy-closing{min-width:0}.legacy-closing caption{text-align:left;color:var(--muted);margin-bottom:.4rem}.legacy-closing :is(td,th[scope=row],code){white-space:normal;overflow-wrap:anywhere}.legacy-closing code{display:block}.legacy-closing td{vertical-align:top}
</style>
