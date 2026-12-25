export function normalizeFred(observations){
  const seen=new Set();
  return observations.map(r=>{
    if(!/^\d{4}-\d{2}-\d{2}$/.test(r.date)||!Number.isFinite(Date.parse(r.date))||new Date(r.date).toISOString().slice(0,10)!==r.date||seen.has(r.date))throw Error('Invalid or duplicate FRED observation date');
    seen.add(r.date);
    const missing=r.value==='.';
    if(!missing&&!/^-?\d+(\.\d+)?$/.test(r.value))throw Error('Invalid FRED observation value');
    const value=missing?null:Number(r.value);
    if(value!==null&&!Number.isFinite(value))throw Error('Invalid FRED number');
    return {date:r.date,value};
  }).sort((a,b)=>a.date.localeCompare(b.date));
}
export const mergeFred=(older,newer)=>[...new Map([...older,...newer].map(r=>[r.date,r])).values()].sort((a,b)=>a.date.localeCompare(b.date));
export function validateFredMetadata(meta,setting){
  if(meta?.id!==setting.id||meta.frequency_short!==setting.frequency||meta.units!==setting.units||meta.seasonal_adjustment_short!==(setting.adjustment||'NSA'))throw Error(setting.id+': unexpected FRED series identity, frequency, units or adjustment');
}
export function spreadCheck(series){
  const map=id=>new Map(series.find(s=>s.id===id).rows.filter(r=>Number.isFinite(r.value)).map(r=>[r.date,r.value]));
  const two=map('DGS2'),ten=map('DGS10'),spread=map('T10Y2Y');
  let checked=0,mismatches=0,latest=null;
  for(const [date,value] of spread)if(two.has(date)&&ten.has(date)){
    checked++;const difference=ten.get(date)-two.get(date)-value;
    if(Math.abs(difference)>.011)mismatches++;
    latest={date,calculated:Number((ten.get(date)-two.get(date)).toFixed(4)),published:value,matches:Math.abs(difference)<=.011};
  }
  return {checked,mismatches,latest};
}

// Revisions cannot be spliced across base years. Only the officially
// announced INDPRO 2017 -> 2022 rebase is authorized here.
export function reconcileFredHistory(oldSeries,oldRaw,incoming,incomingRaw,setting){
  const old=oldSeries||null;
  const raw=oldRaw||null;
  const definitionChanged=old&&(old.units!==setting.units||old.frequency!==setting.frequency);
  if(definitionChanged){
    const allowed=setting.id==='INDPRO'&&old.id==='INDPRO'&&old.units==='Index 2017=100'&&
      setting.units==='Index 2022=100'&&old.frequency==='M'&&setting.frequency==='M'&&
      (old.adjustment||'NSA')==='SA'&&setting.adjustment==='SA';
    if(!allowed)throw Error(setting.id+': historical series definition changed');
    if(!raw||raw.metadata?.units!==old.units||raw.metadata?.frequency_short!=='M'||
       raw.metadata?.id!==old.id||!Array.isArray(raw.observations))throw Error('INDPRO: old vintage metadata missing');
    const dates=new Map(incoming.map(r=>[r.date,r.value]));
    if(old.rows.some(r=>!dates.has(r.date)||(r.value!==null&&dates.get(r.date)===null)))
      throw Error('INDPRO: rebased response does not cover the previous history');
    // Each existing month must be present on the new base. Never merge old values.
    return {rows:incoming,observations:incomingRaw,vintage:{series:old,raw}};
  }
  if(raw&&raw.metadata?.units!==setting.units)
    throw Error(setting.id+': inconsistent historical raw units');
  const older=raw?.observations||[];
  const oldByDate=new Map(older.map(r=>[r.date,r]));
  return {
    rows:mergeFred(old?.rows||[],incoming),
    observations:mergeFred(older,incomingRaw.map(r=>oldByDate.get(r.date)?.value===r.value?oldByDate.get(r.date):r)),
    vintage:null
  };
}
