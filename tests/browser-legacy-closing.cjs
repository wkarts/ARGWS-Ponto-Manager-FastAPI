const assert = require("node:assert/strict");
const { createHash } = require("node:crypto");
const { readFile } = require("node:fs/promises");

module.exports = async function checkLegacyClosing(page, expectedSha, auditSha) {
  await page.getByRole("button",{name:"Relatórios",exact:true}).click();
  await page.getByLabel("Competência",{exact:true}).fill("2025-11");
  await page.getByRole("button",{name:"Histórico do desktop",exact:true}).click();
  const section=page.getByRole("region",{name:"Histórico do desktop",exact:true});
  await section.getByRole("rowheader",{name:"Pessoa sintética",exact:true}).waitFor();
  await section.getByText("Retratos arquivados",{exact:false}).waitFor();
  const save=async (name,hash)=>{
    const waiting=page.waitForEvent("download");
    await section.getByRole("link",{name,exact:true}).click();
    const file=await waiting;
    assert(file.suggestedFilename().endsWith(".json"));
    assert.equal(createHash("sha256").update(await readFile(await file.path())).digest("hex"),hash);
  };
  await save("Baixar retrato JSON",expectedSha);
  await section.getByRole("button",{name:"Conferir trilha",exact:true}).click();
  await section.getByRole("heading",{name:"Trilha preservada do retrato #1"}).waitFor();
  await save("Baixar evento #90",auditSha);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),375);
};
