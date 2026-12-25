import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {normalizeFred,mergeFred,spreadCheck,validateFredMetadata} from '../scripts/fred-data.mjs';
import {fredStats,cropFred} from '../dist/fred-stats.js';
import {fredPlot,renderFred} from '../dist/fred.js';
test('FRED retains historical dates, corrections, missing values and negative oil prices',()=>{
 const old=normalizeFred([{date:'2020-04-20',value:'-36.98'},{date:'2020-04-21',value:'8.91'}]);
 const revised=normalizeFred([{date:'2020-04-21',value:'.'},{date:'2020-04-22',value:'13.64'}]);
 assert.deepEqual(mergeFred(old,revised),[{date:'2020-04-20',value:-36.98},{date:'2020-04-21',value:null},{date:'2020-04-22',value:13.64}]);
 assert.deepEqual(mergeFred(mergeFred(old,revised),revised),mergeFred(old,revised));
 assert.throws(()=>normalizeFred([{date:'2024-02-30',value:'1'}]));
 assert.throws(()=>normalizeFred([{date:'2024-01-01',value:''}]));
});
test('FRED monthly statistics require actual calendar months and daily changes skip missing values',()=>{
 const rows=Array.from({length:13},(_,i)=>({date:new Date(Date.UTC(2024,i,1)).toISOString().slice(0,10),value:100+i}));
 const stats=fredStats({frequency:'M',rows});
 assert.ok(Math.abs(stats.at(-1).yoy-12)<1e-9);assert.equal(stats.at(-1).ma12,106.5);
 const missing=fredStats({frequency:'M',rows:rows.filter((_,i)=>i!==11)}).at(-1);
 assert.equal(missing.pct,null);assert.equal(missing.ma12,null);
 const daily=fredStats({frequency:'D',rows:[{date:'2024-01-01',value:-1},{date:'2024-01-02',value:null},{date:'2024-01-03',value:2}]}).at(-1);
 assert.equal(daily.change,3);assert.equal(daily.pct,null);assert.equal(daily.previousDate,'2024-01-01');
 assert.equal(cropFred(rows,'1').length,13);
});
test('Spread validation only compares matching observed dates and metadata changes fail closed',()=>{
 const series=[['DGS2',4],['DGS10',3.5],['T10Y2Y',-.5]].map(([id,value])=>({id,rows:[{date:'2024-01-01',value}]}));
 assert.equal(spreadCheck(series).latest.matches,true);
 series[2].rows[0].value=.5;assert.equal(spreadCheck(series).mismatches,1);
 series[1].rows[0].date='2024-01-02';assert.equal(spreadCheck(series).checked,0);
 assert.throws(()=>validateFredMetadata({id:'DGS2',frequency_short:'M',units:'Percent'},{id:'DGS2',frequency:'D',units:'Percent'}));
});
test('FRED plots expose grids, negative spread and missing gaps',()=>{
 const svg=fredPlot([{name:'spread',frequency:'D',color:'#123',rows:[{date:'2024-01-01',value:-1},{date:'2024-01-02',value:null},{date:'2024-01-03',value:1}]}],'spread',true);
 assert.match(svg,/<line/);assert.match(svg,/<rect/);assert.equal((svg.match(/d="M[^\"]*/)?.[0].match(/M/g)||[]).length,2);
 assert.doesNotMatch(svg,/NaN|Infinity/);
});
test('Official FRED archive matches public data and configured FRED series',async t=>{
 let data;try{data=JSON.parse(await readFile('data/fred.json','utf8'));}catch(e){if(e.code==='ENOENT'){t.skip('First API collection pending');return;}throw e;}
 const config=JSON.parse(await readFile('config/fred.json','utf8'));
 assert.deepEqual(data,JSON.parse(await readFile('dist/data/fred.json','utf8')));
 assert.deepEqual(data.series.map(s=>s.id),config.series.filter(s=>s.enabled!==false).map(s=>s.id));
 for(const s of data.series){const raw=JSON.parse(await readFile('data/fred/raw/'+s.id+'.json','utf8'));assert.deepEqual(s.rows,normalizeFred(raw.observations));assert.ok(s.rows.length>200);}
 assert.deepEqual(data.spreadCheck,spreadCheck(data.series));
 const html=renderFred(data);assert.doesNotMatch(html,/NaN|undefined|Infinity|api_key/i);assert.match(html,/fred-range/);assert.match(html,/PCOPPUSDM/);
});

test('World Bank silver renders alongside all 15 FRED series with distinct sources',async()=>{
 const data=JSON.parse(await readFile('data/fred.json','utf8')),wb=JSON.parse(await readFile('data/worldbank.json','utf8'));
 assert.equal(data.series.length,15);assert.equal(wb.series[0].id,'WB_SILVER');assert.deepEqual(wb,JSON.parse(await readFile('dist/data/worldbank.json','utf8')));
 for(const range of ['1','3','5','all']){const html=renderFred(data,range,wb);assert.doesNotMatch(html,/NaN|undefined|Infinity|연결 확인 중/);for(const id of ['WB_SILVER','DEXKOUS','DTWEXBGS','DFII10','T10YIE','INDPRO'])assert.ok(html.includes(id));}
 const setting={id:'INDPRO',frequency:'M',units:'Index 2017=100',adjustment:'SA'};
 assert.doesNotThrow(()=>validateFredMetadata({id:'INDPRO',frequency_short:'M',units:setting.units,seasonal_adjustment_short:'SA'},setting));
 assert.throws(()=>validateFredMetadata({id:'INDPRO',frequency_short:'M',units:setting.units,seasonal_adjustment_short:'NSA'},setting));
});

test('INDPRO 2017 to 2022 base migration replaces the whole series and keeps an isolated vintage',async()=>{
 const {reconcileFredHistory}=await import('../scripts/fred-data.mjs');
 const setting={id:'INDPRO',frequency:'M',units:'Index 2022=100',adjustment:'SA'};
 const old={id:'INDPRO',frequency:'M',units:'Index 2017=100',adjustment:'SA',rows:[{date:'2026-01-01',value:110},{date:'2026-02-01',value:111}]};
 const raw={metadata:{id:'INDPRO',frequency_short:'M',units:old.units},observations:old.rows.map(r=>({...r,value:String(r.value)}))};
 const newRaw=[{date:'2026-01-01',value:'100'},{date:'2026-02-01',value:'101'},{date:'2026-03-01',value:'102'}];
 const rows=normalizeFred(newRaw), result=reconcileFredHistory(old,raw,rows,newRaw,setting);
 assert.deepEqual(result.rows,rows);assert.deepEqual(result.observations,newRaw);
 assert.deepEqual(result.vintage,{series:old,raw});assert.equal(old.rows[0].value,110);
 assert.throws(()=>reconcileFredHistory(old,raw,rows.slice(1),newRaw.slice(1),setting),/does not cover/);
 assert.throws(()=>reconcileFredHistory(old,raw,rows,newRaw,{...setting,units:'Some other index'}),/definition changed/);
 assert.throws(()=>reconcileFredHistory(old,null,rows,newRaw,setting),/vintage metadata missing/);
 assert.doesNotThrow(()=>validateFredMetadata({id:'INDPRO',frequency_short:'M',units:'Index 2022=100',seasonal_adjustment_short:'SA'},setting));
});

test('FRED collector end-to-end commits the complete new base and archived old vintage with mocked API',async()=>{
 const {mkdtemp,mkdir,writeFile,rm}=await import('node:fs/promises');
 const {tmpdir}=await import('node:os');const {join,resolve}=await import('node:path');const {spawnSync}=await import('node:child_process');const {pathToFileURL}=await import('node:url');
 const root=await mkdtemp(join(tmpdir(),'fred-rebase-'));
 try{
  for(const dir of ['config','data/fred/raw','dist/data'])await mkdir(join(root,dir),{recursive:true});
  const config=JSON.parse(await readFile('config/fred.json','utf8'));
  const settings=config.series.filter(s=>['DGS2','DGS10','T10Y2Y','INDPRO'].includes(s.id));
  await writeFile(join(root,'config/fred.json'),JSON.stringify({...config,series:settings}));
  const old={id:'INDPRO',frequency:'M',units:'Index 2017=100',adjustment:'SA',rows:[{date:'2000-01-01',value:110},{date:'2000-02-01',value:111}]};
  const raw={metadata:{id:'INDPRO',frequency_short:'M',units:old.units},observations:old.rows.map(r=>({...r,value:String(r.value)}))};
  await writeFile(join(root,'data/fred.json'),JSON.stringify({series:[old]}));
  await writeFile(join(root,'data/fred/raw/INDPRO.json'),JSON.stringify(raw));
  const mock=join(root,'mock.mjs');
  await writeFile(mock,`globalThis.setTimeout=(f)=>{queueMicrotask(f);return 0};globalThis.fetch=async url=>{const id=url.searchParams.get('series_id'),settings=${JSON.stringify(settings)};const s=settings.find(x=>x.id===id);if(!s)throw Error('Unknown id');const values={DGS2:'3',DGS10:'4',T10Y2Y:'1',INDPRO:'100'};const rows=[{date:'2000-01-01',value:values[id]},{date:'2000-02-01',value:values[id]}];return {ok:true,status:200,json:async()=>url.pathname.endsWith('/observations')?{count:2,observations:rows}:{seriess:[{id,title:id,frequency_short:s.frequency,units:s.units,seasonal_adjustment_short:s.adjustment||'NSA'}]}}};`);
  const r=spawnSync(process.execPath,['--import',pathToFileURL(mock).href,resolve('scripts/fetch-fred.mjs')],{cwd:root,env:{...process.env,FRED_API_KEY:'offline-placeholder'},encoding:'utf8',timeout:20000});
  assert.equal(r.status,0,r.stderr);
  const result=JSON.parse(await readFile(join(root,'data/fred.json'),'utf8'));
  assert.equal(result.series.find(s=>s.id==='INDPRO').units,'Index 2022=100');
  assert.deepEqual(result.series.find(s=>s.id==='INDPRO').rows,[{date:'2000-01-01',value:100},{date:'2000-02-01',value:100}]);
  assert.deepEqual(JSON.parse(await readFile(join(root,'data/fred/vintages/INDPRO-2017-base.json'),'utf8')),{series:old,raw});
  assert.equal(await readFile(join(root,'dist/data/fred.json'),'utf8'),await readFile(join(root,'data/fred.json'),'utf8'));
 }finally{await rm(root,{recursive:true,force:true});}
});
