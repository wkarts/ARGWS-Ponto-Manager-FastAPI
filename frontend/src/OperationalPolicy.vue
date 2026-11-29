<script setup>
import { computed, ref, watch } from "vue";

const p=defineProps({config:Object,busy:Boolean}),emit=defineEmits(["save"]);
const user=ref(""),cid=ref(""),mode=ref("inherit"),enabled=ref([]);
const labels={
 "batidas:manage":"Receber AFD e solicitar coleta",
 "tratamentos:manage":"Revisar marcações, ajustar e lançar ocorrências",
 "fechamentos:manage":"Confirmar fechamentos individuais e em lote",
};
const existing=computed(()=>p.config.operational_policies.find(r=>r.company_id===cid.value&&r.username===user.value));
function sync(){
 const r=existing.value;
 mode.value=r?"custom":"inherit";
 enabled.value=r?[...r.rules]:Object.keys(labels);
}
function save(){
 if(!user.value||!cid.value||p.busy)return;
 if(mode.value==="inherit"&&existing.value&&!window.confirm("Retirar a restrição e voltar ao acesso definido pelo papel?"))return;
 emit("save",{username:user.value,company_id:cid.value,rules:mode.value==="custom"?[...enabled.value]:null});
}
watch([existing,cid,user],sync,{immediate:true});
</script>
<template>
<section aria-label="Permissões operacionais da empresa">
 <h2>Permissões operacionais</h2>
 <p>Restrinja ações deste usuário na empresa selecionada. O ajuste não cria vínculo, não libera outra empresa e não muda as permissões de leitura.</p>
 <form @submit.prevent="save">
  <label>Usuário da política<select v-model="user" :disabled="busy" required><option value="">Selecione</option><option v-for="a in config.users.filter(r=>!r.administrator)" :key="a.username" :value="a.username">{{a.username}}</option></select></label>
  <label>Empresa da política<select v-model="cid" :disabled="busy" required><option value="">Selecione</option><option v-for="c in config.companies" :key="c.id" :value="c.id">{{c.name}}</option></select></label>
  <label>Modo de acesso<select v-model="mode" :disabled="busy"><option value="inherit">Manter acesso definido pelo papel</option><option value="custom">Restringir ações nesta empresa</option></select></label>
  <fieldset v-if="mode==='custom'" :disabled="busy"><legend>Ações permitidas, se o papel já autorizar</legend>
   <label v-for="(title,id) in labels" :key="id"><input type="checkbox" :value="id" v-model="enabled">{{title}}</label>
   <small>Nenhuma seleção bloqueia as três ações cobertas por essa política.</small>
  </fieldset>
  <button class="primary" :disabled="busy||!user||!cid">Salvar política operacional</button>
 </form>
 <h3>Restrições explícitas</h3>
 <p v-if="!config.operational_policies.length">Nenhuma restrição personalizada.</p>
 <ul v-else><li v-for="r in config.operational_policies" :key="r.company_id+':'+r.username">
  <strong>{{r.username}} · {{config.companies.find(c=>c.id===r.company_id)?.name}}</strong>: {{r.rules.map(k=>labels[k]).join("; ")||"Três ações bloqueadas"}}
 </li></ul>
</section>
</template>
<style scoped>
form,fieldset{min-width:0}fieldset label{display:flex;gap:.55rem;align-items:center;overflow-wrap:anywhere}
</style>
