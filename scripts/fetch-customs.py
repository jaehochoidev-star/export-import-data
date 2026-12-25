"""Collect official cumulative ten-day export data; credentials never enter output."""
import argparse, os, json, re, calendar, hashlib, time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import urlencode, unquote
from urllib.request import urlopen
import xml.etree.ElementTree as ET

ENDPOINT='https://apis.data.go.kr/1220000/prlstMmUtPrviExpAcrs/getPrlstMmUtPrviExpAcrs'
NAMES=['전체','반도체','철강제품','승용차','석유제품','무선통신기기','선박','자동차부품','컴퓨터주변기기','정밀기기','가전제품']
PRODUCTS=[{'id':f'itemUsdAmt{i:02d}','name':name} for i,name in enumerate(NAMES)]

def parse(raw, expected_month):
    doc=ET.fromstring(raw)
    for el in doc.iter(): el.tag=el.tag.split('}')[-1]
    code=doc.findtext('.//resultCode')
    if code not in ('00','000','0'): raise ValueError('Customs API did not return success')
    rows=[]
    for item in doc.findall('.//item'):
        year=re.sub(r'\D','',item.findtext('priodYear',''))
        mon=re.sub(r'\D','',item.findtext('priodMon',''))
        if len(mon)==6: year,mon=mon[:4],mon[4:]
        month=f'{int(year):04d}-{int(mon):02d}'
        if month!=expected_month: raise ValueError('Unexpected response month')
        day_text=item.findtext('priodDt','').strip()
        days=re.findall(r'\d+',day_text)
        day=int(days[-1]) if days else 31 if '말' in day_text else 0
        if day>100: day=day%100
        end=calendar.monthrange(int(year),int(mon))[1]
        window=day if day in (10,20) else 30 if day in (end,30,31) else None
        if window is None: raise ValueError('Unknown cumulative period')
        values={}
        for p in PRODUCTS:
            text=item.findtext(p['id'])
            if text is None or not re.fullmatch(r'[\d,]+(?:\.\d+)?',text.strip()): raise ValueError('Missing or invalid amount')
            values[p['id']]=float(text.replace(',',''))
        rows.append({'month':month,'window':window,'values':values})
    count=doc.findtext('.//totalCount')
    if count is not None and int(count)!=len(rows): raise ValueError('Truncated response')
    if len({r['window'] for r in rows})!=len(rows): raise ValueError('Duplicate period')
    return rows

def serial_month(month):
    return int(month[:4])*12+int(month[5:])-1


def month_name(serial):
    year, month=divmod(serial,12)
    return f'{year:04d}-{month+1:02d}'


def expected_period(today):
    # Jobs run on the 2nd/12th/22nd, allowing one day after the ordinary release.
    end=today.year*12+today.month-1
    if today.day>=22: return month_name(end),20
    if today.day>=12: return month_name(end),10
    return month_name(end-1),30


def planned_months(previous, today, full_refresh=False):
    end=today.year*12+today.month-1
    stored={serial_month(r['month']) for r in previous.get('rows',[])}
    start=min([2024*12]+list(stored))
    if full_refresh or not stored: return list(range(end,start-1,-1)),None
    # Current and two previous months first (daily + revisions). Old outages
    # cannot block a recent publication. Repair missing history in bounded batches.
    recent=list(range(end,max(start,end-2)-1,-1))
    old=[m for m in range(start,end-2) if m not in recent]
    missing=[m for m in reversed(old) if m not in stored][:3]
    # Rotate one older month per successful or failed run to capture later revisions.
    rotation=int(previous.get('collection',{}).get('rotation',0))
    historical=old[rotation%len(old)] if old else None
    months=list(dict.fromkeys(recent+missing+([historical] if historical is not None else [])))
    return months,(rotation+1)%len(old) if old else 0


def fetch_month(key, month):
    stamp=month.replace('-','')
    query=urlencode({'serviceKey':unquote(key),'strtYymm':stamp,'endYymm':stamp})
    for attempt in range(4):
        try:
            with urlopen(ENDPOINT+'?'+query,timeout=30) as response: raw=response.read(5_000_001)
            if len(raw)>5_000_000: raise ValueError('Response too large')
            return parse(raw,month),hashlib.sha256(raw).hexdigest()
        except Exception as error:
            print(f'{stamp}: attempt {attempt+1} failed ({type(error).__name__})',flush=True)
            if attempt==3:
                raise RuntimeError(f'Customs collection failed for {stamp}') from None
            time.sleep(2**attempt)


def refresh_customs(previous,today,fetch,full_refresh=False):
    # Publish only validated month-level replacements; keep old observations on
    # a per-month failure. The old 202408 outage must not discard new Dec data.
    old_rows=previous.get('rows',[])
    if old_rows and (previous.get('unit')!='천 달러' or previous.get('products')!=PRODUCTS):
        raise ValueError('Unrecognized stored Customs data definition')
    merged={(r['month'],r['window']):r for r in old_rows}
    if len(merged)!=len(old_rows): raise ValueError('Duplicate stored period')
    months,rotation=planned_months(previous,today,full_refresh)
    end=today.year*12+today.month-1
    expected_month,expected_window=expected_period(today)
    failures=[];hashes={};verified=[];current_verified=False
    for serial in months:
        month=month_name(serial)
        try:
            rows,digest=fetch(month)
            windows={r['window'] for r in rows}
            prior={w for m,w in merged if m==month}
            if len(windows)!=len(rows) or any(r['month']!=month for r in rows):
                raise ValueError('Unexpected periods')
            if serial<end and windows!={10,20,30}: raise ValueError('Historical month incomplete')
            if not prior.issubset(windows): raise ValueError('Previously collected period disappeared')
            if month==expected_month and expected_window not in windows:
                raise ValueError('Expected release missing')
            for r in rows: merged[(month,r['window'])]=r
            verified.append(month);hashes[month.replace('-','')]=digest
            if month==expected_month and expected_window in windows: current_verified=True
        except Exception as error:
            # No error string or request URL: credentials could be embedded.
            failures.append(month)
            print(f'{month}: retained previous observations ({type(error).__name__})',flush=True)
        time.sleep(0.5)
    if not merged or (not old_rows and failures):
        raise ValueError('Initial Customs history incomplete; do not publish')
    collected=sorted(merged.values(),key=lambda r:(r['month'],r['window']))
    now=today.isoformat()
    state='success' if current_verified and not failures else 'partial' if verified else 'failed'
    last_success=now if current_verified else previous.get('collection',{}).get('lastSuccessAt')
    output={'status':'live','unit':'천 달러','sourceUrl':'https://www.data.go.kr/data/15157908/openapi.do',
            'updatedAt':now if old_rows!=collected else previous.get('updatedAt',now),
            'products':PRODUCTS,'rows':collected,
            'collection':{'state':state,'lastAttemptAt':now,'lastSuccessAt':last_success,
                          'expectedMonth':expected_month,'expectedWindow':expected_window,
                          'currentVerified':current_verified,'failedMonths':failures,
                          'verifiedMonths':verified,'rotation':rotation or 0}}
    return output,hashes


def main():
    parser=argparse.ArgumentParser(description='Collect current Customs data and reconcile saved history')
    parser.add_argument('--full-refresh',action='store_true',help='Explicitly refresh every stored month')
    args=parser.parse_args()
    key=os.environ.get('CUSTOMS_API_KEY','').strip()
    if not key: raise ValueError('CUSTOMS_API_KEY is required')
    target=Path('dist/data/customs.json')
    previous=json.loads(target.read_text(encoding='utf-8'))
    today=datetime.now(timezone(timedelta(hours=9)))
    output,hashes=refresh_customs(previous,today,lambda m:fetch_month(key,m),args.full_refresh)
    snapshot=Path('data/customs');snapshot.mkdir(parents=True,exist_ok=True)
    (snapshot/(today.date().isoformat()+'.json')).write_text(json.dumps({**output,'responseHashes':hashes},ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    temp=target.with_suffix('.tmp');temp.write_text(json.dumps(output,ensure_ascii=False,indent=2)+'\n',encoding='utf-8');temp.replace(target)
    if output['collection']['state']!='success':
        print('::warning::Customs partial or failed refresh; preserved earlier data and recorded affected months.')
    print(f"Saved {len(output['rows'])} cumulative periods; current release verified={output['collection']['currentVerified']}")

if __name__=='__main__': main()
