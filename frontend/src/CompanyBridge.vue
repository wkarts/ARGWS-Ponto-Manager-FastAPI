<script setup>
import { onMounted, onUnmounted, ref } from "vue";
const props=defineProps({api:Function,company:[String,Number]});
const emit=defineEmits(["changed"]);
const settings=ref(null),message=ref(""),error=ref(""),secret=ref(""),mode=ref(""),busy=ref(false);
let mounted=true;
const path=()=>"/admin/companies/"+props.company+"/bridge";
onMounted(async()=>{
  if(!props.company)return;
  try{const current=await props.api(path());if(mounted)settings.value=current;}
  catch(err){if(mounted)error.value=err.message;}
});
onUnmounted(()=>{mounted=false;secret.value="";});
async function confirm(){
  if(busy.value||!mode.value)return;
  const revoke=mode.value==="revoke";
  busy.value=true;error.value="";message.value="";secret.value="";
  try{
    const api=await props.api(path()+(revoke?"/revoke":"/token"),{method:"POST",headers:{"Content-Type":"application/json"},body:"{}"});
    if(!mounted)return;
    const {token,...state}=api;
    secret.value=token||"";settings.value=state;mode.value="";
    message.value=revoke?"Credencial revogada.":"Credencial emitida.";
    emit("changed");
  }catch(err){if(mounted)error.value=err.message;}
  finally{if(mounted)busy.value=false;}
}
</script>

<template>
  <section aria-label="API / Integrações">
    <span class="eyebrow">ADMINISTRAÇÃO · API / INTEGRAÇÕES</span>
    <h1>Bridge do Ponto Manager</h1>
    <p>Uma conexão HTTPS por empresa para os relógios já vinculados à matriz e às filiais. A conexão parte do Conector local, sem abrir portas na sua rede.</p>
    <p v-if="!company">Selecione a empresa que deseja integrar.</p>
    <p v-if="error" role="alert">{{error}}</p><p v-if="message" role="status">{{message}}</p>
    <section v-if="settings" aria-label="Credencial da empresa">
      <h2>{{settings.company_name}}</h2>
      <p>Credencial: <strong>{{settings.enabled?'Ativa':'Não configurada'}}</strong> · Relógios vinculados: <strong>{{settings.linked_reps}}</strong></p>
      <p v-if="settings.issued_at">Última emissão: {{settings.issued_at}} UTC</p>
      <p>No Conector, abra <strong>API / Integrações → Bridge</strong> e informe o endereço HTTPS deste Ponto Manager e a credencial da empresa.</p>
      <div class="actions" v-if="!mode">
        <button type="button" class="primary" @click="mode='issue'">{{settings.enabled?'Rotacionar credencial':'Gerar credencial'}}</button>
        <button type="button" v-if="settings.enabled" @click="mode='revoke'">Revogar credencial</button>
      </div>
      <form v-else @submit.prevent="confirm">
        <p v-if="mode==='revoke'">O Bridge desta empresa para de receber até que uma nova credencial seja instalada.</p>
        <p v-else-if="settings.enabled">A credencial anterior deixa de funcionar imediatamente.</p>
        <p v-else>A credencial vale para todos os relógios vinculados da empresa, inclusive os das filiais.</p>
        <div class="actions">
          <button class="primary" :disabled="busy">{{mode==='revoke'?'Confirmar revogação':settings.enabled?'Confirmar rotação':'Confirmar emissão'}}</button>
          <button type="button" :disabled="busy" @click="mode=''">Cancelar</button>
        </div>
      </form>
      <div v-if="secret">
        <label>Credencial exibida somente agora <input type="text" :value="secret" readonly autocomplete="off" spellcheck="false" @focus="$event.target.select()"></label>
        <button type="button" @click="secret=''">Ocultar credencial</button>
      </div>
      <p>As chaves legadas dos estabelecimentos são independentes. Para migrar, não mantenha dois Conectores ativos no mesmo relógio.</p>
    </section>
  </section>
</template>
