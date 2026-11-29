<script setup>
import { computed, onMounted, ref } from "vue";
const props = defineProps({ endpoint: String, month: String, api: Function, editable: Boolean });
const state = ref(null), start = ref(""), end = ref(""), reason = ref(""), busy = ref(false);
const status = ref(""), error = ref(""), adjustDay = ref(""), minutes = ref(null), adjustReason = ref("");
const pending = ref(null), compPending=ref(null), compData=ref(null), compDay=ref(""), amount=ref(null), compReason=ref("");
const reversing=ref(null), archived=ref(null);
const opText={consume_credit:"Consumir crédito",cover_debit:"Compensar débito",reverse:"Estorno"};
const origin=(entry)=>entry.kind==="automatic"?"Apuração":entry.kind==="manual"?"Ajuste manual":opText[entry.operation];

const matched = computed(() => state.value && start.value === state.value.start && end.value === state.value.end);
const words = { empty: "Ainda não conciliado", current: "Conciliado com a prévia", outdated: "Automáticos divergentes da prévia", blocked: "Conciliação bloqueada" };
const closing = { open: "Sem cartão fechado", matches: "O cartão atual coincide com o retrato fechado", diverged: "O cartão atual diverge do retrato fechado" };
const classification = { credit: "Crédito", debit: "Débito", neutral: "Neutro" };
const send = (path, data) => props.api(props.endpoint + path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });
const sign = (n) => `${n > 0 ? "+" : ""}${n} min`;
async function load(useRange = false) {
  const q = new URLSearchParams({ month: props.month });
  if (useRange && start.value && end.value) {
    q.set("start", start.value);
    q.set("end", end.value);
  }
  state.value = await props.api(props.endpoint + "?" + q);
  start.value = state.value.start;
  end.value = state.value.end || "";
  if (!compDay.value || compDay.value < start.value || compDay.value > end.value) compDay.value = end.value;
  if (!adjustDay.value || adjustDay.value < start.value || adjustDay.value > end.value) adjustDay.value = end.value;
}
function run(action) {
  return async () => {
    if (busy.value) return;
    busy.value = true;
    status.value = error.value = "";
    try { await action(); } catch (e) { error.value = e.message; } finally { busy.value = false; }
  };
}
const preview = run(async () => { state.value = null; if(!compPending.value){compData.value=null;reversing.value=null;} await load(true); });
const reconcile = run(async () => {
  if (!matched.value || !state.value || state.value.blocked_reason) return;
  const replace = state.value.status === "outdated";
  const text = replace ? "Substituir somente os lançamentos automáticos divergentes deste recorte? Ajustes manuais e cartão fechado serão preservados." :
    "Registrar a prévia conferida deste recorte no banco de horas? Isso não fecha o cartão.";
  if (!confirm(text)) return;
  const result = await send("/reconcile", { month: props.month, start: start.value, end: end.value,
    expected_hash: state.value.expected_hash, reason: reason.value, replace });
  state.value = result;
  archived.value=null; compData.value=null; reversing.value=null;
  reason.value = "";
  status.value = result.changed === 1 ? "1 dia conciliado." :
    result.changed ? `${result.changed} dias conciliados.` : "Recorte já conciliado, sem duplicar lançamentos.";
});
const adjustment = run(async () => {
  if (!pending.value) {
    pending.value = { request_id: crypto.randomUUID(), day: adjustDay.value, minutes: minutes.value, reason: adjustReason.value };
  }
  await send("/adjustments", pending.value);
  pending.value = null;
  minutes.value = null;
  adjustReason.value = "";
  status.value = "Ajuste manual registrado.";
  await load(true);
});
const inspectComp=run(async()=>{
  reversing.value=null;
  compData.value=await props.api(props.endpoint+"/compensations?day="+encodeURIComponent(compDay.value));
});
const prepareReverse=(item)=>run(async()=>{
  compDay.value=item.day;
  compData.value=await props.api(props.endpoint+"/compensations?day="+encodeURIComponent(item.day));
  reversing.value=item;
})();
const sendComp=run(async()=>{
  if(!compPending.value){
    if(!compData.value || compDay.value !== compData.value.day) return;
    const correction=reversing.value;
    const phrase=correction
      ? "Registrar estorno na data efetiva sem apagar a compensação original?"
      : "Registrar somente esta compensação no extrato? Isso não paga, desconta ou integra folha.";
    if(!confirm(phrase))return;
    const info={day:compDay.value,expected_hash:compData.value.expected_hash,reason:compReason.value,request_id:crypto.randomUUID()};
    compPending.value=correction
      ? {path:"/compensations/"+correction.id+"/reverse",body:info}
      : {path:"/compensations",body:{...info,amount:amount.value,operation:compData.value.operation}};
  }
  const correction=!!reversing.value;
  await send(compPending.value.path,compPending.value.body);
  compPending.value=null; compData.value=null; compReason.value=""; reversing.value=null; amount.value=null;
  status.value=correction?"Estorno registrado no extrato.":"Compensação registrada no extrato.";
  await load(true);
});
const openHistory=run(async()=>{archived.value=await props.api(props.endpoint+"/history?month="+encodeURIComponent(props.month));});
onMounted(run(load));
</script>
<template>
  <section class="print-hide" aria-label="Banco de horas">
    <header><h2>Banco de horas · conferência</h2><p>Registra o saldo em minutos por colaborador. Não altera o cartão fechado nem integra folha.</p></header>
    <form class="scope" @submit.prevent="preview">
      <label>Início do recorte<input type="date" v-model="start" :disabled="busy||!!compPending" required></label>
      <label>Fim do recorte<input type="date" v-model="end" :disabled="busy||!!compPending" required></label>
      <button :disabled="busy||!!compPending">Conferir recorte</button>
    </form>
    <p role="status">{{status}}</p><p v-if="error" role="alert">{{error}}</p>
    <template v-if="state">
      <p><strong>{{words[state.status]}}</strong> · {{closing[state.closing.status]}}</p>
      <p v-if="!matched && state.end">Datas alteradas. Confira o novo recorte antes de lançar.</p>
      <p v-if="state.blocked_reason">{{state.blocked_reason}}</p>
      <ul v-if="state.issues.length"><li v-for="problem in state.issues" :key="problem">{{problem}}</li></ul>
      <p>Automáticos: {{sign(state.totals.automatic.balance)}} · Manuais: {{sign(state.totals.manual.balance)}} ·
      Compensações: {{sign(state.totals.compensation.balance)}} · Créditos: {{state.totals.combined.credit}} min · Débitos: {{state.totals.combined.debit}} min ·
      <strong>Saldo neste recorte: {{sign(state.totals.combined.balance)}}</strong></p>
      <p>Saldo anterior: <strong>{{sign(state.carry.opening)}}</strong><template v-if="state.carry.closing!==null"> ·
        Saldo acumulado até {{state.end}}: <strong>{{sign(state.carry.closing)}}</strong></template></p>
      <p v-if="state.carry.compensation_conflicts.length" role="alert">Há {{state.carry.compensation_conflicts.length}} compensação(ões) sem lastro no extrato atualizado. Confira o histórico antes de lançar.</p>
      <details v-if="state.candidate.length"><summary>Ver prévia automática do recorte</summary>
        <div class="table"><table><thead><tr><th>Data</th><th>Classificação</th><th>Saldo</th></tr></thead>
        <tbody><tr v-for="entry in state.candidate" :key="entry.day"><td>{{entry.day}}</td><td>{{classification[entry.classification]}}</td><td>{{sign(entry.minutes)}}</td></tr></tbody></table></div>
      </details>
      <form v-if="editable && matched && ['empty','outdated'].includes(state.status)" class="scope" @submit.prevent="reconcile">
        <label>Justificativa da conciliação<input v-model="reason" minlength="3" maxlength="300" required :disabled="busy"></label>
        <button class="primary" :disabled="busy||!!compPending">{{state.status==='empty'?'Lançar prévia':'Reconciliar automáticos'}}</button>
      </form>
      <h3>Lançamentos registrados</h3>
      <p v-if="!state.entries.length">Nenhum lançamento neste recorte.</p>
      <div v-else class="table"><table><thead><tr><th>Data</th><th>Origem</th><th>Classificação</th><th>Minutos</th><th>Justificativa</th><th>Registrado por</th><th v-if="editable">Ações</th></tr></thead>
        <tbody><tr v-for="entry in state.entries" :key="entry.kind+'-'+entry.id"><td>{{entry.day}}</td><td>{{origin(entry)}}<small v-if="entry.reversal_id"> · Estornado (#{{entry.reversal_id}})</small>
          <small v-if="entry.reverses_id"> · Compensação #{{entry.reverses_id}}</small></td>
        <td>{{classification[entry.classification]}}</td><td>{{sign(entry.minutes)}}</td><td>{{entry.reason}}</td><td>{{entry.actor}}</td>
        <td v-if="editable"><button v-if="entry.kind==='compensation' && entry.operation!=='reverse' && !entry.reversal_id"
          :disabled="busy||!!compPending" @click="prepareReverse(entry)">Preparar estorno</button></td></tr></tbody>
      </table></div>
      <section v-if="editable && matched && state.end">
        <h3>Compensação do saldo registrado</h3>
        <p>Informe a data efetiva e revise o saldo disponível. Não gera pagamento ou desconto de folha.</p>
        <form class="scope" @submit.prevent="inspectComp">
          <label>Data da compensação<input type="date" v-model="compDay" :min="state.start" :max="state.end" :disabled="busy||!!compPending" required></label>
          <button :disabled="busy||!!compPending">Conferir saldo disponível</button>
        </form>
        <template v-if="compData && compDay===compData.day">
          <p>Disponível em {{compData.day}}: <strong>{{sign(compData.balance)}}</strong></p>
          <p v-if="compData.blocked_reason && !reversing">{{compData.blocked_reason}}</p>
          <form v-else class="scope" @submit.prevent="sendComp">
            <p v-if="reversing">Estorno da compensação #{{reversing.id}}: {{sign(-reversing.minutes)}}.</p>
            <label v-else>Minutos para compensar<input type="number" v-model.number="amount" :max="compData.max_amount" min="1" step="1" required :disabled="busy||!!compPending"></label>
            <label>Justificativa da compensação<input v-model="compReason" minlength="3" maxlength="300" required :disabled="busy||!!compPending"></label>
            <button class="primary" :disabled="busy">{{compPending?"Tentar a mesma operação":reversing?"Registrar estorno":opText[compData.operation]}}</button>
            <p v-if="compPending">Confira o extrato antes de trocar esta solicitação; a mesma tentativa não duplica lançamentos.</p>
            <button v-if="compPending" type="button" :disabled="busy" @click="compPending=null;compData=null;reversing=null">Descartar tentativa e atualizar prévia</button>
          </form>
        </template>
      </section>
      <form v-if="editable && matched && state.end" class="scope" @submit.prevent="adjustment">
        <label>Data do ajuste<input type="date" v-model="adjustDay" :min="state.start" :max="state.end" :disabled="busy||!!pending" required></label>
        <label>Ajuste em minutos (com sinal)<input type="number" v-model.number="minutes" min="-1440" max="1440" step="1" :disabled="busy||!!pending" required></label>
        <label>Justificativa do ajuste<input v-model="adjustReason" minlength="3" maxlength="300" :disabled="busy||!!pending" required></label>
        <button :disabled="busy">{{pending?'Tentar o mesmo ajuste':'Registrar ajuste manual'}}</button>
        <p v-if="pending">Confirme o resultado no extrato antes de editar ou sair desta tela, para não lançar em duplicidade.</p>
        <button v-if="pending" type="button" :disabled="busy" @click="preview">Atualizar extrato sem novo ajuste</button>
        <button v-if="pending" type="button" :disabled="busy" @click="pending=null">Descartar tentativa e editar</button>
      </form>
      <section>
        <button :disabled="busy" @click="openHistory">Consultar automáticos substituídos</button>
        <p v-if="archived && !archived.length">Nenhuma substituição nesta competência.</p>
        <div v-else-if="archived" class="table"><table>
          <thead><tr><th>Data</th><th>Original</th><th>Minutos</th><th>Substituição</th><th>Justificativa</th></tr></thead>
          <tbody><tr v-for="line in archived" :key="line.original_id">
            <td>{{line.day}}</td><td>#{{line.original_id}} · {{line.actor}}</td><td>{{sign(line.minutes)}}</td>
            <td>{{line.replacement_id?'#'+line.replacement_id:'Removido do saldo'}} · {{line.replaced_by}}</td>
            <td>{{line.replacement_reason}}</td>
          </tr></tbody>
        </table></div>
      </section>
    </template>
  </section>
</template>
