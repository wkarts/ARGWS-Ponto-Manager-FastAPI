<script setup>
import Admin from "./Admin.vue";
import Timecards from "./Timecards.vue";
import RepExport from "./RepExport.vue";
import Reports from "./Reports.vue";
import Organization from "./Organization.vue";
import { computed, onMounted, ref } from "vue";
const companies=ref([]),devices=ref([]),marks=ref([]),files=ref([]),jobs=ref([]);
const companyId=ref(""), deviceId=ref(""), day=ref(""), status=ref(""), view=ref("marks"), next=ref(null), file=ref(null), compact=ref(false), review=ref(null), reason=ref("");
const administrator=ref(false);
const sections=computed(()=>({marks:"Marcações",files:"Arquivos AFD",jobs:"Coletas",cards:"Cartão de ponto",...(companyId.value?{organization:"Organização",reports:"Relatórios",rep:"Exportação para REP"}:{}),...(administrator.value?{admin:"Configuração"}:{})}));
const labels={accept:"Considerar",ignore:"Desconsiderar",pending:"Na fila",running:"Em execução",done:"Concluída",failed:"Falhou"};
let epoch=0;
const selected=computed(()=>devices.value.find(d=>d.id===deviceId.value));
const canWrite=computed(()=>selected.value?.can_write===true);
async function api(path, options) {
  const response=await fetch("/api/v1"+path,options);
  const value=await response.json().catch(()=>null);
  if (!response.ok) throw new Error(typeof value?.detail==="string"?value.detail:"Não foi possível concluir ("+response.status+").");
  return value;
}
const root=()=>"/devices/"+deviceId.value;
function safe(fn) { return async (...args)=>{try {await fn(...args);} catch(error) {status.value=error.message;}}; }
async function load(cursor=0) {
  const stamp=++epoch;
  if (!deviceId.value) return;
  const base=root();
  const results=await Promise.all([api(base+"/marks?after_nsr="+cursor+(day.value?"&day="+encodeURIComponent(day.value):"")),api(base+"/afd"),api(base+"/jobs")]);
  if (stamp!==epoch) return;
  [marks.value,files.value,jobs.value]=results;
  next.value=marks.value.length===500?marks.value.at(-1).nsr:null;
}
function resetData() {
  marks.value=[];files.value=[];jobs.value=[];next.value=null;status.value="";file.value=null;review.value=null;
}
const changeDevice=safe(async()=>{resetData();await load();});
const changeCompany=safe(async()=>{
  const stamp=++epoch;
  resetData();
  deviceId.value="";
  devices.value=[];
  if(!companyId.value) return;
  const rows=await api("/companies/"+companyId.value+"/devices");
  if(stamp!==epoch) return;
  devices.value=rows;
  deviceId.value=rows[0]?.id??"";
  await load();
});
const collect=safe(async()=>{
  const base=root();
  const r=await api(base+"/collect",{method:"POST",headers:{"Content-Type":"application/json"},body:"{}"});
  if(base!==root())return;
  await load();
  status.value="Coleta #"+r.id+" enfileirada.";
});
const upload=safe(async()=>{
  const base=root();
  const current=file.value;
  if(!current)return;
  const r=await api(base+"/afd",{method:"POST",headers:{"Content-Type":"application/octet-stream","X-AFD-Filename":current.name.replace(/[^ -~]/g,"_")},body:current});
  if(base!==root())return;
  await load();
  status.value=r.inserted+" novas marcações, "+r.duplicates+" repetidas.";
});
function startReview(nsr,decision){review.value={nsr,decision};reason.value="";}
const submitReview=safe(async()=>{
  const base=root();
  const entry=review.value;
  if(!entry||reason.value.trim().length<3)return;
  await api(base+"/marks/"+entry.nsr+"/review",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({decision:entry.decision,reason:reason.value.trim()})});
  if(base!==root())return;
  review.value=null;
  await load(); status.value="Tratamento registrado no histórico.";
});
const refresh=safe(()=>load());
const loadNext=safe(()=>next.value!==null?load(next.value):undefined);
const refreshCompanies=safe(async()=>{
  const result=await api("/companies");
  administrator.value=result.administrator;companies.value=result.companies;
  const active=companyId.value, nextCompany=companies.value.find(x=>x.id===active)?.id??companies.value[0]?.id??"";
  if(nextCompany!==active){companyId.value=nextCompany;await changeCompany();return;}
  if(!active)return;
  // An administrative catalog refresh is not a context switch. Preserve any
  // in-progress AFD selection/review if the same equipment remains available.
  const rows=await api("/companies/"+active+"/devices");
  if(companyId.value!==active)return;
  devices.value=rows;
  if(!rows.some(row=>row.id===deviceId.value)){
    deviceId.value=rows[0]?.id??"";await changeDevice();
  }
});
onMounted(async()=>{await refreshCompanies();if(administrator.value&&!companyId.value)view.value="admin";});
</script>

<template>
<div class="shell" :class="{compact}">
  <aside class="sidebar">
    <div class="brand"><span class="symbol" aria-hidden="true">PM</span><div><strong>Ponto Manager</strong><small>Administração de ponto</small></div></div>
    <button class="toggle" :aria-expanded="!compact" :aria-label="compact?'Expandir navegação':'Recolher navegação'" @click="compact=!compact">{{ compact ? "›" : "‹" }}</button>
    <nav aria-label="Áreas de consulta"><span class="caption">OPERAÇÃO</span>
      <button v-for="(label,key) in sections" :key="key" class="nav-link" :class="{active:view===key}" :aria-current="view===key?'page':undefined" :aria-label="label" :title="label" @click="view=key">
        <span class="nav-icon" aria-hidden="true">{{({marks:"◷",files:"▤",jobs:"↻",cards:"▦",organization:"◎",reports:"▧",rep:"⇩",admin:"⚙"})[key]}}</span><span class="nav-label">{{label}}</span>
      </button>
    </nav>
    <div class="aside-footer">Ponto Manager Web <span>Piloto FastAPI</span></div>
  </aside>
  <div class="workspace">
    <header class="topbar">
      <span class="top-caption">Espaço de trabalho</span>
      <label>Empresa <select v-model="companyId" @change="changeCompany"><option v-if="!companies.length" value="">Sem empresas</option><option v-for="c in companies" :key="c.id" :value="c.id">{{c.name}}</option></select></label>
    </header>
    <main>
      <Admin v-if="view==='admin' && administrator" :api="api" @changed="refreshCompanies" />
      <Reports v-else-if="view==='reports' && companyId" :key="companyId" :company="companyId" :api="api" />
      <Organization v-else-if="view==='organization' && companyId" :key="companyId" :company="companyId" :api="api" />
      <RepExport v-else-if="view==='rep' && companyId" :key="companyId" :company="companyId" :api="api" />
      <Timecards v-else-if="view==='cards' && companyId" :key="companyId" :company="companyId" :api="api" />
      <template v-else><span class="eyebrow">OPERAÇÃO · AFD</span><h1>Marcações e coletas</h1>
      <p>Importe, consulte e revise marcações por empresa e equipamento.</p>
      <section class="scope">
        <label>Equipamento <select v-model="deviceId" @change="changeDevice"><option v-if="!devices.length" value="">Sem equipamentos</option><option v-for="d in devices" :key="d.id" :value="d.id">{{d.name}}</option></select></label>
        <label v-if="view==='marks'">Dia local <input type="date" v-model="day" @change="changeDevice"></label>
        <button type="button" :disabled="!deviceId" @click="refresh">Atualizar</button>
      </section>
      <p role="status">{{status}}</p>
      <div v-if="deviceId" class="content">
        <section v-if="view==='marks'" aria-label="Marcações">
          <h2>Marcações</h2>
          <form v-if="review" @submit.prevent="submitReview">
            <label>Justificativa para NSR {{review.nsr}}<input v-model="reason" minlength="3" maxlength="500" required></label>
            <button class="primary">Registrar {{labels[review.decision].toLowerCase()}}</button><button type="button" @click="review=null">Cancelar</button>
          </form>
          <div class="table"><table><thead><tr><th>NSR</th><th>Trabalhador</th><th>Data e hora</th><th>Tratamento</th><th>Ação</th></tr></thead>
            <tbody><tr v-for="m in marks" :key="m.nsr"><td>{{m.nsr}}</td><td>{{m.worker}}</td><td>{{m.occurred_at}}</td><td>{{labels[m.decision]||"A revisar"}}</td><td class="actions"><button v-if="canWrite" v-for="decision in ['accept','ignore']" :key="decision" @click="startReview(m.nsr,decision)">{{labels[decision]}}</button></td></tr>
            <tr v-if="!marks.length"><td colspan="5">Nenhuma marcação nesta seleção.</td></tr></tbody></table></div>
          <button v-if="next!==null" @click="loadNext">Próxima página</button>
        </section>
        <section v-else-if="view==='files'" aria-label="Arquivos AFD"><h2>Arquivos AFD</h2>
          <form v-if="canWrite" :key="deviceId" @submit.prevent="upload"><label>Arquivo AFD original <input type="file" required @change="file=$event.target.files[0]"></label><button class="primary">Importar</button></form>
          <p v-if="!files.length">Nenhum AFD nesta seleção.</p><ul v-else><li v-for="f in files" :key="f.id+f.origin"><a :href="'/api/v1'+root()+'/afd/'+f.id">{{f.origin==="upload"?"Original enviado":"Texto do conector"}}: {{f.filename}} · {{f.sha256.slice(0,12)}}</a></li></ul>
        </section>
        <section v-else aria-label="Coletas"><h2>Coletas</h2><button v-if="canWrite && selected?.connected" class="primary" @click="collect">Enfileirar coleta</button>
          <p v-if="!jobs.length">Nenhuma coleta registrada.</p><ul v-else><li v-for="j in jobs" :key="j.id">#{{j.id}} · {{labels[j.status]}} <span v-if="j.notice" class="job-notice"> · Aviso: {{j.notice}}</span> <span v-if="j.error">· {{j.error}}</span></li></ul>
        </section>
      </div>
      <p v-else>Nenhum equipamento disponível para sua conta.</p>
      </template>
    </main>
  </div>
</div>
</template>
