<script setup>
import { computed, onMounted, ref } from "vue";
const props = defineProps({ endpoint: String, month: String, api: Function, editable: Boolean });
const state = ref(null), start = ref(""), end = ref(""), reason = ref(""), busy = ref(false);
const status = ref(""), error = ref(""), adjustDay = ref(""), minutes = ref(null), adjustReason = ref("");
const pending = ref(null);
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
const preview = run(async () => { state.value = null; await load(true); });
const reconcile = run(async () => {
  if (!matched.value || !state.value || state.value.blocked_reason) return;
  const replace = state.value.status === "outdated";
  const text = replace ? "Substituir somente os lançamentos automáticos divergentes deste recorte? Ajustes manuais e cartão fechado serão preservados." :
    "Registrar a prévia conferida deste recorte no banco de horas? Isso não fecha o cartão.";
  if (!confirm(text)) return;
  const result = await send("/reconcile", { month: props.month, start: start.value, end: end.value,
    expected_hash: state.value.expected_hash, reason: reason.value, replace });
  state.value = result;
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
onMounted(run(load));
</script>
<template>
  <section class="print-hide" aria-label="Banco de horas">
    <header><h2>Banco de horas · conferência</h2><p>Registra o saldo em minutos por colaborador. Não altera o cartão fechado nem integra folha.</p></header>
    <form class="scope" @submit.prevent="preview">
      <label>Início do recorte<input type="date" v-model="start" :disabled="busy" required></label>
      <label>Fim do recorte<input type="date" v-model="end" :disabled="busy" required></label>
      <button :disabled="busy">Conferir recorte</button>
    </form>
    <p role="status">{{status}}</p><p v-if="error" role="alert">{{error}}</p>
    <template v-if="state">
      <p><strong>{{words[state.status]}}</strong> · {{closing[state.closing.status]}}</p>
      <p v-if="!matched && state.end">Datas alteradas. Confira o novo recorte antes de lançar.</p>
      <p v-if="state.blocked_reason">{{state.blocked_reason}}</p>
      <ul v-if="state.issues.length"><li v-for="problem in state.issues" :key="problem">{{problem}}</li></ul>
      <p>Automáticos: {{sign(state.totals.automatic.balance)}} · Manuais: {{sign(state.totals.manual.balance)}} ·
      Créditos: {{state.totals.combined.credit}} min · Débitos: {{state.totals.combined.debit}} min ·
      <strong>Saldo neste recorte: {{sign(state.totals.combined.balance)}}</strong></p>
      <details v-if="state.candidate.length"><summary>Ver prévia automática do recorte</summary>
        <div class="table"><table><thead><tr><th>Data</th><th>Classificação</th><th>Saldo</th></tr></thead>
        <tbody><tr v-for="entry in state.candidate" :key="entry.day"><td>{{entry.day}}</td><td>{{classification[entry.classification]}}</td><td>{{sign(entry.minutes)}}</td></tr></tbody></table></div>
      </details>
      <form v-if="editable && matched && ['empty','outdated'].includes(state.status)" class="scope" @submit.prevent="reconcile">
        <label>Justificativa da conciliação<input v-model="reason" minlength="3" maxlength="300" required :disabled="busy"></label>
        <button class="primary" :disabled="busy">{{state.status==='empty'?'Lançar prévia':'Reconciliar automáticos'}}</button>
      </form>
      <h3>Lançamentos registrados</h3>
      <p v-if="!state.entries.length">Nenhum lançamento neste recorte.</p>
      <div v-else class="table"><table><thead><tr><th>Data</th><th>Origem</th><th>Classificação</th><th>Minutos</th><th>Justificativa</th><th>Registrado por</th></tr></thead>
        <tbody><tr v-for="entry in state.entries" :key="entry.id"><td>{{entry.day}}</td><td>{{entry.kind==='manual'?'Ajuste manual':'Apuração'}}</td>
        <td>{{classification[entry.classification]}}</td><td>{{sign(entry.minutes)}}</td><td>{{entry.reason}}</td><td>{{entry.actor}}</td></tr></tbody>
      </table></div>
      <form v-if="editable && matched && state.end" class="scope" @submit.prevent="adjustment">
        <label>Data do ajuste<input type="date" v-model="adjustDay" :min="state.start" :max="state.end" :disabled="busy||!!pending" required></label>
        <label>Ajuste em minutos (com sinal)<input type="number" v-model.number="minutes" min="-1440" max="1440" step="1" :disabled="busy||!!pending" required></label>
        <label>Justificativa do ajuste<input v-model="adjustReason" minlength="3" maxlength="300" :disabled="busy||!!pending" required></label>
        <button :disabled="busy">{{pending?'Tentar o mesmo ajuste':'Registrar ajuste manual'}}</button>
        <p v-if="pending">Confirme o resultado no extrato antes de editar ou sair desta tela, para não lançar em duplicidade.</p>
        <button v-if="pending" type="button" :disabled="busy" @click="preview">Atualizar extrato sem novo ajuste</button>
        <button v-if="pending" type="button" :disabled="busy" @click="pending=null">Descartar tentativa e editar</button>
      </form>
    </template>
  </section>
</template>
