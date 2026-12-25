"""Accumulate official Pink Sheet silver observations, preserving earlier months."""
import argparse, io, json, re, math, urllib.request, urllib.error
from pathlib import Path
from datetime import datetime, timezone
import openpyxl

PAGE='https://www.worldbank.org/en/research/commodity-markets'
def extract(content):
    book=openpyxl.load_workbook(io.BytesIO(content),read_only=True,data_only=True)
    rows=list(book['Monthly Prices'].values)
    headers=[(i,row.index('Silver')) for i,row in enumerate(rows[:15]) if row.count('Silver')==1]
    if len(headers)!=1: raise ValueError('Pink Sheet Silver column missing or ambiguous')
    header,col=headers[0]
    if rows[header+1][col]!='($/troy oz)': raise ValueError('Silver units changed')
    result=[];seen=set()
    for row in rows[header+2:]:
        month=str(row[0]);match=re.fullmatch(r'(\d{4})M(\d{2})',month)
        if not match: continue
        year,monthnum=map(int,match.groups())
        date=datetime(year,monthnum,1).strftime('%Y-%m-%d')
        if year<2000: continue
        if date in seen: raise ValueError('Duplicate silver month')
        seen.add(date);value=row[col]
        if value is None or value in ('..','...','…','��'): value=None
        elif isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value<=0: raise ValueError('Invalid silver price')
        result.append({'date':date,'value':value})
    book.close()
    if len(result)<200: raise ValueError('Incomplete silver history')
    return sorted(result,key=lambda r:r['date'])

WORKBOOK_URL='https://thedocs.worldbank.org/en/doc/74e8be41ceb20fa0da750cda2f6b9e4e-0050012026/related/CMO-Historical-Data-Monthly.xlsx'
MAX_BYTES=25_000_000


def validate_freshness(rows,now):
    # Pink Sheet is released in the first business days of the month. Allow
    # through day 7 before requiring the previous month; do not call an old
    # workbook a successful update merely because downloading it worked.
    if now.day>=8:
        previous_month=(now.year-1,12) if now.month==1 else (now.year,now.month-1)
        expected=f'{previous_month[0]:04d}-{previous_month[1]:02d}-01'
    else:
        serial=now.year*12+now.month-3
        y,m=divmod(serial,12)
        expected=f'{y:04d}-{m+1:02d}-01'
    latest=max((r['date'] for r in rows if r['value'] is not None),default='')
    if latest<expected: raise ValueError(f'Pink Sheet workbook is stale: latest {latest}, expected at least {expected}')


def read_workbook(local_path=None):
    if local_path:
        if local_path.stat().st_size>MAX_BYTES: raise ValueError('Pink Sheet workbook too large')
        content=local_path.read_bytes()
    else:
        try:
            with urllib.request.urlopen(WORKBOOK_URL,timeout=60) as response: content=response.read(MAX_BYTES+1)
        except urllib.error.HTTPError as exc:
            # Do not retry a forbidden download or silently substitute a different price series.
            raise RuntimeError(f'World Bank official workbook HTTP {exc.code}. Prior archive retained; verified local workbook import is available.') from None
    if len(content)>MAX_BYTES or not content.startswith(b'PK'): raise ValueError('Invalid Pink Sheet XLSX response')
    return content


def main(argv=None):
    parser=argparse.ArgumentParser(description='Collect the official Pink Sheet Silver series')
    parser.add_argument('--workbook',type=Path,help='Import a current official World Bank XLSX obtained separately')
    args=parser.parse_args(argv)
    content=read_workbook(args.workbook)
    incoming=extract(content)
    now=datetime.now(timezone.utc)
    validate_freshness(incoming,now)
    path=Path('data/worldbank.json')
    old=json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    older=old.get('series',[{'rows':[]}])[0]['rows']
    if older and max(r['date'] for r in older if r['value'] is not None)>max(r['date'] for r in incoming if r['value'] is not None):
        raise ValueError('Pink Sheet workbook predates existing data')
    merged={r['date']:r for r in older}
    # A missing published value is a data gap, not a replacement with zero.
    merged.update({r['date']:r for r in incoming})
    series=[{'id':'WB_SILVER','name':'은','group':'metals','frequency':'M','unit':'달러/트로이온스','provider':'세계은행 Pink Sheet','sourceUrl':PAGE,'rows':sorted(merged.values(),key=lambda r:r['date'])}]
    changed=series!=old.get('series')
    data={'version':1,'status':'live','updatedAt':now.isoformat() if changed else old['updatedAt'],'workbookUrl':WORKBOOK_URL,'series':series}
    text=json.dumps(data,ensure_ascii=False,indent=2)+'\n'
    for target in [path,Path('dist/data/worldbank.json')]:
        target.parent.mkdir(parents=True,exist_ok=True);temp=target.with_suffix('.tmp');temp.write_text(text,encoding='utf-8');temp.replace(target)
    if changed:
        raw=Path('data/worldbank/raw');raw.mkdir(parents=True,exist_ok=True)
        temp=raw/'pink-sheet-monthly.tmp';temp.write_bytes(content);temp.replace(raw/'pink-sheet-monthly.xlsx')
    if args.workbook:
        # Standalone recovery does not run update-market-data.mjs, so update
        # the source status explicitly only after validation/persistence.
        status_path=Path('data/update-status.json')
        status=json.loads(status_path.read_text(encoding='utf-8')) if status_path.exists() else {'version':1,'sources':{}}
        status.setdefault('sources',{})['worldbank']={'state':'success','method':'manual_official_workbook',
            'lastAttemptAt':now.isoformat(),'lastSuccessAt':now.isoformat(),
            'lastDataUpdatedAt':data['updatedAt'],'error':None}
        status_text=json.dumps(status,ensure_ascii=False,indent=2)+'\n'
        for target in [status_path,Path('dist/data/update-status.json')]:
            target.parent.mkdir(parents=True,exist_ok=True)
            temporary=target.with_suffix('.tmp');temporary.write_text(status_text,encoding='utf-8');temporary.replace(target)
    print(f"World Bank Silver: {series[0]['rows'][0]['date']} to {series[0]['rows'][-1]['date']}; changed={changed}")


if __name__=='__main__': main()
