const assert = require("node:assert/strict");

// Run with the isolated synthetic browser database with no access to a real Connector.
module.exports = async function checkEstablishments(page) {
  const origin = new URL(page.url()).origin;
  const api = path => origin+"/api/v1"+path;
  const companyA="Empresa de teste";
  const first="Filial A de bancada", second="Filial B de bancada";
  const tokens=[];
  await page.getByRole("button",{name:"Configuração",exact:true}).click();
  await page.getByRole("button",{name:"Estabelecimentos",exact:true}).click();
  const panel=page.getByRole("region",{name:"Estabelecimentos e Conector"});
  const company=panel.getByLabel("Empresa dos estabelecimentos",{exact:true});
  const site=panel.getByLabel("Estabelecimento para configurar",{exact:true});
  const companyB=(await company.locator("option").filter({hasText:/^Segunda empresa de bancada/}).textContent()).trim();
  await page.setViewportSize({width:375,height:760});
  for(const [org,name] of [[companyA,first],[companyB,second]]){
    await company.selectOption({label:org});
    const disclose=panel.getByText("Nova filial",{exact:true});
    if(!await panel.getByLabel("Nome da filial").isVisible())await disclose.click();
    await panel.getByLabel("Nome da filial").fill(name);
    await panel.getByRole("button",{name:"Cadastrar filial"}).click();
    await panel.getByText("Filial cadastrada.",{exact:true}).waitFor();
    await site.locator("option").filter({hasText:"Filial: "+name}).waitFor({state:"attached"});
    await site.selectOption({label:"Filial: "+name});
    await panel.getByText("Sem credencial ativa",{exact:true}).waitFor();
    assert.equal(await panel.getByLabel("URL de recepção do Gestor").inputValue(),api("/ponto-manager/conector/afd"));
    await panel.getByRole("button",{name:"Gerar token de recepção",exact:true}).click();
    await panel.getByText("Recepção habilitada",{exact:true}).waitFor();
    const secret=panel.getByLabel("Token recém-emitido");
    assert.equal(await secret.getAttribute("type"),"password");
    assert((await secret.inputValue()).length>=24);
    tokens.push(await secret.inputValue());
    await panel.getByRole("button",{name:"Mostrar token",exact:true}).click();
    assert.equal(await secret.getAttribute("type"),"text");
    await panel.getByRole("button",{name:"Fechar exibição do token",exact:true}).click();
    assert.equal(await secret.count(),0);
  }
  assert.notEqual(tokens[0],tokens[1]);
  const configured=await page.request.get(api("/admin/establishments"));
  assert(configured.ok(),await configured.text());
  const snapshot=await configured.json();
  const a=snapshot.establishments.find(x=>x.name===first), b=snapshot.establishments.find(x=>x.name===second);
  assert(a&&b&&a.company_id!==b.company_id);
  assert(a.receiver_configured&&b.receiver_configured);
  assert.equal(snapshot.establishments.filter(x=>x.is_headquarters).length,2);
  const publicConfig=await configured.text();
  assert(tokens.every(token=>!publicConfig.includes(token)));

  const pass="Senha-ficticia-do-teste-001";
  for(const username of ["branch.reader","branch.operator"]){
    const add=await page.request.post(api("/admin/users"),{data:{username,password:pass}});
    assert(add.ok(),await add.text());
  }
  // Refresh the new account choices, then grant each role through the actual admin page.
  await page.getByRole("button",{name:"Marcações",exact:true}).click();
  await page.getByRole("button",{name:"Configuração",exact:true}).click();
  await page.getByRole("button",{name:"Estabelecimentos",exact:true}).click();
  await company.selectOption({label:companyA});
  await site.selectOption({label:"Filial: "+first});
  for(const [username,role,label] of [["branch.reader","viewer","Leitor"],["branch.operator","operator","Operador"]]){
    await panel.getByLabel("Usuário do estabelecimento",{exact:true}).selectOption(username);
    await panel.getByLabel("Permissão no estabelecimento",{exact:true}).selectOption(role);
    await panel.getByRole("button",{name:"Salvar acesso ao estabelecimento",exact:true}).click();
    await panel.getByText(username+" · "+label,{exact:true}).waitFor();
  }

  await page.getByRole("button",{name:"Equipamentos",exact:true}).click();
  for(const [org,name] of [[companyA,first],[companyB,second]]){
    await page.getByLabel("Empresa do REP").selectOption({label:org});
    await page.getByLabel("Estabelecimento do REP").selectOption({label:"Filial: "+name});
    await page.getByLabel("Nome do equipamento").fill("REP "+name);
    await page.getByRole("button",{name:"Cadastrar equipamento",exact:true}).click();
    await page.getByText("Configuração salva.",{exact:true}).waitFor();
  }

  let deviceA;
  for(const [username,canWrite] of [["branch.reader",false],["branch.operator",true]]){
    const headers={Authorization:"Basic "+Buffer.from(username+":"+pass).toString("base64")};
    const get=path=>page.request.get(api(path),{headers});
    const getSites=await get("/companies/"+a.company_id+"/establishments");
    assert(getSites.ok(),await getSites.text());
    const visible=await getSites.json();
    assert.equal(visible.whole_company,false);
    assert.deepEqual(visible.establishments.map(x=>x.id),[a.id]);
    const getOther=await get("/companies/"+b.company_id+"/establishments");
    assert.equal(getOther.status(),404);
    const devices=await get("/companies/"+a.company_id+"/devices?establishment_id="+a.id);
    assert(devices.ok(),await devices.text());
    const rows=await devices.json();
    assert.equal(rows.length,1);
    assert.equal(rows[0].name,"REP "+first);
    deviceA=rows[0].id;
    assert.equal(rows[0].can_write,canWrite);
    assert.equal(Boolean(rows[0].paired),false);
    assert.equal((await get("/companies/"+a.company_id+"/devices?establishment_id="+b.id)).status(),404);
  }

  await page.getByRole("button",{name:"Estabelecimentos",exact:true}).click();
  await company.selectOption({label:companyA});
  await site.selectOption({label:"Filial: "+first});
  page.once("dialog",dialog=>dialog.accept());
  await panel.getByRole("button",{name:"Renovar token de recepção",exact:true}).click();
  const renewed=panel.getByLabel("Token recém-emitido");
  await renewed.waitFor();
  assert.notEqual(await renewed.inputValue(),tokens[0]);
  await panel.getByRole("button",{name:"Fechar exibição do token",exact:true}).click();
  page.once("dialog",dialog=>dialog.accept());
  await panel.getByRole("button",{name:"Revogar token de recepção",exact:true}).click();
  await panel.getByText("Sem credencial ativa",{exact:true}).waitFor();
  const switched=await page.request.get(api("/admin/establishments")).then(r=>r.json());
  assert.equal(Boolean(switched.establishments.find(x=>x.id===a.id).receiver_enabled),false);
  assert.equal(Boolean(switched.establishments.find(x=>x.id===b.id).receiver_enabled),true);
  for(const [username,status] of [["branch.reader",404],["branch.operator",201]]){
    const afd=await page.request.post(api("/devices/"+deviceA+"/afd"),{headers:{
      Authorization:"Basic "+Buffer.from(username+":"+pass).toString("base64"),
      "Content-Type":"application/octet-stream","X-AFD-Filename":"sintetico.txt"
    },data:Buffer.from("0000000013291120260815012345678901\r\n")});
    assert.equal(afd.status(),status,await afd.text());
  }
  assert(await page.evaluate(()=>document.documentElement.scrollWidth===window.innerWidth));
  const reader=await page.context().browser().newContext({
    extraHTTPHeaders:{Authorization:"Basic "+Buffer.from("branch.reader:"+pass).toString("base64")}, viewport:{width:375,height:760}
  });
  try{
    const restricted=await reader.newPage();
    restricted.setDefaultTimeout(8000);
    await restricted.goto(origin);
    const units=restricted.getByLabel("Estabelecimento ativo",{exact:true});
    await units.locator("option").filter({hasText:first}).waitFor({state:"attached"});
    assert.deepEqual(await units.locator("option").allTextContents(),["Filial · "+first]);
    const equipment=restricted.getByRole("combobox",{name:/^Equipamento/});
    await equipment.locator("option").filter({hasText:"REP "+first}).waitFor({state:"attached"});
    assert.deepEqual(await equipment.locator("option").allTextContents(),["REP "+first]);
    assert.equal(await restricted.getByRole("button",{name:"Configuração",exact:true}).count(),0);
    assert.equal(await restricted.getByRole("button",{name:"Cartão de ponto",exact:true}).count(),0);
    assert(await restricted.evaluate(()=>document.documentElement.scrollWidth===window.innerWidth));
  }finally{await reader.close();}
  console.log("Estabelecimentos: dois receptores independentes, emissão/rotação/revogação mascaradas, estação por filial e escopos comprovados.");
};
