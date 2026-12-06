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
    if record.get('verified_timeline') or record.get('period_extension'):
        return '생산·판매기간 근거'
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
