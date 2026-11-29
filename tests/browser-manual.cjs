const assert = require("node:assert/strict");
// Expects browser.cjs's synthetic employee and company, on an open desktop/mobile page.
module.exports = async function checkManual(page) {
  await page.getByRole("button",{name:"Cartão de ponto",exact:true}).click();
  await page.getByLabel("Competência",{exact:true}).fill("2026-12");
  await page.getByRole("button",{name:"Ajustes de marcações",exact:true}).click();
  const manual=page.getByRole("region",{name:"Ajustes de marcações"});
  await manual.getByLabel("Consultar dia").fill("2026-12-02");
  await manual.getByRole("heading",{name:"Batidas de 2026-12-02",exact:true}).waitFor();
  for (const hm of ["08:00","17:00"]){
    await manual.getByLabel("Horário local").fill(hm);
    await manual.getByLabel("Fuso horário (IANA)",{exact:true}).fill("America/Bahia");
    await manual.getByLabel("Justificativa",{exact:true}).fill("Conferência sintética "+hm);
    await manual.getByRole("button",{name:"Adicionar à lista"}).click();
  }
  await manual.getByRole("heading",{name:"Conferir lote (2/100)"}).waitFor();
  await manual.getByRole("button",{name:"Aplicar lote"}).click();
  await manual.getByText(/Lote #\d+ aplicado: 2 alteração/).waitFor();
  assert(await page.evaluate(()=>document.documentElement.scrollWidth===innerWidth));
  await page.getByRole("button",{name:"Cartão",exact:true}).click();
  const row=page.getByRole("row").filter({has:page.getByRole("cell",{name:"2026-12-02",exact:true})});
  await row.getByText("08:00 (manual) · 17:00 (manual)",{exact:true}).waitFor();
  await page.getByRole("button",{name:"Ajustes de marcações",exact:true}).click();
  await manual.getByLabel("Consultar dia").fill("2026-12-02");
  await manual.getByRole("heading",{name:"Batidas de 2026-12-02",exact:true}).waitFor();
  await manual.getByLabel("Operação",{exact:true}).selectOption("void");
  await manual.getByLabel("Batida do dia",{exact:true}).selectOption({index:1});
  await manual.getByLabel("Justificativa",{exact:true}).fill("Anulação sintética justificada");
  await manual.getByRole("button",{name:"Adicionar à lista"}).click();
  await manual.getByRole("button",{name:"Aplicar lote"}).click();
  await manual.getByText(/Lote #\d+ aplicado: 1 alteração/).waitFor();
  await manual.locator("details summary").first().click();
  await manual.getByText(/Anular manual · 2026-12-02 08:00 · Manual #\d+ · Anulação sintética justificada/).waitFor();
};
