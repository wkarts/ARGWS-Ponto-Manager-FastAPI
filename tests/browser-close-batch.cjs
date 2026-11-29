const assert=require("node:assert/strict");
module.exports=async function closeBulk(page){
  await page.setViewportSize({width:375,height:760});
  await page.getByRole("button",{name:"Relatórios",exact:true}).click();
  await page.getByLabel("Competência",{exact:true}).fill("2026-10");
  await page.getByRole("button",{name:"Fechamento em lote",exact:true}).click();
  await page.getByRole("checkbox",{name:"Virada sintética",exact:true}).check();
  await page.getByRole("checkbox",{name:"Plantão sintético",exact:true}).check();
  await page.getByRole("button",{name:"Conferir lote",exact:true}).click();
  await page.getByRole("button",{name:"Confirmar fechamento do lote",exact:true}).waitFor();
  assert.equal(await page.getByRole("cell",{name:"Pronto",exact:true}).count(),2);
  assert(await page.evaluate(()=>document.documentElement.scrollWidth===window.innerWidth));
  page.once("dialog",d=>d.accept());
  await page.getByRole("button",{name:"Confirmar fechamento do lote",exact:true}).click();
  await page.getByText("2 novo(s) fechamento(s).",{exact:false}).waitFor();
  assert.equal(await page.getByRole("cell",{name:"Fechado",exact:true}).count(),2);
};
