<script setup>
import { computed, ref, watch } from "vue";
import CloseBatch from "./CloseBatch.vue";
import LegacyClosings from "./LegacyClosings.vue";
import PeriodHours from "./PeriodHours.vue";
const props=defineProps({company:{type:[Number,String],required:true},api:{type:Function,required:true}});
const titles={hours:"Horas",issues:"Pendências",closings:"Arquivo de fechamentos"};
const metrics={expected:"Previsto",worked:"Trabalhado",balance:"Saldo",extra:"Extra",late:"Atraso",early:"Saída antecipada"};
const date=new Date(), month=ref(date.getFullYear()+"-"+String(date.getMonth()+1).padStart(2,"0"));
const kind=ref("hours"), cursor=ref(0), history=ref([]), limit=ref(10);
const batch=ref(false),legacy=ref(false),period=ref(false);
const data=ref(null), detail=ref(null), busy=ref(false), pending=ref(false), message=ref("");
const path=computed(()=>"/companies/"+props.company+"/reports/"+kind.value);
const params=computed(()=>new URLSearchParams({month:month.value,after:String(cursor.value),limit:String(limit.value)}).toString());
const csv=computed(()=>!data.value?"":"/api/v1"+path.value+(detail.value?"/"+detail.value.key+"?month="+encodeURIComponent(month.value):"?"+params.value)+"&format=csv");
const duration=(n)=>{const v=Math.abs(n);return (n<0?"−":"")+Math.floor(v/60)+":"+String(v%60).padStart(2,"0");};
let version=0,detailVersion=0;
async function load(){
 const id=++version;++detailVersion;data.value=null;detail.value=null;message.value="";pending.value=false;busy.value=true;
 try {if(batch.value||legacy.value||period.value)return;
 if(!/^\d{4}-(0[1-9]|1[0-2])$/.test(month.value)){message.value="Selecione a competência.";return;}
 const r=await props.api(path.value+"?"+params.value);if(id===version)data.value=r;}
 catch(e){if(id===version)message.value=e.message;}finally{if(id===version)busy.value=false;}
}
async function show(row){
 const v=version,id=++detailVersion;detail.value=null;message.value="";pending.value=true;
 try{const r=await props.api(path.value+"/"+row.key+"?month="+encodeURIComponent(month.value));
 if(v===version&&id===detailVersion){detail.value=r.item;if(r.item.sha256!==row.sha256)message.value="O cartão mudou após a consulta do lote. O detalhe mostra a versão atual.";}}
 catch(e){if(v===version&&id===detailVersion)message.value=e.message;}finally{if(v===version&&id===detailVersion)pending.value=false;}
}
function next(){if(data.value?.next_after!=null){history.value.push(cursor.value);cursor.value=data.value.next_after;load();}}
function prev(){if(history.value.length){cursor.value=history.value.pop();load();}}
function reset(){history.value=[];cursor.value=0;load();}
function area(value){batch.value=value==="batch";legacy.value=value==="legacy";period.value=value==="period";reset();}
function closeDetail(){++detailVersion;pending.value=false;detail.value=null;message.value="";}
function printReport(){window.print();}
watch(()=>[props.company,kind.value,month.value,limit.value],reset,{immediate:true,flush:"sync"});
</script>

<template>
<section class="reports" aria-label="Central de relatórios">
 <span class="eyebrow">CONFERÊNCIA · EMPRESA ATIVA</span><h1>Relatórios operacionais</h1>
 <p>Consulte o cartão atual ou os retratos fechados. Estes relatórios não são exportações legais de REP nem folha de pagamento.</p>
 <div class="cardtabs print-hide"><button type="button" :aria-pressed="!batch&&!legacy&&!period" @click="area('current')">Consultar relatórios</button> <button type="button" :aria-pressed="batch" @click="area('batch')">Fechamento em lote</button> <button type="button" :aria-pressed="legacy" @click="area('legacy')">Histórico do desktop</button> <button type="button" :aria-pressed="period" @click="area('period')">Horas por período</button></div>
 <div v-if="!period" class="scope print-hide"><label v-if="!batch && !legacy && !period">Relatório<select aria-label="Tipo de relatório" v-model="kind"><option v-for="(title,k) in titles" :value="k" :key="k">{{title}}</option></select></label>
 <label>Competência<input type="month" v-model="month" required></label>
 <label v-if="!batch && !legacy && !period">Itens por lote<select aria-label="Itens por lote" v-model.number="limit"><option v-for="v in [5,10,25]" :key="v">{{v}}</option></select></label>
 <button v-if="!batch && !legacy && !period" type="button" :disabled="busy" @click="reset">Atualizar relatório</button></div>
 <CloseBatch v-if="batch && month" :key="company+'-'+month" :company="company" :month="month" :api="api"/>
 <LegacyClosings v-if="legacy && month" :company="company" :month="month" :api="api"/>
 <PeriodHours v-if="period && month" :key="company+'-'+month" :company="company" :month="month" :api="api"/>
 <p v-if="!batch && !legacy && !period" role="status">{{message||(busy?"Consultando…":pending?"Abrindo detalhe…":"")}}</p>
 <article v-if="!batch && !legacy && !period && data" class="content">
 <span class="eyebrow">{{kind==='closings'?'RETRATOS FECHADOS':'CARTÃO ATUAL'}} · {{month}}</span>
 <h2>{{titles[kind]}} · {{data.company}}</h2>
 <div class="tools print-hide"><button v-if="detail" @click="closeDetail">Voltar ao lote</button>
 <a v-if="data.rows.length" :href="csv" download>{{detail?'CSV do detalhe':'CSV deste lote'}}</a>
 <button v-if="data.rows.length" @click="printReport">Imprimir {{detail?'detalhe':'este lote'}}</button></div>
 <template v-if="detail">
 <h3>{{detail.employee}} · {{detail.source}}</h3>
 <p v-if="detail.closing_id">Fechamento #{{detail.closing_id}} · {{detail.created_at}} UTC · {{detail.actor}} · Empresa no retrato: {{detail.snapshot_company}}</p>
 <details><summary>Identificação da versão (SHA-256)</summary><code>{{detail.sha256}}</code></details>
 <p v-if="kind==='issues'">Somente dias com pendência no cartão. Não é uma listagem de todas as faltas.</p>
 <div class="table"><table><caption>Detalhe diário · durações em h:mm</caption><thead><tr><th>Dia / situação</th><th>Marcações</th><th>Previsto</th><th>Trabalhado</th><th>Saldo</th><th>Pendências</th></tr></thead>
 <tbody><tr v-for="d in detail.days" :key="d.day"><td>{{d.day}}<br>{{d.label}}</td><td>{{d.punches.join(' / ')||'Sem marcações'}}</td>
 <td>{{duration(d.totals.expected)}}</td><td>{{duration(d.totals.worked)}}</td><td>{{duration(d.totals.balance)}}</td><td>{{d.issues.join('; ')||'Nenhuma'}}</td></tr></tbody></table></div>
 </template>
 <template v-else>
 <p>Lote {{history.length+1}}: {{data.scanned}} {{kind==='closings'?'fechamento(s) consultado(s)':'colaborador(es) consultado(s)'}}. {{data.rows.length}} resultado(s). CSV e impressão incluem somente este lote.</p>
 <div v-if="data.rows.length" class="table"><table><caption>Resumo por colaborador · durações em h:mm</caption><thead><tr><th>Colaborador</th>
 <th v-for="label in metrics" :key="label">{{label}}</th><th>Pendências</th><th v-if="kind==='closings'">Fechado (UTC)</th><th class="print-hide">Detalhe</th></tr></thead>
 <tbody><tr v-for="r in data.rows" :key="r.key"><th scope="row">{{r.employee}}</th><td v-for="(_,k) in metrics" :key="k">{{duration(r.totals[k])}}</td><td>{{r.issue_count}}</td>
 <td v-if="kind==='closings'">#{{r.closing_id}}<br>{{r.created_at}}</td><td class="print-hide"><button @click="show(r)" :aria-label="'Ver detalhe de '+r.employee">Ver detalhe</button></td></tr></tbody></table></div>
 <p v-else>Nenhum resultado neste lote. {{data.next_after!==null?'Há outro lote disponível.':''}}</p>
 <nav class="tools print-hide" aria-label="Paginação de relatórios"><button :disabled="!history.length" @click="prev">Lote anterior</button><button :disabled="data.next_after===null" @click="next">Próximo lote</button></nav>
 </template>
 </article>
</section>
</template>

<style scoped>
.reports{min-width:0}.tools{display:flex;align-items:center;gap:.9rem;flex-wrap:wrap;margin:.7rem 0}.reports th,.reports td{vertical-align:top}.reports td,.reports th[scope=row],.reports code{white-space:normal;overflow-wrap:anywhere}.reports caption{text-align:left;color:#506577;margin:.6rem 0}.reports code{display:block}
@page pontoReport{size:A4 landscape;margin:12mm}
@media print{.reports{page:pontoReport}.reports .print-hide,.reports details,.reports [role=status]{display:none!important}.reports h1{font-size:17pt}.reports h2{font-size:14pt}.reports th,.reports td{padding:3pt}.reports .table{overflow:visible}.reports article{border:0}.reports table{font-size:9pt}.reports tr{break-inside:avoid}}
</style>
