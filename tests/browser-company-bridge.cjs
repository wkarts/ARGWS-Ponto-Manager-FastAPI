const assert=require("node:assert/strict");

module.exports=async function companyBridgeSmoke(page){
  const select=page.locator("header.topbar select").first();
  await select.selectOption("1");
  await page.getByRole("button",{name:"API / Integrações",exact:true}).click();
  const bridge=page.getByRole("region",{name:"API / Integrações"});
  await bridge.getByRole("heading",{name:"Bridge do Ponto Manager"}).waitFor();
  await bridge.getByRole("button",{name:"Gerar credencial",exact:true}).click();
  await bridge.getByRole("button",{name:"Confirmar emissão",exact:true}).click();
  const secret=bridge.getByLabel("Credencial exibida somente agora");
  await secret.waitFor();
  assert.match(await secret.inputValue(),/^pmc_[A-Za-z0-9_-]{43}$/);
  await page.getByRole("button",{name:"Coletas",exact:true}).click();
  await page.getByText("Recepção automática: Bridge da empresa habilitado.").waitFor();
  await page.getByRole("button",{name:"API / Integrações",exact:true}).click();
  await bridge.getByRole("button",{name:"Revogar credencial",exact:true}).waitFor();
  assert.equal(await secret.count(),0,"Credencial deve sumir após navegar");
  await page.setViewportSize({width:375,height:760});
  assert(await page.evaluate(()=>document.documentElement.scrollWidth===window.innerWidth));
  await bridge.getByRole("button",{name:"Revogar credencial",exact:true}).click();
  await bridge.getByRole("button",{name:"Confirmar revogação",exact:true}).click();
  await bridge.getByText("Credencial revogada.",{exact:true}).waitFor();
  await page.setViewportSize({width:1280,height:800});
  console.log("Bridge empresa v3: emissão/revogação, não persistência visual do segredo e layout móvel.");
};
