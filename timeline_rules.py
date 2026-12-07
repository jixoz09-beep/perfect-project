"""Source-backed calendar and photo rules. Do not infer periods from endpoints of observations."""
import re
from urllib.parse import urlsplit

def norm(s):
    return ''.join(c for c in str(s or '').casefold() if c.isalnum())

def number(s):
    s=str(s or '').strip()
    return int(s.split('.')[0]) if re.fullmatch(r'\d{4}(?:\.0+)?',s) else None

def safe_url(s):
    try:
        p=urlsplit(s)
        return p.scheme=='https' and bool(p.netloc) and not p.username and not p.password
    except ValueError:
        return False

def production_intervals(row):
    a,b=number(row.get('생산 시작(근거 기반)')),number(row.get('생산 종료(근거 기반)'))
    status=str(row.get('개별 출처 대조 상태') or '')
    location=str(row.get('기간 근거 위치') or '')
    source=str(row.get('출처 URL') or '')
    if not(a and b and 1769<=a<=b<=2100 and source.startswith('https://')):return []
    if any(x in status+' '+location for x in ('미대조','재대조 전','보조 기록','검토용','직접 관련 여부 별도 확인','부분 대조')):return []
    if '대조' not in status:return []
    return [(a,b)]

def sale_intervals(row):
    a,b=number(row.get('판매 시작')),number(row.get('판매 종료'))
    status=str(row.get('판매기간 검증 상태') or '')
    if not(a and b and 1769<=a<=b<=2100):return []
    if not str(row.get('출처 URL') or '').startswith('https://'):return []
    if any(x in status for x in ('미확인','미확정','미검증','추가 대조','비시판','등재 범위','목록 대조')):return []
    if not any(x in status for x in ('확인','검증','대조')):return []
    return [(a,b)]

def widest_intervals(intervals):
    out=[]
    for a,b in sorted(set(intervals)):
        if out and a<=out[-1][1]+1:
            out[-1]=(out[-1][0],max(b,out[-1][1]))
        else:out.append((a,b))
    return out

def period_years(rows,include_observations=True):
    production=widest_intervals(p for r in rows for p in production_intervals(r))
    sales=widest_intervals(p for r in rows for p in sale_intervals(r))
    years={y for a,b in (*production,*sales) for y in range(a,b+1)}
    if include_observations:
        years.update(y for r in rows if (y:=number(r.get('제작·확인연도'))) is not None)
    return sorted(years)


def explicit_source_interval(label,kind):
    # Require a named period, not "observed 1900–1905" or two model years.
    if kind not in ('production','manufacture','sale','sales'):return None
    text=str(label or '').strip()
    m=re.fullmatch(r'(?:생산\s*기간|판매\s*기간|production\s*period|sales\s*period)\s*[:：]?\s*(\d{4})\s*년?\s*[~–—-]\s*(\d{4})\s*년?',text,re.I)
    if not m:return None
    a,b=map(int,m.groups())
    return (a,b) if 1769<=a<=b<=2100 else None

# Manufacturer archive ranges, not inferred sales dates.
VW='https://www.volkswagen-newsroom.com/en/'
RULES=(
 ('type1','비틀 (Type 1)','Beetle Type 1',1945,2003,'sedan','세단','Type 1',VW+'beetle-kaefer-19567'),
 ('new9c','뉴 비틀','New Beetle',1997,2005,'hatchback','해치백','9C',VW+'new-beetle-19972010-19553'),
 ('new9cfl','뉴 비틀 부분변경','New Beetle facelift',2005,2010,'hatchback','해치백','9C 부분변경',VW+'new-beetle-19972010-19553'),
 ('newcabrio','뉴 비틀 카브리올레','New Beetle Cabriolet',2003,2005,'convertible','컨버터블','1Y',VW+'new-beetle-cabriolet-20032010-19556'),
 ('newcabriofl','뉴 비틀 카브리올레 부분변경','New Beetle Cabriolet facelift',2005,2010,'convertible','컨버터블','1Y 부분변경',VW+'new-beetle-cabriolet-20032010-19556'),
 ('a5','비틀 (A5)','Beetle A5',2011,2016,'hatchback','해치백','A5',VW+'beetle-20112019-19559'),
 ('a5fl','비틀 (A5) 부분변경','Beetle A5 facelift',2016,2019,'hatchback','해치백','A5 부분변경',VW+'beetle-20112019-19559'),
 ('a5cab','비틀 카브리올레','Beetle Cabriolet',2012,2016,'convertible','컨버터블','5C',VW+'beetle-cabriolet-20122019-19562'),
 ('a5cabfl','비틀 카브리올레 부분변경','Beetle Cabriolet facelift',2016,2019,'convertible','컨버터블','5C 부분변경',VW+'beetle-cabriolet-20122019-19562'),
)
RULE_BY_ID={r[0]:r for r in RULES}

def card_for(rule):
    k,ko,raw,first,last,body,body_label,version,url=rule
    vid='AVTIMELINE-'+k
    return {'vehicle_id':vid,'maker_key':'volkswagen','maker_ko':'폭스바겐','origin_code':'DE',
            'model_ko':ko,'raw_model':raw,'year':first,'year_kind':'production','source_kind':'historical',
            'av_root':k,'av_group':vid,'av_body':body,'kept_gen':'','kept_face':'',
            'first_year':first,'last_year':last,'known_year_count':last-first+1,
            'body_label':body_label,'version_label':version,'verified_timeline':True,
            'linked_record_count':1}

def timeline_vehicle(vid):
    if not str(vid).startswith('AVTIMELINE-'):return None
    rule=RULE_BY_ID.get(vid[len('AVTIMELINE-'):])
    return card_for(rule) if rule else None

def dated_label(record):
    return f"{record['first_year']}~{record['last_year']}년 생산"

def query_matches(card,query):
    hay=norm(' '.join((card['maker_ko'],'Volkswagen VW',card['model_ko'],card['raw_model'])))
    return all(norm(word) in hay for word in str(query or '').split() if norm(word))

def exact_beetle(record):
    if record.get('maker_key')!='volkswagen' or record.get('origin_code')!='DE':return False
    # No substring matching: e.g. Cabriolet, RSi, Herbie, Dune remain distinct.
    names={norm(record.get(k)) for k in ('raw_model','model_ko')}
    names |= {n[len(p):] for n in tuple(names) for p in ('volkswagen','vw','폭스바겐') if n.startswith(p)}
    generic={'beetle','비틀','type1','beetletype1','kafer','käfer','newbeetle','뉴비틀','newbeetlefacelift','뉴비틀부분변경','beetlea5','비틀a5','newbeetlecabriolet','뉴비틀카브리올레','newbeetlecabrioletfacelift','뉴비틀카브리올레부분변경'}
    return bool(names & generic)

def apply_timeline(rows,query,year,strict=False):
    if strict or year is None:return list(rows)
    # Preserve any independently confirmed calendar sales and all specialist versions.
    result=[]
    for r in rows:
        if exact_beetle(r) and r.get('scope') not in ('sale','release') and not r.get('annual_sale_id'):
            # Keep early historical prototypes and records with explicit body/version detail.
            if year>=1945 and (not r.get('av_body') or r.get('av_body') in ('sedan','hatchback','convertible')):
                # Official ranges supersede only exact generic nameplate observations.
                if not (r.get('av_body')=='convertible' and year<2003):
                    continue
        result.append(r)
    for rule in RULES:
        c=card_for(rule)
        if c['first_year']<=year<=c['last_year'] and query_matches(c,query):
            c['year']=year
            result.append(c)
    return result

# A source page explicitly identifies the 1999 car and front-left angle.
# Original/preview URL remains external; no unsupported photo is deployed.
PHOTO_PAGE='https://commons.wikimedia.org/wiki/File:1999_Volkswagen_New_Beetle_GLS,_front_left,_06-13-2023.jpg'
PHOTO_URL='https://upload.wikimedia.org/wikipedia/commons/thumb/a/af/1999_Volkswagen_New_Beetle_GLS%2C_front_left%2C_06-13-2023.jpg/960px-1999_Volkswagen_New_Beetle_GLS%2C_front_left%2C_06-13-2023.jpg'

def photo_for(record):
    # Each photograph belongs to the exact documented model year and body.
    # Source-page license metadata is confirmed; network image loading is
    # checked independently and must not be assumed to be successful.
    photos={
        ('AVTIMELINE-new9c',1999):('1999_Volkswagen_New_Beetle_GLS,_front_left,_06-13-2023.jpg','af','1999 뉴 비틀 GLS','MercurySable99'),
        ('AVTIMELINE-new9cfl',2006):('2006_Volkswagen_New_Beetle_Luna_1.6_Front.jpg','6f','2006 뉴 비틀 Luna','Vauxford'),
        ('AVTIMELINE-a5',2013):('2013_Volkswagen_Beetle_2.5L,_front_left,_11-13-2022.jpg','fd','2013 비틀 2.5L','MercurySable99'),
        ('AVTIMELINE-a5cab',2013):('2013_Volkswagen_Beetle_2.5L_Convertible,_front_left,_09-06-2022.jpg','54','2013 비틀 카브리올레','MercurySable99')
    }
    item=photos.get((record.get('vehicle_id'),record.get('year')))
    if not item:return None
    from urllib.parse import quote
    filename,prefix,label,author=item
    path=quote(filename,safe='')
    return {'url':f'https://upload.wikimedia.org/wikipedia/commons/{prefix[0]}/{prefix}/{path}',
            'caption_ko':f'{label} · {author} · CC BY-SA 4.0 · 원본 변경 없음',
            'source_page':'https://commons.wikimedia.org/wiki/File:'+path,
            'license_url':'https://creativecommons.org/licenses/by-sa/4.0/'}


def photo_source_links(rows):
    result={}
    for row in rows:
        for key in ('사진·자료 페이지 URL','사진 직접 URL'):
            for url in re.findall(r'https://[^\s<>"\x27;,|]+',str(row.get(key) or '')):
                url=url.rstrip(').]')
                if safe_url(url):result[url]={'url':url,'label_ko':'사진 출처 후보 (공개 사용 및 외관 검증 전)'}
    return list(result.values())

def timeline_details(vid):
    c=timeline_vehicle(vid)
    if not c:return {}
    r=RULE_BY_ID[vid[len('AVTIMELINE-'):]]
    extra=''
    if r[0]=='new9c':extra=' 1997년 10월 생산 개시, 1998년 1월 공식 공개. 2005년 부분변경과 구분.'
    elif r[0]=='new9cfl':extra=' 2005년 외관 변경, 2010년 7월 생산 종료.'
    elif r[0]=='newcabrio':extra=' 2003년 생산 시작, 2005년 부분변경 이전형.'
    elif r[0]=='newcabriofl':extra=' 2005년 IAA에서 펜더·범퍼·등화류를 변경한 부분변경형 공개. 2010년 생산 종료.'
    elif r[0]=='a5':extra=' 독일 시장 2011년 11월 출시, 2019년 7월 세계 생산 종료.'
    elif r[0]=='type1':extra=' 1938년 초기 차량과 1945년 본격 양산은 구분한다.'
    return {'history_ko':dated_label(c)+'.'+extra,'specifications':[{'label_ko':'생산기간','value':f"{c['first_year']}~{c['last_year']}",'unit':'년'},{'label_ko':'판매기간','value':'시장별 별도 확인 필요','unit':''}],
            'sources':[{'url':r[-1],'label_ko':'폭스바겐 공식 역사 자료'}]}


def calendar_basis(record):
    """Classify a calendar observation without treating model years as sales."""
    if record.get('scope')=='sale' or record.get('annual_sale_id'):
        return '판매 확인'
    if record.get('scope')=='release':
        return '출시 확인'
    if record.get('verified_timeline'):
        return {'manufacture':'제작 확인','introduction':'출시·공개 기록','recorded':'차량 역사 기록','production':'생산기간 근거','sale':'판매 확인'}.get(record.get('year_kind'),'연도 근거')
    if record.get('period_extension'):
        return '생산·판매·제작 근거'
    kind=str(record.get('year_kind') or '')
    label=str(record.get('year_label_ko') or '').casefold()
    if kind in ('model','registration','approval','mixed','observation','recorded'):
        return ''
    if any(x in label for x in ('registration','first_use','first use','등록','최초 사용','model_year','model year','모델 연식','모델연도','미확인','미확정','not necessarily')):
        return ''
    if kind=='production':
        return '생산 확인'
    if kind=='manufacture' and any(x in label for x in ('제작','제조','생산','manufactur','production')):
        return '제작 확인'
    if kind=='introduction' and any(x in label for x in ('출시','공개','발표','도입','launch','release','introduction')):
        return '출시·공개 기록'
    if kind=='generation' and ('세대 시작' in label or 'generation start' in label):
        return '세대 시작 기록'
    return ''

def confirmed_calendar_rows(rows, year):
    result=[]
    for r in rows:
        if r.get('research_provisional'):
            if year not in r.get('calendar_years',()):
                continue
            result.append({**r,'calendar_basis':'생산·판매·제작 근거'})
        else:
            basis=calendar_basis(r)
            if basis:
                result.append({**r,'calendar_basis':basis})
    return result

def historic_calendar_years(rows):
    """Keep actual individual manufacture dates distinct from production spans."""
    years=set(period_years(rows,include_observations=False))
    for r in rows:
        y=number(r.get('제작·확인연도'))
        basis=str(r.get('연도 기준') or '')
        status=str(r.get('개별 출처 대조 상태') or '')
        source=str(r.get('출처 URL') or '')
        if not y or not source.startswith('https://') or '미대조' in status:
            continue
        if any(x in basis for x in ('미확인','미확정','모델연도','모델 연도','표기연도','표기 연도','발행연도','형식표','목록','등록')):
            continue
        if basis in ('제작','제작연도','제작 연도','박물관 소장차 제작연도','박물관 소장 차량 제작연도') or '생산 시작' in basis or '최초 생산연도' in basis:
            years.add(y)
    return tuple(sorted(years))


def year_ranges_label(years):
    """Render only actual included years, retaining gaps between documented runs."""
    years=sorted(set(years))
    if not years:return '연도 미확인'
    blocks=[]
    start=last=years[0]
    for y in years[1:]:
        if y==last+1:
            last=y
        else:
            blocks.append(str(start) if start==last else f'{start}~{last}')
            start=last=y
    blocks.append(str(start) if start==last else f'{start}~{last}')
    return ', '.join(blocks)+'년'


def verified_research_photos(rows):
    """Only independently verified reusable media, keyed by exact research ID."""
    result=[]
    for row in rows:
        if row.get('조사 ID')!='CLASSIC-00647':continue
        if norm(row.get('차량명 (원문)'))!='herbertthomsonpioneersteamcar':continue
        if row.get('제작·확인연도')!='1898':continue
        url='https://collections.museumsvictoria.com.au/items/404812/media/276307/medium'
        if row.get('사진 직접 URL')!=url:continue
        result.append({'url':url,'caption_ko':'허버트 톰슨 증기차(1898년경 완성, 복원 소장차) · Museums Victoria · CC BY 4.0 · 원본 변경 없음','source_page':'https://collections.museumsvictoria.com.au/items/404812','license_url':'https://creativecommons.org/licenses/by/4.0/'})
    return result


# Calendar-gap evidence: model-level ranges and individually documented vehicles
# are distinct. A family fallback never creates a second card where an evidenced
# body/version of that same family is already present.
_THF='https://www.thehenryford.org/collections/explore/'
_PUG='https://www.media.stellantis.com/de-de/peugeot/press/'
_FORD_SOURCE=_THF+'popular-research-topics/ford-motor-co-chronology-1903-2003'
_PUG_SOURCE=_PUG+'kleinwagen-von-peugeot-erfolgsgeschichte-der-20-baureihe-mit-millionen-auflage'
_GAP_RULES=(
 ("eysink-first-1899","eysink","에이싱크","NL","first","초기 단기통 자동차","First single-cylinder automobile",1899,1899,"manufacture","","","family","네덜란드 자동차 역사 협회 기록의 1899년 초기 제작차. 제조사 전체 생산량이나 1919년 종료를 이 모델에 적용하지 않음.","https://conam.info/historie/fabrikanten-autos-en-motorfietsen/fabrikanten-beschrijvingen/570-eysink-amersfoort",(("기통수","1","",),),),
 ("eysink-cyclecar-1913","eysink","에이싱크","NL","cyclecar","사이클카","Cyclecar",1913,1913,"recorded","","","family","1913년 8월 12일 Revue der Sporten에 기록된 소형차. 가격은 당시 광고 가격, 전체 생산기간 미확정.","https://conam.info/historie/fabrikanten-autos-en-motorfietsen/fabrikanten-beschrijvingen/570-eysink-amersfoort",(("기통수","4","",),("출력","9~10","hp",),("최고속도(약)","65","km/h",),("변속기","전진 3단·후진 1단","",),("광고 가격","2400","길더",),),),
 ("econoom-lightcar","econoom","에코놈","NL","lightcar","경량 승용차","Light car",1913,1914,"production","","","family","하우터케이트와 판 아셀트가 암스테르담에서 제작. 프랑스제 부품을 이용했고 제1차 세계대전으로 부품 수급이 막혀 생산 종료. 1915년 광고는 추가 생산 근거로 사용하지 않음.","https://conam.info/historie/fabrikanten-autos-en-motorfietsen/fabrikanten-beschrijvingen/573-econoom-amsterdam",(("생산량(약)","85","대",),("배기량","1130","cc",),("기통수","4","",),("출력","14","hp",),("변속기","3단","",),),),
 ("simplex-tonneau-1902","simplex","심플렉스","NL","tonneau","4인승 토노","Four-seat Tonneau",1902,1902,"recorded","touring","토노","body","1902년 2월 RAI 전시 차량. 초기 외국산 완성차 재판매와 구분하며 전체 생산기간 미확정.","https://conam.info/historie/fabrikanten-autos-en-motorfietsen/fabrikanten-beschrijvingen/542-simplex-amsterdam",(("승차인원","4","명",),),),
 ("simplex-voiturette-1906","simplex","심플렉스","NL","voiturette","2인승 부아튀레트","Two-seat Voiturette",1906,1906,"introduction","","","family","1906년 RAI 공개와 주문 기록. 독일 파프니르 엔진과 체인 후륜구동.","https://conam.info/historie/fabrikanten-autos-en-motorfietsen/fabrikanten-beschrijvingen/542-simplex-amsterdam",(("기통수","2","",),("축거","2000","mm",),("변속기","전진 3단·후진 1단","",),),),
 ("simplex-doublephaeton-1907","simplex","심플렉스","NL","doublephaeton","더블 파에톤","Double Phaeton",1907,1908,"recorded","touring","파에톤","body","1907·1908년 연속 전시 확인. 1907년 14마력, 1908년 16/18마력 엔진. 기간은 전시 근거이며 생산기간은 미확정.","https://conam.info/historie/fabrikanten-autos-en-motorfietsen/fabrikanten-beschrijvingen/542-simplex-amsterdam",(("1908년 광고 가격","4600","길더",),("구동","후륜","",),),),
 ("simplex-delivery-1907","simplex","심플렉스","NL","deliveryvan","배달 밴","Delivery Van",1907,1908,"recorded","van","밴","body","1907·1908년 전시와 배달차 고객 기록. 실제 생산 종료일은 미확정.","https://conam.info/historie/fabrikanten-autos-en-motorfietsen/fabrikanten-beschrijvingen/542-simplex-amsterdam",(("출력","8","hp",),),),
 ("simplex-limousine-1908","simplex","심플렉스","NL","limousine","24/30 HP 리무진","24/30 HP Limousine",1908,1908,"recorded","sedan","리무진","body","협회가 수록한 1908년 차량 자료. 전체 생산기간은 미확정.","https://conam.info/historie/fabrikanten-autos-en-motorfietsen/fabrikanten-beschrijvingen/542-simplex-amsterdam",(("기통수","4","",),("출력","24~30","hp",),),),
 ("simplex-smallcar-1913","simplex","심플렉스","NL","smallcar","10 HP 소형차","10 HP Small Car",1913,1916,"production","","","family","1913년 12월 RAI에 등장. 1915년 조립부문 확장, 1916년 전쟁으로 생산 중단. 개별 차체별 실적 미확정.","https://conam.info/historie/fabrikanten-autos-en-motorfietsen/fabrikanten-beschrijvingen/542-simplex-amsterdam",(("배기량","1093","cc",),("기통수","4","",),("출력","10","hp",),("최고속도(약)","50","km/h",),("변속기","2단","",),("판매가격","2000~2500","길더",),),),
 ("simplex-vanrossum-1914","simplex","심플렉스","NL","vanrossum","반 로숨 특주 리무진","Van Rossum Limousine",1914,1914,"manufacture","sedan","특주 리무진","body","1913년 말 주문, 3개월 제작 후 1914년 2월 11일 나폴리로 발송. 하를럼 김만 차체 제작.","https://conam.info/historie/fabrikanten-autos-en-motorfietsen/fabrikanten-beschrijvingen/542-simplex-amsterdam",(("승차인원","6","명",),("출력","35","hp",),("기통수","4","",),("변속기","4단","",),("최고속도","75","km/h",),),),
 ("simplex-schildpad-1919","simplex","심플렉스","NL","schildpad","스힐트파트 삼륜 시제차","Schildpad prototype",1919,1919,"manufacture","","","family","1919년 제작된 삼륜 소형 시제차. 양산 여부는 확인되지 않음.","https://conam.info/historie/fabrikanten-autos-en-motorfietsen/fabrikanten-beschrijvingen/542-simplex-amsterdam",(("엔진","MAG V형 2기통","",),("변속기","3단","",),),),
 ("gatso-kwik-1939","gatso","가초","NL","kwik","퀵 스포츠카","Kwik",1939,1939,"manufacture","","","family","마우스 가초니더스가 머큐리 섀시를 기반으로 제작 의뢰. 슈터르 앤 판 바켈과 자체 작업장에서 제작.","https://conam.info/historie/fabrikanten-autos-en-motorfietsen/fabrikanten-beschrijvingen/568-gatso-haarlem-1947-1950",(),),
 ("gatso-1500-barchetta-1949","gatso","가초","NL","1500barchetta","1500 바르케타","1500 Barchetta",1949,1949,"manufacture","","","family","1949년 제작된 플라체라는 별명의 소장차 기록. 차대번호 1500623647.","https://conam.info/historie/fabrikanten-autos-en-motorfietsen/fabrikanten-beschrijvingen/568-gatso-haarlem-1947-1950",(),),
 ("lancia-theta-family","lancia","란치아","IT","theta","테타 계열","Theta",1913,1918,"production","","","family","트레카니 인명사전의 모델 생산기간. 1919년 종료로 표기된 다른 자료가 있어 공통 확인 범위를 적용. 차체별 기간은 별도 확인.","https://www.treccani.it/enciclopedia/vincenzo-lancia_(Dizionario-Biografico)/",(("계열 생산량","1696","대",),("배기량","4940","cc",),),),
 ("lancia-trikappa-family","lancia","란치아","IT","trikappa","트리카파 계열","Trikappa",1922,1925,"production","","","family","1922년 V8 양산 도입, 1925년까지 제작된 고급차 계열.","https://www.treccani.it/enciclopedia/vincenzo-lancia_(Dizionario-Biografico)/",(("엔진","V8","",),),),
 ("lancia-astura-family","lancia","란치아","IT","astura","아스투라 계열","Astura",1931,1939,"production","","","family","공식 제조사 연혁의 4개 시리즈 합산 기간. 1934년 3차 시리즈 엔진 변경. 차체별 기간은 추가 확인.","https://www.media.stellantis.com/em-en/lancia/press/lancia-at-the-75th-geneva-international-motor-show",(("계열 생산량","2911","대",),("초기 배기량","2604","cc",),("초기 출력","73","bhp",),("초기 최고속도","125","km/h",),("3차 배기량","2972","cc",),("3차 출력","82","bhp",),),),
 ("fiat-35hp-first","fiat","피아트","IT","35hpfirst","3½ HP","3½ HP",1899,1900,"production","","","family","아리스티데 파촐리가 체이라노의 Welleyes를 바탕으로 개발한 초기 양산차. 후방 수랭식 2기통과 체인 구동.","https://www.museoauto.com/en/collection/fiat-3%C2%BD-hp/",(("생산량","30","대",),("배기량","679","cc",),("출력","4.2","hp",),("최고속도","35","km/h",),("변속기","전진 3단, 후진 없음","",),("연료소비(약)","8","L/100km",),),),
 ("gurney-steam-coach-1831","gurney","거니","GB","steamcoach","증기 승합차","Steam Coach",1831,1831,"recorded","bus","증기 승합차","body","과학박물관의 역사 자료에서 1831년 증기차 실험 기록을 확인. 제조기간으로 확대하지 않는다.","https://collection.sciencemuseumgroup.org.uk/objects/co419657/gurneys-successful-experiment-1831",(),),
 ("rickett-steam-car-1860","rickett","리켓","GB","steamcar","증기 삼륜차","Steam Car",1860,1860,"manufacture","","","family","1860년 제작. 판매 광고 가격은 확인되지만 실제 판매량과 생산 종료연도는 미확정.","https://collection.sciencemuseumgroup.org.uk/people/ap26650",(("기통수","2","",),("최고속도","19","mph",),("광고 가격","180~200","GBP",),),),
 ("grenville-steam-carriage-1875","grenville","그렌빌","GB","steamcarriage","증기 승용차","Steam Carriage",1875,1875,"manufacture","","","family","로버트 네빌 그렌빌의 증기 승용차. 국립자동차박물관 소장 차량으로 판매되지 않은 단독 제작품.","https://nationalmotormuseum.org.uk/collections/vehicles/grenville-steam-carriage/",(("기통수","2","",),("최고속도","18","mph",),("판매 여부","비판매","",),),),
 ("butler-petrol-cycle-1888","butler","버틀러","GB","petrocycle","페트로 사이클","Petro-Cycle",1888,1888,"recorded","","","family","1884년 특허를 받은 단좌 삼륜차의 실제 작동이 1888년 확인됨. 양산은 이루어지지 않았다.","https://nationalmotormuseum.org.uk/help-centre/motoring-firsts/what-was-the-first-motor-car-to-run-on-the-british-highway/",(),),
 ("santler-steam-car-1889","santler","샌틀러","GB","steamcar","증기 자동차","Steam Car",1889,1889,"manufacture","","","family","1889년 제작된 증기차. 이후 가스 엔진을 탑재했고 1894년 휘발유 엔진으로 개조되었다. 같은 실물의 개조를 독립 양산 모델로 계산하지 않음.","https://nationalmotormuseum.org.uk/help-centre/motoring-firsts/what-was-the-first-motor-car-to-run-on-the-british-highway/",(),),
 ("bremer-motor-car-1894","bremer","브레머","GB","motorcar","모터카","Motor Car",1894,1894,"recorded","","","family","1892년 개발을 시작하여 1894년 12월 공공도로에서 처음 운행된 4륜 휘발유 자동차. 완성 시점과 양산기간은 추정하지 않음.","https://nationalmotormuseum.org.uk/help-centre/motoring-firsts/what-was-the-first-motor-car-to-run-on-the-british-highway/",(),),
 ("knight-motor-car-1895","knight","나이트","GB","motorcar","초기 휘발유 삼륜차","Motor Car",1895,1895,"manufacture","","","family","1895년 제작된 삼륜 자동차. 1896년 안정성을 위해 바퀴 하나를 추가한 같은 차량.","https://nationalmotormuseum.org.uk/help-centre/motoring-firsts/what-was-the-first-motor-car-to-run-on-the-british-highway/",(),),
 ("lanchester-prototype-1896","lanchester","랜체스터","GB","prototype1896","초기 시제차","Early Prototype",1896,1896,"recorded","","","family","1895년 개발을 시작하여 1896년 초 도로 시험에 성공. 이후 No.2 소장차 및 양산차와 구분.","https://nationalmotormuseum.org.uk/help-centre/motoring-firsts/what-was-the-first-motor-car-to-run-on-the-british-highway/",(),),
 ("royalenfield-quadricycle-1900","royalenfield","로열 엔필드","GB","quadricycle","콰드리사이클 시제차","Quadricycle",1900,1900,"manufacture","","","family","박물관 표기 연도 1900년. 1898~1902년 부품이 혼재하는 공장 시제차로 양산기간은 아님.","https://nationalmotormuseum.org.uk/collections/vehicles/royal-enfield-quadricycle/",(("배기량","244","cc",),("기통수","1","",),("출력","2.75","hp",),("최고속도","30","mph",),),),
 ("royce-10hp-1904","rollsroyce","롤스로이스","GB","10hp","로이스 10 HP 초기형","Royce 10 HP",1904,1904,"recorded","","","family","1904년 4월 1일 첫 주행. 후속 롤스로이스 상표 판매 계약과 1906년 법인 설립 이전의 초기 차량이며 생산기간 전체로 간주하지 않는다.","https://newsroom.rolls-roycemotorcars.com/sir-frederick-henry-royce-1st-baronet-obe/",(),),
 ("alfa-rl-super-sport","alfaromeo","알파 로메오","IT","rlsupersport","RL 슈퍼 스포츠","RL Super Sport",1922,1927,"production","","","family","알파 로메오 역사박물관이 확인한 주세페 메로시 설계 RL Super Sport 생산기간. RL 전체 계열 생산량과 구분.","https://www.museoalfaromeo.com/en-us/news/Pages/Due-Alfa-storiche-a-Parigi.aspx",(("생산량","393","대",),),),
 ("alfa-6c1500-super-sport","alfaromeo","알파 로메오","IT","6c1500supersport","6C 1500 슈퍼 스포츠","6C 1500 Super Sport",1928,1929,"production","","","family","박물관 설명에서 확인한 1928~1929년 제작 범위. 6C 전체 계열의 생산량과 구분.","https://www.museoalfaromeo.com/en-us/news/Pages/Mille-Miglia-2018-al-Museo.aspx",(("배기량","1487","cc",),("기통수","6","",),("출력","76","hp",),("최고속도","140","km/h",),("생산량","31","대",),),),
 ("studebaker-champion-1947-intro","studebaker","스터드베이커","US","champion1947","챔피언 1947년형","Champion 1947",1946,1946,"introduction","","","family","1946년 5월 공개된 1947년형. 모델연도와 실제 공개연도를 구별한다.","https://studebakermuseum.org/archives-and-education/the-studebaker-history/",(),),
 ("studebaker-commander-1947-intro","studebaker","스터드베이커","US","commander1947","커맨더 1947년형","Commander 1947",1946,1946,"introduction","","","family","1946년 5월 공개된 1947년형. 실제 공개연도 기록이며 개별 차체의 전체 생산기간은 미확정.","https://studebakermuseum.org/archives-and-education/the-studebaker-history/",(),),
 ("studebaker-m5-1947","studebaker","스터드베이커","US","m5","M5 트럭","M5 Truck",1947,1947,"manufacture","pickup","픽업","body","스터드베이커 국립박물관의 1947년 소장·전시 차량 기록. M5 전체 기간으로 확대하지 않는다.","https://studebakermuseum.org/exhibition/keep-truckin-american-pick-truck/",(),),
 ("spyker-60hp-1903","spyker","스파이커","NL","60hp","60 HP 4륜구동 경주차","60 HP Four-wheel Drive Racing Car",1903,1903,"manufacture","","","family","조제프 발랑탱 라비올레트가 6기통 엔진과 4륜구동 장치를 설계. 1903년 12월 파리에서 공개되었으며 1904년 런던 전시 모습으로 복원. 제작 시점은 1902년 가능성도 제기되어 박물관의 1903년 표기를 채택.","https://www.louwmanmuseum.nl/en/collections/automobiles/spyker-60-hp-four-wheel-drive-racing-car",(("배기량","8.8","L",),("기통수","6","",),("출력","60","hp",),("최고속도(박물관 제원)","75","km/h",),("변속기","2단","",),("전장","4000","mm",),("전폭","1720","mm",),("전고","1520","mm",),("축거","1950","mm",),),),
 ("spyker-1522-landaulette-1907","spyker","스파이커","NL","1522hp","15/22 HP 랜돌레트","15/22 HP Three-quarter Landaulette",1907,1907,"manufacture","landaulet","랜돌레트","body","프랑스에서 1960년대 발견된 현존 유일의 랜돌레트 차체 스파이커. 동일 엔진의 더블 파에톤과 차체가 달라 별도 등록.","https://www.louwmanmuseum.nl/en/collections/automobiles/spyker-15-22-hp-three-quarter-landaulette",(("배기량","2.7","L",),("출력","22","hp",),("최고속도","65","km/h",),("변속기","3단","",),("전장","3750","mm",),("전폭","1700","mm",),("전고","2100","mm",),("축거","2300","mm",),),),
 ("bikkers-steam-car-1907","bikkers","비커르스","NL","steamcar","증기 청소차","Steam Cleaning Vehicle",1907,1907,"manufacture","","","family","암스테르담 시가 거리 시설 청소에 사용한 증기 상용차. 로테르담의 A. Bikkers & Zn. 제작. 증기차의 별도 생산기간은 미확정.","https://www.louwmanmuseum.nl/en/collections/automobiles/bikkers-steam-car",(("출력","10","hp",),("최고속도","16","km/h",),("변속기","2단","",),("구동","후륜","",),("전장","3800","mm",),("전폭","1800","mm",),("전고","2850","mm",),("축거","2050","mm",),),),
 ("bambino-200-1955","bambino","밤비노","NL","200","200","200",1955,1955,"manufacture","","","family","네덜란드 베헬의 알웨코가 독일 풀다모빌을 면허 생산한 소형차. 로우만 박물관 소장차의 제작연도만 확정.","https://www.louwmanmuseum.nl/en/collections/automobiles/bambino-200",(("배기량","200","cc",),("출력","9","hp",),("최고속도","70","km/h",),("변속기","4단","",),("전장","3100","mm",),("전폭","1400","mm",),("전고","1360","mm",),("축거","2050","mm",),),),
 ("bambino-sport-intro","bambino","밤비노","NL","sport","스포트","Sport",1957,1957,"introduction","","","family","1957년 출시된 4륜 차체. 1955년형 200과 구분하며 실제 생산 종료연도는 미확정.","https://www.louwmanmuseum.nl/en/collections/automobiles/bambino-200",(),),
 ("daf-600-proto13-1957","daf","DAF","NL","600proto13","600 시제차 13호","600 Prototype #13",1957,1957,"manufacture","","","family","1957년 비공개 시험차. 1958년 전시, 1959년 양산된 DAF 600과 별개의 시제품 기록.","https://www.louwmanmuseum.nl/en/collections/automobiles/daf-600-proto-13",(("배기량","590","cc",),("기통수","2","",),("출력","22","PS",),("최고속도","90","km/h",),("전장","3650","mm",),("전폭","1450","mm",),("전고","1460","mm",),("축거","2250","mm",),),),
 ("rapid-swiss-volkswagen-1946","rapid","라피드","CH","swissvolkswagen","스위스 국민차","Swiss Volkswagen",1946,1946,"manufacture","touring","투어링","body","요제프 간츠의 스위스 소형차 개발에서 이어진 차량. Rapid AG에서 제작한 미복원 11호차. 독일 폭스바겐 브랜드 차량으로 분류하지 않는다.","https://www.louwmanmuseum.nl/en/collections/automobiles/rapid-swiss-volkswagen",(("기통수","1","",),("출력","10","hp",),("최고속도","70","km/h",),("변속기","4단","",),("전장","2850","mm",),("전폭","1150","mm",),("전고","1140","mm",),("축거","1750","mm",),),),
 ("dedion-steam-quadricycle-1887","dedionbouton","드 디옹 부통","FR","steamquadricycle","증기 사륜차","Steam Quadricycle",1887,1887,"manufacture","","","family","드 디옹·부통·트레파르두 제작. 전방 보일러, 2기통 복식 증기기관. 박물관 설명과 제원표의 최고속도·구동방식이 상충하여 두 값을 임의로 단정하지 않음.","https://www.louwmanmuseum.nl/en/collections/automobiles/de-dion-bouton-steam-quadricycle",(("출력","4","hp",),("최고속도(제원표)","35","km/h",),("최고속도(설명)","약 60","km/h",),("전장","2100","mm",),("전폭","1270","mm",),("전고","1360","mm",),("축거","1400","mm",),),),
 ("buffum-stanhope-1895","buffum","버펌","US","stanhope","4기통 스탠호프","Four Cylinder Stanhope",1895,1895,"manufacture","","","family","헨리 버펌이 자체 4기통 기관을 설계했고 조지 피어스가 프레임과 스탠호프 차체를 제작. 제조사 전체 생산량을 이 차종의 생산량으로 오인하지 않음.","https://www.louwmanmuseum.nl/en/collections/automobiles/buffum-four-cylinder-stanhope",(("기통수","4","",),("출력","6","hp",),("최고속도","30","km/h",),("변속기","2단","",),("전장","2900","mm",),("전폭","1550","mm",),("전고","1700","mm",),("축거","1750","mm",),),),
 ("armstrong-hybrid-1896","armstrong","암스트롱","US","hybrid","가솔린 전기 하이브리드 시제차","Petrol-Electric Hybrid",1896,1896,"manufacture","","","family","미국 코네티컷 브리지포트에서 제작된 단 한 대의 초기 하이브리드. 전기식 시동, 전기식 클러치 및 반자동 변속 장치를 적용.","https://www.louwmanmuseum.nl/en/collections/automobiles/armstrong-petrol-electric-hybrid",(("제작량","1","대",),("배기량","6.5","L",),("기통수","2","",),("출력","10","hp",),("최고속도","30","km/h",),("전장","3750","mm",),("전폭","1700","mm",),("전고","1800","mm",),("축거","2300","mm",),),),
 ("lacroix-delaville-lanef-1898","lacroixdelaville","라크루아 에 들라빌","FR","lanef","라 네프","La Nef",1898,1898,"manufacture","","","family","프랑스 아쟁에서 제작된 초기 삼륜차. 드 디옹 부통 단기통 엔진과 벨트식 후륜구동. 제조사 존속기간 1896~1914년은 차종의 생산기간이 아니다.","https://www.louwmanmuseum.nl/en/collections/automobiles/lacroix-et-delaville-la-nef",(("배기량","699","cc",),("출력","2.25","hp",),("최고속도","25","km/h",),("전장","3100","mm",),("전폭","1270","mm",),("전고","1260","mm",),("축거","1750","mm",),),),
 ("temperino-810hp-family","temperino","템페리노","IT","810hp","8/10 HP 계열","8/10 HP",1918,1924,"production","","","family","토리노 자동차박물관의 모델 기간. 소장차는 1920년 제작. 제원은 해당 박물관 자료 기준.","https://www.museoauto.com/es/la-coleccion/temperino-8-10-hp/",(("배기량","1010","cc",),("엔진","V형 2기통","",),("출력","20","CV",),("출력 회전수","2800","rpm",),("최고속도","65","km/h",),),),
 ("fiat-1620hp-family","fiat","피아트","IT","1620hp","16/20 HP 계열","16/20 HP",1903,1906,"production","","","family","토리노 자동차박물관에 기록된 690대 생산. 여러 축거 및 차체가 존재하며 1906년 개량형은 별도 기간 확인 대상.","https://www.museoauto.com/qrcode/storia-tecnica-e-stile-fiat-1620-hp/",(("계열 생산량","690","대",),("축거 사양","2120 / 2585 / 2830","mm",),("초기 배기량","4179","cc",),("초기 출력","20","CV",),("초기 최고속도","70","km/h",),),),
 ("ansaldo-tipo4-sale","ansaldo","안살도","IT","tipo4","티포 4","Tipo 4",1920,1921,"sale","","","family","토리노 자동차박물관의 1920년·1921년 실제 판매량. 구이도 소리아 설계의 소형 승용차. 이 구간은 확인된 판매 실적이지 전체 생산기간이 아니다.","https://www.museoauto.com/en/qrcode/history-of-the-ansaldo/",(("1920년 판매량","187","대",),("1921년 판매량","443","대",),("배기량","1847","cc",),("변속기","3단","",),),),
 ("ansaldo-4cs-intro","ansaldo","안살도","IT","4cs","티포 4CS","Tipo 4CS",1922,1922,"introduction","","","family","기존 4의 후속 형식. 개별 생산 종료는 미확정.","https://www.museoauto.com/en/qrcode/history-of-the-ansaldo/",(("배기량","1980","cc",),),),
 ("ansaldo-6an-intro","ansaldo","안살도","IT","6an","6AN","6AN",1923,1923,"introduction","","","family","6기통 모델 등장. 개별 생산 종료는 미확정.","https://www.museoauto.com/en/qrcode/history-of-the-ansaldo/",(("배기량","1990","cc",),),),
 ("ansaldo-6bn-intro","ansaldo","안살도","IT","6bn","6BN","6BN",1927,1927,"introduction","","","family","배기량을 확대한 6기통 모델. 개별 생산 종료는 미확정.","https://www.museoauto.com/en/qrcode/history-of-the-ansaldo/",(("배기량","2179","cc",),),),
 ("ansaldo-18-intro","ansaldo","안살도","IT","18","티포 18","Tipo 18",1929,1929,"introduction","","","family","1929년 등장한 고급 6기통 모델. 개별 생산 종료는 미확정.","https://www.museoauto.com/en/qrcode/history-of-the-ansaldo/",(("배기량","2782","cc",),),),
 ("ansaldo-22-intro","ansaldo","안살도","IT","22","티포 22","Tipo 22",1929,1929,"introduction","","","family","1929년 등장한 고급 직렬 8기통 모델. 티포 18과 합산 제작된 약 400대의 판매는 1936년에 이뤄졌다고 기록된다. 개별 생산 종료는 미확정.","https://www.museoauto.com/en/qrcode/history-of-the-ansaldo/",(("배기량","3540","cc",),),),
 ("ansaldo-tipo10-family","ansaldo","안살도","IT","tipo10","티포 10 계열","Tipo 10",1926,1929,"sale","","","family","1926~1929년 공급된 저가형 4기통 모델. 실제 연간 생산량은 별도 확인.","https://www.museoauto.com/en/qrcode/history-of-the-ansaldo/",(("배기량","1496","cc",),),),
 ("isotta-8-intro","isottafraschini","이소타 프라스키니","IT","8","티포 8","Tipo 8",1920,1920,"introduction","","","family","토리노 자동차박물관 자료에서 1920년 공개 확인. 후속 8A와 구분.","https://www.museoauto.com/en/qrcode/history-technique-and-style-isotta-fraschini-8a/",(),),
 ("sibal-jeep-family","sibal","국제차량제작","KR","sibal","시발 지프형","Sibal",1955,1963,"production","","","family","대한민국역사박물관 자료의 1955년 8월~1963년 5월 생산기간. 1955년 산업박람회 대통령상 수상, 택시로 널리 사용. 사진이 복원품인지 원형 차량인지 구분해야 한다.","https://archive.much.go.kr/archive/nrms/view.do?idnbr=PS01002025001-001570-00000",(),),
 ("saenara-bluebird","saenara","새나라자동차","KR","saenara","새나라 승용차","Saenara",1962,1963,"production","sedan","세단","body","1962년 8월 부평 조립공장 완성 후 닛산 블루버드 부품 조립·판매. 1963년 7월 사업 중단. 일본 원형 블루버드와 한국 조립·판매 기록을 구분.","https://encykorea.aks.ac.kr/Article/E0080932",(("1962년 조립량","1710","대",),("1963년 5월까지 조립량","1063","대",),),),
 ("shinjin-shinseong-1963","shinjin","신진자동차","KR","shinseong","신성호","Shinseong",1963,1963,"manufacture","","","family","국가기록원은 1963년 11월 신진공업의 신성호 생산을 기록한다. 생산 종료일 미확정.","https://www.archives.go.kr/next/newsearch/listSubjectDescription.do?id=007360&sitePage=1-2-3",(),),
 ("shinjin-microbus-1962","shinjin","신진공업","KR","microbus","25인승 마이크로버스","25-seat Microbus",1962,1962,"introduction","bus","버스","body","1962년 산업박람회 출품 및 상공부 장관상 수상 기록. 출품일을 양산기간으로 확대하지 않음.","https://theme.archives.go.kr/next/photo/motorCar03List.do",(("승차인원","25","명",),),),
 ("shinjin-corona-family","shinjin","신진자동차","KR","corona","코로나 조립생산 계열","Corona",1966,1969,"production","","","family","한국학중앙연구원 자료에 1966년부터 해마다 생산이 증가해 1969년 19,494대에 도달했다는 직접 근거가 있다. 1969년은 확인된 연간 실적의 끝이며 단종 확정연도가 아님. 원형 토요타와 현지 조립기록을 구별.","https://encykorea.aks.ac.kr/Article/E0080938",(("1966년 생산량","3117","대",),("1969년 생산량","19494","대",),("1966년 부품 국산화율","21","%",),),),
 ("shinjin-crown-1967","shinjin","신진자동차","KR","crown","크라운","Crown",1967,1967,"recorded","","","family","1967년 5월 24일 부평공장 크라운 제1호 발주 기념식 기록. 전체 생산기간 미확정.","https://theme.archives.go.kr/next/daily/viewMain.do?selectDay=20120524",(),),
 ("asia-fiat124-intro","asia","아세아자동차","KR","fiat124","피아트 124 국내 조립형","Fiat 124",1970,1970,"introduction","sedan","세단","body","국가기록원은 1970년 아세아자동차의 피아트 124 승용차 생산 개시를 기록. 이탈리아 피아트 원형과 국내 조립을 구분.","https://theme.archives.go.kr/next/photo/motorCar03List.do",(("배기량(공칭)","1.2","L",),),),
 ("kia-k360-intro","kia","기아","KR","k360","K-360","K-360",1962,1962,"introduction","","","family","기아 공식 헤리티지에서 1962년 출시 확인. 소형 삼륜 화물차이며 이후 T-600 계열과 구분.","https://org-worldwide.kia.com/en/brand/our-brand/heritage/vehicles/k-360",(),),
 ("kia-t1500-intro","kia","기아","KR","t1500","T-1500","T-1500",1963,1963,"introduction","","","family","1963년 기아 두 번째 삼륜차 출시. 최대 2톤 적재 가능.","https://worldwide.kia.com/ko/brand/our-brand/heritage/vehicles/t-1500",(("적재량","2000","kg",),("전장","4330","mm",),("전폭","1685","mm",),("전고","1920","mm",),("배기량","1484","cc",),("구동","후륜","",),),),
 ("kia-t2000-family","kia","기아","KR","t2000","T-2000 계열","T-2000",1967,1973,"sale","","","family","1967년 출시 이후 해마다 판매 증가, 1973년 15,953대 판매라는 제조사 기록. 1973년은 마지막 확인 판매연도일 뿐 단종연도는 아니다. 개별 특장차 생산기간은 미확정.","https://worldwide.kia.com/ko/brand/our-brand/heritage/vehicles/t-2000",(("1973년 판매량","15953","대",),("적재량","2000","kg",),("전장","4360~6080","mm",),("전폭","1685~1840","mm",),("전고","1920","mm",),("배기량","1985","cc",),("구동","후륜","",),),),
 ("kia-t600-intro","kia","기아","KR","t600","T-600","T-600",1969,1969,"introduction","","","family","기아 최신 공식 헤리티지의 1969년 출시 기록. 2008년 등록문화유산 제400호 지정. 전체 생산기간 별도 확인.","https://org-worldwide.kia.com/en/brand/our-brand/heritage/vehicles/t-600",(),),
 ("kia-titan-intro","kia","기아","KR","titan","타이탄","Titan",1971,1971,"introduction","","","family","1971년 출시된 초기 4륜 중형 화물차. 후속 세대와 구분. 적재량 범위는 제조사 계열 설명 기준.","https://worldwide.kia.com/en/brand/our-brand/heritage/vehicles/titan",(("적재량(계열)","1.25~2.5","t",),),),
 ("kia-boxer-intro","kia","기아","KR","boxer","복사","Boxer",1971,1971,"introduction","","","family","1971년 타이탄과 함께 출시한 4톤급 화물차. 공식 제원은 계열 기준.","https://worldwide.kia.com/en/brand/our-brand/heritage/vehicles/boxer",(("전장","6420","mm",),("전폭","2175","mm",),("전고","2260","mm",),("배기량","3800~4052","cc",),("적재량","4","t",),),),
 ("kia-brisa-pickup-intro","kia","기아","KR","brisa","브리사 픽업","Brisa Pickup",1973,1973,"introduction","pickup","픽업","body","1973년 출시, 1975년 카타르로 10대 수출한 기아 최초 완성차 수출 모델. 세단과 구분.","https://worldwide.kia.com/ko/brand/our-brand/heritage/vehicles/brisa-pickup",(("전장","3845","mm",),("전폭","1480","mm",),("전고","1472","mm",),("배기량","985","cc",),("구동","후륜","",),),),
 ("kia-brisa-sedan-intro","kia","기아","KR","brisa","브리사 세단","Brisa",1974,1974,"introduction","sedan","세단","body","1974년 기아 첫 승용차로 출시. 1973년 픽업 및 1977년 브리사 II와 구분.","https://worldwide.kia.com/en/brand/our-brand/heritage/vehicles/brisa",(),),
 ("kia-brisa2-intro","kia","기아","KR","brisa2","브리사 II","Brisa II",1977,1977,"introduction","sedan","세단","body","1977년 출시 기록. 1981년 자동차공업 합리화 조치 전 기아 마지막 승용 모델이라는 제조사 설명. 실제 단종연도 별도 확인.","https://worldwide.kia.com/ko/brand/our-brand/heritage/vehicles/brisa-2",(),),
 ("hyundai-cortina-1968","hyundai","현대","KR","cortina","코티나 초기형","Cortina",1968,1968,"introduction","","","family","현대자동차 공식 국내 모델 연혁의 해당 세대 도입연도. 포드 원형과 한국 조립생산 계보를 구분하며 세대별 종료연도 미확정.","https://www.hyundai.com/kr/ko/brand/brandstory/model/cortina-history",(),),
 ("hyundai-cortina-1971","hyundai","현대","KR","cortina","뉴코티나","New Cortina",1971,1971,"introduction","","","family","현대자동차 공식 국내 모델 연혁의 해당 세대 도입연도. 포드 원형과 한국 조립생산 계보를 구분하며 세대별 종료연도 미확정.","https://www.hyundai.com/kr/ko/brand/brandstory/model/cortina-history",(),),
 ("hyundai-cortina-mk4","hyundai","현대","KR","cortina","코티나 마크4","Cortina Mark IV",1977,1977,"introduction","","","family","현대자동차 공식 국내 모델 연혁의 해당 세대 도입연도. 포드 원형과 한국 조립생산 계보를 구분하며 세대별 종료연도 미확정.","https://www.hyundai.com/kr/ko/brand/brandstory/model/cortina-history",(),),
 ("hyundai-cortina-mk5","hyundai","현대","KR","cortina","코티나 마크5","Cortina Mark V",1980,1980,"introduction","","","family","현대자동차 공식 국내 모델 연혁의 해당 세대 도입연도. 포드 원형과 한국 조립생산 계보를 구분하며 세대별 종료연도 미확정.","https://www.hyundai.com/kr/ko/brand/brandstory/model/cortina-history",(),),
 ("ishikawajima-wolseley-a9","ishikawajima","이시카와지마","JP","a9","울즐리 A9 일본 조립형","Wolseley Model A9",1922,1922,"manufacture","","","family","이스즈 공식 연혁에 기록된 영국 울즐리 기술제휴 생산차. 이시카와지마 조선소의 일본 국내 제작 기록이며 영국 울즐리 원형과 구분.","https://www.isuzu.co.jp/museum/tms/2017/english/history/",(),),
 ("ishikawajima-wolseley-cp","ishikawajima","이시카와지마","JP","cp","울즐리 CP 트럭","Wolseley Model CP",1924,1924,"manufacture","","","family","1923년 관동대지진 후 생산시설을 재건해 1924년 완성한 트럭. 전체 생산기간 미확정.","https://www.isuzu.co.jp/museum/tms/2017/english/history/",(),),
 ("sumida-l-intro","sumida","스미다","JP","l","L 트럭","Sumida L Truck",1929,1929,"introduction","","","family","1929년 국산 엔진을 사용한 일본 트럭. 스미다강에서 이름을 가져옴.","https://www.isuzu.co.jp/museum/tms/2017/english/history/",(),),
 ("sumida-m-intro","sumida","스미다","JP","m","M 버스","Sumida M Bus",1929,1929,"introduction","bus","버스","body","이스즈 공식 연혁의 1929년 버스 모델 도입 기록. 생산기간 별도 확인.","https://www.isuzu.co.jp/museum/tms/2017/english/history/",(),),
 ("mitsubishi-model-a","mitsubishi","미쓰비시","JP","modela","모델 A","Model A",1918,1921,"production","","","family","1917년 여름 시제품 개발 시작, 1918년 11월 완성. 1921년까지 시제품을 포함해 22대 제작. 고베 조선소에서 생산. 1917년은 개발 시작이라 완성차 생산기간에서 제외.","https://www.mitsubishi-motors.com/en/newsroom/newsrelease/2019/20191108_1.html",(("생산량(시제품 포함)","22","대",),),),
 ("jitsuyo-gorham-tricar-1919","jitsuyo","지쓰요 자동차","JP","gorhamtricar","고햄 삼륜차 개발 기록","Gorham Tricar",1919,1919,"recorded","","","family","닛산 공식 역사에서 미국 기술자 윌리엄 고햄의 1919년 삼륜차 개발을 확인. 양산 시작과 종료는 미확정.","https://www.nissan-global.com/EN/COMPANY/PROFILE/HERITAGE/HISTORY/",(),),
 ("datsun-10-intro","datsun","닷선","JP","10","10","Datsun 10",1932,1932,"introduction","","","family","닛산 헤리티지에서 최초 닷선 10의 1932년 등장 기록. 1931년 개발 및 후속 11·12형과 구분.","https://www.nissan-global.com/EN/HERITAGE_COLLECTION/datsun_12_phaeton.html",(),),
 ("datsun-12-phaeton-1933","datsun","닷선","JP","12","12 파에톤","Datsun 12 Phaeton",1933,1933,"manufacture","touring","파에톤","body","닛산 헤리티지 소장차는 1933년 12월 회사 설립 시점에 이미 제작돼 있던 모델. 전체 기간 미확정.","https://www.nissan-global.com/EN/HERITAGE_COLLECTION/datsun_12_phaeton.html",(),),
 ("datsun-13-truck-intro","datsun","닷선","JP","13","13 트럭","Datsun 13 Truck",1934,1934,"introduction","pickup","화물차","body","닛산 헤리티지의 1934년 최초 본격 상용 닷선 트럭. 1935년 14 트럭과 구분.","https://www.nissan-global.com/EN/HERITAGE_COLLECTION/short_story/en_p55-02.html",(),),
 ("daf-a30-intro","daf","DAF","NL","a30","A30 트럭","A30 Truck",1949,1949,"introduction","","","family","DAF 공식 75주년 역사에서 1949년 첫 3톤급 트럭 출시 확인. 국내 운송 수요를 겨냥했고 앞 그릴에 7개 크롬 줄이 있었다.","https://www.daf.com/en/news-and-media/news-articles/global/2024/10-06-2024-daf-75-years-of-trucks-from-eindhoven",(("적재량(공칭)","3","t",),),),
 ("daf-do-intro","daf","DAF","NL","do","DO 트럭","DO Truck",1957,1957,"introduction","","","family","1957년 공개된 장거리 운송용 초기 대형 트럭. 자체 설계 10톤급 후차축을 적용. 2세대는 별도 검증.","https://www.daf.com/en/news-and-media/news-articles/global/2024/10-06-2024-daf-75-years-of-trucks-from-eindhoven",(("후차축 하중 등급","10","t",),),),
 ("awz-p70-sedan","awz","AWZ","DD","p70","P70 세단","P70 Limousine",1955,1959,"production","sedan","2도어 세단","body","츠비카우에서 IFA F8 기반으로 개발한 소형차. 1955년 양산 시작, 1959년 계열 종료. 목재 골격에 듀로플라스트 외판. 생산량은 모든 차체 합계.","https://www.firmenauto.de/fahrzeuge/klassiker/trabant-kultauto-ddr-geschichte-chronik-oldtimer-duroplast-zweitakt/",(("계열 생산량","36151","대",),("배기량(공칭)","0.7","L",),("출력","22","PS",),("전장","3740","mm",),),),
 ("awz-p70-wagon","awz","AWZ","DD","p70","P70 왜건","P70 Kombi",1956,1959,"production","wagon","왜건","body","1956년 추가된 왜건. 인조가죽으로 덮인 지붕을 사용. 1959년 P70 생산 종료.","https://www.firmenauto.de/fahrzeuge/klassiker/trabant-kultauto-ddr-geschichte-chronik-oldtimer-duroplast-zweitakt/",(),),
 ("awz-p70-coupe","awz","AWZ","DD","p70","P70 쿠페","P70 Coupé",1957,1959,"production","coupe","쿠페","body","1957년 봄 도입. 강판 차체의 스포츠형으로 세단·왜건과 구분.","https://www.firmenauto.de/fahrzeuge/klassiker/trabant-kultauto-ddr-geschichte-chronik-oldtimer-duroplast-zweitakt/",(("쿠페 생산량(약)","1500","대",),),),
 ("trabant-p50-sedan","trabant","트라반트","DD","p50","500 P50 세단","P50 Limousine",1958,1962,"production","sedan","세단","body","1957년 11월 7일 시험 생산, 1958년 본격 양산. 1962년 P60으로 전환. 생산량은 모든 P50 차체 합계.","https://www.firmenauto.de/fahrzeuge/klassiker/trabant-kultauto-ddr-geschichte-chronik-oldtimer-duroplast-zweitakt/",(("계열 생산량","131450","대",),("1958년 판매가","7650","동독 마르크",),),),
 ("trabant-p50-wagon","trabant","트라반트","DD","p50","500 P50 왜건","P50 Kombi",1960,1962,"production","wagon","왜건","body","1960년 양산 시작. 1958~1959년 시험 생산과 구분. 1962년 P60으로 전환.","https://www.firmenauto.de/fahrzeuge/klassiker/trabant-kultauto-ddr-geschichte-chronik-oldtimer-duroplast-zweitakt/",(),),
 ("trabant-p60-sedan","trabant","트라반트","DD","p60","600 P60 세단","600 P60 Limousine",1962,1964,"production","sedan","세단","body","1962년 P50 후속으로 등장, 1964년 P601 세단으로 교체. 전체 P60 계열 생산량은 1965년까지의 합계.","https://www.firmenauto.de/fahrzeuge/klassiker/trabant-kultauto-ddr-geschichte-chronik-oldtimer-duroplast-zweitakt/",(("계열 생산량","106628","대",),("배기량(공칭)","0.6","L",),("출력","23","PS",),),),
 ("trabant-p60-wagon","trabant","트라반트","DD","p60","600 P60 왜건","600 P60 Kombi",1962,1965,"production","wagon","왜건","body","1962년 소개된 차체 중 하나로 1965년 P601 Universal 양산 시작과 함께 종료.","https://www.firmenauto.de/fahrzeuge/klassiker/trabant-kultauto-ddr-geschichte-chronik-oldtimer-duroplast-zweitakt/",(),),
 ("trabant-601-sedan","trabant","트라반트","DD","601","601 세단 계열","601 Limousine",1964,1990,"production","sedan","2도어 세단","body","1964년 양산 시작, 작센 주립문서보관소에 1990년 6월 29일 종료 기록. 1980년 외관 개량 등 상세 형식별 기간은 별도 검토.","https://www.auto-motor-und-sport.de/oldtimer/trabant-sachsenring-p50-601-1957-1990/",(("601 전체 생산량(모든 변형)","2819622","대",),),),
 ("trabant-601-universal","trabant","트라반트","DD","601","601 우니베르잘 계열","601 Universal",1965,1990,"production","wagon","왜건","body","1965년 양산 시작, 작센 주립문서보관소의 1990년 7월 23일 왜건 생산 종료 기록. 세단과 별개 차체.","https://www.auto-motor-und-sport.de/oldtimer/trabant-sachsenring-p50-601-1957-1990/",(),),
 ("trabant-11-sedan","trabant","트라반트","DD","11","1.1 세단","1.1 Limousine",1990,1991,"production","sedan","세단","body","1990년 5월 양산 개시, 1991년 4월 30일 계열 최종 생산. 시험 생산 연도는 제외. 기존 601과 외관·기관 변경.","https://www.auto-motor-und-sport.de/oldtimer/trabant-sachsenring-p50-601-1957-1990/",(),),
 ("trabant-11-universal","trabant","트라반트","DD","11","1.1 우니베르잘","1.1 Universal",1990,1991,"production","wagon","왜건","body","1990년 5월 양산된 왜건. 1991년 4월 계열 종료. 세단과 다른 차체.","https://www.kfz-mag.de/marken-modelle/trabant/trabant",(),),
 ("emw-3407-1953","emw","EMW","DD","3407","340-7 왜건","340-7 Kombi",1953,1953,"manufacture","wagon","왜건","body","아이제나흐 자동차박물관이 1953년 제작 차량을 소개. 강철 차체와 개선된 후면 공력 설계. 전체 생산기간으로 확대하지 않음.","https://awe-museum.de/2020/05/31/sonderausstellung-eisenacher-kombis-eroeffnet/",(),),
 ("steyr-baby-50-55","steyr","슈타이어","AT","5055","50·55 베이비 계열","50 / 55 Baby",1936,1940,"production","","","family","카를 옌슈케 설계. 50은 1936년 출시, 55는 1938년경 개량. 1940년 생산 종료. 전체 생산량은 합산 수치이며 외관별 기간은 추가 확인.","https://hdgoe.at/steyr_50_55_cars",(("계열 생산량","13000","대",),("50 판매가격","4500","오스트리아 실링",),("55 판매가격","5000","오스트리아 실링",),("50 출력","22","PS",),("50 변속기","4단","",),("승차인원","4","명",),),),
 ("steyr-220-family","steyr","슈타이어","AT","220","220 계열","220",1937,1941,"production","","","family","100·200에서 발전한 고급 승용차. 4도어 세단과 2도어 카브리올레 제작. 생산량은 계열 합계이며 개별 차체 기간은 추가 확인.","https://austria-forum.org/af/Wissenssammlungen/Briefmarken/2006/Steyr_220",(("계열 생산량","5900","대",),("세단 배기량","2260","cc",),("세단 출력","55","PS",),("세단 최고속도","125","km/h",),("세단 중량(약)","1260","kg",),("세단 승차인원","4~5","명",),("세단 연료소비","11~15","L/100km",),),),
 ("lohner-porsche-electric-1900","lohnerporsche","로너 포르쉐","AT","electricphaeton","전기 파에톤 계열","Electric Phaeton",1900,1900,"recorded","","","family","루트비히 로너와 페르디난트 포르쉐 공동 개발. 1900년 파리 만국박람회 금메달 기록. 박물관 소장 27번 차량과 전시차 동일성 및 생산기간은 미확정.","https://www.technischesmuseum.at/tmw-zine/nachhaltigkeits-zine/objektstory_der_lohner_porsche",(),),
 ("austrodaimler-adme-1922","austrodaimler","아우스트로 다임러","AT","adme","ADM-E 시제차","ADM-E Prototype",1922,1922,"manufacture","","","family","1922년 페르디난트 포르쉐가 ADM 섀시를 기반으로 개발한 가솔린 전기식 시제차. 양산되지 않았고 1935년 빈 기술박물관에 기증.","https://www.technischesmuseum.at/tmw-zine/eine_frage_des_antriebs_ferdinand_porsches_adm-e",(("엔진","직렬 6기통","",),("출력(포르쉐 기록)","38","kW",),("출력(후대 문헌)","44","kW",),),),
 ("popp-patentmotorwagen","popp","포프","CH","patentmotorwagen","특허 자동차","Patent Motor Car",1898,1899,"production","","","family","로렌츠 포프가 바젤의 애머 기계공장 및 주물공장에서 1898년과 1899년에 두 대 제작. 소장차는 1898년경 제작된 개방형 시제차이며 제원은 표본 기준.","https://sammlung.verkehrshaus.ch/en/collection/item/112048/",(("생산량","2","대",),("배기량","1594","cc",),("출력","5","kW",),("기통수","2","",),("최고속도","40","km/h",),("전장(약)","2500","mm",),("전폭(약)","1400","mm",),("전고(약)","1500","mm",),("중량(약)","800","kg",),("승차인원","2","명",),),),
 ("turicum-type-d-1912","turicum","투리쿰","CH","typed","타입 D 토르페도","Type D Torpedo",1912,1912,"recorded","","","family","스위스 교통박물관 사진 자료의 원형 차량 연도는 1912년. 촬영일 및 전체 생산기간으로 확대하지 않음.","https://sammlung.verkehrshaus.ch/de/collection/item/138161/",(("배기량","1943","cc",),("기통수","4","",),("출력","16","PS",),("출력 회전수","1800","rpm",),("최고속도","50","km/h",),("승차인원","4","명",),),),
 ("monteverdi-sierra-1978","monteverdi","몬테베르디","CH","sierra","시에라 세단","Sierra Limousine",1978,1978,"manufacture","sedan","세단","body","스위스 교통박물관의 1978년 소장차. 차대번호 9154, 크라이슬러 엔진과 토크플라이트 자동변속기. 에렌베르크 가족 기증. 모델 전체 생산기간 미확정.","https://sammlung.verkehrshaus.ch/de/collection/item/112038/",(("배기량","5210","cc",),("출력","123.5","kW",),("기통수","8","",),("최고속도","190","km/h",),("전장","4900","mm",),("전폭","1800","mm",),("전고","1400","mm",),("중량(약)","1800","kg",),("승차인원","5","명",),),),
 ("minerva-early-1899","minerva","미네르바","BE","early6hp","초기 6 HP","Early 6 HP",1899,1899,"introduction","","","family","1899년 안트베르펜 전시회에서 공개된 소수 제작 차량. 실뱅 드 용이 개발했으며 전방 수평 대향 2기통 엔진과 체인 구동을 사용. 전체 생산기간은 미확정.","https://belgianvehicleheritage.eu/belgische-constructeurs-m/",(("출력","6","hp",),("변속기","3단","",),),),
 ("minerva-type-c","minerva","미네르바","BE","typec","타입 C","Type C",1904,1905,"production","","","family","자동차 유산 협회의 모델별 생산표 기준. 목재 보강 섀시와 보조 섀시를 사용.","https://belgianvehicleheritage.eu/belgische-constructeurs-m/",(("기통수","2","",),("배기량","1450","cc",),("출력","10","hp",),),),
 ("minerva-type-a-minervette","minerva","미네르바","BE","minervette","미네르베트 타입 A","Type A Minervette",1905,1906,"production","","","family","경량 소형차. 관형 섀시와 단기통 엔진을 적용한 모델.","https://belgianvehicleheritage.eu/belgische-constructeurs-m/",(("배기량","635","cc",),("출력","5","hp",),("생산량(약)","600","대",),),),
 ("minerva-type-k","minerva","미네르바","BE","typek","타입 K","Type K",1907,1907,"production","","","family","협회 생산표의 1907년형. 압착강판 섀시 및 구동축을 적용한 6기통 계열.","https://belgianvehicleheritage.eu/belgische-constructeurs-m/",(("배기량","6230","cc",),("출력","40","hp",),("기통수","6","",),),),
 ("minerva-type-l","minerva","미네르바","BE","typel","타입 L","Type L",1908,1909,"production","","","family","협회 생산표의 1908~1909년형. 구동축 방식의 섀시.","https://belgianvehicleheritage.eu/belgische-constructeurs-m/",(("배기량","3760","cc",),("출력","18","hp",),("기통수","4","",),),),
 ("minerva-knight-38-family","minerva","미네르바","BE","knight38","38 HP 나이트 계열","38 HP Knight U/V/Z/CC/HH/MM",1908,1914,"production","","","family","1908년 런던 전시회에서 소개된 슬리브밸브 엔진 계열. 협회가 U·V·Z·CC·HH·MM을 묶어 기록한 기간이며 개별 형식의 전체 기간이 아님.","https://belgianvehicleheritage.eu/belgische-constructeurs-m/",(("배기량","6276","cc",),("출력","38","hp",),("기통수","4","",),),),
 ("minerva-knight-26-family","minerva","미네르바","BE","knight26","26 HP 나이트 계열","26 HP Knight S/X/BB/GG/LL",1910,1914,"production","","","family","협회가 S·X·BB·GG·LL로 묶은 계열. 형식별 개별 기간 및 차체는 미확정.","https://belgianvehicleheritage.eu/belgische-constructeurs-m/",(("배기량","4084","cc",),("출력","26","hp",),("기통수","4","",),),),
 ("minerva-knight-20-postwar","minerva","미네르바","BE","knight20postwar","20 HP 전후 계열","20 HP Knight NN/PP/ZZ",1919,1924,"production","","","family","전쟁 이후 재개한 생산 계열. NN·PP·ZZ의 합산 기간이며 개별 형식에 일괄 적용하지 않음.","https://belgianvehicleheritage.eu/belgische-constructeurs-m/",(("배기량","3750","cc",),("출력","20","hp",),("기통수","4","",),),),
 ("minerva-type-al","minerva","미네르바","BE","typeal","타입 AL","Type AL",1930,1936,"production","","","family","협회 생산표에 단독 모델로 기록된 8기통 고급차. 차체별 기간은 별도 확인.","https://belgianvehicleheritage.eu/belgische-constructeurs-m/",(("배기량","6616","cc",),("출력","40","hp",),("기통수","8","",),),),
 ("nagant-type-d-1909","nagant","나강","BE","typed","타입 D 14/16 HP 타운카","Type D 14/16 HP Town Car",1909,1909,"manufacture","towncar","타운카","body","리에주에서 제작된 로우만 박물관 소장차. 구동축을 채택했으며 아헨에서 차체 제작, 마스트리흐트 고객에게 판매. 복원하지 않은 원형 차량.","https://www.louwmanmuseum.nl/en/collections/automobiles/nagant-type-d-14-16-hp-town-car",(("배기량","1200","cc",),("기통수","4","",),("출력","14~16","hp",),("최고속도","60","km/h",),("변속기","3단","",),("구동","후륜","",),("전장","4230","mm",),("전폭","1580","mm",),("전고","2220","mm",),("축거","2300","mm",),),),
 ("fondu-cf-1906","fondu","퐁뒤","BE","cf","CF","CF",1906,1906,"manufacture","","","family","오토월드의 1906년 소장차. 개별 생산기간 미확정.","https://www.autoworld.be/en/news/museum-week-at-autoworld",(),),
 ("vivinus-duc-1900","vivinus","비비누스","BE","duc","뒤크","Duc",1900,1900,"manufacture","","","family","브뤼셀의 알렉시스 비비누스가 만든 오토월드 소장 초기 자동차. 소장차 제작연도만 적용.","https://www.autoworld.be/en/patronage",(),),
 ("martini-gc-1913","martini","마르티니","CH","gc","GC","GC",1913,1913,"manufacture","","","family","스위스 교통박물관 소장차. 제조사 전체 존속·생산 기간과 해당 모델의 제작연도를 구분. 프라우엔펠트와 생블레즈에서 생산한 회사.","https://sammlung.verkehrshaus.ch/en/collection/item/112027/",(("배기량","2928","cc",),("출력","10","kW",),("기통수","4","",),("최고속도","80","km/h",),("승차인원","6","명",),),),
 ("picpic-r2-1919","picpic","픽픽","CH","r2","R2","R2",1919,1919,"manufacture","","","family","스위스 교통박물관 소장차. 제네바의 피카르와 픽테가 운영한 제조사에서 제작. 조용한 슬리브밸브 엔진과 견고한 구조가 특징.","https://sammlung.verkehrshaus.ch/en/collection/item/112047/",(("배기량","2950","cc",),("출력","37","kW",),("출력 회전수","1800","rpm",),("기통수","4","",),("최고속도","90","km/h",),("승차인원","6","명",),),),
 ("turicum-no2-1904","turicum","투리쿰","CH","no2","No. 2 시제차","No. 2 prototype",1904,1904,"recorded","","","family","마르틴 피셔와 파울 포어브로트의 초기 설계. 박물관 소장품은 재현품이며 원부품 여부도 일부 불확실하다. 1904년 원형 개발 기록으로만 분류하고 재현품 자체 제작연도로 보지 않는다.","https://sammlung.verkehrshaus.ch/en/collection/item/112066/",(),),
 ("fischer-1028-1913","fischer","피셔","CH","1028","10/28","Type 10/28",1913,1913,"manufacture","","","family","스위스 교통박물관 소장 6인승 차량. 마르틴 피셔 설계, 1910년 개발한 슬리브밸브 엔진 적용. 제작 번호 175, 엔진 번호 154.","https://sammlung.verkehrshaus.ch/de/collection/item/112008/",(("배기량","2800","cc",),("출력","24","kW",),("기통수","4","",),("최고속도","70","km/h",),("승차인원","6","명",),("전장","5600","mm",),("전폭","1600","mm",),("전고","2000","mm",),("중량","1450","kg",),),),
 ("praga-charon-family","praga","프라가","CZ","charon","샤롱 계열","Charon",1907,1911,"production","","","family","제조사 연혁 책자의 초기 라이선스 생산 계열. 세부 형식과 판매기간 별도 확인.","https://pragaglobal.com/wp-content/uploads/2014/09/Praga-Global-Brochure-2014.pdf",(),),
 ("praga-grand-family","praga","프라가","CZ","grand","그랜드 계열","Grand",1912,1932,"production","","","family","제조사 연혁의 대형 승용차 계열. 개별 차체와 시리즈 기간은 별도 확인.","https://pragaglobal.com/wp-content/uploads/2014/09/Praga-Global-Brochure-2014.pdf",(),),
 ("praga-alfa-family","praga","프라가","CZ","alfa","알파 계열","Alfa",1913,1942,"production","","","family","1913년 등장. 1922~1926년형, 1929~1933년형, 1937~1942년형 등 여러 시리즈가 존재.","https://pragaglobal.com/praga-history/",(("계열 생산량","9253","대",),),),
 ("praga-piccolo-family","praga","프라가","CZ","piccolo","피콜로 계열","Piccolo",1924,1941,"production","","","family","알파보다 작은 소형 승용차. 후기 P31~P36 시리즈는 1937~1941년. 개별 차체 기간은 별도 확인.","https://pragaglobal.com/praga-history/",(("계열 판매량(약)","18000","대",),),),
 ("praga-lady-family","praga","프라가","CZ","lady","레이디 계열","Lady",1935,1946,"production","","","family","공식 연혁 책자의 기간을 적용. 공식 웹 연혁에는 1947년 종료로 기록되어 1947년 추가 대조 필요.","https://pragaglobal.com/wp-content/uploads/2014/09/Praga-Global-Brochure-2014.pdf",(("계열 생산량(약)","4000","대",),),),
 ("praga-golden-early","praga","프라가","CZ","golden","골든 초기 시리즈","Golden early series",1934,1935,"production","","","family","공식 웹 연혁의 1935년 리무진 표본이 속하는 시리즈.","https://pragaglobal.com/praga-history/",(("배기량","3468","cc",),("출력","50","kW",),("최고속도","120","km/h",),("축거","3500","mm",),("전장","5800","mm",),("전폭","1840","mm",),("중량","1930","kg",),),),
 ("praga-golden-late","praga","프라가","CZ","golden","골든 후기 시리즈","Golden later series",1937,1938,"production","","","family","공식 웹 연혁의 1938년 리무진 표본이 속하는 시리즈.","https://pragaglobal.com/praga-history/",(("배기량","3912","cc",),("출력","57","kW",),("최고속도","130","km/h",),("축거","3500","mm",),("중량","2230","kg",),),),
 ("praga-baby-cabrio-1934","praga","프라가","CZ","baby","베이비 카브리올레","Baby Cabriolet",1934,1934,"manufacture","convertible","4인승 카브리올레","body","1934년 카브리올레 표본의 제작연도.","https://pragaglobal.com/praga-history/",(("배기량","995","cc",),("좌석","4","석",),("축거","2540","mm",),("중량","860","kg",),("최고속도","100","km/h",),),),
 ("tatra-11-intro","tatra","타트라","CZ","11","11","Tatra 11",1923,1923,"introduction","","","family","1923년 도입된 소형 승용차. 중앙 백본 섀시. 종료연도 별도 확인.","https://www.lanemotormuseum.org/events/exhibits/tatra/",(),),
 ("tatra-v570-1933","tatra","타트라","CZ","v570","V 570 시제차","V 570 Prototype",1933,1933,"manufacture","","","family","타트라 박물관 소장 1933년 시제차. 양산차와 구분.","https://www.muzeumtatra.cz/objekty-a-expozice/muzeum-osobnich-automobilu-tatra",(),),
 ("tatra-57-first-family","tatra","타트라","CZ","57","57 초기 시리즈","Tatra 57",1931,1935,"production","","","family","초기 시리즈 생산기간. 후기 57A·57B와 구분.","https://www.lanemotormuseum.org/collection/cars/item/tatra-t57-convertible-1934/",(("초기 시리즈 생산량","5997","대",),("배기량","1155","cc",),("출력","18","bhp",),("변속기","4단 수동","",),("최고속도","50","mph",),),),
 ("tatra-77a-1937","tatra","타트라","CZ","77a","77a","Tatra 77a",1937,1937,"manufacture","","","family","타트라 박물관 전시 1937년 제작 개량형. 전체 모델 기간과 구분.","https://www.muzeumtatra.cz/objekty-a-expozice/muzeum-osobnich-automobilu-tatra",(),),
 ("tatra-87-family","tatra","타트라","CZ","87","87 계열","Tatra 87",1936,1950,"production","","","family","레인 자동차박물관의 생산기간. 전쟁기 제한 생산, 개별 연간 수량 미확정. 공랭식 후방 V8.","https://www.lanemotormuseum.org/collection/cars/item/tatra-t-87-saloon-1947/",(("생산량","3056","대",),("배기량","2968","cc",),("변속기","4단 수동","",),("최고속도","100","mph",),("박물관 표본 신차가","25000","CHF",),),),
 ("tatra-97-family","tatra","타트라","CZ","97","97 계열","Tatra 97",1937,1939,"production","","","family","에리히 레드빈카가 설계에 참여. 박물관의 1936년 시작 기록과 다른 연혁의 1937년이 상충하여 공통 범위만 적용.","https://www.lanemotormuseum.org/collection/cars/item/tatra-t-97-1938/",(("생산량","508","대",),("배기량","1749","cc",),("출력","40","hp",),("최고속도","125","km/h",),("변속기","4단 수동","",),),),
 ("tatra-600-family","tatra","타트라","CZ","600","600 타트라플란 계열","Tatra 600 Tatraplan",1947,1952,"production","","","family","1947년 프라하 공개. 율리우스 마케를리가 설계에 참여. 1951년 스코다 공장으로 생산 이전, 타트라 브랜드 유지.","https://www.lanemotormuseum.org/collection/cars/item/tatra-t-600-tatraplan-blue-1950/",(("생산량","6342","대",),("배기량","1952","cc",),("출력","50","hp",),("변속기","4단 수동","",),("최고속도","81","mph",),("박물관 표본 신차가","11700","CHF",),),),
 ("lk-lw-tricycle","laurinklement","라우린 앤 클레멘트","CZ","lw","LW 삼륜 운송차 계열","LW Three-wheeler",1905,1911,"production","","","family","1905년부터 1911년까지 제조된 삼륜차. 승객용과 화물용 차체가 있으며 개별 차체 기간은 추가 확인 대상. 동명의 이륜차와 구분한다.","https://www.skoda-storyboard.com/en/press-releases/lesser-known-models-from-skoda-autos-125-year-history-the-lw-three-wheeler-from-laurin-klement/",(("출력","5","hp",),("최고속도","40","km/h",),("공차중량","160","kg",),("최대적재량","200","kg",),("축거","1650","mm",),("전륜 윤거","1150","mm",),("1908년 사양 배기량","780","cc",),),),
 ("lk-e-montenegro","laurinklement","라우린 앤 클레멘트","CZ","typemontenegro","E 몬테네그로 계열","Type E Černá Hora-Montenegro",1908,1909,"production","","","family","몬테네그로 우편·승객 운송용 특수 모델. 프란티셰크 케츠가 개발에 참여했고 짧은 축거와 엔진 위 운전석 구조를 적용. 일반 E형과 구분한다.","https://www.skoda-storyboard.com/en/press-releases/lesser-known-models-from-skoda-autos-125-year-history-the-cerna-hora-montenegro-buses-and-vans/",(("축거","2210","mm",),("전륜 윤거","1300","mm",),("전장","3690","mm",),("전고","2820","mm",),),),
 ("skoda-645-family","skoda","스코다","CZ","645","645 계열","645",1929,1934,"production","","","family","리무진, 랜도렛, 튜더, 세단, 파에톤, 카브리올레 등 다양한 차체를 제공한 계열. 개별 차체 기간은 별도 확인.","https://www.skoda-storyboard.com/en/12-skoda-645/",(("계열 생산량","758","대",),),),
 ("skoda-popular-family","skoda","스코다","CZ","popular","포퓰러 계열","Popular",1934,1946,"production","","","family","1934년 첫 고객 인도가 확인된다. 제조사 공식 계열 기간은 1934~1946년이지만 전쟁으로 생산 중단이 있었으므로 모든 개별 연도에 실제 생산량이 확인된 것은 아니다. 개별 차체·연간 실적은 추가 검증 대상.","https://www.skoda-storyboard.com/en/press-releases/the-skoda-popular-celebrates-its-85th-anniversary/",(("계열 생산량","21000 이상","대",),("전후 생산량(약)","250","대",),("초기 판매가격(부터)","17800","CZK",),),),
 ("skoda-rapid-1935-family","skoda","스코다","CZ","rapid1935","래피드 초기 계열","Rapid (1935)",1935,1938,"production","","","family","1935~1938년의 초기 표준형 계열. 후속 OHV형 및 개별 차체와 구분한다.","https://www.skoda-storyboard.com/en/lifestyle/people/i-drive-my-veteran-to-the-shops-i-dont-need-another-car/",(("생산량","4000 이상","대",),("배기량(공칭)","1.4","L",),("출력","31","hp",),),),
 ("skoda-rapid-ohv-family","skoda","스코다","CZ","rapid1500ohv","래피드 OHV 계열","Rapid OHV",1938,1947,"production","","","family","1938~1947년 제조사가 집계한 OHV 계열 기간. 고속도로용 유선형 차체 등 개별 변형 기간은 별도 확인.","https://www.skoda-storyboard.com/en/lifestyle/people/i-drive-my-veteran-to-the-shops-i-dont-need-another-car/",(("계열 생산량","1804","대",),),),
 ("skoda-rapid-motorway","skoda","스코다","CZ","rapid1500highway","래피드 1500 OHV 하이웨이","Rapid 1500 OHV Motorway",1939,1941,"production","","","family","고속도로용으로 개발한 유선형 차체. 일반 래피드와 차체가 다르며 개별 생산량은 제조사 자료의 100대 초과.","https://www.skoda-storyboard.com/en/skoda-world/heritage/original-skodas-from-the-companys-history/",(("생산량","100 이상","대",),),),
 ("skoda-favorit-prewar","skoda","스코다","CZ","favorit1936","파보리트 1936 계열","Favorit (1936)",1936,1941,"production","","","family","전쟁으로 1941년 생산 종료. 1987년 이후의 동명 해치백과 별개인 대형 승용차 계열.","https://www.skoda-storyboard.com/en/press-releases/skoda-auto-landmark-anniversaries-in-2026/",(("계열 생산량","227","대",),),),
 ("skoda-superb902","skoda","스코다","CZ","superb902","슈퍼브 902","Superb Type 902",1936,1936,"production","","","family","제조사 공식 연혁에 1936년 생산으로 명시된 640 이후 모델 형식. 개별 차체는 별도 확인.","https://www.skoda-storyboard.com/en/press-releases/the-flagship-celebrates-an-anniversary-the-first-generation-of-the-modern-skoda-superb-turns-20/",(),),
 ("skoda-superb913","skoda","스코다","CZ","superb913","슈퍼브 913","Superb Type 913",1936,1939,"production","","","family","제조사 공식 연혁에서 1936~1939년 생산이 확인되는 모델 형식.","https://www.skoda-storyboard.com/en/press-releases/the-flagship-celebrates-an-anniversary-the-first-generation-of-the-modern-skoda-superb-turns-20/",(),),
 ("skoda-superb924-family","skoda","스코다","CZ","superb924","슈퍼브 3000 OHV 계열","Superb 3000 OHV Type 924",1938,1949,"production","","","family","1938년 OHV 도입, 1939년 봄 외관 개량. 제조사 기준 1945년까지 113대, 1946~1949년 162대 완성. 연도별 생산 수량 및 차체별 기간은 추가 확인.","https://www.skoda-storyboard.com/en/press-kits/classic-days-2025/skoda-superb-3000-ohv/",(("생산량","275","대",),("배기량","3137","cc",),("출력","85","hp",),("최고속도","125","km/h",),("변속기","4단","",),),),
 ("bollee-obeissante-1873","bollee","볼레","FR","obeissante","로베이상트","L'Obéissante",1873,1873,"manufacture","bus","증기 승합차","body","아메데 볼레가 르망에서 제작한 증기 도로차량. 1875년 르망에서 파리까지 230 km를 18시간에 주행한 기록. 제작연도와 주행연도는 구분.","https://www.arts-et-metiers.net/musee/voiture-vapeur-dite-lobeissante",(("승객","12","명",),("1875년 주행거리","230","km",),("주행 소요시간","18","h",),),),
 ("bollee-mancelle-1878","bollee","볼레","FR","mancelle","라 망셀","La Mancelle",1878,1878,"manufacture","","","family","아메데 볼레가 파리 만국박람회를 위해 약 4개월 만에 제작해 은메달을 받은 증기차. 전방 엔진·후륜구동·독립 앞 현가 구조. 1879년 오스트리아, 1880년 독일 전시는 별도 생산 증거가 아니다. 여러 대 제작되었지만 기간 미확정. 콩피에뉴 국립 자동차박물관에 1927년 기증.","https://chateaudecompiegne.fr/collection/objet/automobile-vapeur-la-mancelle",(("최고속도(약)","40","km/h",),("구동","후륜","",),),),
 ("dedion-steam-tricycle-1883","dedionbouton","드 디옹 부통","FR","steamtricycle","증기 삼륜차","Steam Tricycle",1883,1883,"recorded","","","family","프랑스 공예박물관이 기록한 알베르 드 디옹의 1883년 증기 삼륜차. 개별 생산기간과 차체 세부 형식은 미확정.","https://www.arts-et-metiers.net/musee/tricycle-vapeur-serpollet",(),),
 ("serpollet-tricycle-1888","serpollet","세르폴레","FR","steamtricycle","증기 삼륜차","Steam Tricycle",1888,1888,"manufacture","","","family","프랑스 공예박물관 소장품의 제작연도. 레옹과 앙리 세르폴레의 증기 기술 개발 결과로, 아르망 푸조와도 연관된 초기 차량. 1887년 기술 기록과 소장차 1888년 제작을 구분.","https://www.arts-et-metiers.net/musee/tricycle-vapeur-de-leon-serpollet",(),),
 ("panhard-early-1891","panhardlevassor","파나르 르바소르","FR","early1891","초기 휘발유 자동차","Early petrol automobile",1891,1891,"manufacture","","","family","콩피에뉴 박물관이 1891년 제작 초기 차량 두 대를 소장한다고 기록. 개별 차체 형식과 생산기간 미확정.","https://chateaudecompiegne.fr/collection/les-premieres-automobiles",(),),
 ("bollee-visavis-1896","bollee","볼레","FR","visavis","비스 아 비","Vis-à-vis",1896,1896,"manufacture","","","family","콩피에뉴 박물관 소장품. 아메데 볼레 2세가 제작한 내연기관 차량이며 부친의 증기차와 구별.","https://chateaudecompiegne.fr/collection/objet/automobile-vapeur-la-mancelle",(),),
 ("leonbollee-tricycle-1896","leonbollee","레옹 볼레","FR","tricycle","삼륜차","Motor Tricycle",1896,1896,"manufacture","","","family","콩피에뉴 박물관에 소장된 1896년 제작 삼륜차. 영국 과학박물관에도 1896~1897년으로 기록된 동종 차량이 있으나 전체 생산기간으로 확대하지 않는다.","https://chateaudecompiegne.fr/collection/objet/automobile-vapeur-la-mancelle",(),),
 ("roper-steam-carriage-1863","roper","로퍼","US","steamcarriage","증기 마차 초기 운행 기록","Steam Carriage",1863,1863,"recorded","","","family","헨리 포드 박물관의 약 1863년 증기마차 운행 자료. 정확한 제작일이나 1865년 현존 소장차와 동일한 개체인지는 확정하지 않음.","https://www.thehenryford.org/collections/explore/artifact/195505",(),),
 ("roper-steam-carriage-1865","roper","로퍼","US","steamcarriage","증기 마차","Steam Carriage",1865,1865,"manufacture","","","family","실베스터 로퍼가 매사추세츠 록스버리에서 제작. 헨리 포드 박물관에 소장된 현존 최고령 미국 자동차. 조지 다나 앤드 선 기증.","https://www.thehenryford.org/collections/explore/artifact/78160",(("엔진","2기통 복동 증기","",),("전장","100","in",),("전폭","63","in",),("전고","58","in",),("축거","54.5","in",),("중량","690","lb",),("보어","3.75","in",),("스트로크","10","in",),),),
 ("duryea-motorcarriage-1893","duryea","더리아","US","motorcarriage","모터 캐리지","Motor Carriage",1893,1893,"recorded","","","family","찰스와 프랭크 더리아 형제가 중고 마차를 기반으로 개발. 1893년 9월 21일 매사추세츠 스프링필드에서 시험운행. 1896년 설립된 회사의 양산차와 구별.","https://www.si.edu/object/nmah_694756",(),),
 ("haynes-pioneer-1894","haynes","헤인스","US","pioneer","파이오니어","Pioneer",1894,1894,"manufacture","","","family","엘우드 헤인스가 설계한 1894년 차량. 스미스소니언 미국역사박물관 소장품의 개별 제작연도.","https://americanhistory.si.edu/collections/object/nmah_843055",(),),
 ("stanley-first-steamer-1897","stanley","스탠리","US","firststeamer","초기 증기차","First Stanley Steam Car",1897,1897,"manufacture","","","family","프랜시스와 프리랜 스탠리 형제가 제작한 첫 증기차. 1902년 회사 설립과 구분하고 전체 생산기간을 추정하지 않음.","https://www.thehenryford.org/collections/explore/artifact/181172",(),),
 ("benz-comfortable-1896","benz","벤츠","DE","comfortable","컴포터블 런어바웃","Comfortable Runabout",1896,1899,"production","","","family","헨리 포드 박물관이 확인한 1896~1899년 모델 생산기간. 초기 공기 타이어 적용 차량으로 벨로 계열의 개별 차체 기록과 구분.","https://www.thehenryford.org/collections/explore/artifact/182010",(),),
 ("winton-touring-1900","winton","윈턴","US","touring","투어링 카","Touring Car",1900,1900,"manufacture","touring","투어링","body","헨리 포드 박물관 소장 1900년 차량. 알렉산더 윈턴이 1897년 클리블랜드에 설립한 회사에서 제작. 회사 존속기간을 모델 생산기간으로 적용하지 않음.","https://www.thehenryford.org/collections/explore/artifact/16073",(),),
 ("hancock-infant-1829","hancock","핸콕","GB","infant","인펀트 증기버스","Infant",1829,1829,"manufacture","bus","증기버스","body","월터 핸콕이 런던 스트랫퍼드에서 제작한 10인승 증기버스. 1831년 정기 운행을 시작했다. 전체 생산기간은 확정하지 않음.","https://collection.sciencemuseumgroup.org.uk/people/ap22900/hancock-walter",(("승차인원","10","명",),),),
 ("hancock-enterprise-1833","hancock","핸콕","GB","enterprise","엔터프라이즈 증기버스","Enterprise",1833,1833,"recorded","bus","증기버스","body","1833년 런던 월과 패딩턴 사이 정기 운행이 확인된 증기버스. 제조연도와 운행연도는 구별한다.","https://collection.sciencemuseumgroup.org.uk/people/ap22900/hancock-walter",(),),
 ("hancock-automaton-1836","hancock","핸콕","GB","automaton","오토마톤 증기버스","Automaton",1836,1836,"introduction","bus","증기버스","body","1836년 공개된 2기통 증기버스. 런던 여러 노선에서 700회 이상의 운행을 기록했다.","https://collection.sciencemuseumgroup.org.uk/people/ap22900/hancock-walter",(("좌석","22","석",),("운행 중 속도","20 mph 초과","",),),),
 ("benz-1888-patentcar","benz","벤츠","DE","patentmotorwagen","특허 자동차 개량형","Patent Motor Car (improved version)",1888,1888,"recorded","","","family","1888년 베르타 벤츠 일행의 장거리 여행에 사용된 개량형. 해당 차량의 역사 기록을 확정하며 전체 생산기간은 추정하지 않음.","https://group.mercedes-benz.com/company/tradition/company-history/1885-1886.html",(),),
 ("benz-victoria-1893","benz","벤츠","DE","victoria","빅토리아","Victoria",1893,1893,"introduction","","","family","1893년 차축 피벗 조향장치를 적용한 벤츠 최초의 4륜 계열. 개별 차체별 기간은 별도 확인.","https://group.mercedes-benz.com/company/tradition/company-history/1885-1886.html",(("초기 출력","3","PS",),),),
 ("benz-velo-family","benz","벤츠","DE","velo","벨로 계열","Velo",1894,1900,"production","","","family","제조사 2017년 자료의 1894~1900년 생산기간을 보수적으로 적용. 제조사 작업장 역사 페이지에는 1901년까지 생산으로 표기되어 1901년은 추가 대조 대상. 컴포터블 사양은 별도 확인.","https://media.mercedes-benz.com/en/article/42432925-6096-4ce8-9b7d-5cb04db4d456",(("벨로 계열 생산량(제조사 연혁, 약)","1200","대",),),),
 ("mercedes-811hp","mercedes","메르세데스","DE","811hp","8/11 HP","8/11 hp",1901,1903,"production","","","family","다임러 자동차 회사가 제작한 초기 소형 계열. 제조사 공식 2017년 연혁의 생산기간.","https://media.mercedes-benz.com/en/article/42432925-6096-4ce8-9b7d-5cb04db4d456",(),),
 ("mercedes-simplex40-intro","mercedes","메르세데스","DE","simplex40","심플렉스 40 HP","Mercedes-Simplex 40 hp",1902,1902,"introduction","","","family","1902년 3월 메르세데스 35 HP를 대체한 모델. 제조사 공식 발표에 근거한 출시 기록.","https://media.mercedes-benz.com/en/article/33d826cb-1f4d-4c93-8c42-adef4588351b",(),),
 ("mercedes-simplex60-intro","mercedes","메르세데스","DE","simplex60","심플렉스 60 HP","Mercedes-Simplex 60 hp",1903,1903,"introduction","","","family","1903년 봄 다임러 자동차 회사의 최상위 모델로 등장.","https://media.mercedes-benz.com/article/6018ec8b-3861-43ac-8557-3f026dd06b7e",(),),
 ("lanchester-no2-1897","lanchester","랜체스터","GB","no2","No. 2","Car No. 2",1897,1897,"manufacture","","","family","과학박물관의 1897년 소장차. 2기통 공랭식 엔진과 종방향 구동축, 웜기어를 이용한 후륜구동. 1901년부터 판매된 양산차와 구별.","https://collection.sciencemuseumgroup.org.uk/objects/co24900/lanchester-car-no-2",(("기통수","2","",),("냉각","공랭","",),("구동","후륜","",),),),
 ("foster-steam-1901","foster","포스터","GB","steamcar","증기 자동차","Steam Car",1901,1901,"manufacture","","","family","과학박물관 소장 차량으로 등록번호 BW 57. 소장차 제작연도만 등록하며 제조사 생산기간은 미확정.","https://collection.sciencemuseumgroup.org.uk/objects/co24792/foster-steam-car-1901-registration-no-bw-57",(),),
 ("daimler-gb-22hp-1902","daimler","다임러","GB","22hp","22 HP","22 hp",1902,1902,"introduction","","","family","영국 코번트리 다임러의 퍼시 마틴이 설계한 1902년 신형. 독일 다임러 계열과 별개 제조사.","https://nationalmotormuseum.org.uk/collections/vehicles/daimler-22hp/",(),),
 ("daimler-gb-22hp-tonneau-1903","daimler","다임러","GB","22hp","22 HP 토노","22 hp Tonneau",1903,1903,"manufacture","touring","토노","body","영국 국립자동차박물관 소장 1903년 차량. 후방 진입식 토노 차체와 체인 후륜구동, 관형 라디에이터. 전체 생산기간은 별도 확인.","https://nationalmotormuseum.org.uk/collections/vehicles/daimler-22hp/",(("배기량","4503","cc",),("기통수","4","",),("최고속도","45","mph",),("신차가격","1050","GBP",),),),
 ("lanchester-38hp-1913","lanchester","랜체스터","GB","38hp","38 HP","38 H.P.",1913,1913,"manufacture","","","family","과학박물관 1913년 소장차 기록. 제조사는 당시 자체 차체 제작 부문을 운영했다.","https://collection.sciencemuseumgroup.org.uk/objects/co25105/lanchester-38-h-p-motor-car-1913",(),),
 ("fiat-8hp","fiat","피아트","IT","8hp","8 HP","8 HP",1901,1902,"production","","","family","조반니 엔리코가 기술책임자로 개발한 초기 피아트. 앞쪽 수직 2기통 엔진, 중앙 변속기와 후륜구동. 1901년 이탈리아 일주 행사에 8대 참가. 박물관 소장차는 1947년 소피아 디 브리케라시오 기증.","https://www.museoauto.com/en/collection/fiat-8-hp/",(("배기량","1082","cc",),("출력(박물관 제원)","10","hp",),("출력 회전수","1100","rpm",),("최고속도","45","km/h",),),),
 ("fiat-1216hp","fiat","피아트","IT","1216hp","12/16 HP","12/16 HP",1901,1902,"production","","","family","조반니 엔리코 설계의 4기통 계열. 벌집형 라디에이터를 적용한 초기 세계 수출 모델. 소장차는 목재 토노 차체로 미케티 가문 기증. 개별 차체 기간은 별도 확인.","https://www.museoauto.com/en/collection/fiat-12-16-hp/",(("생산량","110","대",),("배기량","3768","cc",),("출력","16","hp",),("출력 회전수","1200","rpm",),("최고속도","75","km/h",),("동력전달","체인","",),),),
 ("ceirano-5hp","ceirano","체이라노","IT","5hp","5 HP","5 HP",1901,1901,"production","","","family","조반니 바티스타와 마테오 체이라노의 회사가 제작한 초기 모델. 앞쪽 단기통 아스테르 엔진과 측면 라디에이터, 특허 변속기 사용.","https://www.museoauto.com/en/collection/ceirano-5-hp/",(("배기량","639","cc",),("출력","5","hp",),("출력 회전수","800","rpm",),("최고속도","45","km/h",),("변속기","4단","",),),),
 ("fiat-1824hp","fiat","피아트","IT","1824hp","18/24 HP","18/24 HP",1907,1908,"production","","","family","토리노 자동차박물관의 모델 생산기간 및 1908년 소장차 제원. 1930년대 카를로 비스카레티 디 루피아 기증.","https://www.museoauto.com/en/collection/fiat-18-24-hp/",(("배기량","4500","cc",),("출력","26","hp",),("출력 회전수","1100","rpm",),("최고속도","70","km/h",),),),
 ("itala-3545hp-family","itala","이탈라","IT","3545hp","35/45 HP 계열","35/45 HP",1907,1915,"production","","","family","1907년 베이징-파리 경주 우승 섀시와 같은 계열. 박물관의 1909년 팔롬벨라는 마르게리타 왕비용으로 체사레 살라가 제작한 랜도렛이며 전체 기간을 해당 특주 차체에 적용하지 않는다.","https://www.museoauto.com/en/collection/itala-35-45-hp-palombella/",(("배기량(1909 소장차)","7433","cc",),("출력(소장차)","45","hp",),("출력 회전수","1250","rpm",),("최고속도(소장차)","70","km/h",),),),
 ("aquilaitaliana-2530hp","aquilaitaliana","아퀼라 이탈리아나","IT","2530hp","25/30 HP","25/30 HP",1909,1912,"production","","","family","MAUTO 데이터시트에 기록된 생산기간과 1912년 소장차 제원. 본문에서 다른 피아트 경주차를 언급하는 부분은 역사 근거에서 제외.","https://www.museoauto.com/en/collection/aquila-italiana-25-30-hp/",(("배기량","3921","cc",),("기통수","6","",),("출력","50","hp",),("출력 회전수","1800","rpm",),("최고속도","125","km/h",),),),
 ("fiat-zeroa","fiat","피아트","IT","tipozeroa","티포 제로 A","Tipo Zero A",1913,1915,"production","","","family","초기 소형 피아트 계열. 스타빌리멘토 파리나가 시제차 디자인에 참여. 라디에이터 뒤 벨트 구동 팬 적용. 박물관 자료의 A형 기간이며 제로 전체 공개연도와 구분.","https://www.museoauto.com/en/collection/fiat-tipo-zero-a/",(("배기량","1846","cc",),("출력","18","hp",),("출력 회전수","1700","rpm",),("최고속도","70","km/h",),),),
 ("lancia-lambda-family","lancia","란치아","IT","lambda","람다 계열","Lambda",1923,1931,"production","","","family","1922년 파리·런던 공개, 1923년 2월부터 1931년 9월까지의 양산기간. 일체형 구조, 독립 앞 현가장치와 좁은 각도의 V4 엔진 적용. 9개 시리즈와 개별 차체 기간은 별도 확인.","https://artsandculture.google.com/asset/museo-nicolis-lancia-%E2%80%9Clambda-viii-series%E2%80%9D-lancia/VAHgamOpHsMAmw?hl=en",(("생산량(약)","13000","대",),),),
 ("lancia-beta-early-intro","lancia","란치아","IT","beta","베타 초기 모델","Beta",1909,1909,"introduction","","","family","제조사 공식 역사에서 해당 초기 모델의 등장연도를 확인. 훗날 같은 이름을 사용한 다른 세대와 구분하며 종료연도는 미확정.","https://www.media.stellantis.com/em-en/lancia/press/luca-napolitano-celebrates-115-years-of-lancia-history-with-episode-2-of-the-docufilm-elegance-on-the-move",(),),
 ("lancia-gamma-early-intro","lancia","란치아","IT","gamma","감마 초기 모델","Gamma",1910,1910,"introduction","","","family","제조사 공식 역사에서 해당 초기 모델의 등장연도를 확인. 훗날 같은 이름을 사용한 다른 세대와 구분하며 종료연도는 미확정.","https://www.media.stellantis.com/em-en/lancia/press/luca-napolitano-celebrates-115-years-of-lancia-history-with-episode-2-of-the-docufilm-elegance-on-the-move",(),),
 ("lancia-delta-early-intro","lancia","란치아","IT","delta","델타 초기 모델","Delta",1911,1911,"introduction","","","family","제조사 공식 역사에서 해당 초기 모델의 등장연도를 확인. 훗날 같은 이름을 사용한 다른 세대와 구분하며 종료연도는 미확정.","https://www.media.stellantis.com/em-en/lancia/press/luca-napolitano-celebrates-115-years-of-lancia-history-with-episode-2-of-the-docufilm-elegance-on-the-move",(),),
 ("lancia-kappa-early-intro","lancia","란치아","IT","kappa","카파 초기 모델","Kappa",1919,1919,"introduction","","","family","제조사 공식 역사에서 해당 초기 모델의 등장연도를 확인. 훗날 같은 이름을 사용한 다른 세대와 구분하며 종료연도는 미확정.","https://www.media.stellantis.com/em-en/lancia/press/luca-napolitano-celebrates-115-years-of-lancia-history-with-episode-2-of-the-docufilm-elegance-on-the-move",(),),
 ("lancia-aprilia-first","lancia","란치아","IT","aprilia","아프릴리아 1차 시리즈","Aprilia first series",1937,1939,"production","","","family","1936년 공개, 1937년 판매·생산 시작. 빈첸초 란치아가 개발에 참여한 모델로 공기역학적 차체와 앞뒤 독립 현가장치 적용. 1939년 그릴이 바뀐 2차 시리즈로 전환.","https://www.media.stellantis.com/gr-el/lancia/press/lancia-aprilia-to-kiknio-asma-tou-vincenzo-lancia-kai-i-augi-mias-neas-epochis",(("1차 완성차 생산량","10354","대",),("별도 섀시 생산량","4350","대",),("배기량","1352","cc",),),),
 ("lancia-aprilia-second","lancia","란치아","IT","aprilia","아프릴리아 2차 시리즈","Aprilia second series",1939,1949,"production","","","family","1939년 그릴 형상 및 엔진 등을 변경한 후속 시리즈. 제조사 자료는 1949년까지의 기간과 합계 생산량을 제시하며 전쟁기 연간 생산량은 별도 확인.","https://www.media.stellantis.com/gr-el/lancia/press/lancia-aprilia-to-kiknio-asma-tou-vincenzo-lancia-kai-i-augi-mias-neas-epochis",(("2차 생산량","11082","대",),("배기량","1486","cc",),),),
 ("fiat-525ss","fiat","피아트","IT","525","525 SS 스포츠 컨버터블","525 SS",1929,1931,"production","convertible","컨버터블","body","마리오 레벨리 디 보몽 디자인, 피아트 특수차체 부문 제작. 링고토 공장 생산. 기본 525와 다른 개방형 차체.","https://www.media.stellantis.com/em-en/heritage-hub-italy/press/fca-heritage-at-the-auto-e-moto-d-epoca-2017-show",(("배기량","3739","cc",),("출력(약)","90","hp",),("최고속도","120","km/h",),),),
 ("fn-victoria35-1900","fn","FN","BE","victoria","빅토리아 3.5 HP","3.5 HP Victoria",1900,1900,"manufacture","","","family","로우만 박물관 소장차는 1900년 제작. 수랭식 2기통 엔진과 후륜구동, 별도 정비사 좌석을 갖춤. 전체 모델 생산기간으로 확대하지 않음.","https://www.louwmanmuseum.nl/en/collections/automobiles/fn-3-5-hp-victoria",(("출력","3.5","hp",),("최고속도","25","km/h",),("변속기","2단","",),("전장","2600","mm",),("전폭","1390","mm",),("전고","2100","mm",),("축거","2300","mm",),),),
 ("fn-1500s-1925","fn","FN","BE","1500s","1500 S 스포츠","1500 S Sport",1925,1925,"manufacture","","","family","오토월드의 1925년 소장차. 변경된 스포츠 차체로 200대 제작되었고 제조사 경주팀 활동에 활용. 전체 생산기간은 별도 확인.","https://www.autoworld.be/en/patronage",(("생산량","200","대",),),),
 ("minerva-oo-1921","minerva","미네르바","BE","oo","OO 튤립 차체","Type OO Vanden Plas Tulipe",1921,1921,"manufacture","","","family","오토월드 후원 페이지의 1921년 차량. 벨기에 반덴 플라스 차체를 장착한 고급 모델로 알베르 1세가 소유. 다른 페이지의 상충 연도는 검증 필요.","https://www.autoworld.be/en/patronage",(),),
 ("spyker-5hp-1900","spyker","스파이커","NL","5hp","5 HP","5 HP",1900,1900,"manufacture","","","body","암스테르담 트롬펜뷔르흐 공장에서 제작한 첫 독자 차량. 2기통 엔진. 제조사 초기 제작 기록이며 소장차 자체의 제작연도가 아니다.","https://www.louwmanmuseum.nl/en/collections/automobiles/spyker-14-18-hp-double-phaeton",(("출력","5","hp",),),),
 ("spyker-1216-1905","spyker","스파이커","NL","1216hp","12/16 HP 더블 파에톤","12/16 HP Double Phaeton",1905,1905,"manufacture","touring","파에톤","body","영국으로 섀시를 수출하고 현지 차체를 장착한 것으로 추정. 1953년 영화 Genevieve에 등장. 2004년부터 로우만 박물관 소장. 소장차 제작연도만 확정.","https://www.louwmanmuseum.nl/en/collections/automobiles/spyker-12-16-hp-double-phaeton",(("배기량","2500","cc",),("출력","12~16","hp",),("최고속도","60","km/h",),("변속기","3단","",),("구동","후륜","",),("전장","4180","mm",),("전폭","1610","mm",),("전고","1710","mm",),("축거","1950","mm",),),),
 ("spyker-1418-1906","spyker","스파이커","NL","1418hp","14/18 HP 더블 파에톤","14/18 HP Double Phaeton",1906,1906,"manufacture","touring","파에톤","body","수출용으로 제작된 차량. 현존하는 가장 이른 순정 차체의 스파이커로 알려져 있으며 네덜란드 자동차 클럽이 소유했던 기록이 있다. 소장차 제작연도만 확정.","https://www.louwmanmuseum.nl/en/collections/automobiles/spyker-14-18-hp-double-phaeton",(("배기량","2500","cc",),("출력","14~18","hp",),("최고속도","60","km/h",),("변속기","3단","",),("구동","후륜","",),("전장","4010","mm",),("전폭","1700","mm",),("전고","2100","mm",),("축거","2050","mm",),),),
 ("spyker-1522-1907","spyker","스파이커","NL","1522hp","15/22 HP 더블 파에톤","15/22 HP Double Phaeton",1907,1907,"manufacture","touring","파에톤","body","14/18 HP 후속 모델. 저압 윤활 시스템을 도입해 오일 소모를 줄였다. 소장차 제작연도만 확정.","https://www.louwmanmuseum.nl/en/collections/automobiles/spyker-15-22-hp-double-phaeton",(("배기량","2700","cc",),("출력","22","hp",),("최고속도","65","km/h",),("변속기","3단","",),("구동","후륜","",),("전장","3820","mm",),("전폭","1630","mm",),("전고","2100","mm",),("축거","2050","mm",),),),
 ("spyker-7hp-1912","spyker","스파이커","NL","7hp","7 HP 2인승 시제차","7 HP Two-seater Prototype",1912,1912,"manufacture","roadster","2인승 개방형","body","벨기에 기술자 조제프 라비올레트가 설계한 소형 시제차. 양산되지 않은 유일한 차량. 소장차 제작연도만 확정.","https://www.louwmanmuseum.nl/en/collections/automobiles/spyker-7-hp-two-seater",(("배기량","1100","cc",),("출력","7","hp",),("최고속도","45","km/h",),("변속기","3단","",),("구동","후륜","",),("전장","3850","mm",),("전폭","1650","mm",),("전고","2200","mm",),("축거","3350","mm",),),),
 ("spyker-c1-1919","spyker","스파이커","NL","c1","C1 13/30 HP 토르페도","C1 13/30 HP Torpedo Touring",1919,1919,"manufacture","touring","투어링","body","제1차 세계대전 이후 출시된 모델. C1 전체 생산량은 330대이며 그중 3대는 빌헬미나 여왕에게 인도. 소장차 제작연도만 확정.","https://www.louwmanmuseum.nl/en/collections/automobiles/spyker-c1-13-30-hp-torpedo-touring",(("계열 생산량","330","대",),("배기량","3600","cc",),("출력","30","hp",),("최고속도","85","km/h",),("변속기","4단","",),("구동","후륜","",),("전장","4500","mm",),("전폭","1750","mm",),("전고","1750","mm",),("축거","2650","mm",),),),
 ("spyker-c4-coupe-1922","spyker","스파이커","NL","c4","C4 올웨더 쿠페","C4 All-weather Coupé",1922,1922,"manufacture","coupe","쿠페","body","마이바흐 6기통 엔진과 네 바퀴 제동장치를 채택한 소장 차량. 소장차 제작연도만 확정.","https://www.louwmanmuseum.nl/en/collections/automobiles/spyker-c4-all-weather-coupe",(("배기량","5700","cc",),("출력","70","hp",),("최고속도","125","km/h",),("변속기","4단","",),("구동","후륜","",),("전장","5950","mm",),("전폭","1750","mm",),("전고","2000","mm",),("축거","3550","mm",),),),
 ("spyker-c4-torpedo-1924","spyker","스파이커","NL","c4","C4 토르페도 카브리올레","C4 Standard Torpedo Cabriolet",1924,1924,"manufacture","convertible","카브리올레","body","1920년 최초 C4의 장거리 기록 도전이 시작됐고 1925년 회사가 문을 닫았다. 5년간 C4 계열 판매량 150대. 소장차 제작연도만 확정.","https://www.louwmanmuseum.nl/en/collections/automobiles/spyker-c4-standard-torpedo-cabriolet",(("계열 판매량","150","대",),("1921년 토르페도 판매가","15000","길더",),("배기량","5700","cc",),("출력","70","hp",),("최고속도","115","km/h",),("변속기","4단","",),("구동","후륜","",),("전장","5180","mm",),("전폭","1840","mm",),("전고","1820","mm",),("축거","2800","mm",),),),
 ("eysink-1012-1912","eysink","에이싱크","NL","1012hp","10/12 HP","10/12 HP",1912,1912,"manufacture","","","family","현존하는 유일한 에이싱크 자동차. 1912년 구입, 1917년 반납 후 보존, 1980년대 복원, 2007년 로우만 박물관 기증. 제조사의 전체 자동차 생산은 1919년 종료되었다.","https://www.louwmanmuseum.nl/en/collections/automobiles/eysink-10-12-hp",(("제조사 전체 자동차 생산량(약)","330","대",),("출력","10~12","hp",),("최고속도","55","km/h",),("변속기","3단","",),("구동","후륜","",),("전장","3440","mm",),("전폭","1500","mm",),("전고","1700","mm",),("축거","2600","mm",),),),
 ("wartburg-311312","wartburg","바르트부르크","DD","311312","311·312 계열","311 / 312",1955,1966,"production","","","family","1955년 10월 311 양산 개시. 1965년 9월 기존 차체에 코일스프링 섀시를 적용한 312로 전환. 1966년 353 등장. 각 차체별 종료는 별도 확인.","https://awe-museum.de/en/the-museum/the-history-of-automotive-manufacturing/",(),),
 ("wartburg-353-family","wartburg","바르트부르크","DD","353","353·353W 계열","353 / 353 W",1966,1988,"production","","","family","1966년 7월 새 차체의 353 양산 개시. 1975년 353W에 디스크 제동장치 등 개량 적용. 1985년 10월 계열 누적 100만 대. 1988년 후속 1.3 등장. 외관 및 차체별 기간 별도 확인.","https://awe-museum.de/en/the-museum/the-history-of-automotive-manufacturing/",(("1985년 10월 누적 생산","1000000","대",),),),
 ("wartburg-13-family","wartburg","바르트부르크","DD","13","1.3 계열","1.3",1988,1991,"production","","","family","1988년 10월 12일 폭스바겐 엔진을 사용한 1.3 양산 시작. 1991년 4월 10일 최종 차량 생산. 동독에서 시작된 브랜드로 분류하며 마지막 생산 시점은 독일 통일 이후.","https://awe-museum.de/en/the-museum/the-history-of-automotive-manufacturing/",(),),
 ("ifa-f9-eisenach","ifa","IFA","DD","f9","F9 아이제나흐 계열","F 9 (Eisenach)",1953,1955,"production","","","family","1953년 3월 5일 아이제나흐 생산 개시, 1955년 10월 바르트부르크 311로 모델 전환. 다른 공장 생산기간과 구분.","https://awe-museum.de/en/the-museum/the-history-of-automotive-manufacturing/",(("배기량","900","cc",),("엔진","직렬 3기통 2행정","",),),),
 ("fiat-topolino-family","fiat","피아트","IT","topolino","500 토폴리노 계열","500 Topolino",1936,1955,"production","","","family","단테 자코사 설계의 소형차. 1936년 6월 출시 후 1955년까지 3개 시리즈 생산. 링고토 공장과 1947년 이후 미라피오리 공장 생산. 개별 차체와 전쟁기 연간 생산량은 별도 확인.","https://www.media.stellantis.com/it-it/heritage-hub-italy/press/all-heritage-hub-la-fiat-topolino-va-ai-90",(("2026년 제조사 발표 생산량","376000 이상","대",),),),
 ("fiat-508-balilla-intro","fiat","피아트","IT","508balilla","508 발릴라","508 Balilla",1932,1932,"introduction","","","family","1932년 출시된 대중 소형차. 1933년 508 S 스포츠형 등장, 1937년 508 C 후속 공개. 본 자료에서는 1932년 출시만 확정.","https://www.media.stellantis.com/em-en/fiat/press/fca-the-star-of-the-mille-miglia-2016-3",(),),
 ("fiat-508c-intro","fiat","피아트","IT","508c","508 C 발릴라 1100","508 C Balilla 1100",1937,1937,"introduction","","","family","1937년 공개된 후속 소형차. 4단 변속기 적용.","https://www.media.stellantis.com/em-en/heritage-hub-italy/press/fca-heritage-stars-at-automotoretr-2017",(("변속기","4단","",),),),
 ("perodua-kancil-early","perodua","페로두아","MY","kancil","칸칠 초기형","Kancil (1994)",1994,1997,"production","hatchback","5도어 해치백","family","미라 L200 기반 첫 양산차. 1997년 첫 외관 변경까지의 계열. 엔진 사양은 통합.","https://paultan.org/2019/08/28/the-perodua-kancil-turns-25-tracking-the-evolution-and-stubborn-base-price-of-malaysias-cheapest-car/",(("배기량(초기)","660","cc",),),),
 ("perodua-kancil-fl1","perodua","페로두아","MY","kancil","칸칠 1차 부분변경","Kancil (1997 facelift)",1997,2000,"production","hatchback","5도어 해치백","family","1997년 첫 소규모 외관 변경 후 2000년 두 번째 변경.","https://paultan.org/2019/08/28/the-perodua-kancil-turns-25-tracking-the-evolution-and-stubborn-base-price-of-malaysias-cheapest-car/",(),),
 ("perodua-kancil-fl2","perodua","페로두아","MY","kancil","칸칠 2차 부분변경","Kancil (2000 facelift)",2000,2002,"production","hatchback","5도어 해치백","family","2000년 그릴과 투톤 외관 수정. 2002년 대규모 디자인 변경으로 이어짐.","https://paultan.org/2019/08/28/the-perodua-kancil-turns-25-tracking-the-evolution-and-stubborn-base-price-of-malaysias-cheapest-car/",(),),
 ("perodua-kancil-fl3","perodua","페로두아","MY","kancil","칸칠 3차 부분변경","Kancil (2002 facelift)",2002,2009,"production","hatchback","5도어 해치백","family","2002년 원형 헤드램프와 새 대시보드 적용. 2009년 7월 20일 최종 차량 생산.","https://paultan.org/2019/08/28/the-perodua-kancil-turns-25-tracking-the-evolution-and-stubborn-base-price-of-malaysias-cheapest-car/",(("칸칠 계열 최종 생산차 일련번호","722223","",),("생산 종료","2009년 7월 20일","",),),),
 ("perodua-rusa-family","perodua","페로두아","MY","rusa","루사 계열","Rusa",1996,2007,"production","van","밴","family","다이하쓰 제브라 기반 소형 밴. 슬라이딩 도어와 다양한 좌석 사양. 차체별 기간 별도 확인.","https://www.carsome.my/news/item/perodua-a-brief-history",(("배기량(공칭)","1.3 / 1.6","L",),("좌석 사양","2 / 5 / 7","명",),),),
 ("perodua-kembara-family","perodua","페로두아","MY","kembara","켐바라 계열","Kembara",1998,2007,"production","suv","SUV","family","테리오스 J100 기반 소형 SUV. 구동방식과 엔진 사양은 통합하며 외관별 기간은 별도 확인.","https://www.carsome.my/news/item/perodua-a-brief-history",(("배기량(공칭)","1.3","L",),("축거","2420","mm",),),),
 ("perodua-kenari-family","perodua","페로두아","MY","kenari","케나리 계열","Kenari",2000,2009,"production","hatchback","톨보이 해치백","family","다이하쓰 무브 기반 소형차. 부분변경별 기간 별도 확인.","https://www.carsome.my/news/item/perodua-a-brief-history",(("배기량","990","cc",),),),
 ("perodua-kelisa-family","perodua","페로두아","MY","kelisa","켈리사 계열","Kelisa",2001,2007,"production","hatchback","해치백","family","미라 L700 기반 소형차. 부분변경별 기간 별도 확인.","https://www.carsome.my/news/item/perodua-a-brief-history",(("배기량(사양별)","847 / 989","cc",),),),
 ("perodua-nautica-intro","perodua","페로두아","MY","nautica","노티카","Nautica",2008,2008,"introduction","suv","SUV","family","켐바라 후속으로 출시된 일본 완성차 수입 모델. 현지 판매 브랜드의 국적은 말레이시아로 분류하되 말레이시아 생산차로 기록하지 않음.","https://www.carsome.my/news/item/perodua-a-brief-history",(("배기량(공칭)","1.5","L",),),),
 ("perodua-myvi-gen1-pre","perodua","페로두아","MY","myvi","마이비 1세대 초기형","Myvi (2005)",2005,2008,"sale","hatchback","5도어 해치백","family","2005년 5월 출시, 2008년 8월 부분변경. 실제 생산 종료일은 별도 확인.","https://paultan.org/2020/03/11/the-top-10-best-selling-cars-in-malaysia-2010-2019/",(),),
 ("perodua-myvi-gen1-fl","perodua","페로두아","MY","myvi","마이비 1세대 부분변경","Myvi (2008 facelift)",2008,2012,"sale","hatchback","5도어 해치백","family","2008년 8월 부분변경. 2011년 후속 세대 출시 후 2012년까지 1세대 판매 기록이 남아 있음. 재고 판매와 생산을 구분.","https://paultan.org/2020/03/11/the-top-10-best-selling-cars-in-malaysia-2010-2019/",(),),
 ("perodua-myvi-gen2-pre","perodua","페로두아","MY","myvi","마이비 2세대 초기형","Myvi (2011)",2011,2015,"sale","hatchback","5도어 해치백","family","2011년 출시, 2015년 1월 부분변경. 제조사 확인 2세대 전체 생산기간은 2011년 5월~2017년 10월.","https://paultan.org/2020/03/11/the-top-10-best-selling-cars-in-malaysia-2010-2019/",(),),
 ("perodua-myvi-gen2-fl","perodua","페로두아","MY","myvi","마이비 2세대 부분변경","Myvi (2015 facelift)",2015,2017,"sale","hatchback","5도어 해치백","family","2015년 1월 개량형, 2017년 11월 후속 세대로 교체. 2세대 전체 생산량은 51만 9000대 이상.","https://paultan.org/2020/03/11/the-top-10-best-selling-cars-in-malaysia-2010-2019/",(("2세대 전체 생산량","519000 이상","대",),),),
 ("perodua-myvi-gen3-intro","perodua","페로두아","MY","myvi","마이비 3세대 초기형","Myvi (2017)",2017,2017,"introduction","hatchback","5도어 해치백","family","2017년 11월 출시된 3세대. 생산기간과 후기형 판매기간은 별도 확인.","https://www.perodua.com.my/articles/third-generation-perodua-myvi-launched-in-singapore",(),),
 ("perodua-myvi-gen3-fl-intro","perodua","페로두아","MY","myvi","마이비 3세대 부분변경","Myvi (2021 facelift)",2021,2021,"introduction","hatchback","5도어 해치백","family","2021년 11월 개량형 출시. 종료연도는 확인하지 않았으므로 출시연도만 등록.","https://www.perodua.com.my/articles/new-myvi-launched-with-4303-units-booked-within-9-days",(),),
 ("perodua-viva-family","perodua","페로두아","MY","viva","비바 계열","Viva",2007,2014,"production","hatchback","해치백","family","2007년 출시되어 2014년 단종된 칸칠·켈리사 후속 소형차. 제조사 2018년 자료에서 생산 종료 확인.","https://www.carsome.my/news/item/perodua-a-brief-history",(("배기량(공칭)","0.66 / 0.85 / 1.0","L",),),),
 ("perodua-alza-intro","perodua","페로두아","MY","alza","알자 1세대 초기형","Alza (2009)",2009,2009,"introduction","mpv","MPV","family","2009년 출시된 7인승 MPV. 개별 부분변경 판매기간은 별도 확인.","https://www.carsome.my/news/item/perodua-a-brief-history",(("배기량(공칭)","1.5","L",),("승차인원","7","명",),),),
 ("perodua-axia-intro","perodua","페로두아","MY","axia","악시아 1세대 초기형","Axia (2014)",2014,2014,"introduction","hatchback","해치백","family","2014년 출시된 비바 후속 에너지 효율 차량.","https://www.carsome.my/news/item/perodua-a-brief-history",(("배기량(공칭)","1.0","L",),),),
 ("perodua-axia-fl1-intro","perodua","페로두아","MY","axia","악시아 1차 부분변경","Axia (2017 facelift)",2017,2017,"introduction","hatchback","해치백","family","2017년 첫 부분변경 및 가변 밸브 타이밍 엔진 적용.","https://paultan.org/2019/08/28/the-perodua-kancil-turns-25-tracking-the-evolution-and-stubborn-base-price-of-malaysias-cheapest-car/",(),),
 ("perodua-axia-fl2-intro","perodua","페로두아","MY","axia","악시아 2차 부분변경","Axia (2019 facelift)",2019,2019,"introduction","hatchback","해치백","family","2019년 두 번째 부분변경.","https://www.carsome.my/news/item/perodua-a-brief-history",(),),
 ("perodua-bezza-intro","perodua","페로두아","MY","bezza","베자 초기형","Bezza (2016)",2016,2016,"introduction","sedan","세단","family","2016년 출시된 제조사 첫 세단. 악시아 플랫폼 기반.","https://www.carsome.my/news/item/perodua-a-brief-history",(("배기량(공칭)","1.0 / 1.3","L",),),),
 ("perodua-aruz-intro","perodua","페로두아","MY","aruz","아루즈","Aruz",2019,2019,"introduction","suv","SUV","family","2019년 출시된 7인승 후륜구동 SUV. 토요타 러시 기반이지만 브랜드 및 디자인을 구분.","https://www.carsome.my/news/item/perodua-a-brief-history",(("승차인원","7","명",),),),
 ("perodua-ativa-intro","perodua","페로두아","MY","ativa","아티바","Ativa",2021,2021,"introduction","suv","SUV","family","2021년 출시된 록키 기반 전륜구동 SUV.","https://www.carsome.my/news/item/perodua-a-brief-history",(("배기량(공칭)","1.0","L",),("변속기","CVT","",),),),
 ("proton-saga-sedan-intro","proton","프로톤","MY","saga","사가 초기형 세단","Saga Sedan",1985,1985,"introduction","sedan","세단","body","1985년 7월 9일 말레이시아 국민차로 출시. 초기 모델의 판매 종료일은 별도 확인.","https://www.proton.com/corporate/milestones",(),),
 ("proton-saga-aeroback-intro","proton","프로톤","MY","saga","사가 에어로백 초기형","Saga Aeroback",1987,1987,"introduction","hatchback","해치백","body","1987년 10월 에어로백 1.5 출시. 엔진 변경은 별도 차량으로 분리하지 않음.","https://www.proton.com/corporate/milestones",(),),
 ("proton-saga-iswara-intro","proton","프로톤","MY","sagaiswara","사가 이스와라","Saga Iswara",1992,1992,"introduction","","","family","1992년 8월 15일 그릴과 전후 램프, 범퍼를 변경한 계열 출시. 개별 차체 생산기간은 추가 확인.","https://www.proton.com/corporate/milestones",(),),
 ("proton-wira-sedan-intro","proton","프로톤","MY","wira","위라 초기형 세단","Wira Sedan",1993,1993,"introduction","sedan","4도어 세단","body","1993년 5월 21일 출시된 세단. 수출명 Persona와 혼동하지 않도록 원 모델을 유지.","https://www.proton.com/corporate/milestones",(),),
 ("proton-wira-aeroback-intro","proton","프로톤","MY","wira","위라 초기형 에어로백","Wira Aeroback",1993,1993,"introduction","hatchback","5도어 해치백","body","제조사 연혁의 1993년 10월 4일 출시 기록. 전문 기사에는 1994년 등장으로 서술되어 제조사 날짜를 우선.","https://www.proton.com/corporate/milestones",(),),
 ("proton-satria-first-intro","proton","프로톤","MY","satria","사트리아 초기형","Satria",1994,1994,"introduction","hatchback","3도어 해치백","body","1994년 11월 25일 출시된 3도어 해치백. 세부 생산기간은 별도 확인.","https://www.proton.com/corporate/milestones",(),),
 ("proton-perdana-first-intro","proton","프로톤","MY","perdana","페르다나 1세대 초기형","Perdana",1995,1995,"introduction","sedan","세단","body","1995년 1월 26일 최초 상급 세단 출시.","https://www.proton.com/corporate/milestones",(),),
 ("proton-tiara","proton","프로톤","MY","tiara","티아라","Tiara",1996,2000,"production","hatchback","해치백","body","1996년 출시 후 4년 만에 생산 종료된 시트로엥 AX 기반 소형차.","https://paultan.org/2016/09/29/a-look-back-at-the-30-year-history-of-proton/",(("배기량(공칭)","1.1","L",),("변속기","5단 수동","",),),),
 ("proton-putra","proton","프로톤","MY","putra","푸트라","Putra",1996,2001,"production","coupe","2도어 쿠페","body","1996년 12월 출시, 2001년 생산 중단. 2004년 재고 판매는 생산으로 계산하지 않음.","https://paultan.org/2016/09/29/a-look-back-at-the-30-year-history-of-proton/",(("배기량(공칭)","1.8","L",),),),
 ("proton-waja-intro","proton","프로톤","MY","waja","와자 초기형","Waja",2000,2000,"introduction","sedan","세단","body","2000년 5월 출시. 제조사 자체 개발 차종.","https://www.proton.com/corporate/milestones",(),),
 ("proton-juara","proton","프로톤","MY","juara","주아라","Juara",2001,2003,"production","mpv","MPV","body","2001년 7월 출시된 소형 승합차. 미쓰비시 타운박스 와이드 기반이며 2년 후 생산 종료.","https://paultan.org/2016/09/29/a-look-back-at-the-30-year-history-of-proton/",(("승차인원","6","명",),("배기량(공칭)","1.1","L",),("변속기","4단 자동","",),),),
 ("proton-arena-intro","proton","프로톤","MY","arena","아레나","Arena / Jumbuck",2002,2002,"introduction","pickup","2도어 픽업","body","2002년 11월 7일 출시. 호주 수출명 Jumbuck을 같은 차량으로 통합.","https://www.proton.com/corporate/milestones",(),),
 ("proton-gen2-intro","proton","프로톤","MY","gen2","젠투","Gen.2",2004,2004,"introduction","hatchback","해치백","body","2004년 2월 6일 자체 플랫폼 및 CamPro 엔진을 적용한 모델 출시.","https://www.proton.com/corporate/milestones",(("배기량(초기 공칭)","1.6","L",),),),
 ("proton-savvy-intro","proton","프로톤","MY","savvy","새비 초기형","Savvy",2005,2005,"introduction","hatchback","해치백","body","2005년 6월 8일 출시. 부분변경과 종료일은 별도 확인.","https://www.proton.com/corporate/milestones",(),),
 ("proton-satria-neo-intro","proton","프로톤","MY","satrianeo","사트리아 네오","Satria Neo",2006,2006,"introduction","hatchback","3도어 해치백","body","2006년 6월 16일 독자 플랫폼 기반 후속 세대 출시.","https://www.proton.com/corporate/milestones",(),),
 ("proton-persona-2007-intro","proton","프로톤","MY","persona","페르소나 2007년형","Persona (2007)",2007,2007,"introduction","sedan","세단","body","2007년 8월 15일 출시된 세단. 위라의 수출명 Persona와 구분.","https://www.proton.com/corporate/milestones",(),),
 ("proton-saga-second-intro","proton","프로톤","MY","saga","사가 2세대 초기형","Saga (2008)",2008,2008,"introduction","sedan","세단","body","2008년 1월 18일 새로운 사가 출시.","https://www.proton.com/corporate/milestones",(),),
 ("proton-exora-intro","proton","프로톤","MY","exora","엑소라","Exora",2009,2009,"introduction","mpv","MPV","body","2009년 4월 자체 개발 MPV 출시.","https://www.proton.com/corporate/milestones",(),),
 ("proton-inspira-intro","proton","프로톤","MY","inspira","인스피라","Inspira",2010,2010,"introduction","sedan","세단","body","2010년 11월 10일 출시된 세단.","https://www.proton.com/corporate/milestones",(),),
 ("proton-preve-intro","proton","프로톤","MY","preve","프레베","Prevé",2012,2012,"introduction","sedan","세단","body","2012년 4월 16일 출시.","https://www.proton.com/corporate/milestones",(),),
 ("proton-suprima-s-intro","proton","프로톤","MY","suprimas","수프리마 S","Suprima S",2013,2013,"introduction","hatchback","해치백","body","2013년 출시.","https://www.proton.com/corporate/milestones",(),),
 ("proton-iriz-intro","proton","프로톤","MY","iriz","아이리즈","Iriz",2014,2014,"introduction","hatchback","해치백","body","2014년 출시된 소형 해치백.","https://www.proton.com/corporate/milestones",(),),
 ("holden-vg","holden","홀든","AU","vg","VG 유트","VG Utility",1990,1991,"production","","","family","남호주 주립도서관 기록의 VG 생산기간. 유트 차체.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(),),
 ("holden-vq","holden","홀든","AU","vq","VQ 스테이츠맨·카프리스 계열","VQ Statesman / Caprice",1990,1994,"production","","","family","1990년 3월~1994년 3월 장축 세단 계열. 개별 사양 및 부분변경은 별도 확인.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(),),
 ("holden-vp","holden","홀든","AU","vp","VP 코모도어 계열","VP Commodore",1991,1993,"production","","","family","1991년 9월~1993년 7월 계열 생산기간.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(),),
 ("holden-vr","holden","홀든","AU","vr","VR 코모도어 계열","VR Commodore",1993,1995,"production","","","family","1993년 7월~1995년 4월 계열 생산기간.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(),),
 ("holden-vs","holden","홀든","AU","vs","VS 코모도어 계열","VS Commodore",1995,1997,"production","","","family","1995년 4월~1997년 8월 주력 계열. 유트·장축 세단의 별도 종료일은 미확정.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(),),
 ("holden-vt","holden","홀든","AU","vt","VT 코모도어 계열","VT Commodore",1997,2000,"production","","","family","1997년~2000년의 계열. 개별 차체와 부분변경은 별도 확인.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(),),
 ("holden-vx","holden","홀든","AU","vx","VX 코모도어 계열","VX Commodore",2000,2002,"production","","","family","2000년 10월~2002년 9월 계열 생산기간.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(),),
 ("holden-vu","holden","홀든","AU","vu","VU 유트","VU Ute",2000,2002,"production","pickup","유트","body","2000년 10월~2002년 9월 생산된 VX 기반 픽업.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(),),
 ("holden-vy","holden","홀든","AU","vy","VY 코모도어 계열","VY Commodore",2002,2004,"production","","","family","2002년 9월~2004년 8월 계열 생산기간.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(),),
 ("holden-wk","holden","홀든","AU","wk","WK 스테이츠맨·카프리스 계열","WK Statesman / Caprice",2003,2004,"production","","","family","2003년 5월~2004년 8월 장축 계열.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(),),
 ("holden-vz-sedan","holden","홀든","AU","vzsedan","VZ 코모도어 세단","VZ Commodore Sedan",2004,2006,"production","sedan","세단","body","2004년 8월~2006년 7월 주력 세단 생산기간. 후속 VE 세단과 구분.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(),),
 ("holden-vz-wagon","holden","홀든","AU","vzwagon","VZ 코모도어 왜건","VZ Commodore Wagon",2004,2007,"production","wagon","왜건","body","2007년 9월까지 왜건 생산이 이어졌다는 제조사 당시 발표를 보도한 자료. 2006년 세단 교체와 구분.","https://www.goauto.com.au/news/holden/commodore/holden-marks-milestones/2007-09-11/23110.html",(),),
 ("holden-ve","holden","홀든","AU","ve","VE 코모도어 계열","VE Commodore",2006,2013,"production","","","family","2006년 7월~2013년 5월 주력 계열. 왜건과 유트의 개별 출시 및 부분변경은 별도 확인.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(),),
 ("holden-vf","holden","홀든","AU","vf","VF 코모도어 계열","VF Commodore",2013,2017,"production","","","family","2013년 6월~2017년 10월 호주 생산 마지막 계열. 각 차체별 기간은 별도 확인.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(),),
 ("toyota-landcruiser-bj","toyota","토요타","JP","landcruiserbj","랜드크루저 BJ 계열","Toyota BJ / Land Cruiser BJ",1951,1956,"sale","","","family","1951년 8월 출시. 1954년 랜드크루저로 이름을 변경한 동일 계열. 경찰 순찰용 차량으로 채택되었으며 판매 종료는 1956년 1월. 제조사 2021년 공식 연혁의 판매기간이며 생산기간으로 간주하지 않는다.","https://global.toyota/en/newsroom/toyota/35323595.html",(("판매 시작","1951년 8월","",),("판매 종료","1956년 1월","",),),),
 ("toyota-landcruiser-20","toyota","토요타","JP","landcruiser20","랜드크루저 20 시리즈","Land Cruiser 20 Series",1955,1959,"sale","","","family","민간용 디자인으로 변경된 2세대. 해외 수출을 시작한 계열. 개별 차체 기간은 별도 확인. 제조사 2021년 공식 연혁의 판매기간이며 생산기간으로 간주하지 않는다.","https://global.toyota/en/newsroom/toyota/35323595.html",(("판매 시작","1955년 11월","",),("판매 종료","1959년 12월","",),),),
 ("toyota-landcruiser-40","toyota","토요타","JP","landcruiser40","랜드크루저 40 시리즈","Land Cruiser 40 Series",1960,1986,"sale","","","family","1960년 출시된 3세대. 단축·장축 등 개별 차체의 판매기간과 부분변경은 별도 확인. 제조사 2021년 공식 연혁의 판매기간이며 생산기간으로 간주하지 않는다.","https://global.toyota/en/newsroom/toyota/35323595.html",(("판매 시작","1960년 8월","",),("판매 종료","1986년 10월","",),),),
 ("toyota-landcruiser-50","toyota","토요타","JP","landcruiser50","랜드크루저 50 시리즈","Land Cruiser 50 Series",1967,1981,"sale","wagon","왜건","family","넓은 실내와 승차 편의성을 확보한 독립 왜건 계보. 300 시리즈에 이어지는 플래그십 계열의 초기 모델. 제조사 2021년 공식 연혁의 판매기간이며 생산기간으로 간주하지 않는다.","https://global.toyota/en/newsroom/toyota/35323595.html",(("판매 시작","1967년 8월","",),("판매 종료","1981년 7월","",),),),
 ("toyota-landcruiser-60","toyota","토요타","JP","landcruiser60","랜드크루저 60 시리즈","Land Cruiser 60 Series",1980,1990,"sale","wagon","왜건","family","50 시리즈 후속 왜건. 윤거 확대 및 승용 편의장비 개선. 제조사 2021년 공식 연혁의 판매기간이며 생산기간으로 간주하지 않는다.","https://global.toyota/en/newsroom/toyota/35323595.html",(("판매 시작","1980년 8월","",),("판매 종료","1990년 1월","",),),),
 ("toyota-landcruiser-80","toyota","토요타","JP","landcruiser80","랜드크루저 80 시리즈","Land Cruiser 80 Series",1989,1998,"sale","wagon","왜건","family","왜건 계열의 후속 모델로 승차감과 편의장비를 강화. 부분변경별 기간은 별도 확인. 제조사 2021년 공식 연혁의 판매기간이며 생산기간으로 간주하지 않는다.","https://global.toyota/en/newsroom/toyota/35323595.html",(("판매 시작","1989년 10월","",),("판매 종료","1998년 1월","",),),),
 ("toyota-landcruiser-90","toyota","토요타","JP","landcruiser90","랜드크루저 프라도 90 시리즈","Land Cruiser Prado 90 Series",1996,2002,"sale","","","family","프라도 2세대 계열. 앞바퀴 독립 현가를 채택. 3도어·5도어와 개별 부분변경 기간은 별도 확인. 제조사 2021년 공식 연혁의 판매기간이며 생산기간으로 간주하지 않는다.","https://global.toyota/en/newsroom/toyota/35323595.html",(("판매 시작","1996년 5월","",),("판매 종료","2002년 10월","",),),),
 ("toyota-landcruiser-100","toyota","토요타","JP","landcruiser100","랜드크루저 100 시리즈","Land Cruiser 100 Series",1998,2007,"sale","wagon","왜건","family","80 시리즈 후속 왜건 계열. 독립 앞 현가를 도입한 모델 포함. 105 등 개별 차체·형식 기간은 별도 확인. 제조사 2021년 공식 연혁의 판매기간이며 생산기간으로 간주하지 않는다.","https://global.toyota/en/newsroom/toyota/35323595.html",(("판매 시작","1998년 1월","",),("판매 종료","2007년 8월","",),),),
 ("toyota-landcruiser-120","toyota","토요타","JP","landcruiser120","랜드크루저 프라도 120 시리즈","Land Cruiser Prado 120 Series",2002,2009,"sale","","","family","프라도 3세대 계열. 신규 프레임과 전자제어 기술 적용. 차체 및 개별 부분변경은 별도 확인. 제조사 2021년 공식 연혁의 판매기간이며 생산기간으로 간주하지 않는다.","https://global.toyota/en/newsroom/toyota/35323595.html",(("판매 시작","2002년 10월","",),("판매 종료","2009년 8월","",),),),
 ("toyota-landcruiser-200","toyota","토요타","JP","landcruiser200","랜드크루저 200 시리즈","Land Cruiser 200 Series",2007,2021,"sale","wagon","왜건","family","100 시리즈 후속 왜건. 프레임과 플랫폼을 재설계. 판매 종료는 제조사의 2021년 발표상 그해 봄. 제조사 2021년 공식 연혁의 판매기간이며 생산기간으로 간주하지 않는다.","https://global.toyota/en/newsroom/toyota/35323595.html",(("판매 시작","2007년 9월","",),("판매 종료","2021년 봄","",),),),
 ("seat-1400-original","seat","세아트","ES","1400","1400 초기형","1400",1953,1954,"production","sedan","4도어 세단","body","1953년 11월 출시된 세아트 최초 양산차. 1954년 봄 초기형 종료. 바르셀로나 소나 프랑카 공장 생산.","https://www.seatcocheshistoricos.es/SEATHistoricos/en/1950/1400.php",(("생산량","2114","대",),("판매가격(1953)","128675","페세타",),("배기량","1395","cc",),("출력","44","HP",),("최대토크","81.4","Nm",),("최고속도","120","km/h",),("전장","4240","mm",),("전폭","1655","mm",),("전고","1575","mm",),("축거","2650","mm",),("중량","1130","kg",),("승차인원","6","명",),),),
 ("seat-1400a","seat","세아트","ES","1400a","1400 A","1400 A",1954,1956,"production","sedan","4도어 세단","body","1954년 봄 초기형을 대체. 그릴과 뒷펜더 디자인을 수정했으며 1956년 말 1400 B 등장. 종료월은 별도 확인.","https://www.seatcocheshistoricos.es/SEATHistoricos/en/1950/1400.php",(),),
 ("seat-1400b","seat","세아트","ES","1400b","1400 B 계열","1400 B",1956,1960,"production","sedan","4도어 세단","body","1956년 말 중앙 안개등을 갖춘 B형 등장. 1958년 B Especial은 엔진 사양으로 통합. 1960년 C형으로 전환.","https://www.seatcocheshistoricos.es/SEATHistoricos/en/1950/1400.php",(("출력(사양별)","44 / 58","HP",),),),
 ("seat-600n","seat","세아트","ES","600n","600 N 계열","600 N",1957,1963,"production","","","family","1957년 출시 및 1963년 7월 생산 종료. 스페인 대중 자동차 보급을 이끈 초기형. 개별 오픈톱·상용 차체 기간은 별도 확인.","https://www.seatcocheshistoricos.es/SEATHistoricos/en/1950/600n.php",(("생산량","131985","대",),("판매가격","65000","페세타",),("배기량","633","cc",),("출력(초기/1961년 이후)","18 / 20","HP",),("최대토크","33","Nm",),("최고속도","95","km/h",),("전장(초기/1958년 이후)","3220 / 3300","mm",),("전폭","1380","mm",),("전고","1400","mm",),("축거","2000","mm",),("중량","590","kg",),),),
 ("seat-600d","seat","세아트","ES","600d","600 D 계열","600 D",1963,1970,"production","","","family","1963년 7월부터 1970년 2월까지 생산된 개량 계열. 1966~1967년 외관 수정 및 연료탱크 변경은 세부 기간 추가 확인 대상.","https://www.seatcocheshistoricos.es/SEATHistoricos/en/1960/600d.php",(("생산량","418035","대",),("판매가격","63500","페세타",),("배기량","767","cc",),("출력","25","HP",),("최대토크","50","Nm",),("최고속도","108","km/h",),),),
 ("seat-600e","seat","세아트","ES","600e","600 E 계열","600 E",1970,1973,"production","","","family","1970년 2월 개량형 출시, 1973년 8월 종료. L Especial은 1972년 10월 추가된 고급·고출력 사양으로 이 계열에 포함.","https://www.seatcocheshistoricos.es/SEATHistoricos/en/1970/600E.php",(("생산량(E와 L 합계)","244386","대",),("판매가격(E)","68100","페세타",),("배기량(E)","767","cc",),("출력(E)","25","HP",),("최고속도(E)","108","km/h",),),),
 ("seat-800","seat","세아트","ES","800","800","800",1964,1967,"production","sedan","4도어 세단","body","600을 기반으로 축거를 연장한 4도어 모델. 카로세리아스 코스타와 공동 생산, 1967년 5월 종료.","https://www.seatcocheshistoricos.es/SEATHistoricos/en/1960/800.php",(("생산량","18200","대",),("판매가격","75000","페세타",),("배기량","767","cc",),("출력","25","HP",),("최고속도","108","km/h",),),),
 ("seat-600formichetta","seat","세아트","ES","600formichetta","600 포르미체타","600 Formichetta",1962,1967,"production","van","박스 밴","body","600의 후방 차체를 확장한 화물·승합 밴. 1962년 여름부터 1967년 여름까지 생산.","https://www.seatcocheshistoricos.es/SEATHistoricos/en/1960/600formichetta.php",(("생산량","5800","대",),("별도 SEAT-Costa 생산량","2000","대",),("판매가격","94000","페세타",),("배기량(소장 D 기반 차량)","767","cc",),("출력","25","HP",),("최고속도","90","km/h",),("전장","3500","mm",),("전폭","1420","mm",),("전고","1470","mm",),("축거","2200","mm",),("중량","660","kg",),("적재공간","1.61","m³",),),),
 ("seat-1500-monofaro","seat","세아트","ES","1500","1500 초기형","1500 Monofaro",1963,1968,"production","sedan","4도어 세단","body","1963년 중반 출시. 1968년 11월 이중 헤드램프 개량형으로 이어짐.","https://www.seatcocheshistoricos.es/SEATHistoricos/en/1960/1500.php",(("생산량(1500 계열)","140024","대",),("판매가격","138000","페세타",),("배기량","1481","cc",),("출력","72","HP",),("최대토크","113.7","Nm",),("최고속도","140","km/h",),),),
 ("seat-1500-bifaro","seat","세아트","ES","1500bifaro","1500 비파로","1500 Bifaro",1968,1972,"production","sedan","4도어 세단","body","1968년 11월부터 1972년 중반까지 생산된 이중 헤드램프 계열. 1971년 10월 그릴·후면 개량, 세부 기간 별도 확인. 가솔린·디젤은 통합.","https://www.seatcocheshistoricos.es/SEATHistoricos/en/1960/1500bifaro.php",(("생산량(약)","43000","대",),("판매가격","139500","페세타",),("배기량(가솔린)","1481","cc",),("출력(가솔린)","75","HP",),("최고속도","145","km/h",),("전장","4465","mm",),("전폭","1620","mm",),("전고","1431","mm",),("축거","2650","mm",),("중량","1210","kg",),),),
 ("seat-850-spider","seat","세아트","ES","850","850 스포츠 스파이더","850 Sport Spider",1969,1972,"production","roadster","2인승 컨버터블","body","1969년 7월 출시된 오픈카. 1972년 봄 생산 종료.","https://www.seatcocheshistoricos.es/SEATHistoricos/en/1960/850sport.php",(("생산량","1746","대",),("판매가격","138000","페세타",),("배기량","903","cc",),("출력","52","HP",),("최대토크","65","Nm",),("최고속도","150","km/h",),("승차인원","2","명",),),),
 ("seat-124-series1","seat","세아트","ES","124","124 1차 시리즈","124 1st Series",1968,1971,"production","sedan","4도어 세단","body","1968년 4월 출시, 1971년 3월 124 D로 개량. 1969년 세아트 누적 생산 100만 번째 차량이 124였음.","https://www.seatcocheshistoricos.es/SEATHistoricos/en/1960/124serie1.php",(("생산량(1차 시리즈, 약)","110000","대",),("판매가격","118000","페세타",),("배기량","1197","cc",),("출력","60","HP",),("최대토크","87.3","Nm",),("최고속도","140","km/h",),("전장","4030","mm",),("전폭","1625","mm",),("전고","1420","mm",),("축거","2420","mm",),("중량","855","kg",),),),
 ("seat-127-series1","seat","세아트","ES","127","127 1차 시리즈 계열","127 first series",1972,1977,"production","","","family","1972년 등장한 최초의 전륜구동 세아트. 1977년 9월 외관과 실내를 변경한 2차 시리즈 등장.","https://www.seatcocheshistoricos.es/SEATHistoricos/en/1970/127CL2p903.php",(),),
 ("seat-127-series2","seat","세아트","ES","127","127 2차 시리즈 계열","127 second series",1977,1981,"production","","","family","1977년 9월부터 1981년 말까지 생산된 부분변경 계열. 평평한 보닛과 플라스틱 범퍼를 적용. 개별 도어 수·엔진은 추가 확인.","https://www.seatcocheshistoricos.es/SEATHistoricos/en/1970/127CL2p903.php",(("판매가격(2도어 CL)","315852","페세타",),("배기량(2도어 CL)","903","cc",),("출력(2도어 CL)","43","HP",),("최고속도(2도어 CL)","132","km/h",),),),
 ("seat-133","seat","세아트","ES","133","133","133",1974,1979,"production","sedan","2도어 소형차","body","1974년 5월 등장. 600의 후방 엔진 배치와 127에 가까운 디자인을 결합. 스페인 생산기간만 적용.","https://www.seatcocheshistoricos.es/SEATHistoricos/en/1970/133.php",(("생산량","191033","대",),("판매가격","102400","페세타",),("배기량","843","cc",),("출력","37","HP",),("최고속도","125","km/h",),("전장","3451","mm",),("전폭","1421","mm",),("전고","1328","mm",),("축거","2030","mm",),("중량","690","kg",),),),
 ("seat-1200sport","seat","세아트","ES","1200sport","1200·1430 스포츠","1200 Sport / Sport 1430",1975,1979,"production","coupe","2도어 쿠페","body","마르토렐 기술센터에서 개발한 독자 디자인. 1975년 12월 출시, 1979년 중반 종료. 엔진 차이는 하나의 계열로 통합.","https://www.seatcocheshistoricos.es/SEATHistoricos/en/1970/1200sport.php",(("생산량(두 엔진 합계)","19332","대",),("판매가격(1200)","270000","페세타",),("배기량","1197 / 1438","cc",),("출력","67 / 77","HP",),("최고속도","157 / 165","km/h",),("전장","3670","mm",),("전폭","1550","mm",),("전고","1250","mm",),("축거","2220","mm",),("중량","805","kg",),),),
 ("seat-128","seat","세아트","ES","128","128 3P","128 Sport 3P",1976,1979,"production","coupe","3도어 패스트백","body","1976년 말 출시, 1979년 말 생산 종료. 127 기반의 전륜구동 패스트백.","https://www.seatcocheshistoricos.es/SEATHistoricos/en/1970/128.php",(("생산량","31905","대",),("판매가격(1200, 1977년 1월)","245300","페세타",),("배기량(소장 사양)","1289","cc",),("출력(소장 사양)","73","HP",),("최고속도","160","km/h",),("전장","3826","mm",),("전폭","1560","mm",),("전고","1310","mm",),("축거","2223","mm",),("중량","850","kg",),),),
 ("saab-92-family","saab","사브","SE","92","92 계열","92 / 92B",1949,1956,"production","","","family","1947년 공개, 1949년 12월 12일 트롤헤탄 양산 개시. 1956년까지 20,128대 기록. 최종 92B 조립 시점은 1956년 말~1957년 초로 자료가 불명확해 1957년 확정 제외.","https://www.saabmuseum.com/92/my.html",(("생산량(계열)","20128","대",),("배기량(초기)","764","cc",),("출력(초기)","25","hp",),),),
 ("saab-95-family","saab","사브","SE","95","95 왜건 계열","95",1959,1978,"production","wagon","왜건","body","1959년 5월 공개된 7인승 왜건. 1978년 2월 최종 생산. 2행정 및 V4 엔진 사양 통합.","https://www.saabmuseum.com/95/index.html",(("초기 배기량","841","cc",),("변속기","4단 수동","",),("승차인원(초기)","7","명",),),),
 ("saab-96-family","saab","사브","SE","96","96 세단 계열","96",1960,1980,"production","sedan","세단","body","1960년 2월 등장, 1980년 1월 생산 종료. 초기 3기통 2행정과 후속 V4 사양 포함. 부분변경 시기는 추가 확인.","https://www.saabmuseum.com/milestones/",(("초기 배기량","841","cc",),("초기 출력","38","hp",),),),
 ("saab-99-family","saab","사브","SE","99","99 계열","99",1968,1984,"production","","","family","1967년 공개, 1968년 가을 1969년형 판매 시작. 전문 아카이브의 마지막 모델연도 1984. 개별 차체·부분변경은 별도 검증.","https://www.saabmuseum.com/milestones/",(),),
 ("saab-900-classic","saab","사브","SE","900","900 1세대 계열","900 Classic",1978,1993,"production","","","family","1978년 5월 공개 후 그해 가을 판매 시작. 전문 아카이브의 1993년형까지 적용하며 컨버터블의 별도 종료연도는 추가 확인.","https://www.saabmuseum.com/900/index.html",(("생산량(계열, 이상)","900000","대",),),),
 ("saab-9000-family","saab","사브","SE","9000","9000 계열","9000",1984,1998,"production","","","family","1984년 5월 공개, 가을 양산 개시. 1998년까지의 모델 계보. 조르제토 주지아로 디자인 및 Type Four 프로젝트 기반. 개별 차체 기간은 별도 확인.","https://www.saabmuseum.com/9000/my.html",(),),
 ("anadol-a1-mk1","anadol","아나돌","TR","a1mk1","A1 초기형","A1 Mk I",1966,1972,"production","sedan","2도어 세단","body","1966년 12월 양산 개시. 1968년 엔진 변경은 별도 차량으로 분리하지 않으며 1972년 4월 외관 변경형으로 전환.","https://www.anadolturkey.com/web/images/stories/anadol_uretim_adetleri.pdf",(("생산량","15231","대",),("배기량(엔진별)","1198 / 1298","cc",),("출력(엔진별)","49 / 54","PS",),("헤드램프","원형","",),),),
 ("anadol-a1-mk2","anadol","아나돌","TR","a1mk2","A1 부분변경","A1 Mk II",1972,1975,"production","sedan","2도어 세단","body","사각 헤드램프와 변경된 범퍼를 적용한 1972년 4월 개량형. 자료의 기간 종료는 1976년 1월이나 연간 실제 생산량은 1975년까지 확인된다.","https://www.anadolturkey.com/web/images/stories/anadol_uretim_adetleri.pdf",(("생산량","4493","대",),("배기량","1298","cc",),("출력","54","PS",),),),
 ("anadol-a2-mk1","anadol","아나돌","TR","a2mk1","A2 초기형","A2 Mk I",1971,1972,"production","sedan","4도어 세단","body","1969년 시제차를 양산으로 계산하지 않음. 1971년 1월 양산 개시, 1972년 외관 개량.","https://www.anadolturkey.com/web/images/stories/anadol_uretim_adetleri.pdf",(("생산량","1995","대",),("배기량","1298","cc",),("출력","54","PS",),),),
 ("anadol-a2-mk2","anadol","아나돌","TR","a2mk2","A2 부분변경","A2 Mk II",1972,1975,"production","sedan","4도어 세단","body","사각 헤드램프와 유리섬유 범퍼를 적용한 개량형. 연도별 생산표에 1972~1975년 실적이 기록된다.","https://www.anadolturkey.com/web/images/stories/anadol_uretim_adetleri.pdf",(("생산량","18271","대",),("배기량","1298","cc",),("출력","54","PS",),),),
 ("anadol-a2-sl","anadol","아나돌","TR","a2sl","A2 SL","A2 SL",1976,1981,"production","sedan","4도어 세단","body","1976년 그릴과 후면 램프가 변경된 A2. 1981년 8대 생산 기록으로 종료.","https://www.anadolturkey.com/web/images/stories/anadol_uretim_adetleri.pdf",(("생산량","15401","대",),("배기량","1298","cc",),("출력","54","PS",),),),
 ("anadol-stc16","anadol","아나돌","TR","stc16","STC-16","A4 STC 16",1973,1975,"production","coupe","2도어 쿠페","body","1972년 시제차 3대와 양산을 구분. 연간 양산표는 1973~1975년 175대를 기록한다.","https://www.anadolturkey.com/web/images/stories/anadol_uretim_adetleri.pdf",(("생산량(표의 양산 합계)","175","대",),("배기량","1599","cc",),("출력","82","PS",),),),
 ("anadol-sv1600","anadol","아나돌","TR","sv1600","SV 1600","A5 SW 1600",1973,1981,"production","wagon","5도어 왜건","body","1973년 10월 등장한 왜건. 뒷좌석 접이식 구조.","https://www.anadolturkey.com/web/images/stories/anadol_uretim_adetleri.pdf",(("생산량","6092","대",),("배기량","1599","cc",),("출력","65","PS",),),),
 ("anadol-bocek","anadol","아나돌","TR","bocek","뵈제크","A6 Böcek",1975,1977,"production","buggy","오픈 버기","body","공식 기간 표는 1975년으로 기재하나 연도별 실적은 1975년 202대, 1977년 1대. 1976년은 생산 실적이 없어 제외.","https://www.anadolturkey.com/web/images/stories/anadol_uretim_adetleri.pdf",(("생산량","203","대",),("배기량","1298","cc",),("출력","54","PS",),),),
 ("anadol-a8","anadol","아나돌","TR","a8","A8-16 계열","A8-16 / A8-16 SL",1981,1984,"production","sedan","4도어 세단","body","1981년 300대, 후속 SL 1982~1984년 713대. 엔진 및 사양 차이는 한 계열에 기록.","https://www.anadolturkey.com/web/images/stories/anadol_uretim_adetleri.pdf",(("계열 생산량","1013","대",),("배기량(사양별)","1593 / 1599","cc",),),),
 ("otosan500-early","otosan","오토산","TR","500early","500 픽업 초기형","Otosan 500 Pick-up",1971,1975,"production","pickup","픽업","body","원형 헤드램프 및 금속 그릴을 갖춘 초기 픽업. 1971~1975년 연간 생산 실적.","https://www.anadolturkey.com/web/images/stories/anadol_uretim_adetleri.pdf",(("생산량","7509","대",),("배기량","1298","cc",),("출력","54","PS",),),),
 ("otosan500-fl","otosan","오토산","TR","500fl","500 픽업 부분변경","Otosan 500 Pick-up facelift",1976,1986,"production","pickup","픽업","body","사각 헤드램프와 변경 그릴의 후기 픽업. 가솔린과 디젤 사양은 하나로 합침.","https://www.anadolturkey.com/web/images/stories/anadol_uretim_adetleri.pdf",(("생산량(세 사양 합계)","24308","대",),("배기량(사양별)","1298 / 1198 / 1593","cc",),),),
 ("otosan600d","otosan","오토산","TR","600d","600D 픽업","Otosan 600D Pick-up",1987,1991,"production","pickup","픽업","body","1987년 1월~1991년 6월 생산된 후속 픽업. 차체에 매입된 그릴 및 새 엔진.","https://www.anadolturkey.com/web/images/stories/anadol_uretim_adetleri.pdf",(("생산량","5075","대",),("배기량","1881","cc",),("출력","58","PS",),),),
 ("aro-ims57","aro","ARO","RO","ims57","IMS-57","IMS-57",1957,1959,"production","","","family","캄풀룽 공장에서 시작한 초기 모델이며 1959년 IMS-59로 교체됐다.","https://www.rri.ro/en/features-and-reports/rri-encyclopaedia/the-aro-motorcar-id168059.html",(("배기량","3200","cc",),("출력","50","hp",),("최고속도","80","km/h",),),),
 ("aro-ims59","aro","ARO","RO","ims59","IMS-59 계열","IMS-59",1959,1963,"production","","","family","초기 모델의 개량형으로 2도어와 4도어 형식이 존재했다. 전동 와이퍼 적용.","https://www.rri.ro/en/features-and-reports/rri-encyclopaedia/the-aro-motorcar-id168059.html",(("출력","56","hp",),("최고속도","90","km/h",),),),
 ("aro-m461","aro","ARO","RO","m461","M461 초기형","M461",1964,1969,"production","","","family","1964년 시작된 개량형. 1969년 M461 C로 이어졌다.","https://arom461.ro/m461.html",(("계열 생산량(M461 C 포함)","80233","대",),("계열 수출량","46548","대",),),),
 ("aro-m461c","aro","ARO","RO","m461c","M461 C","M461 C",1969,1975,"production","","","family","1969년 등장한 후속 개량형. ARO 24와 병행 생산 뒤 1975년 종료.","https://arom461.ro/arom461e.html",(),),
 ("aro-24","aro","ARO","RO","24","24 시리즈","ARO 24 series",1972,2006,"production","","","family","240에서 시작된 차체 계보. 2·3·5도어 및 파생형의 개별 기간은 추가 확인.","https://www.rri.ro/en/features-and-reports/rri-encyclopaedia/the-aro-motorcar-id168059.html",(),),
 ("aro-10-intro","aro","ARO","RO","10","10 시리즈","ARO 10",1980,1980,"introduction","","","family","1980년 공개된 경량 계보. 이 자료로 종료연도까지 확정하지 않음.","https://www.rri.ro/en/features-and-reports/rri-encyclopaedia/the-aro-motorcar-id168059.html",(),),
 ("gurgel-qt","gurgel","구르젤","BR","qt","QT","QT",1969,1971,"production","","","family","전문 클럽 모델 연혁에 수록된 초기 구르젤 계열.","https://gurgelclube.org.br/site/modelos/",(),),
 ("gurgel-bugato","gurgel","구르젤","BR","bugato","부가토","Bugato",1970,1971,"production","","","family","전문 클럽이 기록한 초기 모델.","https://gurgelclube.org.br/site/modelos/",(),),
 ("gurgel-x10","gurgel","구르젤","BR","x10","X-10","X-10",1975,1977,"production","","","family","전문 클럽의 모델 기간. 세부 차체 기간은 별도 확인.","https://gurgelclube.org.br/site/modelos/",(),),
 ("gurgel-x12","gurgel","구르젤","BR","x12","X-12 계열","X-12",1975,1995,"production","","","family","전문 클럽은 1975~1995년으로 분류한다. 1976년 하드톱 TR이 추가됐으며 개별 사양 기간은 구분 필요.","https://gurgelclube.org.br/site/modelos/modelos-gurgel-x-12-1975-1995/",(),),
 ("gurgel-g800","gurgel","구르젤","BR","g800","G-800","G-800",1982,1988,"production","","","family","전기차 계보의 캐빈에 내연기관을 적용한 모델. 전문 클럽의 기간을 적용.","https://gurgelclube.org.br/site/modelos/modelos-g-800-1982-1988/",(),),
 ("gurgel-br800","gurgel","구르젤","BR","br800","BR-800 계열","BR-800",1988,1991,"production","","","family","1988년 공개된 최종 양산형 계보. 1991년까지 제조사 카탈로그에서 확인되며 개별 차체 기간은 별도 확인.","https://gurgelclube.org.br/site/modelos/modelos-gurgel-br-800-1988-1991/",(),),
 ("gurgel-supermini","gurgel","구르젤","BR","supermini","슈퍼미니","Supermini",1992,1995,"production","","","family","전문 클럽 연혁의 BR-800 후속 계열 기간.","https://gurgelclube.org.br/site/modelos/modelos-gurgel-supermini-1992-1995/",(),),
 ("gurgel-carajas","gurgel","구르젤","BR","carajas","카라자스","Carajás",1984,1989,"production","","","family","전문 클럽 상세 페이지는 1984~1989년으로 분류하고 목록은 1994년으로 표기한다. 상충 기간 중 공통 확인 범위만 적용; 1990~1994년은 추가 조사.","https://gurgelclube.org.br/site/modelos/gurgel-carajas/",(),),
 ("gurgel-xef","gurgel","구르젤","BR","xef","XEF","Xef",1983,1986,"production","","","family","전문 클럽 모델 연혁의 소형 승용차 기간. 1982년 공개와 생산 개시를 구분.","https://gurgelclube.org.br/site/modelos/",(),),
 ("gurgel-motomachine","gurgel","구르젤","BR","motomachine","모토머신","Motomachine",1990,1992,"production","","","family","전문 클럽 모델 연혁의 기간.","https://gurgelclube.org.br/site/modelos/",(),),
 ("fso-warszawa-family","fso","FSO","PL","warszawa","바르샤바 계열","Warszawa",1951,1973,"production","","","family","1951년 GAZ M-20 기반 생산을 시작해 1973년 3월 30일 종료. M-20은 1964년까지 생산됐고 이후 223·224와 왜건·픽업 등이 이어졌다. 개별 차체 기간은 별도 확인.","https://www.fso-sa.com.pl/kim-jestesmy-rozszerzenie/",(("마지막 생산차 일련번호","254421","",),("생산 종료","1973년 3월 30일","",),),),
 ("fso-syrena-family","fso","FSO","PL","syrena","시레나 계열","Syrena",1957,1972,"production","","","family","1957년 FSO에서 초기 제작을 시작했고 1961년 본격적인 조립라인 생산을 시작했다. 1972년 FSM으로 생산을 이전했다. FSO 생산기간만 표시하며 FSM 생산 종료와 구분한다.","https://www.fso-sa.com.pl/kim-jestesmy-rozszerzenie/",(),),
 ("fso-125p-family","fso","FSO","PL","125p","폴스키 피아트 125p 계열","Polski Fiat 125p / FSO 125p",1967,1991,"production","","","family","1965년 피아트와 라이선스 계약을 체결하고 1967년 생산 시작. FSO 1500 및 FSO 125p로 판매명이 바뀌었지만 동일 계보로 관리한다. 1991년 6월 29일 마지막 차량 생산.","https://www.fso-sa.com.pl/kim-jestesmy-rozszerzenie/",(("마지막 생산차 일련번호","1445699","",),("생산 종료","1991년 6월 29일","",),),),
 ("fso-polonez-family","fso","FSO","PL","polonez","폴로네즈 계열","Polonez",1978,2002,"production","","","family","1978년 생산 개시, 1991년 대폭 변경한 Caro 등장. 2002년까지 이어진 계열로 차체 및 개량형의 기간은 별도 확인한다. 초기형은 4단 변속기와 1.3L 또는 1.5L 엔진을 사용했다.","https://www.auto-swiat.pl/wiadomosci/aktualnosci/fso-w-warszawie-11-lat-od-zakonczenia-produkcji-ostatniego-samochodu/ck3e5ds",(),),
 ("lk-voiturette-a","laurinklement","라우린 앤 클레멘트","CZ","voiturettea","부아튀레트 A","Voiturette A",1905,1907,"production","","","family","1905년 10월 공개된 제조사의 첫 자동차. 2인승 구조로 1907년까지 생산됐다.","https://www.skoda-storyboard.com/en/press-kits/classic-days-2026-press-kit/laurin-klement-voiturette-a-1905-1907/",(("출력","7","hp",),("최고속도","40","km/h",),("생산량","44","대",),("판매가격","3600","크라운",),("승차인원","2","명",),),),
 ("lk-s-intro","laurinklement","라우린 앤 클레멘트","CZ","s","S 시리즈","S series",1911,1924,"production","","","family","1911년 4월 16일 공개된 S 계열. 제조사 자료에 따르면 1924년까지 2천 대 이상 제작. 14년간 여러 형식이 중복 생산되었으며 개별 차체 기간은 별도 확인.","https://www.skoda-storyboard.com/en/press-releases/laurin-klement-s-series-the-first-high-volume-model-from-mlada-boleslav-made-its-debut-110-years-ago/",(("초기 배기량","1771","cc",),("초기 출력","14","hp",),("초기 축거","2688","mm",),("초기 변속기","3단 수동","",),("생산량(계열)","2000 이상","대",),),),
 ("skoda-110-family","skoda","스코다","CZ","110","110 계열","Laurin & Klement / Škoda 110",1925,1929,"production","","","family","라우린 앤 클레멘트 시대에 개발됐으나 스코다 로고를 달고 판매된 모델. 계열 전체 2,985대가 생산됐다.","https://www.skoda-storyboard.com/en/press-releases/laurin-klement-s-series-the-first-high-volume-model-from-mlada-boleslav-made-its-debut-110-years-ago/",(("생산량","2985","대",),),),
 ("skoda-422-family","skoda","스코다","CZ","422","422 계열","422",1930,1932,"production","","","family","스코다의 초기 조립라인 생산 모델. 1930년 봄부터 판매되었고 1932년까지 3,466명의 고객이 선택했다.","https://www.skoda-storyboard.com/en/press-releases/laurin-klement-s-series-the-first-high-volume-model-from-mlada-boleslav-made-its-debut-110-years-ago/",(("초기 판매가격","33000","크라운",),("고객 수","3466","명",),),),
 ("skoda-420-intro","skoda","스코다","CZ","420","420","420",1933,1933,"introduction","","","family","1932년 9월 시제차에 이어 1933년 4월 고객 인도 시작. 중앙 강철 백본 구조를 적용했다.","https://www.skoda-storyboard.com/en/press-releases/90th-anniversary-of-the-skoda-product-family-with-steel-backbone/",(),),
 ("skoda-superb640-family","skoda","스코다","CZ","superb640","640 슈퍼브 계열","640 Superb",1935,1936,"production","","","family","1934년 슈퍼브 명칭이 공개됐으며 실제 양산은 1935년 3월 시작. 1936년까지의 640 계열로 후속 형식과 구분한다.","https://www.skoda-storyboard.com/en/press-releases/the-flagship-celebrates-an-anniversary-the-first-generation-of-the-modern-skoda-superb-turns-20/",(),),
 ("mercedes-625","mercedesbenz","메르세데스-벤츠","DE","62538","6/25 PS (6/25/38 PS) 계열","6/25 PS (6/25/38 PS)",1923,1924,"production","","","family","1921년 공개됐으나 제조사 2021년 보도자료는 양산차 출시를 1923년으로 설명한다. 모델표상 1924년까지의 범위로 적용한다. 공개연도와 양산연도를 구분한다.","https://mb-france.mercedes-benz-clubs.com/wp-content/uploads/sites/21/2021/09/20210922PI-Kompressormodelle-1.pdf",()),
 ("mercedes-104065","mercedesbenz","메르세데스-벤츠","DE","104065","10/40 PS (10/40/65 PS) 계열","10/40 PS (10/40/65 PS)",1923,1924,"production","","","family","1921년 공개, 1923년 양산차 출시. 모델표상 1924년 명칭이 10/40/65 PS로 변경되었다.","https://mb-france.mercedes-benz-clubs.com/wp-content/uploads/sites/21/2021/09/20210922PI-Kompressormodelle-1.pdf",()),
 ("mercedes-400-w836","mercedesbenz","메르세데스-벤츠","DE","400","400 (W 836) 계열","15/70/100 PS / Type 400 (W 836)",1924,1929,"production","","","family","1924년부터 생산된 15/70/100 PS 계열. 1928년부터 400으로 불렸다.","https://portugal.mercedes-benz-clubs.com/wp-content/uploads/sites/103/2018/07/100152_passenger_car_models_production_year24-45.pdf",(("섀시 코드","W 836",""),("엔진 코드","M 836",""))),
 ("mercedes-630-w9456","mercedesbenz","메르세데스-벤츠","DE","630","630 (W 9456) 계열","24/100/140 PS / Type 630 (W 9456)",1924,1929,"production","","","family","1924년부터 생산된 24/100/140 PS 계열. 1928년부터 630 명칭을 사용했다.","https://portugal.mercedes-benz-clubs.com/wp-content/uploads/sites/103/2018/07/100152_passenger_car_models_production_year24-45.pdf",(("섀시 코드","W 9456",""),("엔진 코드","M 9456",""))),
 ("mercedes-stuttgart200-w02","mercedesbenz","메르세데스-벤츠","DE","stuttgart200","슈투트가르트 200 (W 02) 계열","8/38 PS / Stuttgart 200 (W 02)",1926,1933,"production","","","family","1926년 8/38 PS로 등장했으며 1928년 슈투트가르트 200 명칭을 사용했다. 차체별 생산기간은 별도 확인.","https://portugal.mercedes-benz-clubs.com/wp-content/uploads/sites/103/2018/07/100152_passenger_car_models_production_year24-45.pdf",(("섀시 코드","W 02",""),("엔진 코드","M 02",""))),
 ("mercedes-1255-w03","mercedesbenz","메르세데스-벤츠","DE","1255","12/55 PS (W 03) 계열","12/55 PS (W 03)",1926,1927,"production","","","family","제조사 모델표의 W 03 계열. 같은 12/55 PS 명칭을 사용한 후속 W 04와 구분한다.","https://portugal.mercedes-benz-clubs.com/wp-content/uploads/sites/103/2018/07/100152_passenger_car_models_production_year24-45.pdf",(("섀시 코드","W 03",""),("엔진 코드","M 03",""))),
 ("mercedes-320-w04","mercedesbenz","메르세데스-벤츠","DE","320","320 (W 04) 계열","12/55 PS / Type 320 (W 04)",1927,1928,"production","","","family","W 04 계열 12/55 PS. 1928년 320 명칭으로 변경되었으며 후대 W 142의 320과 구분한다.","https://portugal.mercedes-benz-clubs.com/wp-content/uploads/sites/103/2018/07/100152_passenger_car_models_production_year24-45.pdf",(("섀시 코드","W 04",""),("엔진 코드","M 04",""))),
 ("mercedes-s-w9856","mercedesbenz","메르세데스-벤츠","DE","types","타입 S (W 9856) 계열","Type S (W 9856)",1927,1928,"production","","","family","제조사 모델표에 1927~1928년으로 기록된 타입 S.","https://portugal.mercedes-benz-clubs.com/wp-content/uploads/sites/103/2018/07/100152_passenger_car_models_production_year24-45.pdf",(("섀시 코드","W 9856",""),("엔진 코드","M 9856",""))),
 ("mercedes-ss-w06","mercedesbenz","메르세데스-벤츠","DE","typess","타입 SS (W 06) 계열","Type SS (W 06)",1928,1933,"production","","","family","1928~1933년 생산된 타입 SS. 엔진 사양 변경은 동일 계열에 기록한다.","https://portugal.mercedes-benz-clubs.com/wp-content/uploads/sites/103/2018/07/100152_passenger_car_models_production_year24-45.pdf",(("섀시 코드","W 06",""),("엔진 코드","M 06",""))),
 ("mercedes-ssk-w06ii","mercedesbenz","메르세데스-벤츠","DE","typessk","타입 SSK (W 06 II) 계열","Type SSK (W 06 II)",1928,1932,"production","","","family","제조사 모델표상 짧은 섀시를 사용한 SSK 계열의 생산기간.","https://portugal.mercedes-benz-clubs.com/wp-content/uploads/sites/103/2018/07/100152_passenger_car_models_production_year24-45.pdf",(("섀시 코드","W 06 II",""),("엔진 코드","M 06",""))),
 ("mercedes-stuttgart260-w11","mercedesbenz","메르세데스-벤츠","DE","stuttgart260","슈투트가르트 260 (W 11) 계열","Stuttgart 260 (W 11)",1929,1933,"production","","","family","제조사 모델표상 10/50 PS 슈투트가르트 260 계열 생산기간.","https://portugal.mercedes-benz-clubs.com/wp-content/uploads/sites/103/2018/07/100152_passenger_car_models_production_year24-45.pdf",(("섀시 코드","W 11",""),("엔진 코드","M 11",""))),
 ("mercedes-770-w07","mercedesbenz","메르세데스-벤츠","DE","770","770 (W 07) 1세대 계열","Type 770 (W 07)",1930,1938,"production","","","family","W 07 기반의 초기 770 계열. 1938년부터 생산된 W 150과 구분.","https://portugal.mercedes-benz-clubs.com/wp-content/uploads/sites/103/2018/07/100152_passenger_car_models_production_year24-45.pdf",(("섀시 코드","W 07",""),("엔진 코드","M 07",""))),
 ("mercedes-170-w15","mercedesbenz","메르세데스-벤츠","DE","170","170 (W 15) 계열","170 (W 15)",1931,1936,"production","","","family","제조사 모델표상 W 15 기반 170 계열. 후속 170 V와 구분.","https://portugal.mercedes-benz-clubs.com/wp-content/uploads/sites/103/2018/07/100152_passenger_car_models_production_year24-45.pdf",(("섀시 코드","W 15",""),("엔진 코드","M 15",""))),
 ("mercedes-130-w23","mercedesbenz","메르세데스-벤츠","DE","130","130 (W 23) 계열","130 (W 23)",1934,1936,"production","","","family","1934~1936년 제조사 모델표의 W 23 계열.","https://portugal.mercedes-benz-clubs.com/wp-content/uploads/sites/103/2018/07/100152_passenger_car_models_production_year24-45.pdf",(("섀시 코드","W 23",""),("엔진 코드","M 23",""))),
 ("mercedes-500k-w29","mercedesbenz","메르세데스-벤츠","DE","500k","500 K (W 29) 계열","500 K (W 29)",1934,1936,"production","","","family","W 29 섀시와 M 24 I 엔진의 500 K 계열. 후속 540 K와 구분한다.","https://portugal.mercedes-benz-clubs.com/wp-content/uploads/sites/103/2018/07/100152_passenger_car_models_production_year24-45.pdf",(("섀시 코드","W 29",""),("엔진 코드","M 24 I",""))),
 ("mercedes-540k-w29","mercedesbenz","메르세데스-벤츠","DE","540k","540 K (W 29) 계열","540 K (W 29)",1936,1939,"production","","","family","W 29 섀시와 M 24 II 엔진을 사용하는 후속 540 K 계열.","https://portugal.mercedes-benz-clubs.com/wp-content/uploads/sites/103/2018/07/100152_passenger_car_models_production_year24-45.pdf",(("섀시 코드","W 29",""),("엔진 코드","M 24 II",""))),
 ("mercedes-260d-w138","mercedesbenz","메르세데스-벤츠","DE","260d","260 D (W 138) 계열","260 D (W 138)",1936,1940,"production","","","family","제조사 모델표상 1936~1940년 생산된 디젤 승용차 계열.","https://portugal.mercedes-benz-clubs.com/wp-content/uploads/sites/103/2018/07/100152_passenger_car_models_production_year24-45.pdf",(("섀시 코드","W 138",""),("엔진 코드","OM 138",""))),
 ("mercedes-770-w150","mercedesbenz","메르세데스-벤츠","DE","770","770 (W 150) 2세대 계열","Type 770 (W 150)",1938,1943,"production","","","family","1938~1943년 생산된 W 150 계열. 초기 W 07 770과 구분한다.","https://portugal.mercedes-benz-clubs.com/wp-content/uploads/sites/103/2018/07/100152_passenger_car_models_production_year24-45.pdf",(("섀시 코드","W 150",""),("엔진 코드","M 150",""))),
 ("kwaishinsha-dat1914","kwaishinsha","카이신샤","JP","dat","DAT (1914)","DAT",1914,1914,"recorded","","","family","1914년 카이신샤가 제작한 DAT 자동차. 닛산 공식 역사에 기록된 제작연도이며 전체 생산기간은 미확정.","https://www.nissan-global.com/EN/HERITAGE_COLLECTION/short_story/en_p09-02.html",()),
 ("kwaishinsha-dat41","kwaishinsha","카이신샤","JP","dat41","DAT 41","Model 41 DAT",1919,1919,"introduction","","","family","1919년 완성 및 출시. 일체 주조 직렬 4기통 엔진을 장착한 초기 일본 승용차.","https://www.nissan-global.com/EN/COMPANY/PROFILE/HERITAGE/HISTORY/",()),
 ("hakuyosha-automo","hakuyosha","하쿠요샤","JP","automo","오토모","Automo",1921,1921,"introduction","","","family","닛산의 일본 자동차 산업사에 기록된 하쿠요샤 오토모의 출시연도. 종료연도는 미확정.","https://www.nissan-global.com/EN/HERITAGE_COLLECTION/short_story/en_p09-02.html",()),
 ("datsun-14-pickup","datsun","닷선","JP","14","14 픽업","14 Pickup",1935,1935,"manufacture","pickup","픽업","body","요코하마 초기 양산 공장에서 제작한 닛산 헤리티지 소장 차량. 전체 생산기간을 뜻하지 않는다.","https://www.nissan-global.com/EN/HERITAGE_COLLECTION/Datsun_14_Pickup.html",()),
 ("toyota-sa","toyota","토요타","JP","sa","토요펫 SA","Toyopet Model SA",1947,1952,"production","sedan","2도어 세단","body","1947년 10월 출시된 소형 후륜구동 세단. 백본 프레임과 4륜 독립 현가를 채택했으며 1952년까지 215대 제작.","https://www.toyota-global.com/company/history_of_toyota/75years/text/taking_on_the_automotive_business/chapter2/section8/item1.html",(("생산량","215","대"),("전장","3800","mm"),("전폭","1590","mm"),("전고","1530","mm"),("축거","2400","mm"),("중량","1170","kg"),("배기량","995","cc"),("출력","27","PS"),("최대출력 회전수","4000","rpm"),("제작 공장","고로모 및 아라카와 반킨",""))),
 ("toyota-corona-family","toyota","토요타","JP","corona","코로나 계보","Corona",1957,2001,"production","","","family","제조사 일본 생산 통계의 전체 모델 계보 기간. 개별 세대·차체의 생산 및 판매기간은 별도 확인.","https://www.toyota-global.com/company/history_of_toyota/75years/data/automotive_business/production/production/japan/production_volume/main.html",(("일본 누적 생산량","8261113","대"),)),
 ("toyota-publica-family","toyota","토요타","JP","publica","퍼블리카 계보","Publica",1961,1988,"production","","","family","제조사 일본 생산 통계의 전체 계보 기간. 픽업을 포함한 세부 형식은 별도 확인.","https://www.toyota-global.com/company/history_of_toyota/75years/data/automotive_business/production/production/japan/production_volume/main.html",(("일본 누적 생산량","1383255","대"),)),
 ("mazda-r360-intro","mazda","마쓰다","JP","r360","R360 쿠페","R360 Coupe",1960,1960,"introduction","coupe","쿠페","body","1960년 5월 출시된 마쓰다의 첫 4륜 승용차. 공식 연혁의 출시연도만 적용.","https://www.mazda.com/en/about/history/1920-1979/",(("배기량","356","cc"),("출력","16","hp"),("승차인원","4","명"))),
 ("mazda-carol360-intro","mazda","마쓰다","JP","carol360","캐롤 360","Carol 360",1962,1962,"introduction","","","family","1962년 2월 공개된 수랭식 4기통 경승용차. 공식 연혁의 출시연도만 적용.","https://www.mazda.com/en/about/history/1920-1979/",(("배기량","358","cc"),("승차인원","4","명"))),
 ("skoda-1101-1102-family","skoda","스코다","CZ","1101","1101·1102 튜더 계열","1101 / 1102 Tudor",1946,1952,"production","","","family","1946년 5월 6일 1101 양산 시작, 1948년 그릴과 범퍼를 개량한 1102 등장. 계열 전체 1952년 생산 종료. 개별 차체별 종료는 별도 확인.","https://www.skoda-storyboard.com/en/press-releases/the-skoda-1101-tudor-celebrates-80-years-with-a-special-exhibition-at-the-skoda-museum/",(("배기량(1101)","1089","cc"),("출력(1101)","32","hp"),("최고속도(1101)","100","km/h"),("연비(1101)","8","L/100km"),("민수용 계열 생산량","66904","대"))),
 ("skoda-1200-family","skoda","스코다","CZ","1200","1200 계열","1200",1952,1956,"production","","","family","1952년 7월 11일 양산 시작. 전강철 차체 및 풍동을 활용한 공력 설계 적용. 1956년 1201 개량형으로 이어졌다.","https://www.skoda-storyboard.com/en/press-releases/70-years-of-the-skoda-1200-all-steel-body-refined-in-the-wind-tunnel/",(("최고속도","105","km/h"),("연료소비량","10","L/100km"),("변속기","4단 수동",""))),
 ("skoda-1201-family","skoda","스코다","CZ","1201","1201 계열","1201",1956,1961,"production","","","family","1956년 초 개량형 생산 개시. 1200/1201 계열 생산은 1961년 가을 종료, 계열 총 67,071대.","https://www.skoda-storyboard.com/en/press-releases/70-years-of-the-skoda-1200-all-steel-body-refined-in-the-wind-tunnel/",(("출력","45","hp"),("최대출력 회전수","4200","rpm"),("1200/1201 계열 생산량","67071","대"))),
 ("daf-44-family","daf","DAF","NL","44","44 계열","44",1966,1974,"production","","","family","전문 클럽의 기술자료에 기록된 DAF 44 전체 생산기간. 부분변경 및 차체별 범위는 별도 확인.","https://www.classic-daf.nl/technische-data-44/",()),
 ("donkervoort-s7","donkervoort","돈커부트","NL","s7","S7","S7",1978,1980,"production","roadster","로드스터","body","1978년 첫 모델로 등장, 제조사에 따르면 2년 후 S8로 교체. 포드 1.6L 엔진 사용.","https://www.donkervoort.com/en/models/heritage/s7/",(("중량","525","kg"),("배기량","1600","cc"),("출력","90","hp"),("변속기","4단 수동",""),("최고속도","170","km/h"))),
 ("donkervoort-s8","donkervoort","돈커부트","NL","s8","S8","S8",1980,1980,"introduction","roadster","로드스터","body","1980년 등장한 두 번째 모델. 종료연도는 제조사 해당 페이지에서 확인되지 않음.","https://www.donkervoort.com/en/models/heritage/s8/",(("중량","625","kg"),("배기량","2000","cc"),("출력","110","hp"),("최고속도","190","km/h"),("변속기","5단 수동",""))),
 ("donkervoort-s8a","donkervoort","돈커부트","NL","s8a","S8A","S8A",1985,1992,"production","roadster","로드스터","body","1985년 개발된 새 섀시와 독립 현가의 S8A. 제조사 연혁은 마지막 S8A 출고를 1992년으로 기록한다.","https://www.donkervoort.com/en/the-story-of-us/history/",()),
 ("donkervoort-d10","donkervoort","돈커부트","NL","d10","D10","D10",1988,1988,"introduction","roadster","로드스터","body","1988년 파리 모터쇼 공개된 10대 한정 모델. 전체 생산기간은 미확정.","https://www.donkervoort.com/en/the-story-of-us/history/",(("생산량","10","대"),)),
 ("donkervoort-d8-zetec","donkervoort","돈커부트","NL","d8zetec","D8 제텍","D8 Zetec",1992,1992,"introduction","roadster","로드스터","body","1992년 S8과 다른 새 섀시를 개발해 첫 D8 등장. 포드 제텍 엔진 적용.","https://www.donkervoort.com/en/models/heritage/d8-zetec/",()),
 ("donkervoort-d8-audi","donkervoort","돈커부트","NL","d8audi","D8 아우디 (AGU)","D8 Audi (AGU)",1999,1999,"introduction","roadster","로드스터","body","1999년 아우디와 협력한 파워트레인 적용 모델. 공식 연혁의 등장연도만 적용.","https://www.donkervoort.com/en/models/heritage/d8-audi-agu/",()),
 ("donkervoort-d8-gt","donkervoort","돈커부트","NL","d8gt","D8 GT","D8 GT",2007,2007,"introduction","coupe","쿠페","body","2007년 제조사 모델 연혁에 기록된 D8 GT. 생산 종료연도 미확정.","https://www.donkervoort.com/en/models/heritage/d8-gt/",()),
 ("donkervoort-d8-gto","donkervoort","돈커부트","NL","d8gto","D8 GTO","D8 GTO",2011,2011,"introduction","","","family","2011년 제조사 모델 연혁에 등재된 D8 GTO. 파생 사양의 기간은 별도 검증.","https://www.donkervoort.com/en/models/",()),
 ("volvo-pv6539","volvo","볼보","SE","pv6539","PV653~659 계열","PV653-9",1933,1937,"production","","","family","제조사 연혁상 1933~1937년의 대형 승용차 계열. 개별 형식의 기간은 별도 확인한다.","https://www.volvocars.com/us/cars/legacy-models/pv653-9/",()),
 ("volvo-pv517","volvo","볼보","SE","pv517","PV51~57 계열","PV51-7",1936,1945,"production","","","family","제조사 연혁상 1936~1945년의 승용차 계열. 전쟁기 개별 연간 생산량은 미확정.","https://www.volvocars.com/us/cars/legacy-models/pv51-7/",()),
 ("volvo-pv80110","volvo","볼보","SE","pv80110","PV801~810 계열","PV801-10",1938,1947,"production","","","family","전용 택시 및 특장차 섀시 계열. PV801은 격벽이 있는 택시, PV802는 격벽이 없는 택시. 계열 생산량 1,848대.","https://www.volvocars.com/us/cars/legacy-models/pv801-10/",(("배기량","3670","cc"),("출력(형식별)","84, 86 또는 90","bhp"),("변속기","3단 수동",""),("생산량(계열)","1848","대"))),
 ("volvo-pv8214","volvo","볼보","SE","pv8214","PV821~824 계열","PV821-4",1947,1948,"production","","","family","제조사 기록의 후속 개량 택시 계열. ED 엔진 사용.","https://www.volvocars.com/us/cars/legacy-models/pv801-10/",(("출력","90","bhp"),("생산량(계열)","800","대"))),
 ("volvo-142","volvo","볼보","SE","142","142","142",1967,1974,"production","sedan","2도어 세단","body","140 시리즈의 2도어형으로 1967년 여름 공개.","https://www.volvocars.com/us/media/press-releases/5F93C0700DE04BBC/",()),
 ("volvo-144","volvo","볼보","SE","144","144","144",1966,1974,"production","sedan","4도어 세단","body","1966년 등장한 140 시리즈의 4도어 세단.","https://www.volvocars.com/us/media/press-releases/4492D94D2DA323D0/",()),
 ("volvo-145","volvo","볼보","SE","145","145","145",1967,1974,"production","wagon","왜건","body","1967년 11월 말 공개된 140 계열 왜건.","https://www.volvocars.com/us/media/press-releases/E838E2594F13DACD/",()),
 ("volvo-164","volvo","볼보","SE","164","164","164",1968,1975,"production","sedan","세단","body","140 계열을 기반으로 한 6기통 상급 세단.","https://www.volvocars.com/us/media/press-releases/0891B80991847FB1/",()),
 ("volvo-244","volvo","볼보","SE","244","244·240 세단 계열","244 / 240 Sedan",1974,1993,"production","sedan","4도어 세단","body","1974년 시작된 240 계열의 4도어 세단. 개별 부분변경 및 244 명칭 변경 시점은 별도 확인.","https://www.volvocars.com/us/cars/legacy-models/244/",()),
 ("volvo-245","volvo","볼보","SE","245","245·240 왜건 계열","245 / 240 Estate",1974,1993,"production","wagon","왜건","body","240 계열 왜건의 전체 기간. 부분변경 및 245 명칭 변경은 별도 확인.","https://www.volvocars.com/us/media/press-releases/F896004FE851370B/",()),
 ("volvo-850-sedan","volvo","볼보","SE","850","850 세단","850 Sedan",1991,1996,"production","sedan","세단","body","1991년 공개된 전륜구동 모델. 1997년형 S70으로 이어졌다.","https://www.volvocars.com/us/media/press-releases/3980C88FDB7AF712/",()),
 ("volvo-850-wagon","volvo","볼보","SE","850","850 왜건","850 Estate",1993,1996,"production","wagon","왜건","body","1993년 2월 공개된 850 왜건. 1997년형 V70으로 이어졌다.","https://www.volvocars.com/us/media/press-releases/26EB1011DF9F3268/",()),
 ("volvo-s40-gen1","volvo","볼보","SE","s40","S40 1세대 계열","S40 Generation 1",1995,2004,"production","sedan","세단","body","제조사 연혁의 S40 1세대 전체 기간. 부분변경은 별도 확인한다.","https://www.volvocars.com/us/cars/legacy-models/s40-generation-1/",()),
 ("volvo-v40-gen1","volvo","볼보","SE","v40","V40 1세대 계열","V40 Generation 1",1995,2004,"production","wagon","왜건","body","제조사 연혁의 V40 1세대 왜건 전체 기간. 부분변경은 별도 확인한다.","https://www.volvocars.com/us/cars/legacy-models/v40-generation-1/",()),
 ("seat-ibiza-gen1","seat","세아트","ES","ibiza","이비자 1세대 계열","Ibiza Mk I",1984,1993,"production","","","family","독자 개발 이비자 첫 세대. 주지아로가 외관, 카르만이 실내 설계, 포르쉐가 파워트레인 개발에 참여. 부분변경은 별도 확인.","https://www.seat-cupra-mediacenter.com/SEAT-Brand/presskits/SEAT-Ibiza-anniversary/SEAT-Ibiza-MK-1",(("생산량(약)","130만","대"),)),
 ("seat-ibiza-gen2","seat","세아트","ES","ibiza","이비자 2세대 계열","Ibiza Mk II",1993,2002,"production","","","family","마르토렐 공장의 가동과 함께 등장한 후속 세대. 부분변경은 별도 확인한다.","https://www.seat-cupra-mediacenter.com/SEAT-Brand/presskits/SEAT-Ibiza-anniversary/SEAT-Ibiza-MK-2",()),
 ("seat-ibiza-gen3-pre","seat","세아트","ES","ibiza","이비자 3세대 초기형 계열","Ibiza Mk III",2002,2006,"production","","","family","2001년 볼로냐 모터쇼 공개. 제조사 연혁의 3세대 범위는 2001~2009년, 2006년 2월 외관 변경. 최초 판매 시점은 별도 확인한다.","https://www.seat-cupra-mediacenter.com/SEAT-Brand/presskits/SEAT-Ibiza-anniversary/SEAT-Ibiza-MK-3",()),
 ("seat-ibiza-gen3-fl","seat","세아트","ES","ibiza","이비자 3세대 부분변경 계열","Ibiza Mk III facelift",2006,2009,"production","","","family","2006년 2월 범퍼 및 실내 변경형 등장. 제조사 연혁의 3세대 종료연도는 2009년.","https://www.seat-cupra-mediacenter.com/SEAT-Brand/presskits/SEAT-Ibiza-anniversary/SEAT-Ibiza-MK-3",()),
 ("holden-fc","holden","홀든","AU","fc","FC 계열","FC",1958,1960,"production","","","family","1958년 5월 FE의 부분변경 모델로 출시되어 1960년 1월 FB로 교체됐다. 개별 차체의 기간은 별도 검증한다.","https://www.streetmachine.com.au/features/holden-75th-anniversary-fx-to-vf",()),
 ("dacia-1100","dacia","다치아","RO","1100","1100 세단","1100",1968,1972,"production","sedan","세단","body","르노 8 기반 최초 다치아 모델. 제조사에 따르면 1968년 8월 3일 첫 출고, 1972년 초까지 3만7500대 이상 생산. 별도 연간 집계는 1971년까지 기록되어 있다.","https://www.dacia.ro/despre-dacia/istoric.html",(("생산량(제조사 발표)","37500 이상","대"),)),
 ("gaz-m21-first","gaz","가즈","RU","m21","M21 볼가 1차 시리즈","M-21 Volga Series I",1956,1958,"production","","","family","트빌리시 자동차박물관의 M21 계열 구분에서 1956~1958년 첫 외관 시리즈로 기록된다.","https://www.tbilisiautomuseum.com/geo/gaz-m21-i/",()),
 ("gaz-m21-second","gaz","가즈","RU","m21","M21 볼가 2차 시리즈","M-21 Volga Series II",1958,1962,"production","","","family","박물관 기록의 두 번째 외관 시리즈. 1958~1962년 생산.","https://www.tbilisiautomuseum.com/geo/gaz-m21-i/",()),
 ("gaz-m21-third","gaz","가즈","RU","m21","M21 볼가 3차 시리즈","M-21 Volga Series III",1962,1970,"production","","","family","박물관 기록의 세 번째 외관 시리즈. 1962~1970년 생산.","https://www.tbilisiautomuseum.com/geo/gaz-m21-i/",()),
 ("gaz-24-family","gaz","가즈","RU","24","GAZ-24 볼가 계열","GAZ-24 Volga",1970,1985,"production","","","family","소비에트 박물관의 GAZ-24 기록에서 확인된 1970~1985년 생산 계열. 24-02 왜건은 개별 차체 기간 별도 확인.","https://sovietmuseum.org/models/model-collection/gaz-24-02-station-wagon/",()),
 ("lada-2101-family","lada","라다","RU","2101","VAZ-2101 계열","VAZ-2101",1970,1988,"production","","","family","1970년 4월 19일 첫 차량 생산. 계열 전체의 생산 종료는 1988년이며 개별 초기형과 개량형의 종료는 구분한다.","https://www.rostec.ru/media/news/zolotaya-kopeyka-k-55-letiyu-vaz-2101/",()),
 ("lada-2107","lada","라다","RU","2107","VAZ-2107 세단","VAZ-2107",1982,2012,"production","sedan","세단","body","1982년 러시아 생산 개시. 2012년 러시아 내 생산 종료. 다른 나라의 생산 및 세부 외관은 별도 검증한다.","https://museumofeveryth.ing/cars/vaz-2107-1982/",()),
 ("holden-fx","holden","홀든","AU","fx","48-215 (FX) 계열","48-215 (FX)",1948,1953,"production","","","family","남호주 주립도서관의 홀든 생산 연혁에 따르면 1948년 11월~1953년 9월 생산. 계열 전체 기간으로 개별 차체의 생산기간은 별도 검증한다.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(("생산 시작","1948년 11월",""),("생산 종료","1953년 9월",""))),
 ("holden-fj","holden","홀든","AU","fj","FJ 계열","FJ",1953,1956,"production","","","family","남호주 주립도서관의 홀든 생산 연혁에 따르면 1953년 10월~1956년 6월 생산. 계열 전체 기간으로 개별 차체의 생산기간은 별도 검증한다.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(("생산 시작","1953년 10월",""),("생산 종료","1956년 6월",""))),
 ("holden-fe","holden","홀든","AU","fe","FE 계열","FE",1956,1958,"production","","","family","남호주 주립도서관의 홀든 생산 연혁에 따르면 1956년 7월~1958년 4월 생산. 계열 전체 기간으로 개별 차체의 생산기간은 별도 검증한다.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(("생산 시작","1956년 7월",""),("생산 종료","1958년 4월",""))),
 ("holden-fb","holden","홀든","AU","fb","FB 계열","FB",1960,1961,"production","","","family","남호주 주립도서관의 홀든 생산 연혁에 따르면 1960년 1월~1961년 5월 생산. 계열 전체 기간으로 개별 차체의 생산기간은 별도 검증한다.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(("생산 시작","1960년 1월",""),("생산 종료","1961년 5월",""))),
 ("holden-ek","holden","홀든","AU","ek","EK 계열","EK",1961,1962,"production","","","family","남호주 주립도서관의 홀든 생산 연혁에 따르면 1961년 5월~1962년 7월 생산. 계열 전체 기간으로 개별 차체의 생산기간은 별도 검증한다.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(("생산 시작","1961년 5월",""),("생산 종료","1962년 7월",""))),
 ("holden-ej","holden","홀든","AU","ej","EJ 계열","EJ",1962,1963,"production","","","family","남호주 주립도서관의 홀든 생산 연혁에 따르면 1962년 7월~1963년 8월 생산. 계열 전체 기간으로 개별 차체의 생산기간은 별도 검증한다.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(("생산 시작","1962년 7월",""),("생산 종료","1963년 8월",""))),
 ("holden-eh","holden","홀든","AU","eh","EH 계열","EH",1963,1965,"production","","","family","남호주 주립도서관의 홀든 생산 연혁에 따르면 1963년 8월~1965년 2월 생산. 계열 전체 기간으로 개별 차체의 생산기간은 별도 검증한다.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(("생산 시작","1963년 8월",""),("생산 종료","1965년 2월",""))),
 ("holden-hd","holden","홀든","AU","hd","HD 계열","HD",1965,1966,"production","","","family","남호주 주립도서관의 홀든 생산 연혁에 따르면 1965년 2월~1966년 4월 생산. 계열 전체 기간으로 개별 차체의 생산기간은 별도 검증한다.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(("생산 시작","1965년 2월",""),("생산 종료","1966년 4월",""))),
 ("holden-hr","holden","홀든","AU","hr","HR 계열","HR",1966,1968,"production","","","family","남호주 주립도서관의 홀든 생산 연혁에 따르면 1966년 4월~1968년 1월 생산. 계열 전체 기간으로 개별 차체의 생산기간은 별도 검증한다.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(("생산 시작","1966년 4월",""),("생산 종료","1968년 1월",""))),
 ("holden-hk","holden","홀든","AU","hk","HK 계열","HK",1968,1969,"production","","","family","남호주 주립도서관의 홀든 생산 연혁에 따르면 1968년 1월~1969년 5월 생산. 계열 전체 기간으로 개별 차체의 생산기간은 별도 검증한다.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(("생산 시작","1968년 1월",""),("생산 종료","1969년 5월",""))),
 ("holden-ht","holden","홀든","AU","ht","HT 계열","HT",1969,1970,"production","","","family","남호주 주립도서관의 홀든 생산 연혁에 따르면 1969년 5월~1970년 7월 생산. 계열 전체 기간으로 개별 차체의 생산기간은 별도 검증한다.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(("생산 시작","1969년 5월",""),("생산 종료","1970년 7월",""))),
 ("holden-hg","holden","홀든","AU","hg","HG 계열","HG",1970,1971,"production","","","family","남호주 주립도서관의 홀든 생산 연혁에 따르면 1970년 7월~1971년 7월 생산. 계열 전체 기간으로 개별 차체의 생산기간은 별도 검증한다.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(("생산 시작","1970년 7월",""),("생산 종료","1971년 7월",""))),
 ("holden-hq","holden","홀든","AU","hq","HQ 계열","HQ",1971,1974,"production","","","family","남호주 주립도서관의 홀든 생산 연혁에 따르면 1971년 7월~1974년 10월 생산. 계열 전체 기간으로 개별 차체의 생산기간은 별도 검증한다.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(("생산 시작","1971년 7월",""),("생산 종료","1974년 10월",""))),
 ("holden-hj","holden","홀든","AU","hj","HJ 계열","HJ",1974,1976,"production","","","family","남호주 주립도서관의 홀든 생산 연혁에 따르면 1974년 10월~1976년 7월 생산. 계열 전체 기간으로 개별 차체의 생산기간은 별도 검증한다.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(("생산 시작","1974년 10월",""),("생산 종료","1976년 7월",""))),
 ("holden-hx","holden","홀든","AU","hx","HX 계열","HX",1976,1977,"production","","","family","남호주 주립도서관의 홀든 생산 연혁에 따르면 1976년 7월~1977년 10월 생산. 계열 전체 기간으로 개별 차체의 생산기간은 별도 검증한다.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(("생산 시작","1976년 7월",""),("생산 종료","1977년 10월",""))),
 ("holden-hz","holden","홀든","AU","hz","HZ 계열","HZ",1977,1980,"production","","","family","남호주 주립도서관의 홀든 생산 연혁에 따르면 1977년 10월~1980년 4월 생산. 계열 전체 기간으로 개별 차체의 생산기간은 별도 검증한다.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(("생산 시작","1977년 10월",""),("생산 종료","1980년 4월",""))),
 ("holden-wb","holden","홀든","AU","wb","WB 계열","WB",1980,1985,"production","","","family","남호주 주립도서관의 홀든 생산 연혁에 따르면 1980년 4월~1985년 4월 생산. 계열 전체 기간으로 개별 차체의 생산기간은 별도 검증한다.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(("생산 시작","1980년 4월",""),("생산 종료","1985년 4월",""))),
 ("holden-vb","holden","홀든","AU","vb","코모도어 VB 계열","Commodore VB",1978,1980,"production","","","family","남호주 주립도서관의 홀든 생산 연혁에 따르면 1978년 10월~1980년 3월 생산. 계열 전체 기간으로 개별 차체의 생산기간은 별도 검증한다.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(("생산 시작","1978년 10월",""),("생산 종료","1980년 3월",""))),
 ("holden-vc","holden","홀든","AU","vc","코모도어 VC 계열","Commodore VC",1980,1981,"production","","","family","남호주 주립도서관의 홀든 생산 연혁에 따르면 1980년 3월~1981년 10월 생산. 계열 전체 기간으로 개별 차체의 생산기간은 별도 검증한다.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(("생산 시작","1980년 3월",""),("생산 종료","1981년 10월",""))),
 ("holden-vh","holden","홀든","AU","vh","코모도어 VH 계열","Commodore VH",1981,1984,"production","","","family","남호주 주립도서관의 홀든 생산 연혁에 따르면 1981년 10월~1984년 2월 생산. 계열 전체 기간으로 개별 차체의 생산기간은 별도 검증한다.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(("생산 시작","1981년 10월",""),("생산 종료","1984년 2월",""))),
 ("holden-vk","holden","홀든","AU","vk","코모도어 VK 계열","Commodore VK",1984,1986,"production","","","family","남호주 주립도서관의 홀든 생산 연혁에 따르면 1984년 2월~1986년 2월 생산. 계열 전체 기간으로 개별 차체의 생산기간은 별도 검증한다.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(("생산 시작","1984년 2월",""),("생산 종료","1986년 2월",""))),
 ("holden-vl","holden","홀든","AU","vl","코모도어 VL 계열","Commodore VL",1986,1988,"production","","","family","남호주 주립도서관의 홀든 생산 연혁에 따르면 1986년 2월~1988년 8월 생산. 계열 전체 기간으로 개별 차체의 생산기간은 별도 검증한다.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(("생산 시작","1986년 2월",""),("생산 종료","1988년 8월",""))),
 ("holden-vn","holden","홀든","AU","vn","코모도어 VN 계열","Commodore VN",1988,1991,"production","","","family","남호주 주립도서관의 홀든 생산 연혁에 따르면 1988년 8월~1991년 9월 생산. 계열 전체 기간으로 개별 차체의 생산기간은 별도 검증한다.","https://stories.slsa.sa.gov.au/the-holden-collection/model-timeline/",(("생산 시작","1988년 8월",""),("생산 종료","1991년 9월",""))),
 ("dacia-1300","dacia","다치아","RO","1300","1300 계열","1300",1969,1979,"production","","","family","르노 12를 기반으로 제작한 초기 다치아 1300. 제조사 역사에 명시된 1969~1979년 생산 구간. 후속 1310과 구분.","https://www.renaultgroup.com/en/magazine/our-group-news/dacia-1300-the-car-that-put-romania-on-the-open-roads/",()),
 ("dacia-1310","dacia","다치아","RO","1310","1310 계열","1310",1979,2004,"production","","","family","1300의 후속 계보. 전면 등화 및 그릴과 후미등이 변경됐다. 1979~2004년의 전체 계보 기간이며 추가 부분변경은 개별 확인한다. 2006년까지 이어진 파생 상용차는 별도 검증한다.","https://www.renaultgroup.com/en/magazine/our-group-news/dacia-1300-the-car-that-put-romania-on-the-open-roads/",()),
 ("maruti-800-family","marutisuzuki","마루티 스즈키","IN","800","800 계열","Maruti 800",1983,2014,"production","","","family","1983년 12월 인도 생산 개시. 스즈키 공식 역사 보도자료에 따르면 2014년 1월까지 누적 290만 대 이상 생산. 세대 및 부분변경별 기간은 별도 확인.","https://www.globalsuzuki.com/globalnews/2026/1124.html",(("생산량(전체 계보)","290만 이상","대"),)),
 ("tata-indica-family","tata","타타","IN","indica","인디카 계열","Indica",1998,2018,"production","","","family","1998년 출시된 인도 개발 승용차. 제조사 대변인 인용 보도는 2018년 생산 종료를 확인한다. 비스타 등 세대별 기간은 별도 검증한다.","https://www.carwale.com/news/tata-motors-discontinues-indica-and-indigo-models/",()),
 ("hindustan-ambassador-family","hindustan","힌두스탄","IN","ambassador","앰배서더 계열","Ambassador",1957,2014,"production","","","family","1957년 생산을 시작한 모리스 옥스퍼드 기반 승용차. 2014년 5월 생산 중단이 보도됐다. 개별 부분변경은 별도 조사한다.","https://www.bbc.com/news/business-27563784",()),
 ("gaz-m20-family","gaz","가즈","RU","m20","M20 포베다 계열","M-20 Pobeda",1946,1958,"production","","","family","트빌리시 자동차박물관의 포베다 기록에 기재된 1946~1958년 생산 계열. 당시 소련에서 생산됐으며 제조사 국적 분류는 현행 러시아 기준이다.","https://www.tbilisiautomuseum.com/geo/pobeda-gaz-m20/",()),
 ("renault-4-family","renault","르노","FR","4","르노 4 계보","Renault 4",1961,1992,"production","","","family","1961~1992년 29개국에서 생산된 전륜구동 소형차 계보. 개별 차체 및 부분변경 기간은 별도 확인한다.","https://theoriginals.renault.com/ko/renault-4",(("생산량(전체 계보)","8135424","대"),)),
 ("renault-5-first-family","renault","르노","FR","5","르노 5 1세대 계보","Renault 5 (first generation)",1972,1985,"production","","","family","1972년 등장한 첫 르노 5 계보. 제조사 박물관의 R5 TL 자료가 제시한 계열 생산기간은 1972~1985년이며 후속 슈페르생크와 구분한다.","https://theoriginals.renault.com/ko/r5-tl",(("생산량(계열)","5580626","대"),)),
 ("citroen-2cv-family","citroen","시트로엥","FR","2cv","2CV 계보","2 CV",1949,1990,"production","","","family","1948년 파리 모터쇼에서 공개, 1949년 7월 양산 시작. 초기 공랭식 수평대향 2기통 엔진을 사용했다. 생산량에는 소형 밴이 포함된다.","https://www.media.stellantis.com/em-en/citroen/press/historic-iconic-and-popular-the-2-cv-celebrates-its-75th-birthday",(("배기량(초기)","375","cc"),("출력(초기)","9","bhp"),("최고속도(초기)","50","km/h"),("생산량(계열)","5114969","대"))),
 ("peugeot-205-family","peugeot","푸조","FR","205","205 계보","205",1983,1998,"production","","","family","1983년 등장해 1998년 생산 종료된 소형차. 3·5도어 해치백, 카브리올레 및 밴은 별도 차체이며 이 기록은 전체 계보의 기간이다.","https://www.media.stellantis.com/em-en/peugeot/press/the-peugeot-205-is-turning-40-an-alluring-sacred-number",(("생산량(계열)","5278050","대"),)),
 ("peugeot-104-family","peugeot","푸조","FR","104","104 계보","104",1972,1988,"production","","","family","1972~1988년 생산된 소형차 계보. 제조사 연혁에는 약 160만 대 생산이 기록된다.","https://www.media.stellantis.com/de-de/peugeot/press/kleinwagen-von-peugeot-eine-erfolgsgeschichte-die-vor-uber-100-jahren-beginnt",(("생산량(약)","1600000","대"),)),
 ("morris-minor-family","morris","모리스","GB","minor","마이너 계보","Minor",1948,1971,"production","","","family","1948~1971년 생산된 모리스 마이너 계보. 트래블러 왜건은 1953년 도입되어 1971년까지 생산됐으며 세단 종료 시점과 구분한다.","https://www.britishmotormuseum.co.uk/online-collections/details-page?row_id=76417800309",(("생산량(약, 전체 계보)","1600000","대"),)),
 ("morris-mini-mk1","morris","모리스","GB","mini","미니 마이너 Mk I","Mini-Minor Mk I",1959,1967,"production","sedan","2도어 세단","body","알렉 이시고니스가 개발한 초대 미니 마이너. 1959년 8월~1967년 10월 생산.","https://www.bmwgroup-classic.com/en/models/mini-classics/product-description-page.ad-788-1.morris-mini-minor.html",(("출력","34","hp"),)),
 ("morris-mini-mk2","morris","모리스","GB","mini","미니 Mk II","Mini Mk II",1967,1969,"production","sedan","2도어 세단","body","1967년 10월 등장한 Mk II. 850 및 1000 엔진 선택지는 별도 트림으로 세지 않는다.","https://www.bmwgroup-classic.com/en/models/mini-classics/product-description-page.ad-1107-1.morris-mini-1000-mk-ii.html",()),
 ("morris-mini-traveller-mk1","morris","모리스","GB","mini","미니 트래블러 Mk I","Mini-Traveller Mk I",1960,1967,"production","wagon","왜건","body","1960년 9월~1967년 10월 생산된 창문이 달린 왜건형 미니.","https://www.bmwgroup-classic.com/en/models/mini-classics/product-description-page.ad-1079-1.morris-mini-traveller.html",()),
 ("morris-mini-traveller-mk2","morris","모리스","GB","mini","미니 트래블러 Mk II","Mini-Traveller Mk II",1967,1969,"production","wagon","왜건","body","1967년 10월~1969년 11월 생산된 후속 왜건. 998cc 엔진이 사용됐다.","https://www.bmwgroup-classic.com/en/models/mini-classics/product-description-page.ad-1110-1.morris-mini-traveller-mk-ii.html",(("배기량","998","cc"),("출력","39","bhp"))),
 ("mini-1969-saloon","mini","미니","GB","mini","미니 세단 (1969)","Mini Saloon (1969)",1969,1980,"production","sedan","2도어 세단","body","1969년 10월부터 별도 Mini 브랜드로 판매된 세단. 850·1000 엔진은 같은 차체의 선택 사양으로 통합. 1000 생산은 1980년 9월까지.","https://www.bmwgroup-classic.com/en/models/mini-classics/product-description-page.ad-1108-1.mini-1000.html",()),
 ("mini-1969-van","mini","미니","GB","mini","미니 밴 (1969)","Mini Van (1969)",1969,1983,"production","van","밴","body","1969년 10월~1983년 5월 생산된 화물 밴. 850·1000 엔진 선택을 별도 차종으로 세지 않는다.","https://www.bmwgroup-classic.com/en/models/mini-classics/product-description-page.ad-1136-1.mini-van-1000.html",()),
 ("mini-1969-pickup","mini","미니","GB","mini","미니 픽업 (1969)","Mini Pick-up (1969)",1969,1983,"production","pickup","픽업","body","1969년 10월~1983년 5월 생산된 픽업형. 엔진별 트림은 통합했다.","https://www.bmwgroup-classic.com/en/models/mini-classics/product-description-page.ad-1139-1.mini-pick-up-1000.html",()),
 ("fiat-500-d","fiat","피아트","IT","500","500 D","500 D",1960,1965,"production","sedan","2도어 세단","body","1960~1965년 생산된 500 D. 전면에 연료탱크가 있으며 용량은 22L로 확대됐다.","https://www.media.stellantis.com/uk-en/fiat/press/preview-the-new-fiat-500",(("연료탱크","22","L"),)),
 ("fiat-500-f-l","fiat","피아트","IT","500","500 F (L 포함)","500 F (including L)",1965,1972,"production","sedan","2도어 세단","body","1965년 등장한 500 F. 1968년 추가된 고급 사양 L은 별도 트림으로 세지 않는다. 1972년 종료.","https://www.media.stellantis.com/uk-en/fiat/press/preview-the-new-fiat-500",()),
 ("fiat-500-r","fiat","피아트","IT","500","500 R","500 R",1972,1975,"production","sedan","2도어 세단","body","1972~1975년 생산된 초기 500 계보의 마지막 시리즈. 테르미니 이메레세 생산량은 16만 8천 대 이상.","https://www.media.stellantis.com/em-en/heritage-hub-italy/press/heritage-hub-hosts-the-exhibition-the-italy-we-love-welcome-to-the-home-of-the-fiat-500",()),
 ("fiat-600-family","fiat","피아트","IT","600","600 계보","600",1955,1970,"production","","","family","1955년 등장한 대중형 소형차. 제조사 자료에 따르면 미라피오리 공장에서 1955~1970년 2,777,313대 생산.","https://www.media.stellantis.com/uk-en/fiat/press/preview-the-new-fiat-500",(("미라피오리 생산량","2777313","대"),)),
 ("ford-v8-1932","ford","포드","US","v8","V8 (1932)","V-8 (1932)",1932,1932,"production","","","family","1932년 처음 생산된 저가형 V8 엔진 탑재 포드 자동차. 해당 연도의 생산 개시 기록이며 전체 엔진 사용 기간과 구분한다.","https://www.thehenryford.org/collections/explore/sets/detail/henry-ford-post-model-t",()),
 ("ford-v8-1933","ford","포드","US","v8","V8 (1933년 기록)","V-8 (1933)",1933,1933,"recorded","","","family","박물관 소장 자료에 1933년 포드 V8 자동차의 전면이 기록돼 있다. 차체 형식 및 생산기간은 미확정.","https://www.thehenryford.org/collections/explore/artifact/164437",()),
 ("ford-v8-1934","ford","포드","US","v8","V8 (1934년 기록)","V-8 (1934)",1934,1934,"recorded","","","family","1934년 8월 새 포드 V8 자동차의 인도 기록이 남아 있다. 개별 차체의 생산기간을 추정하지 않는다.","https://www.thehenryford.org/collections/explore/artifact/285795",()),
 ("ford-1937-roadster","ford","포드","US","v8","V8 로드스터 (1937)","V-8 Roadster (1937)",1937,1937,"recorded","roadster","로드스터","body","헨리 포드 박물관에 보존된 1937년형 로드스터 광고 자료. 판매 라인업 기록으로 연간 생산량은 미확정.","https://www.thehenryford.org/collections/explore/artifact/17188",()),
 ("ford-1940-tudor","ford","포드","US","v8","V8 튜더 (1940)","V-8 Tudor (1940)",1940,1940,"recorded","sedan","2도어 세단","body","1940년형 포드 V8 스탠더드 튜더의 박물관 기록. 해당 모델의 연도 기록으로 생산기간 전체는 미확정.","https://www.thehenryford.org/collections/explore/artifact/42424",()),
 ("ford-f1-1948","ford","포드","US","f1","F-1 픽업 (1948)","F-1 Pickup (1948)",1948,1948,"introduction","pickup","픽업","body","1948년 출시된 F시리즈의 첫 반톤 픽업. 전후 처음으로 새로 설계된 포드 트럭.","https://www.thehenryford.org/collections/explore/artifact/271123",()),
 ("hyundai-pony-family","hyundai","현대","KR","pony","포니·포니2 계보","Pony / Pony II",1975,1990,"production","","","family","현대 공식 모델 연혁의 포니 계보 기간. 1975년 12월 첫 세단, 1976년 픽업, 1977년 왜건, 1980년 3도어 해치백, 1982년 포니2가 출시됐다. 개별 차체의 종료연도가 아니라 계보 전체 기간이며, 세부 형식이 확인된 연도에는 해당 형식을 우선한다.","https://www.hyundai.com/worldwide/ko/footer/corporate/vehicle-history/1970/pony",(("설계자","조르제토 주지아로",""),)),
 ("hyundai-stellar-family","hyundai","현대","KR","stellar","스텔라 계보","Stellar",1983,1997,"production","","","family","1983년 출시된 독자 모델 중형 세단 계보. 현대 공식 모델 연혁의 전체 기간이며 각 부분변경 및 시장별 판매기간은 별도 확인 대상이다.","https://www.hyundai.com/worldwide/ko/footer/corporate/vehicle-history/1980/stellar",(("설계자","조르제토 주지아로",""),)),
 ("hyundai-pony-excel-family","hyundai","현대","KR","ponyexcel","포니 엑셀 계보","Pony Excel",1985,1989,"production","","","family","1985년 해외 시장을 겨냥해 등장한 포니 후속 전륜구동 모델 계보. 1986년 미국 시장 출시. 각 차체 및 판매명은 별도 자료로 구분한다.","https://www.hyundai.com/worldwide/ko/footer/corporate/vehicle-history/1980/pony-excel",()),
 ("skoda-octavia1959-saloon","skoda","스코다","CZ","octavia","옥타비아 1959년형 세단","Octavia Saloon (1959)",1959,1964,"production","sedan","2도어 세단","body","1959년 1월 생산을 시작한 초대 옥타비아. 1964년 4월 11일 2도어 세단 생산이 종료됐다. 1996년 부활한 동명 차종과 구분한다.","https://www.skoda-storyboard.com/en/press-kits/skoda-octavia-press-kit/history-60-years-of-the-skoda-octavia/",(("배기량(기본형)","1100","cc"),("출력(기본형)","40","PS"),("변속기","4단 수동",""),("최고속도","110","km/h"),("연료소비량","7.7","L/100km"))),
 ("skoda-octavia1961-combi","skoda","스코다","CZ","octavia","옥타비아 콤비 (1961)","Octavia Combi (1961)",1961,1971,"production","wagon","왜건","body","1960년 공개 후 1961년 양산. 크바시니 공장에서 1971년 12월 21일 마지막 차량 생산. 1961~1971년 54,100대 생산.","https://www.skoda-storyboard.com/en/press-releases/the-perfect-everyday-companion-25-years-of-the-skoda-octavia-combi/",(("생산량","54100","대"),)),
 ("skoda-1000mb","skoda","스코다","CZ","1000mb","1000 MB","1000 MB",1964,1969,"production","sedan","세단","body","후방 엔진과 일체형 차체를 채택한 양산 승용차. 초기 출력 37마력, 1966년 43마력으로 향상.","https://www.skoda-storyboard.com/en/press-releases/skoda-1000-mb-1964-1969-the-revolutionary-change-of-concept/",(("배기량","1000","cc"),("출력(초기)","37","hp"),("중량","755","kg"),("전장","4170","mm"),("전폭","1620","mm"),("전고","1390","mm"),("최고속도","120","km/h"))),
 ("skoda-110r","skoda","스코다","CZ","110r","110 R 쿠페","110 R Coupé",1970,1980,"production","coupe","쿠페","body","1970~1980년 생산된 후방 엔진 스포츠 쿠페. 130 RS 경주차의 기반이 된 모델이다.","https://www.skoda-storyboard.com/en/press-kits/classic-days-2025/skoda-110-r-coupe/",()),
 ("skoda-favorit-family","skoda","스코다","CZ","favorit","파보리트 계보","Favorit",1987,1994,"production","","","family","1987년 공개된 전륜구동 계보. 제조사 공식 모델 역사에 제시된 1987~1994년 범위를 적용하며, 후속 및 파생형은 별도 검증한다.","https://www.skoda-storyboard.com/en/press-releases/skoda-favorit-1987-1994-the-dawn-of-the-modern-era/",()),
 ("skoda-felicia1994-hatch","skoda","스코다","CZ","felicia","펠리치아 해치백 (1994)","Felicia Hatchback (1994)",1994,2001,"production","hatchback","해치백","body","파보리트 후속으로 1994년 10월 양산 시작. 제조사 차체별 통계의 해치백 915,843대.","https://www.skoda-storyboard.com/en/press-releases/anniversary-25-years-of-the-skoda-felicia/",(("생산량","915843","대"),("기본 엔진 배기량","1289","cc"))),
 ("skoda-felicia1995-combi","skoda","스코다","CZ","felicia","펠리치아 콤비 (1995)","Felicia Combi (1995)",1995,2001,"production","wagon","왜건","body","1995년 추가된 왜건. 제조사 차체별 생산량 351,905대.","https://www.skoda-storyboard.com/en/press-releases/anniversary-25-years-of-the-skoda-felicia/",(("생산량","351905","대"),)),
 ("skoda-felicia1995-pickup","skoda","스코다","CZ","felicia","펠리치아 픽업 (1995)","Felicia Pickup (1995)",1995,2001,"production","pickup","픽업","body","1995년 8월 크바시니에서 생산을 시작한 픽업. 제조사 통계 124,565대.","https://www.skoda-storyboard.com/en/press-releases/anniversary-25-years-of-the-skoda-felicia/",(("생산량","124565","대"),)),
 ("daf-600","daf","DAF","NL","600","600","600",1959,1963,"production","","","family","1958년 공개, 1959년 양산 시작. 벨트식 무단변속기 Variomatic을 적용한 초기 DAF 승용차. 클럽 연혁의 1958년은 공개연도로 별도 구분한다.","https://www.autoweek.nl/autonieuws/artikel/achtergrond-60-jaar-daf-600/",(("변속기","Variomatic 무단변속기",""),)),
 ("daf-750","daf","DAF","NL","750","750","750",1961,1963,"production","","","family","DAF 전문 클럽 연혁에 기록된 A-body 계보. 공랭식 2기통 계열과 Variomatic 변속기를 사용했다.","https://www.classic-daf.nl/modellen/",()),
 ("daf-daffodil30","daf","DAF","NL","daffodil30","다포딜 30","Daffodil 30",1961,1963,"production","","","family","DAF A-body의 다포딜 30. 이후 31·32와 구분되는 계보.","https://www.classic-daf.nl/modellen/",()),
 ("daf-daffodil31","daf","DAF","NL","daffodil31","다포딜 31","Daffodil 31",1963,1965,"production","","","family","1963~1965년형 다포딜 31 계보. 다포딜 30·32와 구분.","https://www.classic-daf.nl/modellen/",()),
 ("daf-daffodil32","daf","DAF","NL","daffodil32","다포딜 32","Daffodil 32",1965,1967,"production","","","family","1965~1967년형 다포딜 32 계보.","https://www.classic-daf.nl/modellen/",()),
 ("daf-33","daf","DAF","NL","33","33","33",1967,1974,"production","","","family","A-body 계열의 후속 소형 승용차. DAF 전문 클럽과 AutoWeek의 생산 종료 기록은 1974년이다.","https://www.classic-daf.nl/modellen/",()),
 ("bmw-303-sedan","bmw","BMW","DE","303","303 세단","303 Sedan",1933,1934,"production","sedan","세단","body","BMW 최초의 자체 개발 직렬 6기통 엔진을 탑재한 세단. 1933년 5월부터 1934년 5월까지 1,655대가 생산됐다.","https://www.bmwgroup-classic.com/en/models/bmw-classics/product-description-page.ad-274-2.bmw-303-sedan.html",(("엔진","직렬 6기통",""),("배기량","1182","cc"),("출력","30","hp"),("최대출력 회전수","4000","rpm"),("최고속도","90","km/h"),("판매가격","3600","RM"),("중량","820","kg"),("연료소비량","약 10","L/100km"),("생산량","1655","대"))),
 ("bmw-303-rolltop","bmw","BMW","DE","303","303 롤톱 세단","303 Roll-top Sedan",1933,1934,"production","rolltop","개폐식 지붕 세단","body","개폐식 지붕을 갖춘 세단. 1933년 6월부터 1934년 1월까지 생산됐으며 직렬 6기통 엔진을 사용했다.","https://www.bmwgroup-classic.com/en/models/bmw-classics/product-description-page.ad-2739-2.bmw-303-roll-top-sedan.html",(("엔진","직렬 6기통",""),("배기량","1182","cc"),("출력","30","hp"),("최대출력 회전수","4000","rpm"),("최고속도","90","km/h"),("판매가격","3735","RM"),("연료소비량","10","L/100km"))),
 ("bmw-303-touring","bmw","BMW","DE","303","303 투어링","303 Touring Car",1933,1934,"production","touring","투어링","body","1933년 8월부터 1934년 2월까지 공장 생산량은 2대였다. 접이식 앞좌석과 넓은 실내 공간을 갖췄다.","https://www.bmwgroup-classic.com/en/models/bmw-classics/product-description-page.ad-1583-2.bmw-303-touring-car.html",(("엔진","직렬 6기통",""),("배기량","1182","cc"),("출력","30","hp"),("최대출력 회전수","4000","rpm"),("최고속도","90","km/h"),("판매가격","4100","RM"),("생산량","2","대"),("승차인원","4","명"))),
 ("bmw-303-convertible4","bmw","BMW","DE","303","303 4인승 컨버터블","303 Convertible 4-seater",1933,1934,"production","convertible","4인승 컨버터블","body","1933년 4월부터 1934년 4월까지 542대가 생산된 4인승 개방형 모델.","https://www.bmwgroup-classic.com/en/models/bmw-classics/product-description-page.ad-275-2.bmw-303-convertible-4-seater.html",(("엔진","직렬 6기통",""),("배기량","1182","cc"),("출력","30","hp"),("최대출력 회전수","4000","rpm"),("최고속도","90","km/h"),("판매가격","4400","RM"),("생산량","542","대"),("승차인원","4","명"))),
 ("bmw-303-convertible2","bmw","BMW","DE","303","303 2인승 컨버터블","303 Convertible 2-seater",1933,1933,"production","roadster","2인승 컨버터블","body","드레스덴의 글레저(Gläser)가 차체를 설계·제작했으며 1933년 5월부터 11월까지 27대가 생산됐다.","https://www.bmwgroup-classic.com/en/models/bmw-classics/product-description-page.ad-2766-1.bmw-303-convertible-2-seater.html",(("엔진","직렬 6기통",""),("배기량","1182","cc"),("출력","30","hp"),("최대출력 회전수","4000","rpm"),("최고속도","90","km/h"),("판매가격","4600","RM"),("생산량","27","대"),("승차인원","2","명"))),
 ("volvo-pv6502","volvo","볼보","SE","pv6502","PV651·PV652 계보","PV650-2 (PV651 / PV652)",1929,1933,"production","","","family","1929년 볼보의 첫 직렬 6기통 DB 엔진이 등장했고 PV651 및 후속 PV652에 사용됐다. 공식 1929~1933년은 PV650-2 계열의 기간으로, 개별 형식의 생산 시작·종료연도를 뜻하지 않는다.","https://www.volvocars.com/us/cars/legacy-models/pv651/",(("엔진(DB 초기형)","직렬 6기통",""),("배기량(DB 초기형)","3010","cc"),("출력(DB 초기형)","55","bhp"),("최대출력 회전수(DB 초기형)","3000","rpm"),("제조사 기록 계열 생산량","2382","대"))),
 # key, maker key, Korean maker, country, model root, Korean model, raw name,
 # start, end, basis, body, Korean body, scope, history, source, specs
 ("volvo-ov4","volvo","볼보","SE","ov4","ÖV4","ÖV4",1927,1929,"production","","","family","1927년 4월 14일 룬드뷔 공장에서 첫 양산차 출고. 개방형 투어러 및 섀시 등 총 275대(개방형 투어러 205대).","https://www.volvocars.com/us/cars/legacy-models/ov4/",(("배기량","1944","cc"),("출력","28","bhp"),("생산량(계열 전체)","275","대"))),
 ("volvo-pv4","volvo","볼보","SE","pv4","PV4","PV4",1927,1929,"production","sedan","세단","body","1927년 여름 등장한 볼보 최초의 세단. 1928년 스페셜형이 도입됐다. 목재 프레임에 인조가죽을 씌운 차체를 사용했다.","https://www.volvocars.com/us/cars/legacy-models/pv4/",(("배기량","1944","cc"),("출력","28","bhp"),("변속기","3단 수동",""),("생산량(PV4 계열)","694","대"))),
 ("volvo-pv36","volvo","볼보","SE","pv36","PV36 카리오카","PV36 Carioca",1935,1938,"production","sedan","세단","body","1935년 도입한 유선형 강철 차체의 6인승 세단. 세단 500대와 별도 특장용 섀시 1대가 생산됐다.","https://www.volvocars.com/us/cars/legacy-models/pv36-carioca/",(("배기량","3670","cc"),("출력","80","bhp"),("축거","2946.4","mm"),("변속기","3단 수동",""),("세단 생산량","500","대"),("최고속도","약 121","km/h"))),
 ("volvo-pv444","volvo","볼보","SE","pv444","PV444","PV444",1946,1958,"production","sedan","2도어 세단","body","1944년 9월 스톡홀름에서 공개된 소형 승용차. 1946년부터 생산됐고 1958년 PV544로 이어졌다. 일체형 차체와 접합 유리를 적용했다.","https://www.volvocars.com/us/cars/legacy-models/pv444/",(("배기량(사양별)","1414 또는 1583","cc"),("변속기","3단 수동",""),("축거","2590.8","mm"),("공개 당시 가격","4800","SEK"),("생산량(PV444 계열)","196005","대"))),
 ("volvo-pv544","volvo","볼보","SE","pv544","PV544","PV544",1958,1965,"production","sedan","2도어 세단","body","1958년 8월 PV444의 후속으로 등장. 넓은 앞뒤 유리와 패딩 대시보드를 적용했으며 1961년 B18 엔진과 12V 전기 계통을 도입했다.","https://www.volvocars.com/us/cars/legacy-models/pv544/",(("배기량(사양별)","1583 또는 1778","cc"),("변속기","3단 또는 4단 수동",""),("생산량(PV544 계열)","243990","대"))),
 ("volvo-pv60","volvo","볼보","SE","pv60","PV60","PV60",1946,1950,"production","sedan","세단","body","전후 생산된 대형 6기통 승용차. PV61 특장용 섀시와 구분하며 계열 전체 생산량은 3006대다.","https://www.volvocars.com/us/media/press-releases/C3471A3ABF21951F/",(("배기량","3670","cc"),("출력","90","bhp"),("축거","2850","mm"),("변속기","3단 수동 및 오버드라이브",""),("생산량(PV60·61 계열)","3006","대"))),
 ('bmw-da2-sedan','bmw','BMW','DE','315psda2','3/15 PS DA 2 세단','3/15 PS DA 2 Sedan',1929,1930,'production','sedan','세단','body',
  '강철 차체의 초기 BMW 승용차. 공식 생산기간은 1929년 3월~1930년 11월이다.',
  'https://www.bmwgroup-classic.com/en/models/bmw-classics/product-description-page.ad-254-2.bmw-3-15-ps-da-2-sedan.html',(('배기량','748.75','cc'),('출력','15','bhp'),('최고속도','75','km/h'),('가격','2475','RM'))),
 ('bmw-da2-tourer','bmw','BMW','DE','315psda2','3/15 PS DA 2 투어러','3/15 PS DA 2 Tourer',1929,1931,'production','touring','투어러','body',
  '오스틴 세븐 기반으로 개발된 초기 BMW 모델의 개방형 투어러. 1929년 3월~1931년 1월 생산.',
  'https://www.bmwgroup-classic.com/en/models/bmw-classics/product-description-page.ad-258-2.bmw-3-15-ps-da-2-tourer.html',(('배기량','748.75','cc'),('출력','15','bhp'),('최고속도','75','km/h'),('가격','2175','RM'))),
 ('bmw-da2-two-seater','bmw','BMW','DE','315psda2','3/15 PS DA 2 오픈 2인승','3/15 PS DA 2 Open-top Two-seater',1929,1932,'production','roadster','오픈 2인승','body',
  '가벼운 목재·강철 구조를 사용한 2인승 개방형 승용차. 1929년 5월~1932년 3월 생산.',
  'https://www.bmwgroup-classic.com/en/models/bmw-classics/product-description-page.ad-257-1.bmw-3-15-ps-da-2-open-top-two-seater.html',(('배기량','748.75','cc'),('출력','15','bhp'),('최고속도','75','km/h'),('가격','2175','RM'),('승차인원','2','명'))),
 ('bmw-da2-van','bmw','BMW','DE','315psda2','3/15 PS DA 2 배달 밴','3/15 PS DA 2 Express Delivery Van',1929,1932,'production','van','밴','body',
  'DA 2 계열의 화물 운송용 차체. 제조사 생산기록은 1929년 5월~1932년 2월이다.',
  'https://www.bmwgroup-classic.com/en/models/bmw-classics/product-description-page.ad-255-2.bmw-3-15-ps-da-2-express-delivery-van.html',()),
 ('citroen-5hp','citroen','시트로엥','FR','5hp','5 HP 타입 C','5 HP Type C',1922,1926,'production','','','family',
  '1922년 등장한 소형차로 2인승·3인승 형식이 있었다. 제조사 기록에 따르면 1926년까지 80,759대가 생산됐다.',
  'https://www.media.stellantis.com/ch-fr/citroen/press/centenaire-de-citroen-la-5-hp-democratise-l-automobile-dans-les-annees-1920',(('배기량','856','cc'),('최고속도','60','km/h'),('생산량','80759','대'))),
 ('renault-kj-intro','renault','르노','FR','kj','6CV 타입 KJ','6CV Type KJ',1922,1922,'introduction','','','family',
  '1922년 공개된 소형 6CV 계열. 1924년 공개된 NN의 선행 모델이다. 전체 생산 종료연도는 별도 확인 대상이다.',
  'https://theoriginals.renault.com/en/type-nn',()),
 ('ford-model-a','ford','포드','US','modela','모델 A','Model A',1927,1931,'production','','','family',
  '1927년 말 생산을 시작한 모델 T 후속 승용차. 1928년형과 생산 개시를 구분한다.',
  'https://www.thehenryford.org/collections/explore/artifact/236623',()),
 ('austin-seven','austin','오스틴','GB','seven','세븐','Seven',1922,1939,'production','','','family',
  '1922년 롱브리지에서 생산을 시작한 소형차 계보. 1939년 종료됐다. 개별 차체 생산기간은 별도 확인 대상이다.',
  'https://www.londonmuseum.org.uk/collections/v/object-721192/car-motor-car/',()),
 ('citroen-type-a','citroen','시트로엥','FR','typea','10 HP 타입 A','10 HP Type A',1919,1921,'production','','','family',
  '1919년 등장한 시트로엥의 초기 양산차 계보. B2와 구분한다.',
  'https://www.citroenorigins.com/en/cars/10-hp-type',()),
 ('renault-type-nn','renault','르노','FR','nn','타입 NN','Type NN',1924,1929,'production','','','family',
  '1924년 파리 모터쇼에서 공개된 6CV 계열의 후속 모델. 1929년까지 생산됐다.',
  'https://theoriginals.renault.com/en/type-nn',()),
 ('toyoda-aa','toyota','토요타','JP','aa','AA형 승용차','Model AA',1936,1942,'production','sedan','세단','body',
  '토요타 최초의 양산 승용차. 제조사 기록에 따르면 1936년 공개됐고 1942년까지 1,404대가 생산됐다.',
  'https://www.toyota-global.com/company/history_of_toyota/75years/vehicle_lineage/car/id60011174/',(('생산량','1404','대'),('초기 판매가(나고야)','3350','엔'))),
 ('ford-model-t','ford','포드','US','modelt','모델 T','Model T',1908,1927,'production','','','family',
  '1908년 판매를 시작한 포드의 대량생산 자동차. 1927년 생산 종료까지 2단 유성기어 변속기를 사용했다.',
  _FORD_SOURCE, (('변속기','2단 유성기어',''),)),
 ('detroit-model90-1922','detroitelectric','디트로이트 일렉트릭','US','model90','모델 90 쿠페','Model 90 Coupe',1922,1922,'manufacture','coupe','쿠페','body',
  '1922년 디트로이트에서 제작된 4인승 전기자동차. 박물관 소장차의 제작연도이며 모델 전체 생산기간은 미확정이다.',
  _THF+'artifact/237667',(('동력','전기',''),('승차인원','4','명'),('전장','4038.6','mm'),('전폭','1651','mm'),('전고','1803.4','mm'),('축거','2540','mm'),('1회 충전 주행거리','약 113~161','km'),('최고속도','약 40','km/h'))),
 ('lincoln-touring-1922','lincoln','링컨','US','modell','모델 L 투어링','Model L Touring Car',1922,1922,'recorded','touring','투어링','body',
  '1922년 링컨 투어링 차량의 역사 기록. 포드는 같은 해 링컨을 인수했다. 해당 자료로 전체 생산기간을 확정하지 않는다.',
  _THF+'artifact/40237',()),
 ('essex-coach-1922','essex','에식스','US','coach','코치','Coach',1922,1922,'introduction','sedan','폐쇄형 차체','body',
  '1922년 등장한 폐쇄형 차체의 코치. 당시 개방형 투어링 자동차에 비해 실용적인 실내를 제공했다.',
  _THF+'sets/detail/vehicle-viewer',()),
 ('peugeot-201','peugeot','푸조','FR','201','201','201',1929,1937,'production','','','family',
  '푸조의 201은 1929년 등장했으며 1930년대 소형차 계보를 형성했다. 앞바퀴 독립 현가를 적용한 형식이 있었다.',
  _PUG_SOURCE,()),
 ('peugeot-202','peugeot','푸조','FR','202','202','202',1938,1949,'production','','','family',
  '1938년 등장한 푸조의 유선형 소형차. 전쟁기 생산 중단 기록이 있으며 1945년 소량 생산 뒤 재개됐다. 자료별 종료연도는 1948~1949년으로 다르다.',
  'https://laventure-association.com/en/modele/202/',()),
 ('peugeot-203','peugeot','푸조','FR','203','203','203',1948,1960,'production','','','family',
  '1948년 등장한 푸조의 일체형 차체 자동차. 개별 차체와 파생형의 생산기간은 별도 자료로 구분한다.',
  _PUG_SOURCE,()),
 ('peugeot-204','peugeot','푸조','FR','204','204','204',1965,1976,'production','','','family',
  '1965년 출시되어 1976년까지 생산된 푸조의 소형차 계보. 차체별 세부 생산기간은 미확정이다.',
  'https://www.media.stellantis.com/em-en/peugeot/press/peugeot-quadruple-anniversaries-recognised-in-may',()),
)
# The 202's known wartime interruption must not be filled merely from family endpoints.
_GAP_EXCLUSIONS={'peugeot-202':frozenset((1943,1944)), 'anadol-bocek':frozenset((1976,))}
_GAP_BY_ID={r[0]:r for r in _GAP_RULES}
_PRE_GAP_APPLY=apply_timeline
_PRE_GAP_VEHICLE=timeline_vehicle
_PRE_GAP_DETAILS=timeline_details
_PRE_GAP_LABEL=dated_label

def _gap_card(rule):
    key,brand,maker,country,root,ko,raw,start,end,basis,body,body_ko,scope,history,url,specs=rule
    vid='AVTIMELINE-'+key
    return {'vehicle_id':vid,'maker_key':brand,'maker_ko':maker,'origin_code':country,
            'model_ko':ko,'raw_model':raw,'year':start,'year_kind':basis,'source_kind':'historical',
            'av_root':root,'av_group':vid,'av_body':body,'kept_gen':'','kept_face':'',
            'first_year':start,'last_year':end,'known_year_count':end-start+1-len(_GAP_EXCLUSIONS.get(key,())),
            'body_label':body_ko,'version_label':'','verified_timeline':True,
            'linked_record_count':1,'gap_scope':scope,'gap_rule':key}

def _gap_match(card,other):
    if card['maker_key']!=other.get('maker_key') or card['origin_code']!=other.get('origin_code'):
        return False
    root=norm(card['av_root'])
    aliases={root,norm(card['raw_model']),norm(card['model_ko'])}
    if card.get('gap_rule','').startswith('toyota-landcruiser-'):
        suffix=card['gap_rule'].rsplit('-',1)[-1]
        for prefix in ('landcruiser','랜드크루저','landcruiserprado','랜드크루저프라도','prado','프라도'):
            aliases.update((norm(prefix+suffix),norm(prefix+suffix+'series'),norm(prefix+suffix+'시리즈'),norm(prefix+'j'+suffix)))
        if suffix=='50':aliases.update(('landcruiser55','landcruiser55series','랜드크루저55','ランドクルーザー55'))
        if suffix=='bj':aliases.update(('toyotabj','bj','토요타bj'))
    names={norm(other.get(k)) for k in ('av_root','raw_model','model_ko')}
    names |= {n[len(p):] for n in tuple(names) for p in (norm(card['maker_key']),norm(card['maker_ko'])) if p and n.startswith(p)}
    if not aliases & names:return False
    # Independently documented versions remain distinct at transition years.
    if card.get('gap_rule') and other.get('gap_rule'):
        return card['gap_rule']==other['gap_rule']
    if card['gap_scope']=='family':
        if card.get('gap_rule')=='renault-5-first-family':
            version=norm(str(other.get('kept_gen') or '')+' '+str(other.get('raw_model') or ''))
            if any(x in version for x in ('gen2','supercinq','superfive','슈페르생크')):return False
        return True
    # A documented coupe or touring body may not disappear into a different body.
    if other.get('av_body') and card['av_body'] and other['av_body']!=card['av_body']:
        return False
    if norm(card['raw_model']) in names or norm(card['model_ko']) in names:return True
    return other.get('av_body')==card['av_body'] and bool(card['av_body'])

def apply_timeline(rows,query,year,strict=False):
    result=_PRE_GAP_APPLY(rows,query,year,strict)
    if strict or year is None:return result
    for rule in _GAP_RULES:
        card=_gap_card(rule)
        if not card['first_year']<=year<=card['last_year'] or year in _GAP_EXCLUSIONS.get(rule[0],()):continue
        terms=(card['maker_key'],card['maker_ko'],card['raw_model'],card['model_ko'])
        brands=terms[:2];models=terms[2:]
        searchable={norm(x) for x in terms}
        searchable.update(norm(brand+' '+model) for brand in brands for model in models)
        q=norm(query)
        if q and not any(q in name for name in searchable):continue
        if any(_gap_match(card,r) for r in result):continue
        card['year']=year
        result.append(card)
    return result

def timeline_vehicle(vid):
    rule=_GAP_BY_ID.get(str(vid).removeprefix('AVTIMELINE-')) if str(vid).startswith('AVTIMELINE-') else None
    return _gap_card(rule) if rule else _PRE_GAP_VEHICLE(vid)

def dated_label(record):
    if not record.get('gap_rule'):return _PRE_GAP_LABEL(record)
    a,b=record['first_year'],record['last_year']
    kind=record['year_kind']
    if kind=='sale':return year_ranges_label(y for y in range(a,b+1) if y not in _GAP_EXCLUSIONS.get(record.get('gap_rule'),()))+' 판매 계보'
    if a==b:return f'{a}년 '+{'manufacture':'제작 확인','recorded':'차량 기록','introduction':'출시 기록','production':'생산 확인'}.get(kind,'기록')
    if kind!='production':return year_ranges_label(range(a,b+1))+' '+{'manufacture':'제작 확인','recorded':'차량 기록','introduction':'출시 기록'}.get(kind,'연도 기록')
    excluded=_GAP_EXCLUSIONS.get(record.get('gap_rule'),())
    if excluded:return year_ranges_label(y for y in range(a,b+1) if y not in excluded)+' 생산 계보'
    return f'{a}~{b}년 생산 계보'

def timeline_details(vid):
    rule=_GAP_BY_ID.get(str(vid).removeprefix('AVTIMELINE-')) if str(vid).startswith('AVTIMELINE-') else None
    if not rule:return _PRE_GAP_DETAILS(vid)
    c=_gap_card(rule)
    specs=[{'label_ko':k,'value':v,'unit':u} for k,v,u in rule[15]]
    specs.insert(0,{'label_ko':'연도 근거','value':dated_label(c),'unit':''})
    source_label='전문 독립 자동차 아카이브' if 'saabmuseum.com' in rule[14] else '차량 역사·제원 근거 자료'
    sources=[{'url':rule[14],'label_ko':source_label}]
    if rule[0] in ('perodua-viva-family','perodua-myvi-gen2-pre','perodua-myvi-gen2-fl'):sources.append({'url':'https://www.perodua.com.my/articles/perodua-gives-commitment-to-continue-parts-supply-for-previous-myvi-model','label_ko':'제조사 공식 생산기간 확인'})
    if rule[0]=='steyr-baby-50-55':sources.append({'url':'https://austria-forum.org/af/Wissenssammlungen/Briefmarken/2018/Steyr_Typ_50_Baby','label_ko':'오스트리아 우정청 역사 자료'})
    if rule[1]=='trabant':sources.append({'url':"https://www.archiv.sachsen.de/archiv/bestand.jsp?bestandid=31076&oid=09.09&syg_id=131023",'label_ko':'작센 주립문서보관소 생산 기록'})
    if rule[0].startswith('awz-p70-'):sources.append({'url':"https://www.archiv.sachsen.de/archiv/bestand.jsp?bestandid=31076&oid=9.9&syg_id=88083",'label_ko':'작센 주립문서보관소 생산 기록'})
    if rule[0].startswith('trabant-11-'):sources.append({'url':"https://www.ddr-museum.de/de/blog/archive/ein-trabi-kommt-die-sammlung",'label_ko':'동독 박물관 차체 기록'})
    if rule[1]=='saab':sources.append({'url':'https://saabcarmuseum.se/en/saabs-historia/','label_ko':'Saab Car Museum 공식 연혁'})
    if rule[0]=='ford-model-a':sources.append({'url':_THF+'artifact/21184','label_ko':'모델 A 엔진 및 1928~1931년형 자료'})
    if rule[0]=='ford-model-t':sources.append({'url':_THF+'artifact/88714','label_ko':'모델 T 변속기 자료'})
    if rule[0]=='peugeot-202':sources.append({'url':'https://www.lanemotormuseum.org/collection/cars/item/peugeot-202-berline/','label_ko':'전쟁기 중단 및 생산기간'})
    return {'history_ko':rule[13], 'specifications':specs,'sources':sources}

# Previously collected Phase 3 family-history evidence. These are factual
# summaries, not production ranges or evidence for an individual generation.
_ST='https://www.media.stellantis.com/'
_HON='https://global.honda/en/'
_SUB='https://www.subaru.co.jp/en/ir/library/pdf/Ir/Ir2022e_05.pdf#page=2'
_PEUGEOT_HISTORY=_ST+'em-en/peugeot/press/from-the-301-to-the-new-308-10-generations-of-the-most-comprehensive-series-in-the-history-of-peugeot'
_FAMILY_HISTORY=(
 ('honda',('crv',),'1995년 일본에서 출시된 CR-V는 승용차에 가까운 주행 특성과 실내 공간을 결합한 SUV 계보이다.',_HON+'CR-V30th/'),
 ('honda',('fit','jazz','fitjazz'),'2001년 등장한 피트는 일부 시장에서 재즈라는 이름으로 판매된 소형차 계보이다.',_HON+'about/history-digest/2000/'),
 ('honda',('nsx',),'1990년 처음 출시된 미드십 스포츠카 계보이다.',_HON+'newsroom/news/2003/c030827a-eng.html'),
 ('honda',('s2000',),'1999년 출시된 2인승 후륜구동 오픈형 스포츠카이다.',_HON+'about/history-digest/75years-history/chapter2/section1_2/page2.html'),
 ('honda',('insight',),'1999년 처음 출시된 혼다의 하이브리드 자동차 계보이다.',_HON+'about/history-digest/75years-history/chapter2/section1_2/page2.html'),
 ('opel',('astra',),'1991년 카데트의 후속으로 등장한 준중형차이며 2021년 공개된 6세대에서 플러그인 하이브리드가 도입됐다.',_ST+'em-en/opel/press/30-years-opel-astra-compact-bestseller-and-ambassador-of-change'),
 ('opel',('corsa',),'1982년 처음 등장한 소형차 계보이다.',_ST+'em-en/opel/press/40-years-in-the-spotlight-the-opel-corsa-becomes-a-fashion-icon'),
 ('opel',('vectra',),'1990년 독일 아이제나흐 공장에서 A형 생산이 시작됐다. 이 날짜는 해당 공장에 한정된다.',_ST+'em-en/opel/press/very-special-anniversary-30-years-opel-from-eisenach'),
 ('opel',('zafira',),'1999년 등장한 A형은 바닥에 접을 수 있는 Flex7 방식의 좌석 구성을 채택했다.',_ST+'em-en/opel/press/serial-success-new-opel-astra-wins-golden-steering-wheel-2022'),
 ('vauxhall',('astra',),'복스홀 아스트라 계보는 1980년 등장했다. 오펠 아스트라의 시작 시기와 구분한다.',_ST+'uk-en/vauxhall/press/vauxhall-astra-astra-sports-tourer-press-information'),
 ('peugeot',('3008',),'2009년 첫 세대가 출시됐고 2016년에 후속 세대가 공개됐다.',_ST+'em-en/peugeot/press/new-peugeot-3008-advanced-suv'),
 ('peugeot',('306',),'1993년 등장한 306은 309와 205 상위 모델을 대체했다. 이후 여러 차체 형식이 추가됐다.',_PEUGEOT_HISTORY),
 ('peugeot',('307',),'2001년 출시됐으며 2002년 유럽 올해의 차로 선정됐다.',_PEUGEOT_HISTORY),
 ('peugeot',('308',),'2007년 등장했으며 2013년과 2021년에 후속 세대가 출시됐다.',_PEUGEOT_HISTORY),
 ('peugeot',('309',),'1987년 3도어가 추가됐고 1994년에 판매 역사가 종료됐다.',_PEUGEOT_HISTORY),
 ('subaru',('exiga',),'2008년 출시된 미니밴 계보이다.',_SUB),
 ('subaru',('brz',),'2012년 출시된 스포츠 쿠페 계보이다.',_SUB),
 ('subaru',('levorg',),'2014년 출시된 왜건 계보이다.',_SUB),
 ('subaru',('ascent',),'2018년 북미 시장에 출시된 모델 계보이다.',_SUB),
 ('subaru',('solterra',),'2022년 출시된 전기자동차 계보이다.',_SUB),
)
_FAMILY_LOOKUP={(brand,key):(description,url) for brand,keys,description,url in _FAMILY_HISTORY for key in keys}

# Phase 3 cumulative evidence: exact marque and family aliases only.
# Family narratives do not change the year, generation, body or specification of any record.
_PHASE3_HISTORY_ADDITIONS = (
    ("bmw",("3series","3시리즈",),"BMW 3시리즈는 1975년 7월 02시리즈의 후속으로 공개됐다. 초대 모델은 운전자 중심 계기판을 채택했고 1977년 6기통 모델이 공개됐다.","https://www.bmwgroup-classic.com/en/models/bmw-classics/product-description-page.ad-2-1.bmw-3-series-e21.html"),
    ("toyota",("yaris","vitz","야리스","비츠",),"야리스는 1999년 등장한 소형차로 작은 차체와 넓은 실내를 함께 추구했다. 2019년 공개된 신형에는 GA-B 플랫폼이 도입됐다.","https://global.toyota/en/newsroom/toyota/29933748.html"),
    ("toyota",("prius","프리우스",),"프리우스는 1997년 양산 하이브리드 승용차로 등장했으며 2003년 2세대에 THS II가 적용됐다.","https://global.toyota/en/detail/217527/"),
    ("toyota",("priusphv","priuspluginhybrid","프리우스phv",),"프리우스 플러그인 하이브리드는 2009년 기업·정부 대상 도입이 발표됐으며 외부 충전이 가능한 하이브리드 계보로 발전했다.","https://global.toyota/en/detail/304819"),
    ("toyota",("priusprime","프리우스프라임",),"프리우스 프라임은 2016년 공개된 외부 충전식 하이브리드 모델이다. 미국 시장에서는 2025년형부터 프리우스 플러그인 하이브리드라는 명칭을 사용한다.","https://pressroom.toyota.com/electrify-the-road-in-the-2025-toyota-prius-plug-in-hybrid/"),
    ("toyota",("rav4","라브4",),"RAV4는 1994년 출시된 승용차형 SUV로 초대 모델은 모노코크 차체와 독립 현가장치를 채택했다.","https://global.toyota/en/detail/7862794"),
    ("toyota",("duet","듀엣",),"1998년 9월 발표된 5도어 소형차로 다이하쓰 스토리아를 바탕으로 OEM 공급되었다.","https://global.toyota/en/detail/8048567"),
    ("toyota",("altezza","알테자",),"후륜구동 스포츠 세단 계열로 RS200·AS200 사양을 제공했다. 1999년 5월 일본 올해의 차 수상 기념 특별사양이 발표됐다.","https://global.toyota/en/detail/12070953"),
    ("toyota",("voltz","볼츠",),"GM과 협력해 개발한 차량으로 2002년 일본 판매를 시작했다. 미국 NUMMI 공장에서 생산해 일본으로 수입했다.","https://global.toyota/en/detail/210803"),
    ("toyota",("versos","베르소s",),"2010년 파리 모터쇼에서 공개된 유럽형 소형 MPV로 공간 활용과 경제성을 강조했다.","https://global.toyota/en/detail/328741"),
    ("toyota",("iq",),"전장 약 3m의 초소형 차체에 4인승 패키지를 구현했다. 2008년 10월 출시 계획이 발표됐다.","https://global.toyota/jp/detail/1521222"),
    ("volkswagen",("tiguan","티구안",),"2006년 콘셉트카 공개를 거쳐 2007년 출시된 소형 SUV로 초대 모델에는 선택형 4MOTION 사륜구동이 제공됐다.","https://www.volkswagen-newsroom.com/en/press-releases/the-new-tiguan-edition-20-volkswagen-celebrates-two-decades-of-a-success-story-20508"),
    ("volkswagen",("jetta","제타",),"1979년 골프 기반 세단으로 등장했으며 1984년과 1992년 후속 세대가 공개됐다.","https://www.volkswagen-newsroom.com/en/jetta-1-19791984-19640"),
    ("volkswagen",("atlascrosssport","아틀라스크로스스포츠",),"2019년 미국 채터누가에서 공개된 아틀라스의 5인승 쿠페형 SUV 파생 모델로 MQB 플랫폼을 공유한다.","https://www.volkswagen-newsroom.com/en/press-releases/volkswagen-unveils-the-new-atlas-cross-sport-suv-coupe-5435"),
    ("peugeot",("504",),"1968년 세단으로 등장했으며 이듬해 쿠페와 카브리올레가 추가됐다. 이후 왜건과 픽업으로 확장됐다.","https://www.media.stellantis.com/de-de/peugeot/press/50-jahre-peugeot-504-coupe-und-cabriolet"),
    ("peugeot",("505",),"1979년 504의 후속으로 등장한 중대형 승용차로 후륜구동을 유지했고 여러 국가에서 생산됐다.","https://www.media.stellantis.com/es-es/peugeot/press/40-anos-del-peugeot-505-un-coche-mundial-elegante-robusto-y-polivalente"),
    ("opel",("ascona","아스코나",),"1970년 A형으로 등장해 1975년 B형으로 이어진 승용차 계보이다.","https://www.media.stellantis.com/fr-fr/opel/press/50-ans-de-legendes-les-opel-ascona-b-et-manta-b-des-icones-intemporelles-qui-continuent-d-inspirer"),
    ("opel",("manta","만타",),"1970년 9월 공개된 4인승 스포츠 쿠페로 1975년 만타 B가 뒤를 이었고 1988년까지 생산되었다.","https://www.media.stellantis.com/em-en/opel/press/the-opel-legend-turns-50-a-fish-called-manta"),
    ("volvo",("480",),"1985년 공개되고 1986년 생산이 시작된 4인승 스포츠 해치백이다. 볼보의 첫 양산 전륜구동차로 팝업 헤드램프와 가로배치 4기통 엔진을 채택했다.","https://www.volvocars.com/intl/media/press-releases/4B66144C06A24E61/"),
    ("volvo",("300series","343","345","340","360",),"볼보 300 시리즈는 1976년 343으로 시작되었으며 1979년 5도어 345, 1982년 360이 등장했다.","https://www.volvocars.com/se/media/models/300series/1976/"),
    ("citroen",("2cv",),"1948년부터 1990년까지 생산된 소형차로 공랭식 2기통 엔진과 독립식 4륜 서스펜션 등 실용적인 설계를 채택했다.","https://www.citroenorigins.com/index.php/fr/vehicule/2cv"),
    ("fiat",("126","126p",),"1972년 등장한 후륜구동 소형차로 폴란드에서는 1973년부터 126p가 생산되어 2000년까지 이어졌다.","https://www.media.stellantis.com/pl-pl/fiat/press/to-ju%C5%BC-35-lat"),
    ("fiat",("127",),"1971년 4월 공개된 소형차로 피아트의 전륜구동 소형차 기술을 대표한다.","https://www.media.stellantis.com/gr-el/fiat/press/50-anniversary-fiat-127"),
    ("hyundai",("santacruz","싼타크루즈",),"미국 시장을 위해 개발한 픽업으로 2021년 7월 미국에서 출시됐다. 2015년 동명 콘셉트카와 양산형은 구분한다.","https://www.hyundai.com/worldwide/en/newsroom/detail/0000000487"),
    ("renault",("6","r6","르노6",),"1968년 파리 모터쇼에서 소개된 5도어 해치백으로 르노 4의 기술적 토대를 활용했다.","https://theoriginals.renault.com/en/r6"),
    ("mitsubishi",("starion","스타리온",),"1982년 5월 출시된 후륜구동 스포츠 쿠페로 공기역학적인 웨지형 차체와 터보 엔진이 특징이다.","https://www.mitsubishi-motors.com/jp/company/history/car/"),
    ("mitsubishi",("cordia","코르디아",),"1982년 3월 출시된 전륜구동 2도어 쿠페로 트레디아와 함께 개발됐다.","https://www.mitsubishi-motors.com/jp/company/history/car/?MID=57"),
    ("mitsubishi",("tredia","트레디아",),"1982년 3월 출시된 전륜구동 4도어 세단으로 코르디아와 기술적 기반을 공유했다.","https://www.mitsubishi-motors.com/jp/company/history/car/?MID=57"),
    ("mercedesbenz",("vaneo","바네오",),"2001년 프랑크푸르트 모터쇼에서 공개되고 2002년 봄 판매 계열에 도입된 소형 다목적 밴으로 Vito 및 Viano와 구분된다.","https://media.mercedes-benz.com/en/article/3825e3e2-bac9-4b6b-88b1-0b6b6c8e164a"),
    ("mercedesbenz",("eqv",),"V-Class 계열의 전기 구동 MPV로 2019년 3월 콘셉트, 같은 해 8월 양산형이 공개됐다.","https://media.mercedes-benz.com/article/ad38f11d-5103-456c-a9f7-a765ef185462"),
    ("alfaromeo",("montreal","몬트리올",),"1967년 엑스포 콘셉트카를 토대로 1970년 제네바 모터쇼에서 양산형을 공개한 GT 쿠페다. 베르토네 디자인과 2.6L V8이 특징이며 1977년까지 3,925대가 제작됐다.","https://www.media.stellantis.com/de-de/alfa-romeo/press/50-jahre-alfa-romeo-montreal-einzigartiger-gran-turismo-mit-rennsport-genen"),
    ("triumph",("tr7",),"1975~1981년 생산된 스포츠카로 1978년 스피크에서 캔리로 생산이 이전되고 1980년 솔리헐로 옮겨졌다.","https://www.britishmotormuseum.co.uk/explore/museum-blog/standard-triumph-factory-at-canley"),
    ("triumph",("spitfire","스핏파이어",),"트라이엄프 스포츠카로 영국 캔리 공장에서 1980년 마지막 스핏파이어가 생산됐다.","https://www.britishmotormuseum.co.uk/explore/museum-blog/standard-triumph-factory-at-canley"),
    ("triumph",("tr6",),"1969년 1월 공개된 스포츠카로 코번트리 캔리에서 조립됐으며 1976년 생산이 종료됐다.","https://shop.britishmotormuseum.co.uk/products/pod1034277"),
    ("triumph",("stag","스태그",),"영국 자동차 박물관에는 1977년 최종 생산 스태그가 보존되어 있다.","https://www.britishmotormuseum.co.uk/online-collections"),
    ("mg",("mgb","mgbgt",),"1962년 등장한 스포츠카로 로드스터에 이어 1965년 GT가 추가됐다. 두 차체의 생산은 1980년까지 이어졌다.","https://www.britishmotormuseum.co.uk/news/celebrate-the-mgbs-60th-birthday-at-the-british-motor-museum"),
    ("reliant",("scimitarss1","ss1",),"1984년 버밍엄 모터쇼에서 공개된 2인승 오픈 스포츠카로 독립현가장치와 백본 섀시를 채택했다.","https://www.britishmotormuseum.co.uk/online-collections/details-page?row_id=76417800331"),
    ("mazda",("demio","mazda2","데미오","마쓰다2","2",),"1996년 일본에서 등장한 데미오는 작은 차체의 실내 공간 활용성을 높인 소형차 계보로 2002년 세대교체를 거쳐 해외에서 마쓰다2 명칭을 사용했다.","https://newsroom.mazda.com/en/publicity/release/2006/200610/061004.html"),
    ("mazda",("axela","mazda3","악셀라","마쓰다3","3",),"2003년 일본에서 출시된 악셀라는 해외에서 마쓰다3로 알려진 소형 승용차 계보이다.","https://www.mazda.com/en/about/history/2000-2004/"),
    ("mazda",("atenza","mazda6","아텐자","마쓰다6","6",),"2002년 일본에서 출시된 아텐자는 해외에서 마쓰다6로 판매된 중형차 계보이다.","https://www.mazda.com/en/about/history/2000-2004/"),
    ("mazda",("cx5",),"2012년 등장한 CX-5는 스카이액티브 기술과 코도 디자인을 적용한 크로스오버 SUV 계보다.","https://newsroom.mazda.com/en/publicity/release/2020/202001/200130a.html"),
    ("subaru",("legacy","레거시",),"레오네의 후속으로 개발되어 1988년 생산을 시작하고 1989년 일본에서 출시됐다.","https://www.subaru.co.jp/en/news/archives/press/2005/05_03_15e.html"),
    ("subaru",("forester","포레스터",),"1996년 생산을 시작해 1997년 일본에서 판매를 개시한 크로스오버 SUV이다.","https://www.subaru.co.jp/en/news/archives/press/2006/06_02_20e.html"),
    ("subaru",("impreza","임프레자",),"1992년 출시되어 레거시 및 포레스터와 함께 1990년대 후반 스바루의 주요 승용차 제품군을 구성했다.","https://www.subaru.co.jp/en/ir/library/pdf/ar/ar_1998e.pdf#page=8"),
)
for _brand,_keys,_description,_url in _PHASE3_HISTORY_ADDITIONS:
    for _key in _keys:
        _FAMILY_LOOKUP.setdefault((_brand,_key),(_description,_url))


def enrich_family_history(record,detail):
    if not record:return detail
    brand=record.get('maker_key','')
    keys={norm(record.get(k)) for k in ('av_root','raw_model','model_ko')}
    matches={_FAMILY_LOOKUP[(brand,k)] for k in keys if (brand,k) in _FAMILY_LOOKUP}
    if len(matches)!=1:return detail
    description,url=next(iter(matches))
    result=dict(detail or {})
    old=result.get('history_ko') or ''
    note='모델 계보 공통 역사: '+description
    if description not in old:result['history_ko']='\n\n'.join(x for x in (old,note) if x)
    sources=list(result.get('sources') or [])
    if not any(isinstance(x,dict) and x.get('url')==url for x in sources):
        sources.append({'url':url,'label_ko':'제조사 공식 모델 계보 자료'})
    result['sources']=sources
    return result


# Read-only registry: only exact dated photographs, with source-page attribution.
# Do not attach a photographed body or model year to the whole family.
_PHOTO_CATALOG=(
 ("spyker-60hp-1903",1903,"Spyker_first_4x4_1903.jpg","1903 스파이커 60 HP","Laika-vintage","CC BY-SA 3.0","https://creativecommons.org/licenses/by-sa/3.0/","spyker","60hp","",),
 ("bikkers-steam-car-1907",1907,"1907_Bikkers_Steam_Car_photo1.JPG","1907 비커르스 증기 청소차","Alf van Beem","CC0 1.0","https://creativecommons.org/publicdomain/zero/1.0/","bikkers","steamcar","",),
 ("bambino-200-1955",1955,"1955_Bambino_200_photo1.JPG","1955 밤비노 200","Alf van Beem","CC0 1.0","https://creativecommons.org/publicdomain/zero/1.0/","bambino","200","",),
 ("armstrong-hybrid-1896",1896,"Den_Haag_Louwman_Museum_1896_Armstrong_Petrol-Electric_Hybrid.JPG","1896 암스트롱 하이브리드","Hajotthu","CC BY-SA 3.0","https://creativecommons.org/licenses/by-sa/3.0/","armstrong","hybrid","",),
 ("tatra-87-family",1947,"1947_Tatra_Type_87_Saloon_(29816604587).jpg","1947 타트라 87 세단","Sicnag","CC BY 2.0","https://creativecommons.org/licenses/by/2.0/","tatra","87","sedan",),
 ("trabant-601-sedan",1964,"1964_Trabant_601_S_(12911092935).jpg","1964 트라반트 601 S 세단","Charlie","CC BY 2.0","https://creativecommons.org/licenses/by/2.0/","trabant","601","sedan",),
 ("lincoln-touring-1922",1922,"1922_Lincoln_Model_L_7-passenger_Touring_(124_A).jpg","1922 링컨 모델 L 7인승 투어링","Anorak Cline","CC BY 2.0","https://creativecommons.org/licenses/by/2.0/","lincoln","modell","touring"),
 ("peugeot-201",1930,"Peugeot_201_Saloon_(1930)_Classic-Gala_2022_1X7A0267.jpg","1930 푸조 201 세단","Alexander Migl","CC BY-SA 4.0","https://creativecommons.org/licenses/by-sa/4.0/","peugeot","201","sedan"),
 ("peugeot-203",1950,"1950_Peugeot_203_-_fvl-1_(4637117815).jpg","1950 푸조 203","Rex Gray","CC BY 2.0","https://creativecommons.org/licenses/by/2.0/","peugeot","203","sedan"),
 ("volvo-pv36",1935,"Volvo_PV36_Carioca_1935.jpg","1935 볼보 PV36 카리오카 세단","Lars-Göran Lindgren Sweden","CC BY-SA 3.0","https://creativecommons.org/licenses/by-sa/3.0/","volvo","pv36","sedan"),
 ("volvo-pv60",1946,"Volvo_PV60_Sedan_1946.jpg","1946 볼보 PV60 택시형 세단","Lars-Göran Lindgren Sweden","CC BY-SA 3.0","https://creativecommons.org/licenses/by-sa/3.0/","volvo","pv60","sedan"),
 ("volvo-ov4",1927,"OV4_1.JPG","볼보 ÖV4 (1927년형 자료)","Peter Froese","CC BY-SA 3.0","https://creativecommons.org/licenses/by-sa/3.0/","volvo","ov4","touring"),
 ('ford-model-t',1922,'1922_ford_model_t.jpg','1922 포드 모델 T 투어링','Sandra Fauconnier','CC BY-SA 3.0','https://creativecommons.org/licenses/by-sa/3.0/', 'ford','modelt','touring'),
 ('ford-model-a',1928,'1928_Model_A_Ford.jpg','1928 포드 모델 A 튜더','Richard Smith','CC BY 2.0','https://creativecommons.org/licenses/by/2.0/', 'ford','modela','tudor'),
 ('austin-seven',1922,'Austin_Seven_1922.jpg','1922 오스틴 세븐','작자 미상','Public Domain Mark 1.0','https://creativecommons.org/publicdomain/mark/1.0/', 'austin','seven',''),
 ('citroen-type-a',1919,'Citroën_Type_A,_1919_(0).jpg','1919 시트로엥 타입 A','Cjp24','CC BY-SA 4.0','https://creativecommons.org/licenses/by-sa/4.0/', 'citroen','typea',''),
 ('renault-type-nn',1926,'Renault_nn_1926_06011703.jpg','1926 르노 NN','Walter Vermeir','CC BY-SA 3.0','https://creativecommons.org/licenses/by-sa/3.0/', 'renault','nn',''),
 ('toyoda-aa',1936,'Toyoda_Modell_AA_(Replica),_1936_(Japan)_in_the_Toyota_Automobile_Museum.JPG','1936 토요다 AA 복제 전시차','NearEMPTiness','CC BY-SA 4.0','https://creativecommons.org/licenses/by-sa/4.0/', 'toyota','aa','sedan'),
 ('bmw-da2-two-seater',1930,'BMW_3-15_PS_(Typ_DA_2),_Bj._1930_(2006-07-16_Sp).jpg','1930 BMW 3/15 PS DA 2 오픈 2인승','Lothar Spurzem','CC BY-SA 2.0 DE','https://creativecommons.org/licenses/by-sa/2.0/de/', 'bmw','315psda2','roadster'),
)
_PRE_CLASSIC_PHOTO=photo_for

def photo_for(record):
    prior=_PRE_CLASSIC_PHOTO(record)
    if prior:return prior
    from hashlib import md5
    from urllib.parse import quote
    for key,year,filename,label,author,license_name,license_url,maker,root,body in _PHOTO_CATALOG:
        if record.get('year')!=year:continue
        exact_id=record.get('vehicle_id')=='AVTIMELINE-'+key
        # Existing cards require an exact structural body, never a broad family match.
        exact_body=(bool(body) and record.get('maker_key')==maker and
                    norm(record.get('av_root'))==norm(root) and record.get('av_body')==body)
        if not (exact_id or exact_body):continue
        name=quote(filename,safe='')
        digest=md5(filename.encode('utf-8'),usedforsecurity=False).hexdigest()
        url=f'https://upload.wikimedia.org/wikipedia/commons/{digest[0]}/{digest[:2]}/{name}'
        return {'url':url,'caption_ko':f'{label} · {author} · {license_name} · 원본 변경 없음',
                'source_page':'https://commons.wikimedia.org/wiki/File:'+name,'license_url':license_url}
    return None
