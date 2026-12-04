import {test,expect} from './fixtures.js';
test.beforeEach(async({fixtureOrigins})=>{for(const origin of ["https://maimai.party"])fixtureOrigins.synthetic(origin);});
import {readFile} from 'node:fs/promises';
import {resolve,extname,sep} from 'node:path';
const root=resolve(process.env.MAIMAI_BROWSER_OUTPUT||'../../output/browser-tests');
const types={'.html':'text/html','.js':'application/javascript','.css':'text/css','.json':'application/json','.svg':'image/svg+xml','.png':'image/png','.webp':'image/webp'};
test('default local and staging policy blocks the Cloudflare browser beacon',async({page,context})=>{
 const external=[];
 await context.route('**/*',async route=>{
  const url=new URL(route.request().url());
  if(url.hostname!=='maimai.party'){external.push(url.href);return route.fulfill({contentType:'application/javascript',body:'window.retiredBeaconExecuted=true;'});}
  const file=resolve(root,'lab','.'+url.pathname+(url.pathname.endsWith('/')?'index.html':''));
  if(!file.startsWith(root+sep))return route.abort();
  try{let body=await readFile(file);if(extname(file)==='.html')body=Buffer.from(body.toString().replace('</body>','<script src="https://static.cloudflareinsights.com/beacon.min.js"></script></body>'));await route.fulfill({contentType:types[extname(file)]||'application/octet-stream',body});}
  catch{await route.fulfill({status:404,body:''});}
 });
 await page.goto('https://maimai.party/');await expect(page.locator('#catalog-count strong')).toHaveText('6');
 expect(await page.evaluate(()=>window.retiredBeaconExecuted)).toBeUndefined();expect(external).toEqual([]);
 await page.locator('#settings-toggle').click();await page.locator('#analytics-settings').click();
 await expect(page.locator('#analytics-dialog')).toContainText('Separate daily feature counts');
});

test('production build contains one beacon while Google remains opt-in',async({page,context,fixtureOrigins})=>{
 for(const origin of ['https://static.cloudflareinsights.com','https://cloudflareinsights.com'])fixtureOrigins.synthetic(origin);
 const calls=[];
 await context.route('**/*',async route=>{
  const url=new URL(route.request().url());
  if(url.hostname==='static.cloudflareinsights.com'){
   calls.push('beacon');
   return route.fulfill({contentType:'application/javascript',body:`window.nativeBeaconLoaded=(window.nativeBeaconLoaded||0)+1;window.emitNativeBeacon=()=>fetch('https://cloudflareinsights.com/cdn-cgi/rum',{method:'POST',body:'fictional-rum'});window.emitNativeBeacon();`});
  }
  if(url.hostname==='cloudflareinsights.com'){
   calls.push('rum');return route.fulfill({status:204,headers:{'access-control-allow-origin':'https://maimai.party'},body:''});
  }
  if(url.hostname!=='maimai.party'){calls.push(url.hostname);return route.abort();}
  if(url.pathname==='/__usage')return route.fulfill({status:204,body:''});
  const file=resolve(root,'public-analytics','.'+decodeURIComponent(url.pathname)+(url.pathname.endsWith('/')?'index.html':''));
  if(!file.startsWith(root+sep))return route.abort();
  try{const body=await readFile(file);await route.fulfill({contentType:types[extname(file)]||'application/octet-stream',body});}
  catch{await route.fulfill({status:404,body:''});}
 });
 await page.goto('https://maimai.party/');await expect(page.locator('#catalog-count strong')).toHaveText('6');
 await expect.poll(()=>calls.filter(x=>x==='rum').length).toBe(1);
 expect(await page.evaluate(()=>window.nativeBeaconLoaded)).toBe(1);
 await page.getByRole('button',{name:'No thanks',exact:true}).click();
 await page.evaluate(()=>window.emitNativeBeacon());
 await expect.poll(()=>calls.filter(x=>x==='rum').length).toBe(2);
 expect(calls.filter(x=>!['beacon','rum'].includes(x))).toEqual([]);
 expect((await context.cookies()).some(c=>c.name.startsWith('_ga'))).toBe(false);
 await page.locator('#settings-toggle').click();await page.locator('#analytics-settings').click();
 await expect(page.locator('#analytics-dialog')).toContainText('Separate daily feature counts');
 await page.locator('#analytics-close').click();
 await page.locator('#about-tab').click();
 const disclosures={"en": "Cloudflare Web Analytics also measures traffic and page performance on the public site, separately from Google Analytics and the daily feature counts. The Google choice and the daily-count privacy controls do not control this vendor-managed beacon.", "ja": "公開サイトでは、Cloudflare Web Analyticsもトラフィックとページのパフォーマンスを測定します。これはGoogle Analyticsや日次の機能利用集計とは別の仕組みです。Googleの設定や日次集計のプライバシー設定は、Cloudflareが管理するこのビーコンには適用されません。", "ko": "공개 사이트에서는 Cloudflare Web Analytics도 트래픽과 페이지 성능을 측정합니다. 이는 Google Analytics 및 일별 기능 사용 집계와 별개입니다. Google 선택 설정과 일별 집계의 개인정보 보호 설정은 Cloudflare가 관리하는 이 비콘을 제어하지 않습니다.", "zh-Hans": "Cloudflare Web Analytics也会衡量公开网站的流量和页面性能，与Google Analytics及每日功能使用计数相互独立。Google选项和每日计数的隐私控制不会控制这个由Cloudflare管理的信标。"};
 for(const [locale,description]of Object.entries(disclosures)){
  await page.locator('.site-header [data-language="'+locale+'"]').click();
  await page.locator('#privacy').evaluate(node=>{node.open=true;});
  const paragraph=page.locator('#privacy p').filter({hasText:'Cloudflare Web Analytics'});
  await expect(paragraph).toHaveText(description);
  await expect(paragraph).toBeVisible();
  expect(await paragraph.evaluate(node=>node.scrollWidth<=node.clientWidth+1&&node.scrollHeight<=node.clientHeight+1)).toBe(true);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBe(true);
 }
 const ledger=JSON.parse(await readFile(resolve(root,'public-analytics','permalinks.json'),'utf8'));
 for(const locale of ['en','ja','ko','zh-hans','id']){
  for(const kind of ['songs','versions']){
   const slug=Object.values(ledger[kind])[0],before=calls.filter(x=>x==='beacon').length,rumBefore=calls.filter(x=>x==='rum').length;
   await page.goto(`https://maimai.party/${locale}/${kind}/${encodeURIComponent(slug)}/`);
   await expect.poll(()=>calls.filter(x=>x==='beacon').length).toBe(before+1);
   await expect.poll(()=>calls.filter(x=>x==='rum').length).toBe(rumBefore+1);
   expect(await page.evaluate(()=>window.nativeBeaconLoaded)).toBe(1);
   await expect(page.locator('script[src="https://static.cloudflareinsights.com/beacon.min.js"]')).toHaveCount(1);
  }
 }
 // Navigation imports page content, not the fetched page's beacon or shell scripts.
 const before=calls.filter(x=>x==='beacon').length;
 await expect(page.locator('#catalog-count strong')).toHaveText(/^[1-9][0-9]*$/);
 await expect(page.locator('script[src="https://static.cloudflareinsights.com/beacon.min.js"]')).toHaveCount(1);
 await page.locator('[data-version-browser] .site-header [data-language="en"]').click();
 await expect(page).toHaveURL(/\/en\/versions\//);
 await expect(page.locator('script[src="https://static.cloudflareinsights.com/beacon.min.js"]')).toHaveCount(1);
 expect(calls.filter(x=>x==='beacon').length).toBe(before);
 expect(await page.evaluate(()=>window.nativeBeaconLoaded)).toBe(1);
 expect(calls.filter(x=>!['beacon','rum'].includes(x))).toEqual([]);

});


test('excluded documents have no beacon or RUM request',async({page,context})=>{
 // Every request leaving the site is aborted. The support page asks for its payment
 // provider's script, which is not this test's subject: only the analytics hosts count.
 const analytics=[];
 await context.route('**/*',async route=>{
  const url=new URL(route.request().url());
  if(url.hostname!=='maimai.party'){
   if(/(^|\.)cloudflareinsights\.com$/.test(url.hostname))analytics.push(url.href);
   return route.abort();
  }
  // Inspect each excluded document itself, including the lab redirect's initial DOM.
  // Stub its navigation script so it cannot replace that DOM with the tagged home page.
  if(url.pathname==='/lab-redirect.js')return route.fulfill({contentType:'application/javascript',body:''});
  const file=resolve(root,'public-analytics','.'+decodeURIComponent(url.pathname));
  if(!file.startsWith(root+sep))return route.abort();
  try{await route.fulfill({contentType:types[extname(file)]||'application/octet-stream',body:await readFile(file)});}
  catch{await route.fulfill({status:404,body:''});}
 });
 for(const name of ['support.html','support-return.html','lab/index.html','404.html',
  ...['en','ja','ko','zh-Hans','id'].map(locale=>`player-import-help.${locale}.html`)]){
  const response=await page.goto('https://maimai.party/'+name);
  expect(response.status(),name).toBe(200);
  await expect(page.locator('script[src*="beacon.min.js"],script[data-cf-beacon]')).toHaveCount(0);
  expect(analytics,name).toEqual([]);
 }
});
