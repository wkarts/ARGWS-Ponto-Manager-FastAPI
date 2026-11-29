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
  await page.getByText("Carga nominal por dia (opcional)",{exact:true}).click();
  await page.getByLabel("Segunda · Minutos previstos").fill("420");
  await page.getByRole("button",{name:"Salvar vigência"}).click();
  await page.getByText("Registro salvo no vínculo.").waitFor();
  await page.getByText("Consultar vigências e aviso",{exact:true}).click();
  await page.getByText("2026-12-01 · Semana com folga de teste · Folga mensal",{exact:true}).click();
  await page.getByText("2 folga(s) · Terça · alternadas",{exact:true}).waitFor();
  await page.getByText("Carga nominal: 420 min",{exact:false}).waitFor();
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
  await page.getByRole("row").filter({has:page.getByRole("cell",{name:"2026-12-07",exact:true})})
    .getByRole("cell",{name:"7:00",exact:true}).waitFor();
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

module.exports.rotation = async function checkRotation(page) {
  await page.setViewportSize({width:375,height:760});
  await page.getByRole("button",{name:"Cartão de ponto",exact:true}).click();
  await page.getByRole("button",{name:"Colaborador",exact:true}).click();
  await page.getByLabel("Nome completo").fill("Plantão sintético");
  await page.getByLabel("Identificador no AFD").fill("017777777776");
  await page.getByLabel("Admissão").fill("2026-10-31");
  await page.getByRole("button",{name:"Salvar",exact:true}).click();
  await page.getByText("Cadastro salvo.",{exact:true}).waitFor();
  await page.getByLabel("Competência").fill("2026-11");
  await page.getByRole("button",{name:"Jornadas e avisos",exact:true}).click();
  await page.getByLabel("Nome da regra").fill("Escala A");
  await page.getByLabel("Válida a partir de").fill("2026-10-31");
  await page.getByLabel("Regime",{exact:true}).selectOption("rotation_12x36");
  await page.getByLabel("Data do plantão de referência").fill("2026-10-31");
  assert.equal(await page.getByText("Grade da semana",{exact:true}).count(),0);
  await page.getByRole("button",{name:"Informar intervalo",exact:true}).click();
  assert.equal(await page.getByLabel("Plantão saída 1",{exact:true}).inputValue(),"01:00");
  assert.equal(await page.getByLabel("Plantão dia do horário 2").inputValue(),"1");
  assert(await page.evaluate(()=>document.documentElement.scrollWidth===window.innerWidth));
  if(process.env.PONTO_SMOKE_OUT)await page.screenshot({path:process.env.PONTO_SMOKE_OUT+"/escala-12x36-mobile.png"});
  await page.getByRole("button",{name:"Salvar vigência"}).click();
  await page.getByText("Registro salvo no vínculo.").waitFor();
  await page.getByText("Consultar vigências e aviso",{exact:true}).click();
  await page.getByText("2026-10-31 · Escala A · Escala 12×36",{exact:true}).click();
  await page.getByText("Plantão de referência: 2026-10-31",{exact:false}).waitFor();
  const seed=await page.request.post(new URL("/api/v1/devices/1/afd",page.url()).href,{
    data:Buffer.from("0000960013311020261900017777777776\r\n0000960023011120260100017777777776\r\n0000960033011120260200017777777776\r\n0000960043011120260700017777777776\r\n"),
    headers:{"Content-Type":"application/octet-stream","X-AFD-Filename":"plantao-teste.txt"}
  });
  assert.equal(seed.status(),201,await seed.text());
  await page.getByRole("button",{name:"Cartão",exact:true}).click();
  await page.getByLabel("Competência").fill("2026-10");
  const row=page.getByRole("row").filter({hasText:"2026-11-01 07:00"});
  await row.getByText("Plantão · escala 12×36",{exact:true}).waitFor();
  assert.match(await row.textContent(),/2026-10-31.*11:00.*11:00.*0:00/);
  await page.getByLabel("Competência").fill("2026-11");
  await page.getByRole("row").filter({hasText:"2026-11-01"}).getByText("Folga · escala 12×36",{exact:true}).waitFor();
  assert.equal(await page.getByText("2026-11-01 07:00",{exact:false}).count(),0);
};
