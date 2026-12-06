"""Regression checks for calendar basis, sourced periods and separate model versions."""
import unittest
from timeline_rules import timeline_details, timeline_vehicle, enrich_family_history, dated_label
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
    def test_1922_usa_gap(self):
        rows=apply_timeline([], '',1922)
        us={r['vehicle_id'] for r in rows if r['origin_code']=='US'}
        self.assertTrue({'AVTIMELINE-ford-model-t','AVTIMELINE-detroit-model90-1922','AVTIMELINE-lincoln-touring-1922','AVTIMELINE-essex-coach-1922'} <= us)
        self.assertEqual(len(us),4)
    def test_ford_t_period_and_existing_body(self):
        for year in range(1908,1928):
            self.assertTrue(any(r['vehicle_id']=='AVTIMELINE-ford-model-t' for r in apply_timeline([],'Model T',year)))
        self.assertFalse(apply_timeline([],'Model T',1928))
        row={'vehicle_id':'existing','maker_key':'ford','origin_code':'US','av_root':'modelt','raw_model':'Model T Touring','av_body':'touring'}
        self.assertEqual(apply_timeline([row],'Model T',1922),[row])
    def test_verified_country_ranges(self):
        for term,start,end,country in (
            ('Model A',1927,1931,'US'),('Austin Seven',1922,1939,'GB'),
            ('Type NN',1924,1929,'FR'),('10 HP Type A',1919,1921,'FR'),
            ('Model AA',1936,1942,'JP')):
            for year in range(start,end+1):
                self.assertTrue(any(r['origin_code']==country for r in apply_timeline([],term,year)),(term,year))
        self.assertFalse(apply_timeline([],'Model T',1928))
    def test_peugeot_period_gap(self):
        for year in (1938,1942,1945,1949):
            self.assertTrue(any(r['vehicle_id']=='AVTIMELINE-peugeot-202' for r in apply_timeline([],'Peugeot 202',year)))
        for year in (1943,1944,1950):
            self.assertFalse(apply_timeline([],'Peugeot 202',year))
    def test_new_history_and_specifications(self):
        d=timeline_details('AVTIMELINE-detroit-model90-1922')
        self.assertTrue(d['history_ko'])
        self.assertTrue(any(x['label_ko']=='축거' and x['value']=='2540' for x in d['specifications']))
        self.assertTrue(d['sources'][0]['url'].startswith('https://'))
        self.assertEqual(dated_label(timeline_vehicle('AVTIMELINE-detroit-model90-1922')),'1922년 제작 확인')
    def test_family_history_only_for_exact_identity(self):
        a=enrich_family_history({'maker_key':'opel','av_root':'astra'}, {})
        b=enrich_family_history({'maker_key':'vauxhall','av_root':'astra'}, {})
        self.assertIn('1991',a['history_ko'])
        self.assertIn('1980',b['history_ko'])
        self.assertEqual(enrich_family_history({'maker_key':'other','av_root':'astra'}, {}),{})
        self.assertEqual(enrich_family_history({'maker_key':'honda','raw_model':'NSX unrelated'}, {}),{})
    def test_bmw_body_periods(self):
        expected={1929:4,1930:4,1931:3,1932:2,1933:0}
        for y,n in expected.items():
            self.assertEqual(len([r for r in apply_timeline([],'BMW 3/15',y) if r['maker_key']=='bmw']),n)
        d=timeline_details('AVTIMELINE-bmw-da2-sedan')
        self.assertTrue(any(x['label_ko']=='가격' and x['value']=='2475' for x in d['specifications']))
    def test_classic_photo_registry(self):
        for name,y in [('ford-model-t',1922),('ford-model-a',1928),('austin-seven',1922),('citroen-type-a',1919),('renault-type-nn',1926),('toyoda-aa',1936),('bmw-da2-two-seater',1930)]:
            photo=photo_for({'vehicle_id':'AVTIMELINE-'+name,'year':y})
            self.assertTrue(photo['url'].startswith('https://upload.wikimedia.org/'))
            self.assertTrue(photo['license_url'].startswith('https://creativecommons.org/'))
            self.assertIsNone(photo_for({'vehicle_id':'AVTIMELINE-'+name,'year':y+100}))
        self.assertIsNone(photo_for({'vehicle_id':'other','year':1922,'maker_key':'ford','av_root':'modelt','av_body':'coupe'}))
    def test_volvo_exact_ranges(self):
        for key,a,b in [('ov4',1927,1929),('pv4',1927,1929),('pv36',1935,1938),('pv444',1946,1958),('pv544',1958,1965),('pv60',1946,1950)]:
            vid='AVTIMELINE-volvo-'+key
            for y in range(a,b+1):
                self.assertIn(vid,{r['vehicle_id'] for r in apply_timeline([], '', y)})
            for y in (a-1,b+1):
                self.assertNotIn(vid,{r['vehicle_id'] for r in apply_timeline([], '', y)})
        self.assertEqual(calendar_basis(timeline_vehicle('AVTIMELINE-detroit-model90-1922')),'제작 확인')
        self.assertEqual(calendar_basis(timeline_vehicle('AVTIMELINE-renault-kj-intro')),'출시·공개 기록')
        self.assertEqual(calendar_basis(timeline_vehicle('AVTIMELINE-lincoln-touring-1922')),'차량 역사 기록')
    def test_additional_photo_attribution(self):
        for key,y in [('lincoln-touring-1922',1922),('peugeot-201',1930),('peugeot-203',1950),('volvo-pv36',1935),('volvo-pv60',1946),('volvo-ov4',1927)]:
            photo=photo_for({'vehicle_id':'AVTIMELINE-'+key,'year':y})
            self.assertTrue(photo and photo['source_page'].startswith('https://commons.wikimedia.org/wiki/File:'))
            self.assertIn('creativecommons.org',photo['license_url'])
            self.assertIsNone(photo_for({'vehicle_id':'AVTIMELINE-'+key,'year':y+100}))
        self.assertIn('/3/38/',photo_for({'vehicle_id':'AVTIMELINE-lincoln-touring-1922','year':1922})['url'])
    def test_bmw_303_body_specific_ranges(self):
        for year,n in ((1932,0),(1933,5),(1934,4),(1935,0)):
            self.assertEqual(len([r for r in apply_timeline([], 'BMW 303',year) if r.get('av_root')=='303']),n)
        d=timeline_details('AVTIMELINE-bmw-303-convertible2')
        self.assertTrue(any(x['label_ko']=='생산량' and x['value']=='27' for x in d['specifications']))
        self.assertTrue(any(x['label_ko']=='판매가격' and x['value']=='4600' for x in d['specifications']))
    def test_pv6502_family_range(self):
        for y in range(1929,1934):
            self.assertIn('AVTIMELINE-volvo-pv6502',{r['vehicle_id'] for r in apply_timeline([], '볼보',y)})
        self.assertNotIn('AVTIMELINE-volvo-pv6502',{r['vehicle_id'] for r in apply_timeline([], '볼보',1934)})
    def test_audited_country_gap_ranges(self):
        for key,a,b,country in (
            ('hyundai-pony-family',1975,1990,'KR'),
            ('hyundai-stellar-family',1983,1997,'KR'),
            ('hyundai-pony-excel-family',1985,1989,'KR'),
            ('skoda-octavia1959-saloon',1959,1964,'CZ'),
            ('skoda-octavia1961-combi',1961,1971,'CZ'),
            ('skoda-1000mb',1964,1969,'CZ'),
            ('skoda-110r',1970,1980,'CZ'),
            ('skoda-favorit-family',1987,1994,'CZ'),
            ('skoda-felicia1994-hatch',1994,2001,'CZ'),
            ('skoda-felicia1995-combi',1995,2001,'CZ'),
            ('skoda-felicia1995-pickup',1995,2001,'CZ'),
            ('daf-600',1959,1963,'NL'),('daf-33',1967,1974,'NL')):
            vid='AVTIMELINE-'+key
            for y in range(a,b+1):
                self.assertIn(vid,{r['vehicle_id'] for r in apply_timeline([], '', y) if r['origin_code']==country})
            for y in (a-1,b+1):
                self.assertNotIn(vid,{r['vehicle_id'] for r in apply_timeline([], '', y)})
        self.assertEqual(timeline_vehicle('AVTIMELINE-hyundai-pony-family')['gap_scope'],'family')
    def test_western_country_gap_batch(self):
        cases=(('renault-4-family',1961,1992,'FR'),('citroen-2cv-family',1949,1990,'FR'),
               ('peugeot-205-family',1983,1998,'FR'),('morris-minor-family',1948,1971,'GB'),
               ('mini-1969-van',1969,1983,'GB'),('fiat-600-family',1955,1970,'IT'),
               ('ford-v8-1932',1932,1932,'US'),('ford-v8-1933',1933,1933,'US'),
               ('ford-v8-1934',1934,1934,'US'))
        for key,a,b,country in cases:
            vid='AVTIMELINE-'+key
            for y in range(a,b+1):
                self.assertIn(vid,{r['vehicle_id'] for r in apply_timeline([], '', y) if r['origin_code']==country})
            for y in (a-1,b+1):
                self.assertNotIn(vid,{r['vehicle_id'] for r in apply_timeline([], '', y)})
        for key1,key2,y in (('morris-mini-mk1','morris-mini-mk2',1967),
                            ('morris-mini-traveller-mk1','morris-mini-traveller-mk2',1967),
                            ('fiat-500-d','fiat-500-f-l',1965),('fiat-500-f-l','fiat-500-r',1972)):
            ids={r['vehicle_id'] for r in apply_timeline([], '', y)}
            self.assertTrue({'AVTIMELINE-'+key1,'AVTIMELINE-'+key2}<=ids)
    def test_holden_and_other_audited_country_ranges(self):
        cases=(("holden-fx",1948,1953,"AU"),("holden-fj",1953,1956,"AU"),("holden-fe",1956,1958,"AU"),("holden-fb",1960,1961,"AU"),("holden-ek",1961,1962,"AU"),("holden-ej",1962,1963,"AU"),("holden-eh",1963,1965,"AU"),("holden-hd",1965,1966,"AU"),("holden-hr",1966,1968,"AU"),("holden-hk",1968,1969,"AU"),("holden-ht",1969,1970,"AU"),("holden-hg",1970,1971,"AU"),("holden-hq",1971,1974,"AU"),("holden-hj",1974,1976,"AU"),("holden-hx",1976,1977,"AU"),("holden-hz",1977,1980,"AU"),("holden-wb",1980,1985,"AU"),("holden-vb",1978,1980,"AU"),("holden-vc",1980,1981,"AU"),("holden-vh",1981,1984,"AU"),("holden-vk",1984,1986,"AU"),("holden-vl",1986,1988,"AU"),("holden-vn",1988,1991,"AU"),("dacia-1300",1969,1979,"RO"),("dacia-1310",1979,2004,"RO"),("maruti-800-family",1983,2014,"IN"),("tata-indica-family",1998,2018,"IN"),("hindustan-ambassador-family",1957,2014,"IN"),("gaz-m20-family",1946,1958,"RU"))
        for key,a,b,country in cases:
            vid='AVTIMELINE-'+key
            for y in range(a,b+1):
                self.assertIn(vid,{r['vehicle_id'] for r in apply_timeline([], '', y) if r['origin_code']==country})
            for y in (a-1,b+1):
                self.assertNotIn(vid,{r['vehicle_id'] for r in apply_timeline([], '', y)})
        for y in range(1960,1992):
            self.assertTrue(any(r['origin_code']=='AU' for r in apply_timeline([], '', y)))
        for y in range(1960,2015):
            self.assertTrue(any(r['origin_code']=='IN' for r in apply_timeline([], '', y)))
    def test_additional_gap_intervals(self):
        cases=(("holden-fc",1958,1960,"AU"),("dacia-1100",1968,1972,"RO"),("gaz-m21-first",1956,1958,"RU"),("gaz-m21-second",1958,1962,"RU"),("gaz-m21-third",1962,1970,"RU"),("gaz-24-family",1970,1985,"RU"),("lada-2101-family",1970,1988,"RU"),("lada-2107",1982,2012,"RU"))
        for key,a,b,country in cases:
            vid='AVTIMELINE-'+key
            for y in range(a,b+1):
                self.assertIn(vid,{r['vehicle_id'] for r in apply_timeline([], '', y) if r['origin_code']==country})
            for y in (a-1,b+1):
                self.assertNotIn(vid,{r['vehicle_id'] for r in apply_timeline([], '', y)})
        for y in range(1946,2013):
            self.assertTrue(any(r['origin_code']=='RU' for r in apply_timeline([], '', y)),y)
        for y in range(1948,1992):
            self.assertTrue(any(r['origin_code']=='AU' for r in apply_timeline([], '', y)),y)
    def test_volvo_seat_gap_batch(self):
        cases=(("volvo-pv6539",1933,1937,"SE"),("volvo-pv517",1936,1945,"SE"),("volvo-pv80110",1938,1947,"SE"),("volvo-pv8214",1947,1948,"SE"),("volvo-142",1967,1974,"SE"),("volvo-144",1966,1974,"SE"),("volvo-145",1967,1974,"SE"),("volvo-164",1968,1975,"SE"),("volvo-244",1974,1993,"SE"),("volvo-245",1974,1993,"SE"),("volvo-850-sedan",1991,1996,"SE"),("volvo-850-wagon",1993,1996,"SE"),("volvo-s40-gen1",1995,2004,"SE"),("volvo-v40-gen1",1995,2004,"SE"),("seat-ibiza-gen1",1984,1993,"ES"),("seat-ibiza-gen2",1993,2002,"ES"),("seat-ibiza-gen3-pre",2002,2006,"ES"),("seat-ibiza-gen3-fl",2006,2009,"ES"))
        for key,a,b,country in cases:
            vid='AVTIMELINE-'+key
            for y in range(a,b+1):
                self.assertIn(vid,{r['vehicle_id'] for r in apply_timeline([], '', y) if r['origin_code']==country})
            for y in (a-1,b+1):
                self.assertNotIn(vid,{r['vehicle_id'] for r in apply_timeline([], '', y)})
        ids={r['vehicle_id'] for r in apply_timeline([], 'Ibiza',2006)}
        self.assertTrue({'AVTIMELINE-seat-ibiza-gen3-pre','AVTIMELINE-seat-ibiza-gen3-fl'}<=ids)
    def test_japan_netherlands_czech_evidence(self):
        for key,a,b,country in (("kwaishinsha-dat1914",1914,1914,"JP"),("kwaishinsha-dat41",1919,1919,"JP"),("hakuyosha-automo",1921,1921,"JP"),("datsun-14-pickup",1935,1935,"JP"),("toyota-sa",1947,1952,"JP"),("toyota-corona-family",1957,2001,"JP"),("toyota-publica-family",1961,1988,"JP"),("mazda-r360-intro",1960,1960,"JP"),("mazda-carol360-intro",1962,1962,"JP"),("skoda-1101-1102-family",1946,1952,"CZ"),("skoda-1200-family",1952,1956,"CZ"),("skoda-1201-family",1956,1961,"CZ"),("daf-44-family",1966,1974,"NL"),("donkervoort-s7",1978,1980,"NL"),("donkervoort-s8",1980,1980,"NL"),("donkervoort-s8a",1985,1992,"NL"),("donkervoort-d10",1988,1988,"NL"),("donkervoort-d8-zetec",1992,1992,"NL"),("donkervoort-d8-audi",1999,1999,"NL"),("donkervoort-d8-gt",2007,2007,"NL"),("donkervoort-d8-gto",2011,2011,"NL")):
            vid='AVTIMELINE-'+key
            for y in range(a,b+1):
                self.assertIn(vid,{r['vehicle_id'] for r in apply_timeline([], '', y) if r['origin_code']==country})
            for y in (a-1,b+1):
                self.assertNotIn(vid,{r['vehicle_id'] for r in apply_timeline([], '', y)})
        self.assertEqual(calendar_basis(timeline_vehicle('AVTIMELINE-mazda-r360-intro')),'출시·공개 기록')
        self.assertEqual(calendar_basis(timeline_vehicle('AVTIMELINE-toyota-sa')),'생산기간 근거')
    def test_mercedes_historical_production_ranges(self):
        for key,a,b in (("mercedes-625",1923,1924),("mercedes-104065",1923,1924),("mercedes-400-w836",1924,1929),("mercedes-630-w9456",1924,1929),("mercedes-stuttgart200-w02",1926,1933),("mercedes-1255-w03",1926,1927),("mercedes-320-w04",1927,1928),("mercedes-s-w9856",1927,1928),("mercedes-ss-w06",1928,1933),("mercedes-ssk-w06ii",1928,1932),("mercedes-stuttgart260-w11",1929,1933),("mercedes-770-w07",1930,1938),("mercedes-170-w15",1931,1936),("mercedes-130-w23",1934,1936),("mercedes-500k-w29",1934,1936),("mercedes-540k-w29",1936,1939),("mercedes-260d-w138",1936,1940),("mercedes-770-w150",1938,1943)):
            vid='AVTIMELINE-'+key
            for y in range(a,b+1):
                self.assertIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y)})
            for y in (a-1,b+1):
                self.assertNotIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y)})
        ids={r['vehicle_id'] for r in apply_timeline([], '',1938)}
        self.assertTrue({'AVTIMELINE-mercedes-770-w07','AVTIMELINE-mercedes-770-w150'}<=ids)
    def test_polish_czech_historical_records(self):
        for key,a,b,country in (("fso-warszawa-family",1951,1973,"PL",),("fso-syrena-family",1957,1972,"PL",),("fso-125p-family",1967,1991,"PL",),("fso-polonez-family",1978,2002,"PL",),("lk-voiturette-a",1905,1907,"CZ",),("lk-s-intro",1911,1924,"CZ",),("skoda-110-family",1925,1929,"CZ",),("skoda-422-family",1930,1932,"CZ",),("skoda-420-intro",1933,1933,"CZ",),("skoda-superb640-family",1935,1936,"CZ",),):
            vid='AVTIMELINE-'+key
            for y in range(a,b+1):
                self.assertIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y) if r['origin_code']==country})
            for y in (a-1,b+1):
                self.assertNotIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y)})
        self.assertEqual(calendar_basis(timeline_vehicle('AVTIMELINE-lk-s-intro')),'생산기간 근거')
        self.assertEqual(calendar_basis(timeline_vehicle('AVTIMELINE-skoda-superb640-family')),'생산기간 근거')
    def test_turkey_romania_brazil_gap_ranges(self):
        for key,a,b,country in (("anadol-a1-mk1",1966,1972,"TR",),("anadol-a1-mk2",1972,1975,"TR",),("anadol-a2-mk1",1971,1972,"TR",),("anadol-a2-mk2",1972,1975,"TR",),("anadol-a2-sl",1976,1981,"TR",),("anadol-stc16",1973,1975,"TR",),("anadol-sv1600",1973,1981,"TR",),("anadol-bocek",1975,1977,"TR",),("anadol-a8",1981,1984,"TR",),("otosan500-early",1971,1975,"TR",),("otosan500-fl",1976,1986,"TR",),("otosan600d",1987,1991,"TR",),("aro-ims57",1957,1959,"RO",),("aro-ims59",1959,1963,"RO",),("aro-m461",1964,1969,"RO",),("aro-m461c",1969,1975,"RO",),("aro-24",1972,2006,"RO",),("aro-10-intro",1980,1980,"RO",),("gurgel-qt",1969,1971,"BR",),("gurgel-bugato",1970,1971,"BR",),("gurgel-x10",1975,1977,"BR",),("gurgel-x12",1975,1995,"BR",),("gurgel-g800",1982,1988,"BR",),("gurgel-br800",1988,1991,"BR",),("gurgel-supermini",1992,1995,"BR",),("gurgel-carajas",1984,1989,"BR",),("gurgel-xef",1983,1986,"BR",),("gurgel-motomachine",1990,1992,"BR",),):
            vid='AVTIMELINE-'+key
            for y in range(a,b+1):
                ids={r['vehicle_id'] for r in apply_timeline([], '',y) if r['origin_code']==country}
                if key=='anadol-bocek' and y==1976:self.assertNotIn(vid,ids)
                else:self.assertIn(vid,ids)
            for y in (a-1,b+1):self.assertNotIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y)})
        self.assertEqual(dated_label(timeline_vehicle('AVTIMELINE-anadol-bocek')),'1975, 1977년 생산 계보')
    def test_seat_saab_documented_periods(self):
        for key,a,b,country in (("seat-1400-original",1953,1954,"ES",),("seat-1400a",1954,1956,"ES",),("seat-1400b",1956,1960,"ES",),("seat-600n",1957,1963,"ES",),("seat-600d",1963,1970,"ES",),("seat-600e",1970,1973,"ES",),("seat-800",1964,1967,"ES",),("seat-600formichetta",1962,1967,"ES",),("seat-1500-monofaro",1963,1968,"ES",),("seat-1500-bifaro",1968,1972,"ES",),("seat-850-spider",1969,1972,"ES",),("seat-124-series1",1968,1971,"ES",),("seat-127-series1",1972,1977,"ES",),("seat-127-series2",1977,1981,"ES",),("seat-133",1974,1979,"ES",),("seat-1200sport",1975,1979,"ES",),("seat-128",1976,1979,"ES",),("saab-92-family",1949,1956,"SE",),("saab-95-family",1959,1978,"SE",),("saab-96-family",1960,1980,"SE",),("saab-99-family",1968,1984,"SE",),("saab-900-classic",1978,1993,"SE",),("saab-9000-family",1984,1998,"SE",),):
            vid='AVTIMELINE-'+key
            for y in range(a,b+1):
                self.assertIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y) if r['origin_code']==country})
            for y in (a-1,b+1):self.assertNotIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y)})
        for year in range(1957,1980):self.assertTrue(any(r['origin_code']=='ES' for r in apply_timeline([], '',year)))
    def test_land_cruiser_official_sales_periods(self):
        for key,a,b in (("toyota-landcruiser-bj",1951,1956,),("toyota-landcruiser-20",1955,1959,),("toyota-landcruiser-40",1960,1986,),("toyota-landcruiser-50",1967,1981,),("toyota-landcruiser-60",1980,1990,),("toyota-landcruiser-80",1989,1998,),("toyota-landcruiser-90",1996,2002,),("toyota-landcruiser-100",1998,2007,),("toyota-landcruiser-120",2002,2009,),("toyota-landcruiser-200",2007,2021,),):
            vid='AVTIMELINE-'+key
            for y in range(a,b+1):
                self.assertIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y) if r['origin_code']=='JP'})
            for y in (a-1,b+1):self.assertNotIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y)})
            self.assertEqual(calendar_basis(timeline_vehicle(vid)),'판매 확인')
            self.assertIn('판매 계보',dated_label(timeline_vehicle(vid)))
        existing={'vehicle_id':'test-lc90','maker_key':'toyota','origin_code':'JP','av_root':'landcruiser','raw_model':'Land Cruiser Prado 90','model_ko':'랜드크루저 프라도 90'}
        ids={r['vehicle_id'] for r in apply_timeline([existing],'랜드크루저',1998)}
        self.assertIn('test-lc90',ids)
        self.assertNotIn('AVTIMELINE-toyota-landcruiser-90',ids)
        self.assertIn('AVTIMELINE-toyota-landcruiser-100',ids)
    def test_proton_holden_documented_coverage(self):
        for key,a,b,country,basis in (("proton-saga-sedan-intro",1985,1985,"MY","introduction",),("proton-saga-aeroback-intro",1987,1987,"MY","introduction",),("proton-saga-iswara-intro",1992,1992,"MY","introduction",),("proton-wira-sedan-intro",1993,1993,"MY","introduction",),("proton-wira-aeroback-intro",1993,1993,"MY","introduction",),("proton-satria-first-intro",1994,1994,"MY","introduction",),("proton-perdana-first-intro",1995,1995,"MY","introduction",),("proton-tiara",1996,2000,"MY","production",),("proton-putra",1996,2001,"MY","production",),("proton-waja-intro",2000,2000,"MY","introduction",),("proton-juara",2001,2003,"MY","production",),("proton-arena-intro",2002,2002,"MY","introduction",),("proton-gen2-intro",2004,2004,"MY","introduction",),("proton-savvy-intro",2005,2005,"MY","introduction",),("proton-satria-neo-intro",2006,2006,"MY","introduction",),("proton-persona-2007-intro",2007,2007,"MY","introduction",),("proton-saga-second-intro",2008,2008,"MY","introduction",),("proton-exora-intro",2009,2009,"MY","introduction",),("proton-inspira-intro",2010,2010,"MY","introduction",),("proton-preve-intro",2012,2012,"MY","introduction",),("proton-suprima-s-intro",2013,2013,"MY","introduction",),("proton-iriz-intro",2014,2014,"MY","introduction",),("holden-vg",1990,1991,"AU","production",),("holden-vq",1990,1994,"AU","production",),("holden-vp",1991,1993,"AU","production",),("holden-vr",1993,1995,"AU","production",),("holden-vs",1995,1997,"AU","production",),("holden-vt",1997,2000,"AU","production",),("holden-vx",2000,2002,"AU","production",),("holden-vu",2000,2002,"AU","production",),("holden-vy",2002,2004,"AU","production",),("holden-wk",2003,2004,"AU","production",),("holden-vz-sedan",2004,2006,"AU","production",),("holden-vz-wagon",2004,2007,"AU","production",),("holden-ve",2006,2013,"AU","production",),("holden-vf",2013,2017,"AU","production",),):
            vid='AVTIMELINE-'+key
            for y in range(a,b+1):
                self.assertIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y) if r['origin_code']==country})
            for y in (a-1,b+1):self.assertNotIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y)})
            self.assertEqual(calendar_basis(timeline_vehicle(vid)),{'production':'생산기간 근거','introduction':'출시·공개 기록'}[basis])
        for y in range(1991,2018):self.assertTrue(any(r['origin_code']=='AU' for r in apply_timeline([], '',y)))
    def test_perodua_documented_coverage(self):
        for key,a,b,basis in (("perodua-kancil-early",1994,1997,"production",),("perodua-kancil-fl1",1997,2000,"production",),("perodua-kancil-fl2",2000,2002,"production",),("perodua-kancil-fl3",2002,2009,"production",),("perodua-rusa-family",1996,2007,"production",),("perodua-kembara-family",1998,2007,"production",),("perodua-kenari-family",2000,2009,"production",),("perodua-kelisa-family",2001,2007,"production",),("perodua-nautica-intro",2008,2008,"introduction",),("perodua-myvi-gen1-pre",2005,2008,"sale",),("perodua-myvi-gen1-fl",2008,2012,"sale",),("perodua-myvi-gen2-pre",2011,2015,"sale",),("perodua-myvi-gen2-fl",2015,2017,"sale",),("perodua-myvi-gen3-intro",2017,2017,"introduction",),("perodua-myvi-gen3-fl-intro",2021,2021,"introduction",),("perodua-viva-family",2007,2014,"production",),("perodua-alza-intro",2009,2009,"introduction",),("perodua-axia-intro",2014,2014,"introduction",),("perodua-axia-fl1-intro",2017,2017,"introduction",),("perodua-axia-fl2-intro",2019,2019,"introduction",),("perodua-bezza-intro",2016,2016,"introduction",),("perodua-aruz-intro",2019,2019,"introduction",),("perodua-ativa-intro",2021,2021,"introduction",),):
            vid='AVTIMELINE-'+key
            for y in range(a,b+1):
                self.assertIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y) if r['origin_code']=='MY'})
            for y in (a-1,b+1):self.assertNotIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y)})
            self.assertEqual(calendar_basis(timeline_vehicle(vid)),{'production':'생산기간 근거','introduction':'출시·공개 기록','sale':'판매 확인'}[basis])
        for y in range(1994,2018):self.assertTrue(any(r['origin_code']=='MY' for r in apply_timeline([], '',y)))
    def test_historic_museum_coverage(self):
        for key,a,b,country,basis in (("spyker-5hp-1900",1900,1900,"NL","manufacture",),("spyker-1216-1905",1905,1905,"NL","manufacture",),("spyker-1418-1906",1906,1906,"NL","manufacture",),("spyker-1522-1907",1907,1907,"NL","manufacture",),("spyker-7hp-1912",1912,1912,"NL","manufacture",),("spyker-c1-1919",1919,1919,"NL","manufacture",),("spyker-c4-coupe-1922",1922,1922,"NL","manufacture",),("spyker-c4-torpedo-1924",1924,1924,"NL","manufacture",),("eysink-1012-1912",1912,1912,"NL","manufacture",),("wartburg-311312",1955,1966,"DD","production",),("wartburg-353-family",1966,1988,"DD","production",),("wartburg-13-family",1988,1991,"DD","production",),("ifa-f9-eisenach",1953,1955,"DD","production",),("fiat-topolino-family",1936,1955,"IT","production",),("fiat-508-balilla-intro",1932,1932,"IT","introduction",),("fiat-508c-intro",1937,1937,"IT","introduction",),):
            vid='AVTIMELINE-'+key
            for y in range(a,b+1):self.assertIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y) if r['origin_code']==country})
            for y in (a-1,b+1):self.assertNotIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y)})
            self.assertEqual(calendar_basis(timeline_vehicle(vid)),{'production':'생산기간 근거','introduction':'출시·공개 기록','manufacture':'제작 확인'}[basis])
    def test_early_italian_belgian_records(self):
        for key,a,b,country,basis in (("fiat-8hp",1901,1902,"IT","production",),("fiat-1216hp",1901,1902,"IT","production",),("ceirano-5hp",1901,1901,"IT","production",),("fiat-1824hp",1907,1908,"IT","production",),("itala-3545hp-family",1907,1915,"IT","production",),("aquilaitaliana-2530hp",1909,1912,"IT","production",),("fiat-zeroa",1913,1915,"IT","production",),("lancia-lambda-family",1923,1931,"IT","production",),("lancia-beta-early-intro",1909,1909,"IT","introduction",),("lancia-gamma-early-intro",1910,1910,"IT","introduction",),("lancia-delta-early-intro",1911,1911,"IT","introduction",),("lancia-kappa-early-intro",1919,1919,"IT","introduction",),("lancia-aprilia-first",1937,1939,"IT","production",),("lancia-aprilia-second",1939,1949,"IT","production",),("fiat-525ss",1929,1931,"IT","production",),("fn-victoria35-1900",1900,1900,"BE","manufacture",),("fn-1500s-1925",1925,1925,"BE","manufacture",),("minerva-oo-1921",1921,1921,"BE","manufacture",),):
            vid='AVTIMELINE-'+key
            for y in range(a,b+1):self.assertIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y) if r['origin_code']==country})
            for y in (a-1,b+1):self.assertNotIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y)})
            self.assertEqual(calendar_basis(timeline_vehicle(vid)),{'production':'생산기간 근거','introduction':'출시·공개 기록','manufacture':'제작 확인'}[basis])
    def test_early_british_german_records(self):
        for key,a,b,country,basis in (("hancock-infant-1829",1829,1829,"GB","manufacture",),("hancock-enterprise-1833",1833,1833,"GB","recorded",),("hancock-automaton-1836",1836,1836,"GB","introduction",),("benz-1888-patentcar",1888,1888,"DE","recorded",),("benz-victoria-1893",1893,1893,"DE","introduction",),("benz-velo-family",1894,1900,"DE","production",),("mercedes-811hp",1901,1903,"DE","production",),("mercedes-simplex40-intro",1902,1902,"DE","introduction",),("mercedes-simplex60-intro",1903,1903,"DE","introduction",),("lanchester-no2-1897",1897,1897,"GB","manufacture",),("foster-steam-1901",1901,1901,"GB","manufacture",),("daimler-gb-22hp-1902",1902,1902,"GB","introduction",),("daimler-gb-22hp-tonneau-1903",1903,1903,"GB","manufacture",),("lanchester-38hp-1913",1913,1913,"GB","manufacture",),):
            vid='AVTIMELINE-'+key
            for y in range(a,b+1):self.assertIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y) if r['origin_code']==country})
            for y in (a-1,b+1):self.assertNotIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y)})
            self.assertEqual(calendar_basis(timeline_vehicle(vid)),{'production':'생산기간 근거','introduction':'출시·공개 기록','manufacture':'제작 확인','recorded':'차량 역사 기록'}[basis])
    def test_early_french_american_records(self):
        for key,a,b,country,basis in (("bollee-obeissante-1873",1873,1873,"FR","manufacture",),("bollee-mancelle-1878",1878,1878,"FR","manufacture",),("dedion-steam-tricycle-1883",1883,1883,"FR","recorded",),("serpollet-tricycle-1888",1888,1888,"FR","manufacture",),("panhard-early-1891",1891,1891,"FR","manufacture",),("bollee-visavis-1896",1896,1896,"FR","manufacture",),("leonbollee-tricycle-1896",1896,1896,"FR","manufacture",),("roper-steam-carriage-1863",1863,1863,"US","recorded",),("roper-steam-carriage-1865",1865,1865,"US","manufacture",),("duryea-motorcarriage-1893",1893,1893,"US","recorded",),("haynes-pioneer-1894",1894,1894,"US","manufacture",),("stanley-first-steamer-1897",1897,1897,"US","manufacture",),("benz-comfortable-1896",1896,1899,"DE","production",),("winton-touring-1900",1900,1900,"US","manufacture",),):
            vid='AVTIMELINE-'+key
            for y in range(a,b+1):self.assertIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y) if r['origin_code']==country})
            for y in (a-1,b+1):self.assertNotIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y)})
            self.assertEqual(calendar_basis(timeline_vehicle(vid)),{'production':'생산기간 근거','manufacture':'제작 확인','recorded':'차량 역사 기록'}[basis])
    def test_czech_early_documented_periods(self):
        for key,a,b in (("lk-lw-tricycle",1905,1911,),("lk-e-montenegro",1908,1909,),("skoda-645-family",1929,1934,),("skoda-popular-family",1934,1946,),("skoda-rapid-1935-family",1935,1938,),("skoda-rapid-ohv-family",1938,1947,),("skoda-rapid-motorway",1939,1941,),("skoda-favorit-prewar",1936,1941,),("skoda-superb902",1936,1936,),("skoda-superb913",1936,1939,),("skoda-superb924-family",1938,1949,),):
            vid='AVTIMELINE-'+key
            for y in range(a,b+1):self.assertIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y) if r['origin_code']=='CZ'})
            for y in (a-1,b+1):self.assertNotIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y)})
            self.assertEqual(calendar_basis(timeline_vehicle(vid)),'생산기간 근거')
            self.assertTrue(timeline_details(vid)['sources'])
    def test_praga_tatra_historic_periods(self):
        for key,a,b,basis in (("praga-charon-family",1907,1911,"production",),("praga-grand-family",1912,1932,"production",),("praga-alfa-family",1913,1942,"production",),("praga-piccolo-family",1924,1941,"production",),("praga-lady-family",1935,1946,"production",),("praga-golden-early",1934,1935,"production",),("praga-golden-late",1937,1938,"production",),("praga-baby-cabrio-1934",1934,1934,"manufacture",),("tatra-11-intro",1923,1923,"introduction",),("tatra-v570-1933",1933,1933,"manufacture",),("tatra-57-first-family",1931,1935,"production",),("tatra-77a-1937",1937,1937,"manufacture",),("tatra-87-family",1936,1950,"production",),("tatra-97-family",1937,1939,"production",),("tatra-600-family",1947,1952,"production",),):
            vid='AVTIMELINE-'+key
            for y in range(a,b+1):self.assertIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y) if r['origin_code']=='CZ'})
            for y in (a-1,b+1):self.assertNotIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y)})
            self.assertEqual(calendar_basis(timeline_vehicle(vid)),{'production':'생산기간 근거','manufacture':'제작 확인','introduction':'출시·공개 기록'}[basis])
            self.assertTrue(timeline_details(vid)['sources'])
    def test_belgian_swiss_classic_coverage(self):
        for key,a,b,country,basis in (("minerva-early-1899",1899,1899,"BE","introduction",),("minerva-type-c",1904,1905,"BE","production",),("minerva-type-a-minervette",1905,1906,"BE","production",),("minerva-type-k",1907,1907,"BE","production",),("minerva-type-l",1908,1909,"BE","production",),("minerva-knight-38-family",1908,1914,"BE","production",),("minerva-knight-26-family",1910,1914,"BE","production",),("minerva-knight-20-postwar",1919,1924,"BE","production",),("minerva-type-al",1930,1936,"BE","production",),("nagant-type-d-1909",1909,1909,"BE","manufacture",),("fondu-cf-1906",1906,1906,"BE","manufacture",),("vivinus-duc-1900",1900,1900,"BE","manufacture",),("martini-gc-1913",1913,1913,"CH","manufacture",),("picpic-r2-1919",1919,1919,"CH","manufacture",),("turicum-no2-1904",1904,1904,"CH","recorded",),("fischer-1028-1913",1913,1913,"CH","manufacture",),):
            vid='AVTIMELINE-'+key
            for y in range(a,b+1):self.assertIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y) if r['origin_code']==country})
            for y in (a-1,b+1):self.assertNotIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y)})
            self.assertEqual(calendar_basis(timeline_vehicle(vid)),{'production':'생산기간 근거','manufacture':'제작 확인','introduction':'출시·공개 기록','recorded':'차량 역사 기록'}[basis])
            self.assertTrue(timeline_details(vid)['sources'])
    def test_austrian_swiss_museum_records(self):
        for key,a,b,country,basis in (("steyr-baby-50-55",1936,1940,"AT","production",),("steyr-220-family",1937,1941,"AT","production",),("lohner-porsche-electric-1900",1900,1900,"AT","recorded",),("austrodaimler-adme-1922",1922,1922,"AT","manufacture",),("popp-patentmotorwagen",1898,1899,"CH","production",),("turicum-type-d-1912",1912,1912,"CH","recorded",),("monteverdi-sierra-1978",1978,1978,"CH","manufacture",),):
            vid='AVTIMELINE-'+key
            for y in range(a,b+1):self.assertIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y) if r['origin_code']==country})
            for y in (a-1,b+1):self.assertNotIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y)})
            self.assertEqual(calendar_basis(timeline_vehicle(vid)),{'production':'생산기간 근거','manufacture':'제작 확인','recorded':'차량 역사 기록'}[basis])
            self.assertTrue(timeline_details(vid)['sources'])
    def test_east_german_distinct_body_records(self):
        for key,a,b,basis in (("awz-p70-sedan",1955,1959,"production",),("awz-p70-wagon",1956,1959,"production",),("awz-p70-coupe",1957,1959,"production",),("trabant-p50-sedan",1958,1962,"production",),("trabant-p50-wagon",1960,1962,"production",),("trabant-p60-sedan",1962,1964,"production",),("trabant-p60-wagon",1962,1965,"production",),("trabant-601-sedan",1964,1990,"production",),("trabant-601-universal",1965,1990,"production",),("trabant-11-sedan",1990,1991,"production",),("trabant-11-universal",1990,1991,"production",),("emw-3407-1953",1953,1953,"manufacture",),):
            vid='AVTIMELINE-'+key
            for y in range(a,b+1):self.assertIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y) if r['origin_code']=='DD'})
            for y in (a-1,b+1):self.assertNotIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y)})
            self.assertEqual(calendar_basis(timeline_vehicle(vid)),{'production':'생산기간 근거','manufacture':'제작 확인'}[basis])
            self.assertTrue(timeline_details(vid)['sources'])
        ids={r['vehicle_id'] for r in apply_timeline([], '',1958)}
        self.assertTrue({'AVTIMELINE-awz-p70-sedan','AVTIMELINE-awz-p70-wagon','AVTIMELINE-awz-p70-coupe'}.issubset(ids))
    def test_korean_japanese_dutch_early_records(self):
        for key,a,b,country,basis in (("sibal-jeep-family",1955,1963,"KR","production",),("saenara-bluebird",1962,1963,"KR","production",),("shinjin-shinseong-1963",1963,1963,"KR","manufacture",),("shinjin-microbus-1962",1962,1962,"KR","introduction",),("shinjin-corona-family",1966,1969,"KR","production",),("shinjin-crown-1967",1967,1967,"KR","recorded",),("asia-fiat124-intro",1970,1970,"KR","introduction",),("kia-k360-intro",1962,1962,"KR","introduction",),("kia-t1500-intro",1963,1963,"KR","introduction",),("kia-t2000-family",1967,1973,"KR","sale",),("kia-t600-intro",1969,1969,"KR","introduction",),("kia-titan-intro",1971,1971,"KR","introduction",),("kia-boxer-intro",1971,1971,"KR","introduction",),("kia-brisa-pickup-intro",1973,1973,"KR","introduction",),("kia-brisa-sedan-intro",1974,1974,"KR","introduction",),("kia-brisa2-intro",1977,1977,"KR","introduction",),("hyundai-cortina-1968",1968,1968,"KR","introduction",),("hyundai-cortina-1971",1971,1971,"KR","introduction",),("hyundai-cortina-mk4",1977,1977,"KR","introduction",),("hyundai-cortina-mk5",1980,1980,"KR","introduction",),("ishikawajima-wolseley-a9",1922,1922,"JP","manufacture",),("ishikawajima-wolseley-cp",1924,1924,"JP","manufacture",),("sumida-l-intro",1929,1929,"JP","introduction",),("sumida-m-intro",1929,1929,"JP","introduction",),("mitsubishi-model-a",1918,1921,"JP","production",),("jitsuyo-gorham-tricar-1919",1919,1919,"JP","recorded",),("datsun-10-intro",1932,1932,"JP","introduction",),("datsun-12-phaeton-1933",1933,1933,"JP","manufacture",),("datsun-13-truck-intro",1934,1934,"JP","introduction",),("daf-a30-intro",1949,1949,"NL","introduction",),("daf-do-intro",1957,1957,"NL","introduction",),):
            vid='AVTIMELINE-'+key
            for y in range(a,b+1):
                self.assertIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y) if r['origin_code']==country})
            for y in (a-1,b+1):
                self.assertNotIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y)})
            self.assertEqual(calendar_basis(timeline_vehicle(vid)),{'production':'생산기간 근거','manufacture':'제작 확인','introduction':'출시·공개 기록','recorded':'차량 역사 기록','sale':'판매 확인'}[basis])
            self.assertTrue(timeline_details(vid)['sources'])
    def test_museum_expansion_and_attributed_photos(self):
        for key,a,b,country,basis in (("spyker-60hp-1903",1903,1903,"NL","manufacture",),("spyker-1522-landaulette-1907",1907,1907,"NL","manufacture",),("bikkers-steam-car-1907",1907,1907,"NL","manufacture",),("bambino-200-1955",1955,1955,"NL","manufacture",),("bambino-sport-intro",1957,1957,"NL","introduction",),("daf-600-proto13-1957",1957,1957,"NL","manufacture",),("rapid-swiss-volkswagen-1946",1946,1946,"CH","manufacture",),("dedion-steam-quadricycle-1887",1887,1887,"FR","manufacture",),("buffum-stanhope-1895",1895,1895,"US","manufacture",),("armstrong-hybrid-1896",1896,1896,"US","manufacture",),("lacroix-delaville-lanef-1898",1898,1898,"FR","manufacture",),("temperino-810hp-family",1918,1924,"IT","production",),("fiat-1620hp-family",1903,1906,"IT","production",),("ansaldo-tipo4-sale",1920,1921,"IT","sale",),("ansaldo-4cs-intro",1922,1922,"IT","introduction",),("ansaldo-6an-intro",1923,1923,"IT","introduction",),("ansaldo-6bn-intro",1927,1927,"IT","introduction",),("ansaldo-18-intro",1929,1929,"IT","introduction",),("ansaldo-22-intro",1929,1929,"IT","introduction",),("ansaldo-tipo10-family",1926,1929,"IT","sale",),("isotta-8-intro",1920,1920,"IT","introduction",),):
            vid='AVTIMELINE-'+key
            for y in range(a,b+1):self.assertIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y) if r['origin_code']==country})
            for y in (a-1,b+1):self.assertNotIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y)})
            self.assertTrue(timeline_details(vid)['sources'])
        for key,year,author in (("spyker-60hp-1903",1903,"Laika-vintage",),("bikkers-steam-car-1907",1907,"Alf van Beem",),("bambino-200-1955",1955,"Alf van Beem",),("armstrong-hybrid-1896",1896,"Hajotthu",),("tatra-87-family",1947,"Sicnag",),("trabant-601-sedan",1964,"Charlie",),):
            vid='AVTIMELINE-'+key
            photo=photo_for({'vehicle_id':vid,'year':year})
            self.assertTrue(photo['url'].startswith('https://upload.wikimedia.org/'))
            self.assertIn(author,photo['caption_ko'])
            self.assertTrue(photo['license_url'].startswith('https://creativecommons.org/'))
            self.assertIsNone(photo_for({'vehicle_id':vid,'year':year-1}))
    def test_british_pioneer_and_postwar_archive_records(self):
        for key,a,b,country,basis in (("gurney-steam-coach-1831",1831,1831,"GB","recorded",),("rickett-steam-car-1860",1860,1860,"GB","manufacture",),("grenville-steam-carriage-1875",1875,1875,"GB","manufacture",),("butler-petrol-cycle-1888",1888,1888,"GB","recorded",),("santler-steam-car-1889",1889,1889,"GB","manufacture",),("bremer-motor-car-1894",1894,1894,"GB","recorded",),("knight-motor-car-1895",1895,1895,"GB","manufacture",),("lanchester-prototype-1896",1896,1896,"GB","recorded",),("royalenfield-quadricycle-1900",1900,1900,"GB","manufacture",),("royce-10hp-1904",1904,1904,"GB","recorded",),("alfa-rl-super-sport",1922,1927,"IT","production",),("alfa-6c1500-super-sport",1928,1929,"IT","production",),("studebaker-champion-1947-intro",1946,1946,"US","introduction",),("studebaker-commander-1947-intro",1946,1946,"US","introduction",),("studebaker-m5-1947",1947,1947,"US","manufacture",),):
            vid='AVTIMELINE-'+key
            for y in range(a,b+1):self.assertIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y) if r['origin_code']==country})
            for y in (a-1,b+1):self.assertNotIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y)})
            self.assertEqual(calendar_basis(timeline_vehicle(vid)),{'production':'생산기간 근거','manufacture':'제작 확인','introduction':'출시·공개 기록','recorded':'차량 역사 기록'}[basis])
            self.assertTrue(timeline_details(vid)['sources'])
    def test_dutch_and_italian_historic_records(self):
        for key,a,b,country,basis in (("eysink-first-1899",1899,1899,"NL","manufacture",),("eysink-cyclecar-1913",1913,1913,"NL","recorded",),("econoom-lightcar",1913,1914,"NL","production",),("simplex-tonneau-1902",1902,1902,"NL","recorded",),("simplex-voiturette-1906",1906,1906,"NL","introduction",),("simplex-doublephaeton-1907",1907,1908,"NL","recorded",),("simplex-delivery-1907",1907,1908,"NL","recorded",),("simplex-limousine-1908",1908,1908,"NL","recorded",),("simplex-smallcar-1913",1913,1916,"NL","production",),("simplex-vanrossum-1914",1914,1914,"NL","manufacture",),("simplex-schildpad-1919",1919,1919,"NL","manufacture",),("gatso-kwik-1939",1939,1939,"NL","manufacture",),("gatso-1500-barchetta-1949",1949,1949,"NL","manufacture",),("lancia-theta-family",1913,1918,"IT","production",),("lancia-trikappa-family",1922,1925,"IT","production",),("lancia-astura-family",1931,1939,"IT","production",),("fiat-35hp-first",1899,1900,"IT","production",),):
            vid='AVTIMELINE-'+key
            for y in range(a,b+1):self.assertIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y) if r['origin_code']==country})
            for y in (a-1,b+1):self.assertNotIn(vid,{r['vehicle_id'] for r in apply_timeline([], '',y)})
            self.assertEqual(calendar_basis(timeline_vehicle(vid)),{'production':'생산기간 근거','manufacture':'제작 확인','introduction':'출시·공개 기록','recorded':'차량 역사 기록'}[basis])
            self.assertTrue(timeline_details(vid)['sources'])
        self.assertIn('차량 기록',dated_label(timeline_vehicle('AVTIMELINE-simplex-doublephaeton-1907')))
        self.assertNotIn('생산',dated_label(timeline_vehicle('AVTIMELINE-simplex-doublephaeton-1907')))
    def test_photo_exact_year(self):
        self.assertTrue(photo_for({'vehicle_id':'AVTIMELINE-a5','year':2013})['url'].startswith('https://upload.wikimedia.org/'))
        self.assertIsNone(photo_for({'vehicle_id':'AVTIMELINE-a5','year':2016}))

if __name__=='__main__': unittest.main()
