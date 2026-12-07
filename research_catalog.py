"""Unify sourced historical vehicle observations with the normal catalog.
Existing IDs and the original database remain immutable."""
from collections import defaultdict, Counter
from functools import lru_cache
import hashlib
import math
import re
from threading import Lock
from urllib.parse import urlsplit

import classic_research as cr
from timeline_rules import period_years, explicit_source_interval, dated_label, apply_timeline, timeline_vehicle, timeline_details, photo_source_links, confirmed_calendar_rows, historic_calendar_years, year_ranges_label, verified_research_photos, enrich_family_history

COUNTRIES = {'미국':'US','프랑스':'FR','영국':'GB','독일':'DE','이탈리아':'IT','벨기에':'BE','체코':'CZ','캐나다':'CA','네덜란드':'NL','대한민국':'KR','스페인':'ES','러시아':'RU','오스트리아':'AT','스위스':'CH','일본':'JP','호주':'AU','헝가리':'HU','스웨덴':'SE','뉴질랜드':'NZ','아르헨티나':'AR','노르웨이':'NO','소련':'SU','폴란드':'PL','파키스탄':'PK','핀란드':'FI','덴마크':'DK','동독':'DD','중국':'CN','칠레':'CL','라트비아':'LV'}
MAKER_KO = {'Peugeot':'푸조','De Dion-Bouton':'드 디옹 부통','Hudson':'허드슨','White':'화이트','Kissel':'키셀','Chalmers':'차머스','Fiat':'피아트','Franklin':'프랭클린','Overland':'오버랜드','Haynes':'헤인스','Delahaye':'들라에','Cole':'콜','Velie':'벨리','Mitchell':'미첼','Auburn':'오번','Moon':'문','Knox':'녹스','Benz & Cie.':'벤츠','Packard':'팩커드','Ford':'포드','Renault':'르노','Buick':'뷰익','Cadillac':'캐딜락','Oldsmobile':'올즈모빌','Daimler':'다임러','Winton':'윈턴','Stutz':'스터츠','Hupmobile':'허프모빌','Rolls-Royce':'롤스로이스','Napier':'네이피어','Panhard et Levassor':'파나르 르바소르','Dodge':'닷지','Chevrolet':'쉐보레','Studebaker':'스터드베이커','Pierce-Arrow':'피어스 애로','Maxwell':'맥스웰','Oakland':'오클랜드','Rambler':'램블러','Brush':'브러시','Stanley':'스탠리','Cartercar':'카터카','Simplex':'심플렉스','Locomobile':'로코모빌','Chrysler':'크라이슬러','Wolseley':'울즐리','Austin':'오스틴','Lancia':'란치아','Humber':'험버','Rover':'로버','Opel':'오펠','Darracq':'다라크','Mors':'모르스'}
WORDS={'touring':'투어링','runabout':'런어바웃','roadster':'로드스터','speedster':'스피드스터','sedan':'세단','coupe':'쿠페','coupé':'쿠페','phaeton':'페이톤','limousine':'리무진','landaulet':'란돌레','model':'모델','type':'타입','torpedo':'토르페도','victoria':'빅토리아','racer':'레이서','racing car':'경주차','electric':'전기차','steam car':'증기차','truck':'트럭','bus':'버스','chassis':'섀시','prototype':'시제품','delivery':'배달용','double':'더블','single':'싱글','light':'경량','grand prix':'그랑프리','two-seater':'2인승','four-seater':'4인승','six-cylinder':'6기통','four-cylinder':'4기통'}

def name_terms(raw, ko, makers):
    # Do not strip arbitrary normalized prefixes (e.g. Fordson -> son).
    # Callers separately supply names stripped at real word boundaries.
    return {cr.norm(n) for n in (raw,ko) if cr.norm(n)}

def value(row,key):
    return str(row.get(key) or '').strip()

def is_vehicle(row):
    return value(row,cr.KIND).startswith(('기존 차량','차량 후보')) and bool(value(row,cr.NAME) or value(row,cr.NAME_KO))

def observed_years(rows, production_only=False):
    return period_years(rows, include_observations=not production_only)


def label(raw, ko, maker, maker_ko):
    if ko and re.search('[가-힣]',ko):
        return ko
    text=ko or raw
    if maker and maker_ko and maker!=maker_ko:
        text=re.sub(r'^'+re.escape(maker)+r'(?=\s|$)',lambda _:maker_ko,text,flags=re.I)
    for word,korean in sorted(WORDS.items(),key=lambda x:-len(x[0])):
        text=re.sub(r'(?<![A-Za-z])'+re.escape(word)+r'(?![A-Za-z])',lambda _:korean,text,flags=re.I)
    return text

def sources(rows):
    out={}
    for row in rows:
        for key in cr.SOURCES:
            for url in re.findall(r'https?://[^\s<>"\x27;,|]+',value(row,key)):
                url=url.rstrip(').]')
                try:
                    parsed=urlsplit(url)
                    if parsed.scheme!='https' or not parsed.netloc or parsed.username or parsed.password: continue
                except ValueError:continue
                out[url]={'url':url,'label_ko':'차량 조사 출처'}
    return list(out.values())

def details(rows):
    hist=[]
    spec=defaultdict(list)
    for row in rows:
        for key in (*cr.HISTORY,):
            v=value(row,key)
            if v and v not in hist: hist.append(v)
        for key in (*cr.SPECS,*cr.PERIODS,'제작자·설계자'):
            v=value(row,key)
            if v and v not in spec[key]:spec[key].append(v)
    units={'전장 (mm)':'mm','전폭 (mm)':'mm','전고 (mm)':'mm','축거 (mm)':'mm','중량 (kg)':'kg','출력 (hp, 원문)':'hp','배기량 (cc)':'cc','최고속도 (km/h)':'km/h'}
    return {'photos':verified_research_photos(rows),'photo_source_links':photo_source_links(rows),'history_ko':'\n\n'.join(hist),'specifications':[{'label_ko':k,'value':' / '.join(v),'unit':units.get(k,'')} for k,v in spec.items()], 'sources':sources(rows)}

class IntegratedCatalog:
    def __init__(self,base,root):
        self.base=base
        self.root=root
        self.rows,self._raw_index=cr.load(root)
        self._cards={}
        self._linked=defaultdict(list)
        self._linked_periods={}
        self._observations={}
        self._groups={}
        self._built=False
        self._build_lock=Lock()

    def __getattr__(self,key):
        return getattr(self.base,key)

    def _build(self):
        if self._built:return
        with self._build_lock:
            if not self._built:
                self._build_index()
                self._built=True

    def _build_index(self):
        grouped=defaultdict(list)
        for row in self.rows:
            if not is_vehicle(row):continue
            country=COUNTRIES.get(value(row,cr.COUNTRY),'UNKNOWN')
            maker=cr.norm(value(row,cr.MAKER))
            raw=value(row,cr.NAME) or value(row,cr.NAME_KO)
            year=cr.year_num(row.get(cr.YEAR))
            maker=self.base._av_canonical_brand_year(maker,raw,value(row,cr.NAME_KO),year) if maker else ''
            clean=self.base._av19_strip(raw,maker,value(row,cr.MAKER))
            # Strip only explicit marque prefixes; keep historical body and version text.
            key=(country,maker,cr.norm(clean))
            if not key[2]:continue
            grouped[key].append(row)
        if not grouped:
            return
        # Exact name and manufacturer only; never merge based on approximate spelling.
        wanted={key[:2] for key in grouped if key[1]}
        wanted_names=defaultdict(set)
        for (country,maker,key),rs in grouped.items():
            wanted_names[(country,maker)].add(key)
            for row in rs:
                for name in (value(row,cr.NAME),value(row,cr.NAME_KO)):
                    wanted_names[(country,maker)].update(name_terms(name,self.base._av19_strip(name,maker,value(row,cr.MAKER)),{maker}))
        existing=defaultdict(set)
        makers=defaultdict(set)
        group_ids={}
        representatives={}
        explicit_periods=defaultdict(set)
        maxyear=max((cr.year_num(r.get(cr.YEAR)) or 0 for r in self.rows),default=0)
        with self.base.connection() as con:
            cursor=con.execute("SELECT k.origin,k.brand,k.group_id,v.vehicle_id,v.year,n.raw_name,n.name_ko,m.maker_key,m.name_ko,c.first_year,c.last_year,v.year_kind,v.year_label_ko FROM av_idx.vehicle_keys k JOIN vehicles v ON v.vehicle_id=k.vehicle_id JOIN models n ON n.model_id=v.model_id JOIN makers m ON m.maker_id=n.maker_id JOIN av_idx.cards c ON c.group_id=k.group_id WHERE v.year IS NULL OR v.year<=? OR v.year_label_ko LIKE '%~%' OR v.year_label_ko LIKE '%–%' OR v.year_label_ko LIKE '%-%'",(maxyear,))
            for country,brand,gid,vid,y,raw,ko,oldmaker,oldlabel,first,last,kind,year_label in cursor:
                if not gid:continue
                interval=explicit_source_interval(year_label,kind)
                if interval:
                    explicit_periods[gid].update(range(interval[0],interval[1]+1))
                    representatives.setdefault(gid,vid)
                mk={cr.norm(brand),cr.norm(oldmaker),cr.norm(oldlabel),cr.norm(self.base.maker_display_label(brand,oldlabel,y))}
                mk.discard('')
                hits={x for x in mk if (country,x) in wanted}
                if not hits:continue
                for maker in hits:
                    makers[(country,maker)].add((brand,self.base.maker_display_label(brand,oldlabel,y)))
                    clean_raw=self.base._av19_strip(raw,brand,oldlabel)
                    clean_ko=self.base._av19_strip(ko,brand,oldlabel)
                    for name in (name_terms(raw,ko,mk)|name_terms(clean_raw,clean_ko,mk)) & wanted_names[(country,maker)]:
                        existing[(country,maker,name)].add((gid,first,last))
                        group_ids[vid]=gid
                        representatives.setdefault(gid,vid)
        linked=defaultdict(list)
        linked_periods={}
        cards={}
        observations_by_id={}
        raw_by_id={r[cr.ID]:r for r in self.rows}
        support=defaultdict(list)
        for row in self.rows:
            if is_vehicle(row):continue
            for identifier in re.split(r'[;,|\s]+',value(row,'관련 조사 ID')):
                if identifier in raw_by_id:support[identifier].append(row)
        for (country,maker,key),rs in grouped.items():
            years=observed_years(rs)
            raw=value(rs[0],cr.NAME) or value(rs[0],cr.NAME_KO)
            maker_raw=value(rs[0],cr.MAKER)
            ko=next((value(r,cr.NAME_KO) for r in rs if re.search('[가-힣]',value(r,cr.NAME_KO))), '')
            choices=makers.get((country,maker),set())
            brands={b for b,_ in choices}
            brand=next(iter(brands)) if len(brands)==1 else (maker or 'unidentified')
            display=self.base.maker_display_label(brand,MAKER_KO.get(maker_raw,maker_raw or '제조사 미확인'),years[0] if years else None)
            mk={maker,cr.norm(maker_raw),cr.norm(display),cr.norm(brand)}-{''}
            candidates=set()
            clean_raw=self.base._av19_strip(raw,brand,display)
            clean_ko=self.base._av19_strip(ko,brand,display)
            for n in name_terms(raw,ko,mk)|name_terms(clean_raw,clean_ko,mk):
                for gid,first,last in existing.get((country,maker,n),()):
                    if not years or first is None or last is None or any(first<=y<=last for y in years):
                        candidates.add(gid)
            observations=list(rs)
            for r in rs:observations.extend(support.get(r[cr.ID],()))
            if len(candidates)==1:
                gid=next(iter(candidates))
                linked[gid].extend(observations)
                linked_periods.setdefault(gid,set()).update(historic_calendar_years(rs))
                continue
            # Multiple possible canonical identities are not invented as another vehicle.
            if len(candidates)>1:
                continue
            ident='AVHIST-'+hashlib.sha256(repr((country,maker,key)).encode()).hexdigest()[:24]
            display_model=self.base.normalize_catalog_model(brand, '', label(raw,ko,maker_raw,display), raw, display)
            photo_research_ids = defaultdict(list)
            for record in rs:
                evidence_year = cr.year_num(value(record, cr.YEAR))
                if evidence_year is not None:
                    photo_research_ids[str(evidence_year)].append(value(record, cr.ID))
            card={'vehicle_id':ident,'maker_key':brand,'maker_ko':display,'origin_code':country,
                  'model_ko':display_model,'raw_model':raw,'year':years[0] if years else None,
                  'year_kind':'recorded','source_kind':'historical','av_root':key,'av_group':ident,
                  'av_body':'','kept_gen':'','kept_face':'','first_year':years[0] if years else None,
                  'last_year':years[-1] if years else None,'known_year_count':len(years),
                  'linked_record_count':len(observations),'research_provisional':True,
                  'photo_research_ids':dict(photo_research_ids),
                  'calendar_years':historic_calendar_years(rs), 'documented_years':tuple(years)}
            cards[ident]=(card,tuple(years))
            observations_by_id[ident]=observations
        for gid,years in explicit_periods.items():
            linked_periods.setdefault(gid,set()).update(years)
        for gid,years in linked_periods.items():
            vid=representatives.get(gid)
            if vid is None or not years:continue
            card=self.base.vehicle(vid)
            if not card:continue
            cards.setdefault('period:'+gid,({**card,'av_group':gid,'period_extension':True},tuple(sorted(years))))
        self._linked=linked
        self._linked_periods=linked_periods
        self._cards=cards
        self._observations=observations_by_id
        self._groups=group_ids

    def _extra(self,query='',year=None,countries=None,maker=None,strict=False,unknown=False):
        if strict:return []
        self._build()
        terms=[cr.norm(q) for q in str(query or '').split() if cr.norm(q)]
        result=[]
        for card,years in self._cards.values():
            if card.get('period_extension') and year is None:continue
            if unknown and years:continue
            if year is not None and year not in years:continue
            if countries is not None and card['origin_code'] not in countries:continue
            if maker and card['maker_key']!=maker:continue
            searchable=cr.norm(' '.join(str(card.get(k) or '') for k in ('maker_key','maker_ko','model_ko','raw_model')))
            if not all(t in searchable for t in terms):continue
            result.append({**card,'year':year if year is not None else card['year']})
        return sorted(result,key=lambda r:(r['maker_ko'],r['model_ko'],r['vehicle_id']))

    def _merge_periods(self,base,extra):
        groups={r.get('av_group') for r in base if r.get('av_group')}
        ids={r['vehicle_id'] for r in base}
        return [*base,*(r for r in extra if r['vehicle_id'] not in ids and (not r.get('av_group') or r['av_group'] not in groups))]

    @lru_cache(maxsize=1)
    def _dated_records(self,query,year,strict=False):
        base=self.base.search(query,year,None,None,strict,False,1,None)['rows']
        return self._merge_periods(base,self._extra(query,year,strict=strict))

    @lru_cache(maxsize=1)
    def annual_records(self,query,year,strict_model=False):
        base=self.base.annual_records(query,year,strict_model)
        extra=self._extra(query,year,strict=strict_model)
        if strict_model:
            merged=self._merge_periods(base,extra)
        else:
            # Filter weak observations before merging, so a raw registration
            # cannot suppress an independently documented period extension.
            merged=self._merge_periods(confirmed_calendar_rows(base,year),
                                       confirmed_calendar_rows(extra,year))
            merged=confirmed_calendar_rows(apply_timeline(merged,query,year,False),year)
            # Exact overlapping first-generation Mirai records. The original
            # source and official calendar sale evidence remain separately stored.
            # https://global.toyota/en/newsroom/toyota/22740159.html
            # https://global.toyota/en/newsroom/toyota/33558148.html
            if year==2014:
                source_id='AV-40A0350E5810EF7A350E'
                sale_id='AVSALE-d06a80a4f9646830a0b19620'
                ids={r['vehicle_id'] for r in merged}
                if {source_id,sale_id} <= ids:
                    merged=[{**r,'annual_sale_id':sale_id,'av_body':'sedan','kept_gen':'gen1'}
                            if r['vehicle_id']==source_id else r
                            for r in merged if r['vehicle_id']!=sale_id]
        return tuple(sorted(merged,key=lambda r:(r['maker_ko'],r['model_ko'],r['vehicle_id'])))

    def annual_country_counts(self,query,year,strict_model=False):
        return dict(Counter(r['origin_code'] for r in self.annual_records(query,year,strict_model)))

    def annual_maker_options(self,query,year,countries=None,strict_model=False):
        names={r['maker_key']:r['maker_ko'] for r in self.annual_records(query,year,strict_model) if countries is None or r['origin_code'] in countries}
        return [{'maker_key':k,'name_ko':v} for k,v in sorted(names.items(),key=lambda kv:kv[1])]

    def annual_search(self,query,year,countries=None,maker=None,strict_model=False,page=1,page_size=18):
        rows=[r for r in self.annual_records(query,year,strict_model) if (countries is None or r['origin_code'] in countries) and (not maker or maker==r['maker_key'])]
        pages=max(1,math.ceil(len(rows)/page_size));page=max(1,min(page,pages))
        return {'rows':rows[(page-1)*page_size:page*page_size],'total':len(rows),'page':page,'pages':pages}

    def country_counts(self,query='',year=None,strict_model=False,unknown_year=False):
        if year is not None and not unknown_year and self._extra(query,year,strict=strict_model):
            return dict(Counter(r['origin_code'] for r in self._dated_records(query,year,strict_model)))
        counts=Counter(self.base.country_counts(query,year,strict_model,unknown_year))
        counts.update(r['origin_code'] for r in self._extra(query,year,strict=strict_model,unknown=unknown_year))
        return dict(counts)

    def maker_options(self,query='',year=None,countries=None,strict_model=False,unknown_year=False):
        if year is not None and not unknown_year and self._extra(query,year,strict=strict_model):
            names={r['maker_key']:r['maker_ko'] for r in self._dated_records(query,year,strict_model) if countries is None or r['origin_code'] in countries}
            return [{'maker_key':k,'name_ko':v} for k,v in sorted(names.items(),key=lambda kv:kv[1])]
        names={r['maker_key']:r['name_ko'] for r in self.base.maker_options(query,year,countries,strict_model,unknown_year)}
        for r in self._extra(query,year,countries,strict=strict_model,unknown=unknown_year):
            names.setdefault(r['maker_key'],r['maker_ko'])
        return [{'maker_key':k,'name_ko':v} for k,v in sorted(names.items(),key=lambda kv:kv[1])]

    def search(self,query='',year=None,countries=None,maker=None,strict_model=False,unknown_year=False,page=1,page_size=18):
        extra=self._extra(query,year,countries,maker,strict_model,unknown_year)
        if not extra:return self.base.search(query,year,countries,maker,strict_model,unknown_year,page,page_size)
        if year is not None and not unknown_year:
            rows=[r for r in self._dated_records(query,year,strict_model) if (countries is None or r['origin_code'] in countries) and (not maker or r['maker_key']==maker)]
            if page_size is None:return {'rows':rows,'total':len(rows),'page':1,'pages':1}
            page_size=min(60,max(1,int(page_size)));pages=max(1,math.ceil(len(rows)/page_size));page=max(1,min(int(page),pages))
            return {'rows':rows[(page-1)*page_size:page*page_size],'total':len(rows),'page':page,'pages':pages}
        if not extra:return self.base.search(query,year,countries,maker,strict_model,unknown_year,page,page_size)
        if page_size is None:
            first=self.base.search(query,year,countries,maker,strict_model,unknown_year,1,None)
            return {'rows':first['rows']+extra,'total':first['total']+len(extra),'page':1,'pages':1}
        page_size=min(60,max(1,int(page_size)))
        first=self.base.search(query,year,countries,maker,strict_model,unknown_year,page,page_size)
        base_total=first['total'];total=base_total+len(extra)
        pages=max(1,math.ceil(total/page_size));page=max(1,min(int(page),pages))
        offset=(page-1)*page_size
        rows=[]
        if offset<base_total:
            if first['page']!=page:
                first=self.base.search(query,year,countries,maker,strict_model,unknown_year,page,page_size)
            rows=list(first['rows'])
        rows+=extra[max(0,offset-base_total):max(0,offset-base_total)+page_size-len(rows)]
        return {'rows':rows,'total':total,'page':page,'pages':pages}

    def vehicle(self,vid):
        self._build()
        timeline=timeline_vehicle(vid)
        if timeline:return timeline
        if vid in self._cards:return dict(self._cards[vid][0])
        return self.base.vehicle(vid)

    def load_details(self,vid):
        if vid.startswith(('AVHIST-','AVTIMELINE-')):return self.load_group_details(vid)
        out=self.base.load_details(vid)
        if not out.get('photos'):
            gid=self._groups.get(vid)
            if gid and self._linked.get(gid):
                photos=verified_research_photos(self._linked[gid])
                if photos:out={**out,'photos':photos}
        return out

    def load_group_details(self,vid):
        self._build()
        if vid.startswith('AVTIMELINE-'):return timeline_details(vid)
        if vid in self._observations:return details(self._observations[vid])
        original=enrich_family_history(self.base.vehicle(vid),self.base.load_group_details(vid))
        gid=self._groups.get(vid)
        if not gid:
            record=self.base.vehicle(vid)
            gid=record.get('av_group') if record else None
        linked=self._linked.get(gid,())
        if not linked:return original
        supplemental=details(linked)
        out=dict(original)
        history=out.get('history_ko','')
        if supplemental['history_ko'] and supplemental['history_ko']!=history:
            out['history_ko']='\n\n'.join(x for x in (history,supplemental['history_ko']) if x)
        specs=list(out.get('specifications',[]))
        seen={(str(x.get('label_ko')),str(x.get('value'))) for x in specs if isinstance(x,dict)}
        specs.extend(x for x in supplemental['specifications'] if (str(x.get('label_ko')),str(x.get('value'))) not in seen)
        out['specifications']=specs
        out['photo_source_links']=supplemental.get('photo_source_links',[])
        out['photos']=list({p.get('url') or p.get('path'):p for p in (*out.get('photos',[]),*supplemental.get('photos',[])) if isinstance(p,dict) and (p.get('url') or p.get('path'))}.values())
        out['sources']=list({s.get('url'):s for s in (*out.get('sources',[]),*supplemental['sources']) if isinstance(s,dict) and s.get('url')}.values())
        return out

    def identity_badges(self,record):
        if record.get('verified_timeline'):return [x for x in (record.get('body_label'),record.get('version_label')) if x]
        if record.get('period_extension'):return ['생산·판매·제작 근거']
        if record.get('research_provisional'):return ['식별 검토 중']
        return self.base.identity_badges(record)

    def identity_year_label(self,record):
        if record.get('verified_timeline'):return dated_label(record)
        if record.get('period_extension'):return str(record.get('year'))+'년 생산·판매·제작 근거'
        if record.get('research_provisional'):
            first,last=record.get('first_year'),record.get('last_year')
            return year_ranges_label(record.get('documented_years',()))+' 자료'
        return self.base.identity_year_label(record)

@lru_cache(maxsize=1)
def _integrate(base,root,size,mtime):
    return IntegratedCatalog(base,root)

def integrate(base,root):
    path=root/cr.DATA_NAME
    if not path.is_file():return base
    stat=path.stat()
    return _integrate(base,root,stat.st_size,stat.st_mtime_ns)
