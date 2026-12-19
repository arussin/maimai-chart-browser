import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
import {Miniflare,convertV4MiniflareOptions} from 'miniflare';
import worker from '../worker.mjs';
import staging from '../staging.mjs';
import {identifiedAutomation} from '../automation.ts';
import {AUTOMATION_EXACT,AUTOMATION_PATTERNS} from '../../community-badge/traffic-policy.mjs';

// The crawler whose burst of posts was counted as page views on 18 December 2026.
const exa='Mozilla/5.0 (compatible; ExaSearchBot/1.0; +https://crawler.exa.ai/)';
const chrome='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36';
const row={event:'page_view',page:'charts',detail:'',count:1};
const diagnostic={operation:'refresh',stage:'transport',reason:'worker_timeout',outcome:'failed',source:'maishift',mode:'automatic',duration:'over_10s',instrumentation:'diagnostics-1',count:1};
const req=(agent,body={version:1,events:[row]},origin='https://maimai.party')=>new Request(origin+'/__usage',{method:'POST',
 headers:{Origin:origin,'Content-Type':'application/json','CF-Connecting-IP':'192.0.2.10',...(agent===null?{}:{'User-Agent':agent})},body:JSON.stringify(body)});

test('clients that name themselves crawlers, monitors or test tools are identified; browsers are not',()=>{
 for(const agent of [exa,
  'Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)',
  'Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko; compatible; Googlebot/2.1; +http://www.google.com/bot.html) Chrome/159.0.0.0 Safari/537.36',
  'Mozilla/5.0 (compatible; bingbot/2.0; +http://www.bing.com/bingbot.htm)',
  'Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko; compatible; GPTBot/1.2; +https://openai.com/gptbot)',
  'Mozilla/5.0 (compatible; Baiduspider/2.0; +http://www.baidu.com/search/spider.html)',
  'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) HeadlessChrome/159.0.0.0 Safari/537.36',
  'Mozilla/5.0 (Linux; Android 11; moto g power) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Mobile Safari/537.36 Chrome-Lighthouse',
  'facebookexternalhit/1.1 (+http://www.facebook.com/externalhit_uatext.php)',
  'Maimai-Verification/1 (hosting comparison)','Adam-Sites-Uptime/1 (daily-sites-brief outage check)',
  'curl/8.11.0','python-requests/2.32.3','x'.repeat(400)+' SomeCrawler/1'])
  assert.equal(identifiedAutomation(agent),true,agent);
 for(const agent of [chrome,
  'Mozilla/5.0 (iPhone; CPU iPhone OS 26_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.1 Mobile/15E148 Safari/604.1',
  'Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Mobile Safari/537.36',
  'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:149.0) Gecko/20100101 Firefox/149.0',
  'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.1 Safari/605.1.15',
  'Mozilla/5.0 (Linux; Android 14; SAMSUNG SM-S918B) AppleWebKit/537.36 (KHTML, like Gecko) SamsungBrowser/29.0 Chrome/150.0.0.0 Mobile Safari/537.36',
  // Patterns without a leading % match from the start of the name only.
  'Mozilla/5.0 (compatible) curl/8.11.0',
  // Past the first 512 characters nothing is matched.
  'x'.repeat(512)+' SomeCrawler/1',
  '',null,undefined])
  assert.equal(identifiedAutomation(agent),false,String(agent));
 // The owner canary is a Node client: the badge's two exact names are not applied here.
 for(const agent of AUTOMATION_EXACT)assert.equal(identifiedAutomation(agent),false,agent);
});

test('every pattern of the shared policy is matched as its LIKE filter would match it',()=>{
 assert.equal(AUTOMATION_PATTERNS.length,50);
 for(const pattern of AUTOMATION_PATTERNS){
  assert.equal(identifiedAutomation(pattern.replaceAll('%','<any text>').replaceAll('_','?')),true,pattern);
  assert.equal(identifiedAutomation(pattern.replaceAll('%','')),true,pattern);
  // Case matters, as it does in the analytics filter.
  const other=pattern.replaceAll('%','').replace(/[A-Za-z]/,letter=>letter===letter.toLowerCase()?letter.toUpperCase():letter.toLowerCase());
  if(!AUTOMATION_PATTERNS.some(p=>identifiedAutomationLike(p,other)))assert.equal(identifiedAutomation(other),false,other);
 }
});
// An independent reading of one LIKE pattern, to decide what the case-changed name should do.
function identifiedAutomationLike(pattern,name){
 const parts=pattern.split('%');let at=0;
 const same=(part,start)=>name.length>=start+part.length&&[...part].every((c,i)=>c==='_'||c===name[start+i]);
 if(!same(parts[0],0))return false;at=parts[0].length;
 if(parts.length===1)return name.length===at;
 for(const part of parts.slice(1,-1)){let found=-1;for(let i=at;i<=name.length-part.length;i++)if(same(part,i)){found=i;break;}if(found<0)return false;at=found+part.length;}
 const last=parts.at(-1);return name.length-last.length>=at&&same(last,name.length-last.length);
}

test('a crawler gets the empty opt-out answer before the limiter, the body or D1, and its name is kept nowhere',async(t)=>{
 const logs=[];let writes=0;
 for(const method of ['log','info','warn','error','debug'])t.mock.method(console,method,(...args)=>logs.push(args));
 const env={USAGE_ENABLED:'true',get USAGE_LIMITER(){throw Error('must not access');},get USAGE_DB(){writes++;throw Error('must not access');}};
 for(const entry of [worker,staging])for(const body of [{version:1,events:[row]},{version:2,events:[diagnostic]},'not-json']){
  const origin=entry===worker?'https://maimai.party':'https://staging.maimai.party';
  const request=req(exa,body,origin);
  const response=await entry.fetch(request,env);
  assert.equal(response.status,204);assert.equal(response.headers.get('X-Maimai-Usage-Receipt'),null);
  assert.equal(response.headers.get('Cache-Control'),'no-store');assert.equal(response.headers.get('X-Maimai-Usage-Limiter'),null);
  assert.equal(await response.text(),'');assert.equal(request.bodyUsed,false);
  assert(!JSON.stringify([...response.headers]).includes('Exa'));
 }
 assert.equal(writes,0);assert.deepEqual(logs,[]);
 // Protocol errors are still reported to a crawler as to anyone.
 const wrong=req(exa);wrong.headers.set('Origin','https://other.invalid');
 assert.equal((await worker.fetch(wrong,env)).status,400);
});

test('a browser, a client with no name and the owner canary are stored as before',async()=>{
 const bound=[];
 const env={USAGE_ENABLED:'true',USAGE_LIMITER:{limit:async()=>({success:true})},
  USAGE_DB:{prepare(sql){return {bind(...values){bound.push([sql,values]);return {};}}},async batch(){}}};
 for(const agent of [chrome,null,'node']){
  const response=await worker.fetch(req(agent),env);
  assert.equal(response.status,204);assert.equal(response.headers.get('X-Maimai-Usage-Receipt'),'stored');
 }
 assert.equal(bound.length,3);
 assert(!JSON.stringify(bound).includes('Mozilla'));
});

test('built production Worker drops a crawler burst in the local runtime and still counts a browser',async()=>{
 const runtime=new Miniflare(convertV4MiniflareOptions({
  modules:true,scriptPath:fileURLToPath(new URL('../worker.mjs',import.meta.url)),
  compatibilityDate:'2026-09-22',bindings:{USAGE_ENABLED:'true'},d1Databases:['USAGE_DB'],
  ratelimits:{USAGE_LIMITER:{namespace_id:'987655',simple:{limit:2,period:60}}},
  outboundService:()=>{throw Error('No external requests allowed');},
 }));
 try{
  const database=await runtime.getD1Database('USAGE_DB');
  for(const name of ['0001_daily.sql','0002_import_receipts.sql','0003_diagnostics.sql'])
   for(const sql of (await readFile(new URL('../migrations/'+name,import.meta.url),'utf8')).replace(/--[^\n]*/g,'').split(';').filter(s=>s.trim()))await database.prepare(sql).run();
  const post=agent=>runtime.dispatchFetch('https://maimai.party/__usage',{method:'POST',
   headers:{Origin:'https://maimai.party','Content-Type':'application/json','CF-Connecting-IP':'192.0.2.10','User-Agent':agent},body:JSON.stringify({version:1,events:[row]})});
  // Far more than the limiter allows: none reaches it, so the browser on the same address is still served.
  for(let i=0;i<12;i++){
   const response=await post(exa);
   assert.equal(response.status,204);assert.equal(response.headers.get('X-Maimai-Usage-Receipt'),null);
  }
  const counted=await post(chrome);
  assert.equal(counted.status,204);assert.equal(counted.headers.get('X-Maimai-Usage-Receipt'),'stored');
  assert.equal((await database.prepare('SELECT SUM(count) AS n FROM usage_daily').first()).n,1);
 }finally{await runtime.dispose();}
});
