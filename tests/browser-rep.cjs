const assert = require("node:assert/strict");
const { readFile } = require("node:fs/promises");

// Expects the main synthetic browser scenario's company and collaborator.
module.exports = async function checkRep(page) {
  await page.getByRole("button",{name:"Exportação para REP",exact:true}).click();
  const company=page.getByRole("region",{name:"Cadastro da empresa para REP"});
  await company.getByLabel("CPF ou CNPJ da empresa").fill("12.345.678/0001-90");
  await company.getByLabel("Município").fill("São Paulo");
  await company.getByLabel("UF",{exact:true}).fill("SP");
  await company.getByRole("button",{name:"Salvar dados da empresa",exact:true}).click();
  await page.getByText("Cadastro REP da empresa salvo.",{exact:true}).waitFor();
  const emp=page.getByRole("region",{name:"Cadastro de colaboradores para REP"});
  await emp.getByLabel("Colaborador",{exact:true}).selectOption({label:"Colaboradora de teste · Sem cadastro REP"});
  await emp.getByLabel("CPF do colaborador").fill("100.100.100-01");
  await emp.getByLabel("PIS do colaborador").fill("200.20020.20-8");
  await emp.getByLabel("Matrícula para REP").fill("009");
  await emp.getByLabel("Incluir nos arquivos REP").check();
  await emp.getByRole("button",{name:"Salvar dados do colaborador"}).click();
  await page.getByText("Cadastro REP do colaborador salvo.",{exact:true}).waitFor();
  const generation=page.getByRole("region",{name:"Gerar TXT",exact:true});
  await generation.getByLabel("Data de referência dos vínculos").fill("2026-11-23");
  const wait=page.waitForEvent("download");
  await generation.getByRole("button",{name:"Baixar TXT de colaboradores"}).click();
  const download=await wait;
  assert.equal(download.suggestedFilename(),"rep_colaboraador.txt");
  assert.deepEqual(await readFile(await download.path()),Buffer.from("\n\n1+1+I[010010010001[Colaboradora de teste[1[1[009","utf8"));
  await page.getByText(/TXT gerado: rep_colaboraador.txt/).waitFor();
  const layout=await page.evaluate(()=>({
    width:innerWidth, scrollWidth:document.documentElement.scrollWidth,
    overflow:[...document.querySelectorAll("body *")].filter(e=>e.getBoundingClientRect().right>innerWidth+1)
      .slice(0,10).map(e=>[e.tagName,e.getAttribute("aria-label")||e.className,Math.round(e.getBoundingClientRect().right)])
  }));
  assert.equal(layout.scrollWidth,layout.width,JSON.stringify(layout));
};
