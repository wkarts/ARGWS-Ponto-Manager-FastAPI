<script setup>
import {computed,onMounted,ref,watch} from "vue";
const p=defineProps({device:Number,name:String,company:Number,api:Function});
const base=computed(()=>"/devices/"+p.device+"/rep-bridge");
const state=ref(null),operation=ref("get_status"),people=ref(null),person=ref(""),repId=ref(""),confirm=ref(""),requestId=ref(null);
const busy=ref(false),message=ref(""),detail=ref(null),review=ref("");
const ops={get_status:"Consultar conexão do REP",get_employee:"Conferir colaborador no REP",get_employer:"Consultar empregador no REP",
  upsert_employee:"Cadastrar novo colaborador",remove_employee:"Remover colaborador do REP",upsert_employer:"Cadastrar empregador inicial",synchronize_clock:"Sincronizar data e hora"};
const changes=["upsert_employee","remove_employee","upsert_employer","synchronize_clock"];
const labels={pending:"Aguardando Conector",running:"Entregue ao Conector",ok:"Confirmado",denied:"Recusado no Conector",
 unavailable:"Sem resposta ou não disponível",uncertain:"Resultado incerto · revisão local",expired:"Vencido antes da execução"};
const change=computed(()=>changes.includes(operation.value));
const employee=computed(()=>["get_employee","upsert_employee","remove_employee"].includes(operation.value));
const subject=computed(()=>employee.value||operation.value==="upsert_employer");
const phrase=computed(()=>"CONFIRMAR "+p.device+" "+operation.value+" "+(subject.value?repId.value:"-"));
const menu=computed(()=>Object.keys(ops).filter(x=>(state.value?.can_mutate||!changes.includes(x))&&
    (!state.value?.reported||state.value.reported.includes(x))));
async function load(){
 const r=await p.api(base.value);
 state.value=r;
 if(!menu.value.includes(operation.value))operation.value=menu.value[0]||"";
}
function take(fn){return async(...args)=>{if(busy.value)return;busy.value=true;message.value="";
 try{await fn(...args);}catch(e){message.value=e.message;}finally{busy.value=false;}
};}
const reload=take(load);
const post=(path,body)=>p.api(base.value+path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
watch(operation,()=>{person.value="";repId.value="";confirm.value="";});
watch([operation,person,repId],()=>{requestId.value=null;});
watch(employee,async flag=>{
 if(!flag||people.value!==null)return;
 try{people.value=(await p.api("/companies/"+p.company+"/people")).people;}
 catch(e){message.value=e.message;}
});
const send=take(async()=>{
 if(!state.value?.can_request||!menu.value.includes(operation.value)||change.value&&confirm.value!==phrase.value)return;
 if(!requestId.value)requestId.value=crypto.randomUUID();
 const data={request_id:requestId.value,operation:operation.value};
 if(employee.value){data.employee_id=Number(person.value);data.rep_employee_id=repId.value;}
 if(operation.value==="upsert_employer")data.rep_employer_id=repId.value;
 if(change.value)data.confirmation=confirm.value;
 const result=await post("/commands",data);
 confirm.value="";requestId.value=null;detail.value=null;await load();
 message.value="Solicitação "+result.id+" registrada. Aguarde confirmação do Conector.";
});
const open=take(async id=>{detail.value=await p.api(base.value+"/commands/"+id);review.value="";});
const acknowledge=take(async()=>{
 if(!detail.value)return;
 await post("/commands/"+detail.value.id+"/acknowledge",{reason:review.value});
 await load();detail.value=null;review.value="";
 message.value="Conferência local registrada sem repetir a operação anterior.";
});
onMounted(reload);
</script>
<template>
<section aria-label="Operações do REP">
 <h2>Operações do REP</h2>
 <p><strong>{{name}}</strong>. O Conector local verifica a autorização e o modelo antes de atender. Registrar não significa executar.</p>
 <button type="button" @click="reload" :disabled="busy">Atualizar operações</button>
 <template v-if="state">
 <p v-if="!state.enabled">Vincule o equipamento e habilite o receptor do estabelecimento antes de solicitar.</p>
 <p v-else-if="state.reported===null">O Conector não informou permissões recentes. A disponibilidade ainda não foi confirmada.</p>
 <p v-else>Operações anunciadas pelo Conector: {{state.reported.map(x=>ops[x]).join(" · ")||"nenhuma"}}.</p>
 <form v-if="state.enabled&&state.can_request&&menu.length" @submit.prevent="send">
  <label>Operação<select v-model="operation"><option v-for="x in menu" :key="x" :value="x">{{ops[x]}}</option></select></label>
  <label v-if="employee">Colaborador da empresa<select v-model="person" required><option value="">Selecione</option><option v-for="e in people||[]" :key="e.id" :value="e.id">{{e.name}} · #{{e.id}}</option></select></label>
  <label v-if="subject">Identificador exato no REP<input v-model="repId" inputmode="numeric" :pattern="employee?'[0-9]{1,12}':'[0-9]{1,14}'" :maxlength="employee?12:14" required></label>
  <p v-if="employee">Não é a chave interna do cadastro. Confira a matrícula em Exportação para REP antes de identificar um colaborador existente.</p>
  <template v-if="change">
   <p v-if="operation==='upsert_employee'">Somente novo cadastro confirmado; registro existente não é substituído. Senha, crachá e biometria permanecem locais.</p>
   <p v-if="operation==='remove_employee'">Remove somente no equipamento. O vínculo do Gestor e suas marcações não são excluídos. O Conector confere novamente nome e matrícula antes de remover.</p>
   <p v-if="operation==='upsert_employer'">Usa o documento e o nome no cadastro desta empresa. O Conector não substitui um empregador existente.</p>
   <p v-if="operation==='synchronize_clock'">O Conector usa a hora de sua instalação. Não é possível enviar uma data arbitrária pelo Gestor.</p>
   <label>Digite <code>{{phrase}}</code><input v-model="confirm" aria-label="Confirmação exata" maxlength="100" required autocomplete="off"></label>
  </template>
  <button class="primary" :disabled="busy||!operation||change&&confirm!==phrase">Registrar operação</button>
 </form>
 <h3>Histórico do equipamento</h3>
 <p v-if="!state.history.length">Nenhuma operação registrada.</p>
 <ul v-else><li v-for="x in state.history" :key="x.id">{{ops[x.operation]}} · {{labels[x.state]}} · {{x.created_at}} UTC
   <span v-if="x.reviewed_at"> · Revisada.</span>
   <button v-if="state.can_request" type="button" :disabled="busy" @click="open(x.id)">Ver resultado</button>
 </li></ul>
 <section v-if="detail" aria-label="Resultado do REP">
  <p>{{labels[detail.state]}} · {{ops[detail.operation]}}</p>
  <p v-if="detail.result?.online!==undefined">Conexão informada: {{detail.result.online?"online":"offline"}}.</p>
  <p v-if="detail.result?.employee">{{detail.result.employee.name}} · matrícula {{detail.result.employee.registration}} · ID {{detail.result.employee.id}}.</p>
  <p v-else-if="detail.result?.match===false">Os dados do REP não correspondem ao cadastro selecionado. Nenhum vínculo confirmado.</p>
  <p v-else-if="detail.result&&'employee' in detail.result">Não encontrado no equipamento.</p>
  <p v-if="detail.result?.employer">{{detail.result.employer.legal_name}} · ID {{detail.result.employer.id}}.</p>
  <p v-else-if="detail.result&&'employer' in detail.result">Nenhum empregador encontrado.</p>
  <form v-if="detail.state==='uncertain'&&state.can_mutate&&!detail.reviewed_at" @submit.prevent="acknowledge">
   <p>Confira o estado diretamente no equipamento. Não reenviamos gravações com resultado incerto.</p>
   <label>O que você conferiu?<input v-model.trim="review" minlength="10" maxlength="200" required></label>
   <button type="submit" :disabled="busy">Registrar conferência local</button>
  </form>
 </section>
 </template>
 <p role="status">{{message||(busy?"Consultando…":"")}}</p>
</section>
</template>
<style scoped>form{margin:.9rem 0}code,li{overflow-wrap:anywhere}li{margin:.35rem 0}h3{margin-top:1rem}</style>
