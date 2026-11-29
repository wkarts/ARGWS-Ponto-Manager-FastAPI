const assert=require("node:assert/strict");
module.exports=async function bridgeSmoke(page){
  const origin=new URL(page.url()).origin;
  function url(path){return origin+path;}
  async function admin(path,data,expect=200){
    const result=await page.request.post(url("/api/v1/admin"+path),{data});
    assert.equal(result.status(),expect,await result.text());
    return result.json();
  }
  const name="Empresa ponte sintética";
  const C=(await admin("/companies",{name},201)).id;
  const config=await page.request.get(url("/api/v1/admin/establishments"));
  const E=(await config.json()).establishments.find(e=>e.company_id===C);
  const key="00000000-0000-0000-0000-000000000909";
  const D=(await admin("/devices",{company_id:C,establishment_id:E.id,name:"REP B de bancada",timezone:"America/Bahia",connector_uuid:key},201)).id;
  await admin("/establishments/"+E.id+"/receiver/token",{});
  await page.reload();
  const company=page.locator("header.topbar select").first();
  await company.locator("option").filter({hasText:name}).waitFor({state:"attached"});
  await company.selectOption(String(C));
  await page.getByRole("button",{name:"Operações do REP",exact:true}).click();
  const section=page.getByRole("region",{name:"Operações do REP"});
  await section.getByRole("heading",{name:"Operações do REP"}).waitFor();
  await section.getByRole("combobox",{name:/^Operação/}).selectOption("synchronize_clock");
  const submit=section.getByRole("button",{name:"Registrar operação"});
  assert(await submit.isDisabled());
  await section.getByRole("textbox",{name:"Confirmação exata"}).fill("CONFIRMAR "+D+" synchronize_clock -");
  await submit.click();
  await section.getByText("Aguardando Conector",{exact:false}).waitFor();
  await page.setViewportSize({width:375,height:760});
  assert(await page.evaluate(()=>document.documentElement.scrollWidth===window.innerWidth));
  console.log("Bridge REP v2: confirmação, equipamento isolado, solicitação pendente e interface móvel.");
};
