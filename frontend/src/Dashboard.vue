<script setup>
import { computed, onMounted, onUnmounted, ref } from "vue";
const p=defineProps({company:Number,api:Function});
const emit=defineEmits(["navigate"]);
const info=ref(null), start=ref(""), end=ref(""), busy=ref(false), error=ref("");
let seq=0;
const nf=new Intl.NumberFormat("pt-BR");
const count=v=>nf.format(v);
const labels={pending:"Na fila",running:"Em execução",done:"Concluída",failed:"Falhou"};
const connector={
  not_configured:"Nenhum estabelecimento configurou o recebimento do Conector local.",
  awaiting_delivery:"Recebimento habilitado; ainda não há entrega do Conector registrada.",
  received:"Há entrega do Conector registrada. Isso não confirma que o agente ou o relógio esteja online."
};
const maxima=computed(()=>Math.max(1,...(info.value?.daily||[]).map(d=>d.marks)));
function dmy(day){const [year,month,date]=day.split("-");return `${date}/${month}/${year}`;}
function dateTime(stamp){
  const d = new Date(stamp.replace(" ","T")+(/(?:Z|[+-]\d{2}:?\d{2})$/.test(stamp)?"":"Z"));
  return Number.isNaN(d.getTime())?stamp:new Intl.DateTimeFormat("pt-BR",{dateStyle:"short",timeStyle:"short",timeZone:"UTC"}).format(d)+" UTC";
}
async function load(defaults=false){
  const id=++seq;
  error.value="";busy.value=true;
  const q=defaults?"":"?"+new URLSearchParams({start:start.value,end:end.value});
  try{
    const snapshot=await p.api("/companies/"+p.company+"/dashboard"+q);
    if(id!==seq)return;
    info.value=snapshot;
    start.value=snapshot.period.start;end.value=snapshot.period.end;
  }catch(e){if(id===seq) error.value=e.message;}
  finally{if(id===seq)busy.value=false;}
}
onMounted(()=>load(true));
onUnmounted(()=>{seq++});
</script>
<template>
  <section class="dashboard" aria-label="Painel de operação">
    <span class="eyebrow">OPERAÇÃO · EMPRESA ATIVA</span>
    <h1>Painel de operação</h1>
    <p>Marcações, entregas de AFD e histórico nesta empresa. A coleta ocorre no estabelecimento, pelo Conector local.</p>
    <form class="scope" @submit.prevent="load()">
      <label>Início do período<input type="date" v-model="start" :max="info?.period.today_utc" :disabled="busy" required></label>
      <label>Fim do período<input type="date" v-model="end" :min="start||undefined" :max="info?.period.today_utc" :disabled="busy" required></label>
      <button class="primary" :disabled="busy">Atualizar painel</button>
      <button type="button" :disabled="busy" @click="load(true)">Últimos 7 dias</button>
    </form>
    <p v-if="busy" role="status">Carregando resumo da empresa.</p>
    <p v-if="error" role="alert">{{error}}<template v-if="info"> O resumo anterior permanece exibido.</template></p>
    <template v-if="info">
      <p class="eyebrow">Período exibido: {{dmy(info.period.start)}} a {{dmy(info.period.end)}}</p>
      <div class="dashboard-grid">
        <article class="metric" data-tone="blue">
          <h2>Marcações do AFD</h2>
          <strong class="count">{{count(info.marks.total)}}</strong>
          <p v-if="info.missing.includes('marks')">Nenhuma marcação de AFD no período.</p>
          <p v-else>{{count(info.marks.unreviewed)}} sem decisão · {{count(info.marks.accepted)}} consideradas · {{count(info.marks.ignored)}} desconsideradas</p>
          <button @click="emit('navigate','marks')">Abrir Marcações</button>
        </article>
        <article class="metric" data-tone="teal">
          <h2>Arquivos AFD</h2>
          <strong class="count">{{count(info.afd.files)}}</strong>
          <p v-if="info.missing.includes('afd_receipts')">Nenhum recebimento de AFD no período.</p>
          <p v-else>{{count(info.afd.receipts)}} recebimentos · {{count(info.afd.origins.upload)}} por envio · {{count(info.afd.origins.connector)}} pelo Conector</p>
          <button @click="emit('navigate','files')">Abrir Arquivos AFD</button>
        </article>
        <article class="metric" data-tone="purple">
          <h2>Solicitações de coleta (legado)</h2>
          <strong class="count">{{count(info.collections.total)}}</strong>
          <p v-if="info.missing.includes('collection_requests')">Nenhuma solicitação registrada no período.</p>
          <p v-else>{{count(info.collections.done)}} concluídas ({{count(info.collections.done_without_file)}} sem arquivo persistido) · {{count(info.collections.failed)}} com falha · {{count(info.collections.pending)}} na fila · {{count(info.collections.running)}} em execução</p>
          <button @click="emit('navigate','jobs')">Abrir Coletas</button>
        </article>
      </div>
      <section class="dashboard-status content">
        <h2>Recebimento por estabelecimento</h2>
        <p>{{connector[info.connector_configuration]}}</p>
        <p>{{count(info.receiver.establishments)}} estabelecimentos · {{count(info.receiver.enabled)}} com recebimento habilitado.</p>
        <p v-if="info.equipment.registered">{{count(info.equipment.registered)}} equipamentos cadastrados · {{count(info.equipment.linked)}} com UUID.</p><p v-else>Nenhum equipamento cadastrado.</p>
        <p v-if="info.receiver.last_delivery">Última entrega do Conector: {{dateTime(info.receiver.last_delivery)}}.</p>
        <p v-if="info.collections.last_request">Solicitação legada mais recente do período: {{dateTime(info.collections.last_request.created_at)}} · {{labels[info.collections.last_request.status]}}.</p>
        <button @click="emit('navigate','cards')">Abrir Cartão de ponto</button>
      </section>
      <section class="content">
        <h2>Movimento por dia</h2>
        <p>Marcações pela data local gravada pelo equipamento; recebimentos e solicitações pelo dia UTC.</p>
        <p v-if="!info.marks.total && !info.afd.receipts && !info.collections.total">Nenhum movimento disponível para detalhar.</p>
        <details v-else>
          <summary>Ver totais por dia</summary>
          <div class="table"><table>
            <thead><tr><th>Dia</th><th>Marcações</th><th>Recebimentos AFD</th><th>Solicitações</th></tr></thead>
            <tbody><tr v-for="day in info.daily" :key="day.day">
              <th scope="row">{{dmy(day.day)}}</th><td><meter aria-hidden="true" :value="day.marks" :max="maxima"></meter> {{count(day.marks)}}</td>
              <td>{{count(day.afd_receipts)}}</td><td>{{count(day.requests)}}</td>
            </tr></tbody>
          </table></div>
        </details>
      </section>
    </template>
  </section>
</template>

<style scoped>
.dashboard-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,14rem),1fr));gap:.8rem;margin:.8rem 0}
.metric{background:#fff;border:1px solid var(--line);border-top:4px solid #245ad4;border-radius:.7rem;padding:1rem;display:flex;flex-direction:column;align-items:flex-start;min-width:0}
.metric[data-tone="teal"]{border-top-color:#147567}.metric[data-tone="purple"]{border-top-color:#6b46a0}
.metric h2{font-size:1.05rem;margin-bottom:.55rem}.count{font-size:clamp(1.6rem,5vw,2.35rem);overflow-wrap:anywhere}
.metric p{margin:.4rem 0 .9rem}.metric button{margin-top:auto}.dashboard-status{margin:1rem 0}
.dashboard meter{width:min(5em,100%);vertical-align:middle}.dashboard summary{cursor:pointer;margin-bottom:.7rem}
</style>
