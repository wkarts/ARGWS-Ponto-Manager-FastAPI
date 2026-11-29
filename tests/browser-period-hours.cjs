const assert = require("node:assert/strict");
module.exports=async page=>{
  await page.setViewportSize({width:375,height:760});
  await page.getByRole("button",{name:"Relatórios",exact:true}).click();
  await page.getByRole("button",{name:"Horas por período",exact:true}).click();
  const section=page.getByRole("region",{name:"Horas por período",exact:true});
  await section.getByLabel("Início do período").fill("2026-11-30");
  await section.getByLabel("Fim do período").fill("2026-12-01");
  await section.getByRole("button",{name:"Consultar período"}).click();
  await section.getByText("2026-11-30 a 2026-12-01",{exact:false}).waitFor();
  await section.getByRole("rowheader",{name:"Colaboradora de teste"}).waitFor();
  const href=await section.getByRole("link",{name:"Baixar CSV do período"}).getAttribute("href");
  const result=await page.request.get(new URL(href,page.url()).href);
  assert.equal(result.status(),200);
  assert((await result.text()).includes("Cartão atual (conferência)"));
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),375);
  await page.setViewportSize({width:1280,height:800});
  console.log("Relatório de horas: virada de competência, CSV e mobile aprovados.");
};
