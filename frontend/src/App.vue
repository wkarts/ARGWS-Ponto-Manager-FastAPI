<script setup>
import Admin from "./Admin.vue";
import Timecards from "./Timecards.vue";
import RepExport from "./RepExport.vue";
import RepBridge from "./RepBridge.vue";
import CompanyBridge from "./CompanyBridge.vue";
import Dashboard from "./Dashboard.vue";
import Reports from "./Reports.vue";
import Organization from "./Organization.vue";
import { computed, onMounted, ref } from "vue";
const companies=ref([]),devices=ref([]),marks=ref([]),files=ref([]),jobs=ref([]);
const companyId=ref(""), deviceId=ref(""), day=ref(""), status=ref(""), view=ref("marks"), next=ref(null), file=ref(null), compact=ref(false), review=ref(null), reason=ref("");
const inbox=ref({last_status:null,deliveries:[]});
const login=ref({kind:null,csrf_token:null}), signingOut=ref(false);
const administrator=ref(false), establishments=ref([]), establishmentId=ref(""), wholeCompany=computed(()=>companies.value.find(c=>c.id===companyId.value)?.whole_company===true);
const wholeViews=["cards","dashboard","organization","reports","rep","bridge"];

const sections=computed(()=>({marks:"Marcações",files:"Arquivos AFD",jobs:"Coletas",...(wholeCompany.value?{cards:"Cartão de ponto",dashboard:"Painel",organization:"Organização",reports:"Relatórios",rep:"Exportação para REP",bridge:"Operações do REP"}:{}),...(administrator.value?{integrations:"API / Integrações",admin:"Configuração"}:{})}));
const labels={accept:"Considerar",ignore:"Desconsiderar",pending:"Na fila",running:"Em execução",done:"Concluída",failed:"Falhou"};
let epoch=0;
const selected=computed(()=>devices.value.find(d=>d.id===deviceId.value));
const canReceive=computed(()=>selected.value?.can_receive===true);
const canReview=computed(()=>selected.value?.can_review===true);
async function api(path, options={}, format="json") {
  const headers=new Headers(options.headers);
  const method=(options.method||"GET").toUpperCase();
  if(login.value.kind==="session"&&!["GET","HEAD","OPTIONS"].includes(method)){
    headers.set("X-CSRF-Token",login.value.csrf_token);
  }
  const response=await fetch("/api/v1"+path,{...options,headers});
  if(response.status===401){window.location.replace("/login");}
  if(format==="raw")return response;
  const value=await response.json().catch(()=>null);
  if (!response.ok) throw new Error(typeof value?.detail==="string"?value.detail:"Não foi possível concluir ("+response.status+").");
  return value;
}
const logout=safe(async()=>{
  if(signingOut.value)return;
  signingOut.value=true;
  try{
    await api("/auth/logout",{method:"POST",headers:{"Content-Type":"application/json"},body:"{}"});
    window.location.replace("/login");
  }finally{signingOut.value=false;}
});
const root=()=>"/devices/"+deviceId.value;
function safe(fn) { return async (...args)=>{try {await fn(...args);} catch(error) {status.value=error.message;}}; }
async function load(cursor=0) {
  const stamp=++epoch;
  if (!deviceId.value) return;
  const base=root();
  const results=await Promise.all([api(base+"/marks?after_nsr="+cursor+(day.value?"&day="+encodeURIComponent(day.value):"")),api(base+"/afd"),api(base+"/jobs"),api(base+"/inbox")]);
  if (stamp!==epoch) return;
  [marks.value,files.value,jobs.value,inbox.value]=results;
  next.value=marks.value.length===500?marks.value.at(-1).nsr:null;
}
function resetData() {
  inbox.value={last_status:null,deliveries:[]};marks.value=[];files.value=[];jobs.value=[];next.value=null;status.value="";file.value=null;review.value=null;
}
const changeDevice=safe(async()=>{resetData();await load();});
async function refreshUnits(reset=false){
  const active=companyId.value;
  if(!active){establishments.value=[];establishmentId.value="";return;}
  const result=await api("/companies/"+active+"/establishments");
  if(active!==companyId.value)return;
  establishments.value=result.establishments;
  const previous=establishmentId.value;
  establishmentId.value=establishments.value.find(x=>x.id===previous)?.id??establishments.value[0]?.id??"";
  await refreshDevices(reset||previous!==establishmentId.value);
}
async function refreshDevices(reset=false){
  const active=companyId.value, unit=establishmentId.value;
  if(reset){++epoch;resetData();deviceId.value="";devices.value=[];}
  if(!active||!unit)return;
  const rows=await api("/companies/"+active+"/devices?establishment_id="+encodeURIComponent(unit));
  if(active!==companyId.value||unit!==establishmentId.value)return;
  devices.value=rows;
  if(!rows.some(r=>r.id===deviceId.value)){deviceId.value=rows[0]?.id??"";await changeDevice();}
}
const changeEstablishment=safe(()=>refreshDevices(true));
const changeCompany=safe(async()=>{
  ++epoch;resetData();devices.value=[];deviceId.value="";establishmentId.value="";establishments.value=[];
  if(!wholeCompany.value && wholeViews.includes(view.value))view.value="marks";
  await refreshUnits(true);
});
const collect=safe(async()=>{
  const base=root();
  const result=await api(base+"/collect",{method:"POST",headers:{"Content-Type":"application/json"},body:"{}"});
  if(base!==root())return;
  await load();status.value="Solicitação registrada: "+result.id+". O Conector local consultará a fila por HTTPS.";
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
function startReview(nsr,decision){if(!canReview.value)return;review.value={nsr,decision};reason.value="";}
const submitReview=safe(async()=>{
  const base=root();
  const entry=review.value;
  if(!canReview.value||!entry||reason.value.trim().length<3)return;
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
  if(!wholeCompany.value&&wholeViews.includes(view.value))view.value="marks";
  await refreshUnits(false);
});
onMounted(safe(async()=>{
  login.value=await api("/auth/session");
  await refreshCompanies();
  if(administrator.value&&!companyId.value)view.value="admin";
}));
</script>

<template>
<div class="shell" :class="{compact}">
  <aside class="sidebar">
    <div class="brand"><span class="symbol" aria-hidden="true">PM</span><div><strong>Ponto Manager</strong><small>Administração de ponto</small></div></div>
    <button class="toggle" :aria-expanded="!compact" :aria-label="compact?'Expandir navegação':'Recolher navegação'" @click="compact=!compact">{{ compact ? "›" : "‹" }}</button>
    <nav aria-label="Áreas de consulta"><span class="caption">OPERAÇÃO</span>
      <button v-for="(label,key) in sections" :key="key" class="nav-link" :class="{active:view===key}" :aria-current="view===key?'page':undefined" :aria-label="label" :title="label" @click="view=key">
        <span class="nav-icon" aria-hidden="true">{{({marks:"◷",files:"▤",jobs:"↻",cards:"▦",dashboard:"▥",organization:"◎",reports:"▧",rep:"⇩",bridge:"⇄",integrations:"⇋",admin:"⚙"})[key]}}</span><span class="nav-label">{{label}}</span>
      </button>
    </nav>
    <div class="aside-footer">Ponto Manager Web <span>Piloto FastAPI</span></div>
  </aside>
  <div class="workspace">
    <header class="topbar">
      <span class="top-caption">Espaço de trabalho</span>
      <label>Empresa <select v-model="companyId" @change="changeCompany"><option v-if="!companies.length" value="">Sem empresas</option><option v-for="c in companies" :key="c.id" :value="c.id">{{c.name}}</option></select></label>
      <label v-if="companyId">Estabelecimento <select aria-label="Estabelecimento ativo" v-model="establishmentId" @change="changeEstablishment"><option v-if="!establishments.length" value="">Sem acesso operacional</option><option v-for="e in establishments" :key="e.id" :value="e.id">{{e.is_headquarters?"Matriz":"Filial"}} · {{e.name}}</option></select></label>
      <button v-if="login.kind==='session'" type="button" :disabled="signingOut" @click="logout">Sair</button>
    </header>
    <main>
      <Admin v-if="view==='admin' && administrator" :api="api" @changed="refreshCompanies" />
      <CompanyBridge v-else-if="view==='integrations' && administrator" :key="companyId" :api="api" :company="companyId" @changed="refreshCompanies" />
      <Dashboard v-else-if="view==='dashboard' && companyId" :key="companyId" :company="companyId" :api="api" @navigate="view=$event" />
      <Reports v-else-if="view==='reports' && companyId" :key="companyId" :company="companyId" :api="api" />
      <Organization v-else-if="view==='organization' && companyId" :key="companyId" :company="companyId" :api="api" />
      <RepExport v-else-if="view==='rep' && companyId" :key="companyId" :company="companyId" :api="api" />
      <Timecards v-else-if="view==='cards' && companyId" :key="companyId" :company="companyId" :api="api" />
      <template v-else><span class="eyebrow">OPERAÇÃO · AFD</span><h1>Marcações e coletas</h1>
      <p>Importe, consulte e revise marcações por empresa e equipamento.</p>
      <p v-if="!wholeCompany">Seu perfil acessa somente a operação dos estabelecimentos autorizados. Cadastros de pessoal, cartão e relatórios gerais exigem acesso à empresa inteira.</p>
      <section class="scope">
        <label>Equipamento <select v-model="deviceId" @change="changeDevice"><option v-if="!devices.length" value="">Sem equipamentos</option><option v-for="d in devices" :key="d.id" :value="d.id">{{d.name}}</option></select></label>
        <label v-if="view==='marks'">Dia local <input type="date" v-model="day" @change="changeDevice"></label>
        <button type="button" :disabled="!deviceId" @click="refresh">Atualizar</button>
      </section>
      <p role="status">{{status}}</p>
      <div v-if="deviceId" class="content">
        <section v-if="view==='marks'" aria-label="Marcações">
          <h2>Marcações</h2>
          <form v-if="canReview && review" @submit.prevent="submitReview">
            <label>Justificativa para NSR {{review.nsr}}<input v-model="reason" minlength="3" maxlength="500" required></label>
            <button class="primary">Registrar {{labels[review.decision].toLowerCase()}}</button><button type="button" @click="review=null">Cancelar</button>
          </form>
          <div class="table"><table><thead><tr><th>NSR</th><th>Trabalhador</th><th>Data e hora</th><th>Tratamento</th><th>Ação</th></tr></thead>
            <tbody><tr v-for="m in marks" :key="m.nsr"><td>{{m.nsr}}</td><td>{{m.worker}}</td><td>{{m.occurred_at}}</td><td>{{labels[m.decision]||"A revisar"}}</td><td class="actions"><button v-if="canReview" v-for="decision in ['accept','ignore']" :key="decision" @click="startReview(m.nsr,decision)">{{labels[decision]}}</button></td></tr>
            <tr v-if="!marks.length"><td colspan="5">Nenhuma marcação nesta seleção.</td></tr></tbody></table></div>
          <button v-if="next!==null" @click="loadNext">Próxima página</button>
        </section>
        <section v-else-if="view==='files'" aria-label="Arquivos AFD"><h2>Arquivos AFD</h2>
          <form v-if="canReceive" :key="deviceId" @submit.prevent="upload"><label>Arquivo AFD original <input type="file" required @change="file=$event.target.files[0]"></label><button class="primary">Importar</button></form>
          <p v-if="!files.length">Nenhum AFD nesta seleção.</p><ul v-else><li v-for="f in files" :key="f.id+f.origin"><a :href="'/api/v1'+root()+'/afd/'+f.id">{{f.origin==="upload"?"Original enviado":"Texto do conector"}}: {{f.filename}} · {{f.sha256.slice(0,12)}}</a></li></ul>
        </section>
        <RepBridge v-else-if="view==='bridge' && wholeCompany" :key="companyId+'-'+deviceId" :api="api" :device="deviceId" :company="companyId" :name="selected?.name"/>
        <section v-else aria-label="Coletas"><h2>Coletas</h2><button v-if="(selected?.receiver_enabled || selected?.company_bridge_enabled) && selected?.paired && canReceive" class="primary" @click="collect">Solicitar coleta ao Conector</button><p>O Conector local envia marcações por HTTPS. Não é necessária nenhuma porta de entrada na rede do estabelecimento.</p><p v-if="selected">Recepção automática: {{selected.company_bridge_enabled?'Bridge da empresa habilitado':selected.receiver_enabled?'receptor do estabelecimento habilitado':'não habilitada'}}.</p>
          <p v-if="inbox.last_status">Último estado informado pelo Conector: {{inbox.last_status.state}} · {{inbox.last_status.received_at}} UTC. Não é teste de conexão em tempo real.</p><p v-else>Nenhum estado informado pelo Conector.</p>
          <h3>Últimas entregas aceitas</h3><ul v-if="inbox.deliveries.length"><li v-for="r in inbox.deliveries" :key="r.delivery_id"><a :href="'/api/v1'+root()+'/afd/'+r.afd_id">AFD recebido</a> · {{r.accepted_at}} UTC · SHA-256 {{r.sha256.slice(0,12)}}</li></ul><p v-else>Nenhuma entrega automática aceita para este equipamento.</p>
          <h3>Solicitações e histórico</h3><p v-if="!jobs.length">Nenhuma coleta registrada.</p><ul v-else><li v-for="j in jobs" :key="j.id">#{{j.id}} · {{labels[j.status]}} <span v-if="j.notice" class="job-notice"> · Aviso: {{j.notice}}</span> <span v-if="j.error">· {{j.error}}</span></li></ul>
        </section>
      </div>
      <p v-else>Nenhum equipamento disponível para sua conta.</p>
      </template>
    </main>
  </div>
</div>
</template>
