<script setup>
import { computed, onMounted, ref } from "vue";

const p=defineProps({endpoint:String,month:String,api:Function,editable:Boolean});
const emit=defineEmits(["changed"]);
const items=ref([]), closed=ref(false), loaded=ref(false), busy=ref(false), status=ref("");
const allowed=ref(false),canEdit=computed(()=>p.editable&&allowed.value);
const choice=ref({day:"",kind:"minutes",minutes:60,reason:""});
const cancelling=ref(null), cancelReason=ref("");
const upload=ref(null);
const end=computed(()=>{
  const [y,m]=p.month.split("-").map(Number);
  return p.month+"-"+new Date(Date.UTC(y,m,0)).getUTCDate();
});

function send(path,body){
  return p.api(p.endpoint+path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
}
function encoded(file){
  if(!file)return Promise.resolve(null);
  if(!file.size||file.size>2*1024*1024)throw new Error("Selecione um arquivo de até 2 MiB.");
  return new Promise((resolve,reject)=>{
    const reader=new FileReader();
    reader.onload=()=>resolve({filename:file.name,content_b64:String(reader.result).split(",",2)[1]});
    reader.onerror=()=>reject(new Error("Não foi possível ler o anexo."));
    reader.readAsDataURL(file);
  });
}
async function refresh(){
  const r=await p.api(p.endpoint+"/allowances?month="+encodeURIComponent(p.month));
  items.value=r.allowances;closed.value=r.closed;allowed.value=r.can_write===true;loaded.value=true;
}
async function act(fn){
  if(!canEdit.value||busy.value||!loaded.value||closed.value)return;
  busy.value=true;status.value="";
  try{await fn();emit("changed");await refresh();}
  catch(e){status.value=e.message;}
  finally{busy.value=false;}
}
function add(){
  return act(async()=>{
    const {day,kind,minutes,reason}=choice.value;
    const evidence=await encoded(upload.value?.files[0]);
    await send("/allowances",{day,kind,...(kind==="minutes"?{minutes}:{}),reason,...(evidence?{evidence}:{})});
    if(upload.value)upload.value.value="";
    choice.value.reason="";status.value="Abono registrado.";
  });
}
function voidEntry(){
  return act(async()=>{
    await send("/allowances/"+cancelling.value+"/void",{reason:cancelReason.value});
    cancelling.value=null;cancelReason.value="";status.value="Abono anulado. O histórico foi preservado.";
  });
}
onMounted(()=>refresh().catch(e=>status.value=e.message));
</script>

<template>
<section aria-label="Abonos por dia">
  <h2>Abonos por dia</h2>
  <p>Abone até o déficit do dia, por inteiro ou em minutos. O lançamento não cria batidas, horas trabalhadas ou saldo extra. Em turno com virada, informe o dia de início.</p>
  <p v-if="closed">Competência fechada. Somente consulta.</p>
  <form v-if="canEdit&&!closed&&loaded" @submit.prevent="add">
    <label>Data do abono<input type="date" required :min="month+'-01'" :max="end" v-model="choice.day"></label>
    <label>Tipo de abono<select aria-label="Tipo de abono" v-model="choice.kind"><option value="minutes">Parcial em minutos</option><option value="day">Déficit integral do dia</option></select></label>
    <label v-if="choice.kind==='minutes'">Minutos autorizados<input type="number" required min="1" max="1440" v-model.number="choice.minutes"></label>
    <label>Justificativa do abono<input v-model.trim="choice.reason" required maxlength="120"></label>
    <label>Comprovante opcional <input ref="upload" type="file" accept=".pdf,.png,.jpg,.jpeg"></label>
    <p>PDF, PNG ou JPEG, até 2 MiB. O comprovante só pode ser baixado por operadores autorizados e não aparece no cartão.</p>
    <button class="primary" :disabled="busy">Registrar abono</button>
  </form>
  <h3>Histórico da competência</h3>
  <p v-if="loaded&&!items.length">Nenhum abono lançado.</p>
  <ul v-else>
    <li v-for="r in items" :key="r.id">
      <strong>{{r.day}} · {{r.kind==="day"?"Integral":r.minutes+" min"}}</strong>
      <p>{{r.reason}} · {{r.actor}} · {{r.created_at}} UTC</p>
      <p v-if="r.evidence"><a :href="'/api/v1'+endpoint+'/allowances/'+r.id+'/evidence'" download>Baixar comprovante: {{r.evidence.filename}}</a></p>
      <p v-if="r.void_at">Anulado: {{r.void_reason}} · {{r.void_actor}} · {{r.void_at}} UTC</p>
      <button v-else-if="canEdit&&!closed&&cancelling!==r.id" type="button"
              :disabled="busy" @click="cancelling=r.id;cancelReason=''">Anular abono {{r.day}}</button>
      <form v-if="canEdit&&cancelling===r.id" @submit.prevent="voidEntry">
        <label>Justificativa da anulação<input required maxlength="120" v-model.trim="cancelReason"></label>
        <button class="primary" :disabled="busy">Confirmar anulação</button>
        <button type="button" :disabled="busy" @click="cancelling=null">Voltar</button>
      </form>
    </li>
  </ul>
  <p role="status">{{status}}</p>
</section>
</template>
<style scoped>
section{margin-top:1rem;padding-top:1rem;border-top:1px solid #ccd5dc}
ul{padding-left:1rem}
li{margin-bottom:1rem;overflow-wrap:anywhere}
li p{margin:.25rem 0}
</style>
