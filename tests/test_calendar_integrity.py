"""Regression checks for calendar basis, sourced periods and separate model versions."""
import unittest
from timeline_rules import calendar_basis, confirmed_calendar_rows, historic_calendar_years, widest_intervals, explicit_source_interval, apply_timeline, photo_for

class CalendarIntegrity(unittest.TestCase):
    def test_conflicting_ranges(self):
        self.assertEqual(widest_intervals([(1997,2010),(1998,2009)]),[(1997,2010)])
        self.assertEqual(widest_intervals([(1900,1902),(1905,1907)]),[(1900,1902),(1905,1907)])
    def test_basis(self):
        for kind in ('model','registration','mixed','approval','observation'):
            self.assertFalse(calendar_basis({'year_kind':kind}))
        self.assertFalse(calendar_basis({'year_kind':'manufacture','year_label_ko':'제조연도·최초 사용연도'}))
        self.assertEqual(calendar_basis({'year_kind':'model','annual_sale_id':'verified'}),'판매 확인')
        self.assertEqual(calendar_basis({'year_kind':'production','year_label_ko':'생산기간'}),'생산 확인')
    def test_raw_records_preserved_as_raw(self):
        row={'vehicle_id':'raw','year_kind':'registration','year':2026}
        self.assertEqual(confirmed_calendar_rows([row],2026),[])
        self.assertEqual(confirmed_calendar_rows([dict(row,annual_sale_id='sales')],2026)[0]['vehicle_id'],'raw')
    def test_production_period(self):
        row={'생산 시작(근거 기반)':'1900','생산 종료(근거 기반)':'1904','출처 URL':'https://example.org/record','개별 출처 대조 상태':'생산기간 원문 대조'}
        self.assertEqual(historic_calendar_years([row]),tuple(range(1900,1905)))
    def test_beetle(self):
        for year in range(1945,2004):
            self.assertIn('AVTIMELINE-type1',[r['vehicle_id'] for r in apply_timeline([],'비틀',year)])
        self.assertFalse(apply_timeline([],'비틀',2026))
        versions={r['vehicle_id'] for r in apply_timeline([],'비틀',2005)}
        self.assertTrue({'AVTIMELINE-new9c','AVTIMELINE-new9cfl'}<=versions)
    def test_photo_exact_year(self):
        self.assertTrue(photo_for({'vehicle_id':'AVTIMELINE-a5','year':2013})['url'].startswith('https://upload.wikimedia.org/'))
        self.assertIsNone(photo_for({'vehicle_id':'AVTIMELINE-a5','year':2016}))

if __name__=='__main__': unittest.main()
