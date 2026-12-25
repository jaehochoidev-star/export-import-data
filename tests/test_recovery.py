import copy, importlib.util, json, unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
def module(name):
    spec=importlib.util.spec_from_file_location(name,ROOT/'scripts'/f'{name}.py')
    value=importlib.util.module_from_spec(spec);spec.loader.exec_module(value);return value
customs=module('fetch-customs')
worldbank=module('fetch-worldbank')

class Recovery(unittest.TestCase):
    def setUp(self):
        # Frozen synthetic history, independent of new production publications.
        rows=[]
        for serial in range(2024*12,2026*12+12):
            month=customs.month_name(serial)
            for window in ([10] if month=='2026-12' else [10,20,30]):
                rows.append({'month':month,'window':window,'values':{
                    product['id']:1000*(index+1)*window for index,product in enumerate(customs.PRODUCTS)}})
        self.previous={'status':'live','unit':'천 달러','products':customs.PRODUCTS,
                       'updatedAt':'2026-12-13T00:00:00+09:00','rows':rows}
        self.today=datetime(2026,12,22,10,tzinfo=timezone(timedelta(hours=9)))
        self.previous['collection']={'rotation':7}
        self.by_month={}
        for row in self.previous['rows']: self.by_month.setdefault(row['month'],[]).append(row)
        self.seen=[]
    def fake(self,month):
        self.seen.append(month)
        if month=='2024-08': raise RuntimeError('network failure')
        rows=copy.deepcopy(self.by_month.get(month,[]))
        if month=='2026-12' and len(rows)==1:
            rows.append({'month':month,'window':20,'values':{k:v*2 for k,v in rows[0]['values'].items()}})
        return rows,'mock-hash'
    @patch.object(customs.time,'sleep')
    def test_old_month_failure_does_not_discard_current(self,_sleep):
        result,_=customs.refresh_customs(self.previous,self.today,self.fake)
        self.assertEqual(self.seen[0],'2026-12')
        self.assertEqual(result['collection']['state'],'partial')
        self.assertTrue(result['collection']['currentVerified'])
        self.assertIn('2024-08',result['collection']['failedMonths'])
        self.assertEqual(result['rows'][-1]['window'],20)
        old={(r['month'],r['window']):r for r in self.previous['rows']}
        merged={(r['month'],r['window']):r for r in result['rows']}
        self.assertEqual(merged[('2024-08',20)],old[('2024-08',20)])
        self.assertTrue(old.keys()<=merged.keys())
    @patch.object(customs.time,'sleep')
    def test_current_month_failure_keeps_previous_and_labels_stale(self,_sleep):
        def failed_current(month):
            if month=='2026-12': raise RuntimeError('offline')
            return self.fake(month)
        result,_=customs.refresh_customs(self.previous,self.today,failed_current)
        self.assertFalse(result['collection']['currentVerified'])
        self.assertIn('2026-12',result['collection']['failedMonths'])
        self.assertEqual(result['rows'],self.previous['rows'])
        self.assertEqual(result['updatedAt'],self.previous['updatedAt'])
    @patch.object(customs.time,'sleep')
    def test_partial_historical_month_never_replaces_stored_month(self,_sleep):
        def truncated(month):
            if month=='2026-11': return self.by_month[month][:1],'mock'
            return self.fake(month)
        result,_=customs.refresh_customs(self.previous,self.today,truncated)
        self.assertTrue(result['collection']['currentVerified'])
        self.assertIn('2026-11',result['collection']['failedMonths'])
        self.assertEqual([r for r in result['rows'] if r['month']=='2026-11'],self.by_month['2026-11'])
    def test_release_window_after_month_boundary(self):
        self.assertEqual(customs.expected_period(datetime(2027,1,2)),('2026-12',30))
        self.assertEqual(customs.expected_period(datetime(2027,1,12)),('2027-01',10))
    def test_worldbank_stale_workbook_and_freshness(self):
        with self.assertRaisesRegex(ValueError,'stale'):
            worldbank.validate_freshness([{'date':'2026-09-01','value':65}],self.today)
        worldbank.validate_freshness([{'date':'2026-11-01','value':65}],self.today)
        with self.assertRaises(ValueError):
            worldbank.validate_freshness([{'date':'2026-11-01','value':None}],self.today)
    def test_worldbank_403_explicit_failure(self):
        from urllib.error import HTTPError
        with patch.object(worldbank.urllib.request,'urlopen',side_effect=HTTPError('https://example.test',403,'Forbidden',None,None)):
            with self.assertRaisesRegex(RuntimeError,'HTTP 403'):
                worldbank.read_workbook()

if __name__=='__main__':unittest.main()
