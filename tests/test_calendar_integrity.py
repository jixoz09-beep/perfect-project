"""Regression checks for calendar basis, sourced periods and separate model versions."""
import unittest
from timeline_rules import calendar_basis, confirmed_calendar_rows, historic_calendar_years, widest_intervals, explicit_source_interval, apply_timeline, photo_for, year_ranges_label, sale_intervals, verified_research_photos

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
    def test_disjoint_years(self):
        self.assertEqual(year_ranges_label([1901,1902,1905,1906]),'1901~1902, 1905~1906년')
        self.assertEqual(year_ranges_label([]),'연도 미확인')
    def test_listing_not_sales(self):
        row={'판매 시작':'1905','판매 종료':'1911','출처 URL':'https://example.org','판매기간 검증 상태':'공식 제품군 등재 범위 확인'}
        self.assertEqual(sale_intervals(row),[])
    def test_verified_museum_photo(self):
        row={'조사 ID':'CLASSIC-00647','차량명 (원문)':'Herbert Thomson Pioneer Steam Car','제작·확인연도':'1898','사진 직접 URL':'https://collections.museumsvictoria.com.au/items/404812/media/276307/medium'}
        self.assertEqual(len(verified_research_photos([row])),1)
        self.assertEqual(verified_research_photos([dict(row, **{'제작·확인연도':'1900'})]),[])
    def test_photo_exact_year(self):
        self.assertTrue(photo_for({'vehicle_id':'AVTIMELINE-a5','year':2013})['url'].startswith('https://upload.wikimedia.org/'))
        self.assertIsNone(photo_for({'vehicle_id':'AVTIMELINE-a5','year':2016}))

if __name__=='__main__': unittest.main()
