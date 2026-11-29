const assert=require("node:assert/strict");

module.exports=async function session(browser,origin){
  const ctx=await browser.newContext({viewport:{width:375,height:760}});
  try{
    const page=await ctx.newPage();
    await page.goto(origin);
    await page.waitForURL(origin+"/login");
    await page.getByRole("heading",{name:"Entrar",exact:true}).waitFor();
    assert(await page.evaluate(()=>document.documentElement.scrollWidth===window.innerWidth));
    if(process.env.PONTO_SMOKE_OUT)await page.screenshot({path:process.env.PONTO_SMOKE_OUT+"/login-mobile.png"});
    await page.getByLabel("Usuário",{exact:true}).fill("tester");
    await page.getByLabel("Senha",{exact:true}).fill("teste-ficticio12345");
    await page.getByRole("button",{name:"Entrar",exact:true}).click();
    await page.waitForURL(origin+"/");
    await page.getByRole("button",{name:"Sair",exact:true}).waitFor();
    assert(await page.evaluate(()=>document.documentElement.scrollWidth===window.innerWidth));
    const sealed=(await ctx.cookies()).find(c=>c.name==="__Host-ponto-session");
    assert(sealed && sealed.secure && sealed.httpOnly && sealed.sameSite==="Strict");
    assert(!(await page.evaluate(()=>document.cookie)).includes("__Host-ponto-session"));
    await page.getByRole("button",{name:"Arquivos AFD",exact:true}).click();
    const uploaded=page.waitForResponse(r=>r.url().endsWith("/api/v1/devices/1/afd")&&r.request().method()==="POST");
    await page.getByLabel("Arquivo AFD original").setInputFiles({name:"sintetico.txt",mimeType:"text/plain",buffer:Buffer.from("0000000013291120260815012345678901\r\n")});
    await page.getByRole("button",{name:"Importar",exact:true}).click();
    const receipt=await uploaded;
    const h=await receipt.request().allHeaders();
    assert.equal(receipt.status(),201,JSON.stringify({body:await receipt.text(),origin:h.origin,csrf:!!h["x-csrf-token"],mode:h["sec-fetch-mode"],site:h["sec-fetch-site"]}));
    assert(h["origin"]===origin || (!h["origin"] && h["sec-fetch-site"]==="same-origin"));
    assert.match((await receipt.request().allHeaders())["x-csrf-token"],/^[0-9a-f]{64}$/);
    await page.getByRole("button",{name:"Exportação para REP",exact:true}).click();
    await page.getByLabel("CPF ou CNPJ da empresa").fill("12.345.678/0001-90");
    await page.getByLabel("Município").fill("São Paulo");
    await page.getByLabel("UF",{exact:true}).fill("SP");
    await page.getByRole("button",{name:"Salvar dados da empresa",exact:true}).click();
    await page.getByText("Cadastro REP da empresa salvo.",{exact:true}).waitFor();
    const downloading=page.waitForEvent("download");
    await page.getByRole("button",{name:"Baixar TXT da empresa",exact:true}).click();
    assert.equal((await downloading).suggestedFilename(),"rep_empresa_henry_1.txt");
    await page.getByRole("button",{name:"Sair",exact:true}).click();
    await page.waitForURL(origin+"/login");
    assert(!(await ctx.cookies()).some(c=>c.name==="__Host-ponto-session"));
    console.log("Sessão Chromium: login, cookie protegido, upload/download com CSRF, logout e layout móvel.");
  }finally{await ctx.close();}
};
