// Runs only against the disposable browser QA database with the authenticated fixture.
const assert = require("node:assert/strict");
module.exports = async function checkSchedules(page) {
  await page.setViewportSize({width:1280,height:800});
  await page.getByRole("button",{name:"Cartão de ponto",exact:true}).click();
  await page.getByRole("button",{name:"Colaborador",exact:true}).click();
  await page.getByLabel("Nome completo").fill("Jornada sintética por dia");
  await page.getByLabel("Identificador no AFD").fill("011222333445");
  await page.getByLabel("Admissão").fill("2026-12-01");
  await page.getByRole("button",{name:"Salvar",exact:true}).click();
  await page.getByText("Cadastro salvo.",{exact:true}).waitFor();
  await page.getByRole("button",{name:"Jornadas e avisos",exact:true}).click();
  await page.getByLabel("Nome da regra").fill("Semana com folga de teste");
  await page.getByLabel("Válida a partir de").fill("2026-12-01");
  await page.getByLabel("Regime").selectOption("monthly_rest");
  await page.getByLabel("Dia das folgas").selectOption("2");
  await page.getByRole("button",{name:"Salvar vigência"}).click();
  await page.getByText("Registro salvo no vínculo.").waitFor();
  await page.getByText("Consultar vigências e aviso",{exact:true}).click();
  await page.getByText("2026-12-01 · Semana com folga de teste · Folga mensal",{exact:true}).click();
  await page.getByText("2 folga(s) · Terça · alternadas",{exact:true}).waitFor();
  await page.setViewportSize({width:375,height:760});
  assert(await page.evaluate(()=>document.documentElement.scrollWidth===window.innerWidth));
  if(process.env.PONTO_SMOKE_OUT)await page.screenshot({path:process.env.PONTO_SMOKE_OUT+"/jornadas-mobile.png"});
  await page.setViewportSize({width:1280,height:800});
  if(process.env.PONTO_SMOKE_OUT)await page.screenshot({path:process.env.PONTO_SMOKE_OUT+"/jornadas-desktop.png"});
  await page.getByRole("button",{name:"Aviso prévio",exact:true}).click();
  await page.getByLabel("Modalidade").selectOption("reduce_end");
  await page.getByLabel("Início",{exact:true}).fill("2026-12-23");
  await page.getByLabel("Término do vínculo previsto no aviso").fill("2026-12-31");
  await page.getByLabel("Cumprir até").fill("2026-12-28");
  await page.getByLabel("Fundamento do lançamento").fill("Conferência sintética");
  page.once("dialog",d=>d.accept());
  await page.getByRole("button",{name:"Registrar aviso",exact:true}).click();
  await page.getByText("O aviso registrado está disponível",{exact:false}).waitFor();
  await page.getByRole("button",{name:"Cartão",exact:true}).click();
  await page.getByLabel("Competência").fill("2026-12");
  await page.getByText("Folga mensal alternada",{exact:true}).first().waitFor();
  await page.getByText("Aviso prévio: redução de 2 horas",{exact:false}).first().waitFor();
};

module.exports.overnight = async function checkOvernight(page) {
  await page.setViewportSize({width:1280,height:800});
  await page.getByRole("button",{name:"Cartão de ponto",exact:true}).click();
  await page.getByRole("button",{name:"Colaborador",exact:true}).click();
  await page.getByLabel("Nome completo").fill("Virada sintética");
  await page.getByLabel("Identificador no AFD").fill("017777777775");
  await page.getByLabel("Admissão").fill("2026-10-31");
  await page.getByRole("button",{name:"Salvar",exact:true}).click();
  await page.getByText("Cadastro salvo.",{exact:true}).waitFor();
  await page.getByRole("button",{name:"Jornadas e avisos",exact:true}).click();
  await page.getByLabel("Nome da regra").fill("Sábado à noite");
  await page.getByLabel("Válida a partir de").fill("2026-10-31");
  await page.getByLabel("Regime",{exact:true}).selectOption("overnight");
  for(const day of ["Segunda","Terça","Quarta","Quinta","Sexta"]) await page.getByLabel(day,{exact:true}).uncheck();
  await page.getByLabel("Sábado",{exact:true}).check();
  await page.getByRole("button",{name:"Remover 2º período"}).click();
  await page.getByLabel("Sábado entrada 1",{exact:true}).fill("22:00");
  await page.getByLabel("Sábado saída 1",{exact:true}).fill("06:00");
  await page.getByLabel("Sábado dia do horário 2").selectOption("1");
  await page.getByRole("button",{name:"Salvar vigência"}).click();
  await page.getByText("Registro salvo no vínculo.").waitFor();
  const seed=await page.request.post(new URL("/api/v1/devices/1/afd",page.url()).href,{
    data:Buffer.from("0000950013311020262200017777777775\r\n0000950023011120260600017777777775\r\n"),
    headers:{"Content-Type":"application/octet-stream","X-AFD-Filename":"virada-teste.txt"}
  });
  assert.equal(seed.status(),201,await seed.text());
  await page.getByRole("button",{name:"Cartão",exact:true}).click();
  await page.getByLabel("Competência").fill("2026-10");
  const row = page.getByRole("row").filter({hasText:"2026-11-01 06:00"});
  await row.getByText("Turno com virada",{exact:true}).waitFor();
  assert.match(await row.textContent(),/2026-10-31.*8:00.*8:00.*0:00/);
  if(process.env.PONTO_SMOKE_OUT)await row.screenshot({path:process.env.PONTO_SMOKE_OUT+"/jornadas-virada-cartao.png"});
  await page.setViewportSize({width:375,height:760});
  await row.scrollIntoViewIfNeeded();
  assert(await page.evaluate(()=>document.documentElement.scrollWidth===window.innerWidth));
  if(process.env.PONTO_SMOKE_OUT)await page.screenshot({path:process.env.PONTO_SMOKE_OUT+"/jornadas-virada-mobile.png"});
};
