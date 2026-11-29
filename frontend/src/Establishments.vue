<script setup>
import {computed,ref,watch} from "vue";
const p=defineProps({api:Function,config:Object,sites:Object});
const emit=defineEmits(["changed"]);
const company=ref(""),siteId=ref(""),newName=ref(""),name=ref("");
const issuedToken=ref(""),showToken=ref(false);
const receiverUrl=new URL("/api/v1/ponto-manager/conector/afd",window.location.origin).href;
const username=ref(""),role=ref("viewer"),busy=ref(false),status=ref(""),error=ref("");
const companies=computed(()=>p.config?.companies??[]);
const sites=computed(()=>(p.sites?.establishments??[]).filter(x=>x.company_id===company.value));
const selected=computed(()=>sites.value.find(x=>x.id===siteId.value));
const grants=computed(()=>(p.sites?.grants??[]).filter(x=>x.establishment_id===siteId.value));
const users=computed(()=>(p.config?.users??[]).filter(x=>!x.administrator));
const connectorState=computed(()=>selected.value?.receiver_enabled?"Recepção habilitada":"Sem credencial ativa");
watch(companies,rows=>{if(!rows.some(x=>x.id===company.value))company.value=rows[0]?.id??"";},{immediate:true});
watch(sites,rows=>{if(!rows.some(x=>x.id===siteId.value))siteId.value=rows[0]?.id??"";},{immediate:true});
watch(selected,s=>{name.value=s?.name??"";},{immediate:true});
watch(siteId,()=>hideToken());
watch([siteId,username],()=>{role.value=grants.value.find(x=>x.username===username.value)?.role??"viewer";});
function hideToken(){issuedToken.value="";showToken.value=false;}
function reset(){hideToken();username.value="";status.value="";error.value="";}
const post=(path,data)=>p.api("/admin/establishments"+path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});
async function run(fn,success,fallback){
 if(busy.value)return;
 busy.value=true;status.value="";error.value="";
 try{await fn();status.value=success;emit("changed");}catch(e){error.value=fallback??e.message;}finally{busy.value=false;}
}
const saveSite=()=>run(async()=>{
 const r=await post("",{company_id:company.value,name:newName.value});newName.value="";
 if(r?.id)pendingId=r.id;
},"Filial cadastrada.");
let pendingId=null;
watch(sites,rows=>{if(pendingId&&rows.some(x=>x.id===pendingId)){siteId.value=pendingId;pendingId=null;}});
const rename=()=>run(()=>post("/"+siteId.value+"/name",{name:name.value}),"Nome do estabelecimento salvo.");
function issue(){
 const s=selected.value;
 if(!s||(s.receiver_configured&&!confirm("Renovar o token? A credencial anterior deixará de funcionar imediatamente. Atualize o Conector local após renovar.")))return;
 hideToken();
 return run(async()=>{
  const value=await post("/"+s.id+"/receiver/token",{});
  if(!value?.token)throw new Error("Credencial não recebida");
  if(siteId.value===s.id)issuedToken.value=value.token;
 },"Token emitido para este estabelecimento.","Não foi possível emitir o token.");
}
function revoke(){
 const s=selected.value;
 if(!s?.receiver_configured||!confirm("Revogar o token deste estabelecimento? O Conector local deixará de enviar. Cadastros e AFDs existentes serão preservados."))return;
 hideToken();
 return run(()=>post("/"+s.id+"/receiver/revoke",{}),"Recepção revogada neste estabelecimento.");
}
function grant(){
 if(role.value==="none"&&!confirm("Remover o acesso deste usuário a este estabelecimento?"))return;
 run(()=>post("/"+siteId.value+"/grants",{username:username.value,role:role.value}),"Permissão do estabelecimento salva.");
}
</script>

<template>
<section class="est-admin" aria-label="Estabelecimentos e Conector">
<h2>Estabelecimentos e Conector</h2>
<p>A Matriz e cada Filial têm credenciais independentes. O Conector instalado no estabelecimento envia os AFDs por HTTPS de saída ao Gestor. Não é necessário abrir portas de entrada na rede do estabelecimento. A importação manual continua disponível sem credencial.</p>
<div class="scope">
<label>Empresa dos estabelecimentos<select v-model="company" aria-label="Empresa dos estabelecimentos" :disabled="busy" @change="reset">
<option v-if="!companies.length" value="">Sem empresas</option><option v-for="c in companies" :key="c.id" :value="c.id">{{c.name}}</option></select></label>
<label>Estabelecimento para configurar<select v-model="siteId" aria-label="Estabelecimento para configurar" :disabled="busy" @change="reset">
<option v-if="!sites.length" value="">Nenhum estabelecimento</option><option v-for="s in sites" :key="s.id" :value="s.id">{{s.is_headquarters?'Matriz: ':'Filial: '}}{{s.name}}</option></select></label>
</div>
<p role="status">{{status}}</p><p v-if="error" role="alert">{{error}}</p>
<details v-if="company"><summary>Nova filial</summary><form @submit.prevent="saveSite"><label>Nome da filial<input v-model="newName" required maxlength="120"></label><button class="primary" :disabled="busy">Cadastrar filial</button></form></details>
<template v-if="selected">
<form @submit.prevent="rename"><label>Nome do estabelecimento<input v-model="name" required maxlength="120"></label><button :disabled="busy">Salvar nome do estabelecimento</button></form>
<section aria-label="Recepção de AFD" class="est-box"><h3>Recepção de AFD</h3>
<p>Estado: <strong>{{connectorState}}</strong>. A credencial identifica somente este estabelecimento e não confirma que o Conector local já iniciou os envios.</p>
<p v-if="selected.receiver_token_issued_at">Última emissão: {{selected.receiver_token_issued_at}} UTC</p>
<p>Use a URL pública HTTPS abaixo no remetente local compatível. Vincule o UUID do REP ao mesmo estabelecimento. O remetente envia a credencial no cabeçalho <code>Authorization: Bearer</code>, nunca na URL.</p>
<label>URL de recepção do Gestor<input :value="receiverUrl" readonly spellcheck="false"></label>
<p v-if="!receiverUrl.startsWith('https://')" role="note">O endereço desta sessão não usa HTTPS. Em produção, configure a URL pública HTTPS do Gestor antes de enviar.</p>
<p>A versão instalada do Conector precisa oferecer envio ao receptor do Ponto Manager.</p>
<div class="cardtabs">
<button type="button" class="primary" :disabled="busy" @click="issue">{{selected.receiver_configured?'Renovar token de recepção':'Gerar token de recepção'}}</button>
<button v-if="selected.receiver_configured" type="button" :disabled="busy" @click="revoke">Revogar token de recepção</button>
</div>
<div v-if="issuedToken" class="est-box" aria-label="Token de recepção recém-emitido">
<p>O token é exibido uma única vez. Configure-o no Conector local por um canal seguro. Depois de ocultado, só poderá emitir outro.</p>
<label>Token recém-emitido<input :value="issuedToken" :type="showToken?'text':'password'" readonly spellcheck="false" autocomplete="off"></label>
<div class="cardtabs"><button type="button" @click="showToken=!showToken">{{showToken?'Mascarar token':'Mostrar token'}}</button><button type="button" @click="hideToken">Fechar exibição do token</button></div>
</div>
</section>
<section aria-label="Acessos ao estabelecimento" class="est-box"><h3>Acessos ao estabelecimento</h3>
<p>Estes vínculos definem quem pode acessar os equipamentos neste local. Administradores da instalação não dependem de vínculo.</p>
<form @submit.prevent="grant"><label>Usuário do estabelecimento<select v-model="username" required aria-label="Usuário do estabelecimento"><option value="">Selecione</option><option v-for="u in users" :key="u.username" :value="u.username">{{u.username}}</option></select></label>
<label>Permissão no estabelecimento<select v-model="role" aria-label="Permissão no estabelecimento"><option value="viewer">Leitor · consulta</option><option value="operator">Operador · consulta e operações</option><option value="none">Remover acesso</option></select></label>
<button class="primary" :disabled="busy||!users.length">Salvar acesso ao estabelecimento</button></form>
<ul v-if="grants.length"><li v-for="g in grants" :key="g.username">{{g.username}} · {{g.role==='operator'?'Operador':'Leitor'}}</li></ul>
<p v-else>Nenhum acesso específico concedido.</p></section>
</template>
</section>
</template>

<style scoped>
.est-box{border-top:1px solid var(--line);margin-top:1rem;padding-top:1rem}.est-admin label{min-width:0;max-width:100%;grid-template-columns:minmax(0,1fr)}.est-admin :is(select,input){min-width:0}.est-admin summary{cursor:pointer}.est-box input[readonly]{width:min(100%,44rem)}
</style>
