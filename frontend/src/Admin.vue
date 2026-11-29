<script setup>
import {computed,ref,onMounted,watch} from "vue";
import Establishments from "./Establishments.vue";
import OperationalPolicy from "./OperationalPolicy.vue";
const props=defineProps({api:Function}),emit=defineEmits(["changed"]);
const config=ref(null),siteConfig=ref(null),tab=ref("company"), busy=ref(false),msg=ref(""),err=ref("");
const company=ref(""),login=ref(""),pass=ref(""),target=ref(""),cid=ref(""),role=ref("viewer"),name=ref(""),uuid=ref(""),zone=ref("America/Bahia");
const site=ref("");
const tabs={company:"Empresas",users:"Usuários",grants:"Acessos da empresa",operations:"Permissões operacionais",establishments:"Estabelecimentos",devices:"Equipamentos"};
const destinations=computed(()=>siteConfig.value?.establishments.filter(s=>s.company_id===cid.value)??[]);
const siteFor=id=>siteConfig.value?.establishments.find(s=>s.id===id);
watch(cid,()=>{site.value="";});
async function refresh(){
 [config.value,siteConfig.value]=await Promise.all([props.api("/admin/configuration"),props.api("/admin/establishments")]);
 if(!cid.value)cid.value=config.value.companies[0]?.id||"";
}
async function changed(){try{await refresh();emit("changed");}catch(e){err.value=e.message;}}
async function save(route,data){if(busy.value)return;busy.value=true;msg.value="";err.value="";try{await props.api("/admin"+route,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});pass.value="";await refresh();emit("changed");msg.value="Configuração salva.";}catch(e){err.value=e.message;}finally{busy.value=false;}}
function allowGrant(){if(role.value==="none"&&!window.confirm("Remover o acesso deste usuário à empresa escolhida?"))return;save("/grants",{username:target.value,company_id:cid.value,role:role.value});}
function rotate(){if(!target.value||!window.confirm("Substituir a senha desse usuário?"))return;save("/users/"+encodeURIComponent(target.value)+"/password",{password:pass.value});}
onMounted(()=>refresh().catch(e=>err.value=e.message));
</script>
<template><span class="eyebrow">INSTALAÇÃO · ADMINISTRAÇÃO</span><h1>Configuração</h1><p>Cadastre sua primeira empresa, um equipamento e os operadores. Cadastrar um relógio não inicia envios.</p>
<div class="cardtabs"><button v-for="(t,k) in tabs" :aria-pressed="k===tab" @click="tab=k;msg='';err='';pass='';target=''">{{t}}</button></div>
<p role="status">{{msg}}</p><p role="alert" v-if="err">{{err}}</p>
<section v-if="config" class="content admin-content">
<template v-if="tab==='company'"><h2>Empresas</h2><form @submit.prevent="save('/companies',{name:company})"><label>Nome da empresa<input v-model="company" required maxlength="120"></label><button class="primary" :disabled="busy">Cadastrar empresa</button></form><ul><li v-for="c in config.companies" :key="c.id">{{c.name}}</li></ul></template>
<template v-if="tab==='users'"><h2>Usuários</h2><form @submit.prevent="save('/users',{username:login,password:pass})"><label>Login do novo usuário<input v-model="login" required pattern="[A-Za-z0-9_.\-]{1,64}" autocomplete="off"></label><label>Senha inicial<input v-model="pass" required type="password" autocomplete="new-password" minlength="14" maxlength="128"></label><button class="primary" :disabled="busy">Cadastrar usuário</button></form>
<details><summary>Trocar senha de usuário</summary><form @submit.prevent="rotate"><label>Conta<select v-model="target" required><option value="">Selecione</option><option v-for="a in config.users" :value="a.username">{{a.username}}</option></select></label><label>Nova senha<input v-model="pass" type="password" autocomplete="new-password" minlength="14" required></label><button :disabled="busy">Trocar senha</button></form></details></template>
<template v-if="tab==='grants'"><h2>Acessos da empresa</h2><p>Este vínculo dá acesso às pessoas, cartões e relatórios da empresa inteira. Para permitir acesso a equipamentos, conceda acesso à Matriz ou à Filial na guia Estabelecimentos.</p><form @submit.prevent="allowGrant"><label>Usuário<select v-model="target" required><option value="">Selecione</option><option v-for="a in config.users.filter(x=>!x.administrator)" :value="a.username">{{a.username}}</option></select></label><label>Empresa do vínculo<select v-model="cid" required><option v-for="c in config.companies" :value="c.id">{{c.name}}</option></select></label><label>Permissão<select v-model="role"><option value="viewer">Consulta</option><option value="operator">Operação</option><option value="none">Remover acesso</option></select></label><button class="primary" :disabled="busy">Salvar acesso</button></form><ul><li v-for="g in config.grants" :key="g.company_id+g.username">{{g.username}} · {{config.companies.find(c=>c.id===g.company_id)?.name}} · {{g.role==='operator'?'Operação':'Consulta'}}</li></ul></template>
<OperationalPolicy v-if="tab==='operations'" :config="config" :busy="busy" @save="v=>save('/operational-policy',v)" />
<Establishments v-if="tab==='establishments'" :config="config" :sites="siteConfig" :api="props.api" @changed="changed" />
<template v-if="tab==='devices'"><h2>Equipamentos</h2><p>Escolha a Matriz ou a Filial de destino. Para receber AFDs enviados pelo Conector local, use o UUID deste equipamento nele cadastrado. A Bridge da empresa reconhecerá o relógio automaticamente; as credenciais antigas por estabelecimento continuam independentes. Sem UUID ou sem credencial, continue importando o AFD manualmente.</p>
<form @submit.prevent="save('/devices',{company_id:cid,establishment_id:site,name,timezone:zone,connector_device_id:uuid||null})">
<label>Empresa do REP<select v-model="cid" required aria-label="Empresa do REP"><option v-for="c in config.companies" :key="c.id" :value="c.id">{{c.name}}</option></select></label>
<label>Estabelecimento do REP<select v-model="site" required aria-label="Estabelecimento do REP"><option value="">Selecione a Matriz ou Filial</option><option v-for="s in destinations" :key="s.id" :value="s.id">{{s.is_headquarters?'Matriz: ':'Filial: '}}{{s.name}}</option></select></label>
<label>Nome do equipamento<input v-model="name" required maxlength="120"></label><label>Fuso IANA<input v-model="zone" required></label><label>UUID do REP no Conector (opcional)<input v-model.trim="uuid"></label><button class="primary" :disabled="busy||!site">Cadastrar equipamento</button></form>
<ul><li v-for="d in config.devices" :key="d.id">{{d.name}} · {{siteFor(d.establishment_id)?.name??"Estabelecimento indisponível"}} · {{d.timezone}} · {{d.connector_uuid?"Com UUID":"Somente arquivo"}}</li></ul></template>
</section></template>

<style scoped>.admin-content label{grid-template-columns:minmax(0,1fr);max-width:100%;min-width:0}.admin-content :is(select,input){min-width:0}</style>
