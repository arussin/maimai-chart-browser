// Public release verification only; no accounts, imports, analytics or credentials.
import {readFile,writeFile} from 'node:fs/promises';
import path from 'node:path';
import {deliveryArguments,compareDeliveryBytes} from './pilot_inspection.mjs';
const {root,deployment,origins}=deliveryArguments(process.argv.slice(2));
const inventory=JSON.parse(await readFile(path.join(root,'public-inventory.json'),'utf8'));
const prefix='pilot/maishift/browser/';
const manifest=JSON.parse(await readFile(path.join(root,'public',prefix,'manifest.json'),'utf8'));
const startup=manifest.releases.find(r=>r.version===manifest.default).startup;
const index=JSON.parse(await readFile(path.join(root,'public',prefix,startup.path),'utf8'));
const detail=Object.values(index.detail_buckets)[0].path;
const files=['index.html','manifest.json',...['index.html','manifest.json','lab-loader.js','challenge-review.js','challenge-review.css','player-data.js','player-data.css','player-sources.js','import-placement.js','player-range-controls.js',startup.path,detail].map(p=>prefix+p)];
const checks=[];
for(const origin of origins){
  for(let start=0;start<files.length;start+=3){
    const group=await Promise.all(files.slice(start,start+3).map(async file=>{
      const url=origin+'/'+file.replace(/index\.html$/,'');
      const response=await fetch(url,{credentials:'omit',redirect:'error',referrerPolicy:'no-referrer',signal:AbortSignal.timeout(30000)});
      const comparison=compareDeliveryBytes(Buffer.from(await response.arrayBuffer()),await readFile(path.join(root,'public',file)),inventory[file],file.endsWith('.html'));
      const cache=response.headers.get('cache-control');
      const security=Object.fromEntries(['content-security-policy','x-frame-options','x-robots-tag','x-content-type-options','referrer-policy'].map(k=>[k,response.headers.get(k)]));
      let policy=true;
      if(file.startsWith(prefix)){
        const expectedCache=file===prefix+'index.html'?'no-cache':file===prefix+startup.path||file===prefix+detail?'public, max-age=31536000, immutable':'no-store';
        policy=cache===expectedCache&&security['x-frame-options']==='DENY'&&security['x-robots-tag']==='noindex, nofollow'&&security['x-content-type-options']==='nosniff'&&security['referrer-policy']==='no-referrer'&&security['content-security-policy']==="default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self' https:; base-uri 'none'; frame-ancestors 'none'; form-action 'none'";
      }
      return {origin,file,status:response.status,...comparison,inventorySha256:inventory[file],cache,security,verified:response.ok&&comparison.verified&&policy};
    }));checks.push(...group);
  }
}
const result={deployment,origins,verifiedAt:new Date().toISOString(),passed:checks.every(r=>r.verified),checks};
await writeFile(path.join(root,'hosted-assets.json'),JSON.stringify(result,null,2));
if(!result.passed)throw Error(JSON.stringify(checks.filter(r=>!r.verified)));
console.log(JSON.stringify({passed:true,checks:checks.length,deployment}));
