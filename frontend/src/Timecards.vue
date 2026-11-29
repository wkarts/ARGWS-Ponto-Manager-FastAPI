<script setup>
import { computed,ref,onMounted,watch } from "vue";
import Schedules from "./Schedules.vue";
import TimeBank from "./TimeBank.vue";
import BankBatch from "./BankBatch.vue";
import Manual from "./Manual.vue";
import Allowances from "./Allowances.vue";
const p=defineProps({company:Number,api:Function}), list=ref([]), id=ref(""), edit=ref(false),data=ref(null), snapshot=ref(null), status=ref(""), busy=ref(false);
const now=new Date(), ym=ref(now.getFullYear()+"-"+String(now.getMonth()+1).padStart(2,"0"));
const tab=ref("card"), fields=ref({name:"",identifier:"",admitted:"",effective:"",jname:"",times:"08:00,12:00,13:00,17:00",week:[1,2,3,4,5],tIn:5,tOut:5,hday:"",hname:"",kind:"justified",start:"",end:"",reason:""});
const operation=ref({});
const canTreat=computed(()=>operation.value["tratamentos:manage"]===true);
const canClose=computed(()=>data.value?.can_close===true);
const base="/companies/"+p.company;
const url=()=>base+"/people/"+id.value;
let epoch=0;
const fmt=(v)=> (v<0?"−":"")+Math.floor(Math.abs(v)/60)+":"+String(Math.abs(v)%60).padStart(2,"0");
const send=(path,body)=>p.api(path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
function safe(fn){return async(...a)=>{if(busy.value)return;busy.value=true;status.value="";try{await fn(...a);}catch(e){status.value=e.message;}finally{busy.value=false;}};}
async function fetchList(){const res=await p.api(base+"/people");list.value=res.people;edit.value=res.can_write;operation.value=res.operational_permissions??{};if(!id.value)id.value=list.value[0]?.id||"";}
async function load(){const seq=++epoch;data.value=null;snapshot.value=null;if(!id.value||!ym.value)return;const result=await p.api(url()+"/card?month="+encodeURIComponent(ym.value));if(seq===epoch)data.value=result;}
watch([id,ym],()=>{load().catch(e=>status.value=e.message);});
onMounted(()=>fetchList().catch(e=>status.value=e.message));
const save=safe(async()=>{
 const f=fields.value;switch(tab.value){
 case "person":{const r=await send(base+"/people",{name:f.name,admitted:f.admitted,identifier:f.identifier});await fetchList();id.value=r.id;break;}
 case "schedule":{const times=f.times.split(",").map(t=>t.trim());await send(url()+"/schedules",{name:f.jname,effective:f.effective,tolerance_in:f.tIn,tolerance_out:f.tOut,days:f.week.map(weekday=>({weekday,times}))});break;}
 case "holiday": await send(base+"/holidays",{day:f.hday,name:f.hname});break;
 case "absence":if(!canTreat.value)return;await send(url()+"/absences",{start:f.start,end:f.end,kind:f.kind,reason:f.reason});break;
 }tab.value="card";await load();status.value="Cadastro salvo.";
});
const close=safe(async()=>{if(!canClose.value||!confirm("Fechar e preservar esta versão para conferência? O documento é imutável."))return;await send(url()+"/close",{month:ym.value,expected_hash:data.value.sha256});await load();status.value="Fechamento de conferência salvo.";});
const original=safe(async()=>{const target=url(),key=data.value.closing.id;const r=await p.api(target+"/closings/"+key);if(url()===target && data.value?.closing?.id===key)snapshot.value=r;});
function markText(x){return (x.local_day?x.local_day+" ":"")+x.time+(x.source==="manual"?" (manual)":"")}
function printDoc(){window.print()}
</script>
<template>
<span class="eyebrow">TRATAMENTO · CONFERÊNCIA</span><h1>Cartão de ponto</h1><p>Confira as horas previstas, trabalhadas e as pendências antes de fechar o mês de cada colaborador.</p>
<section class="scope print-hide"><label>Colaborador<select v-model="id"><option v-if="!list.length" value="">Nenhum cadastro</option><option v-for="e in list" :key="e.id" :value="e.id">{{e.name}}</option></select></label>
<label>Competência<input v-model="ym" type="month" required></label></section>
<div class="cardtabs print-hide"><button v-for="[k,t] in [['card','Cartão'],['bank','Banco de horas'],['bank-batch','Banco por seleção'],['manual','Ajustes de marcações'],['rules','Jornadas e avisos'],...(edit?[['person','Colaborador'],['schedule','Jornada fixa'],['holiday','Feriado']]:[]),...(canTreat?[['absence','Ausência / férias']]:[])]" :disabled="busy||(!id && ['bank','manual','schedule','absence','rules'].includes(k))" :aria-pressed="tab===k" @click="tab=k">{{t}}</button></div>
<p role="status">{{status}}</p>
<div class="content"><TimeBank v-if="tab==='bank' && id && ym" :key="id+'-'+ym" :endpoint="url()+'/time-bank'" :month="ym" :api="p.api" :editable="edit" />
<BankBatch v-else-if="tab==='bank-batch' && ym" :key="p.company+'-'+ym" :company="p.company" :month="ym" :people="list" :api="p.api" :editable="edit" />
<Manual v-else-if="tab==='manual' && id && ym" :key="p.company+'-'+id+'-'+ym" :endpoint="url()" :month="ym" :api="p.api" :employee-name="list.find(x=>x.id===id)?.name" :editable="canTreat" @changed="load().catch(e=>status=e.message)" />
<Schedules v-else-if="tab==='rules' && id" :key="p.company+'-'+id" :endpoint="url()" :api="p.api" :editable="edit" @changed="load().catch(e=>status=e.message)"/>
<form v-else-if="(edit && ['person','schedule','holiday'].includes(tab)) || (canTreat && tab==='absence')" @submit.prevent="save">
<template v-if="tab==='person'"><label>Nome completo<input v-model="fields.name" required maxlength="120"></label><label>Identificador no AFD<input v-model="fields.identifier" required pattern="[0-9]{11,12}" inputmode="numeric"></label><label>Admissão<input type="date" v-model="fields.admitted" required></label></template>
<template v-if="tab==='schedule'"><label>Nome da jornada<input v-model="fields.jname" required></label><label>Início da vigência<input type="date" v-model="fields.effective" required></label><label>Pares diurnos separados por vírgula<input v-model="fields.times" required></label><fieldset><legend>Dias com a mesma jornada</legend><label v-for="(w,i) in ['Seg','Ter','Qua','Qui','Sex','Sáb','Dom']"><input type="checkbox" v-model="fields.week" :value="i+1">{{w}}</label></fieldset><label>Tolerância de entrada (min)<input type="number" min="0" max="120" v-model.number="fields.tIn"></label><label>Tolerância de saída (min)<input type="number" min="0" max="120" v-model.number="fields.tOut"></label></template>
<template v-if="tab==='holiday'"><label>Nome do feriado da empresa<input v-model="fields.hname" required></label><label>Data<input type="date" v-model="fields.hday" required></label></template>
<template v-if="tab==='absence'"><label>Ocorrência<select v-model="fields.kind"><option value="justified">Ausência justificada</option><option value="vacation">Férias</option></select></label><label>De<input type="date" v-model="fields.start" required></label><label>Até (inclusive)<input type="date" v-model="fields.end" required></label><label>Motivo<input v-model="fields.reason" required maxlength="120"></label></template>
<button class="primary" :disabled="busy">Salvar</button></form>
<template v-else-if="tab==='card' && data"><header><span class="eyebrow">{{(snapshot||data).card.company}} · {{ym}}</span><h2>{{(snapshot||data).card.employee}}</h2><p>{{(snapshot||data).card.scope.replace(/^Conferência · /,'').replace(/^j/,'J')}} · {{snapshot?'Versão fechada de conferência':'Prévia atual de conferência'}}</p></header>
<p><strong>{{fmt((snapshot||data).card.totals.worked)}}</strong> trabalhadas · {{fmt((snapshot||data).card.totals.expected)}} previstas · Saldo {{fmt((snapshot||data).card.totals.balance)}}</p>
<p v-if="data.closing && data.sha256!==data.closing.sha256" role="alert">A prévia atual difere do fechamento preservado.</p>
<div class="cardtabs print-hide"><button v-if="canClose && !data.closing" :disabled="busy||!!data.card.issues.length||!data.card.days.length" class="primary" @click="close">Fechar conferência</button><button v-if="data.closing && !snapshot" @click="original">Ver versão fechada</button><button v-if="snapshot" @click="snapshot=null">Ver prévia atual</button><a v-if="data.closing" :href="'/api/v1'+url()+'/closings/'+data.closing.id+'/csv'">Baixar CSV fechado</a><button @click="printDoc">Imprimir cartão exibido</button></div>
<div class="table"><table><thead><tr><th>Data</th><th>Regra</th><th>Batidas</th><th>Previsto</th><th>Trabalho</th><th>Saldo</th><th>Pendência</th></tr></thead><tbody><tr v-for="r in (snapshot||data).card.days" :key="r.day"><td>{{r.day}}</td><td>{{r.label}}<small v-if="r.notice_credit"> · Abono de aviso: {{fmt(r.notice_credit)}}</small><small v-if="r.allowance"> · {{r.allowance.state==='applied'?'Abono aplicado: '+fmt(r.allowance.applied_minutes):r.allowance.state==='blocked'?'Abono não aplicado: revise as ocorrências':'Abono sem déficit'}}</small></td><td>{{r.punches.map(markText).join(" · ")||"—"}}</td><td>{{fmt(r.expected)}}</td><td>{{fmt(r.worked)}}</td><td>{{fmt(r.balance)}}</td><td>{{r.issues.join("; ")||"—"}}<small v-if="r.unassigned_punches?.length"> · Sem atribuição: {{r.unassigned_punches.map(markText).join(" · ")}}</small></td></tr></tbody></table></div>
</template><p v-else>Selecione um colaborador e a competência para consultar o cartão.</p>
<Allowances v-if="tab==='absence' && id && ym" :key="p.company+'-'+id+'-'+ym" :endpoint="url()" :month="ym" :api="p.api" :editable="canTreat" @changed="load().catch(e=>status=e.message)" />
</div>
</template>
