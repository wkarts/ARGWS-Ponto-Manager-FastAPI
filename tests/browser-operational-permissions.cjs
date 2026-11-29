const assert=require("node:assert/strict");
module.exports=async page=>{
 const origin=new URL(page.url()).origin;
 const api=path=>origin+"/api/v1"+path;
 const user="profile.operator",password="Senha-da-bancada-123456";
 for(const [path,data] of [["/admin/users",{username:user,password}],["/admin/grants",{username:user,company_id:1,role:"operator"}]]){
   const r=await page.request.post(api(path),{data});assert(r.ok(),await r.text());
 }
 const list=await (await page.request.get(api("/admin/establishments"))).json();
 const matrix=list.establishments.find(s=>s.company_id===1&&s.is_headquarters);
 assert(matrix);
 const grant=await page.request.post(api("/admin/establishments/"+matrix.id+"/grants"),{data:{username:user,role:"operator"}});
 assert(grant.ok(),await grant.text());
 await page.getByRole("button",{name:"Marcações",exact:true}).click();
 await page.getByRole("button",{name:"Configuração",exact:true}).click();
 await page.getByRole("button",{name:"Permissões operacionais",exact:true}).click();
 const policy=page.getByRole("region",{name:"Permissões operacionais da empresa"});
 await policy.getByLabel("Usuário da política").selectOption(user);
 await policy.getByLabel("Empresa da política").selectOption({label:"Empresa de teste"});
 await policy.getByLabel("Modo de acesso").selectOption("custom");
 await policy.getByLabel("Revisar marcações, ajustar e lançar ocorrências").uncheck();
 await policy.getByLabel("Confirmar fechamentos individuais e em lote").uncheck();
 await policy.getByRole("button",{name:"Salvar política operacional"}).click();
 await page.getByText("Configuração salva.",{exact:true}).waitFor();
 await policy.getByText(user+" · Empresa de teste",{exact:true}).waitFor();

 const ctx=await page.context().browser().newContext({viewport:{width:375,height:760},
    extraHTTPHeaders:{Authorization:"Basic "+Buffer.from(user+":"+password).toString("base64")}});
 try{
  const limited=await ctx.newPage();
  await limited.goto(origin);
  await limited.getByRole("heading",{name:"Marcações e coletas"}).waitFor();
  await limited.getByRole("row").nth(1).waitFor();
  assert.equal(await limited.getByRole("button",{name:"Considerar",exact:true}).count(),0);
  assert.equal(await limited.getByRole("button",{name:"Desconsiderar",exact:true}).count(),0);
  await limited.getByRole("button",{name:"Arquivos AFD",exact:true}).click();
  await limited.getByLabel("Arquivo AFD original").waitFor();
  await limited.getByRole("button",{name:"Cartão de ponto",exact:true}).click();
  await limited.getByLabel("Competência",{exact:true}).fill("2026-10");
  await limited.getByText("Prévia atual de conferência",{exact:false}).waitFor();
  assert.equal(await limited.getByRole("button",{name:"Fechar conferência",exact:true}).count(),0);
  assert.equal(await limited.getByRole("button",{name:"Ausência / férias",exact:true}).count(),0);
  await limited.getByRole("button",{name:"Ajustes de marcações",exact:true}).click();
  await limited.getByRole("heading",{name:/Histórico de lotes/}).waitFor();
  assert.equal(await limited.getByRole("button",{name:"Adicionar à lista",exact:true}).count(),0);
  await limited.getByRole("button",{name:"Grade mensal",exact:true}).click();
  await limited.getByRole("button",{name:"Atualizar grade",exact:true}).waitFor();
  assert.equal(await limited.getByRole("button",{name:"Aplicar ajustes da grade",exact:true}).count(),0);
  assert.equal(await limited.evaluate(()=>document.documentElement.scrollWidth),375);
 }finally{await ctx.close();}
 console.log("Permissões operacionais: configuração admin e operador de recepção sem revisão, tratamento ou fechamento comprovados no Chromium móvel.");
};
