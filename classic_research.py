"""Read-only AUTOVERSE classic-car research overlay; source records are not vehicle IDs."""
from __future__ import annotations

import csv
import gzip
import re
import unicodedata
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

DATA_NAME = 'classic_research.csv.gz'
ID = '조사 ID'
NAME = '차량명 (원문)'
NAME_KO = '차량명 (한국어)'
MAKER = '제조사 (선택)'
COUNTRY = '국적'
YEAR = '제작·확인연도'
KIND = '기록 구분'
HISTORY = ('역사 종합(재조사)', '재접속 근거 요약', '제작자·설계자', '비고')
SPECS = ('동력', '차체·용도', '전장 (mm)', '전폭 (mm)', '전고 (mm)', '축거 (mm)', '중량 (kg)', '출력 (hp, 원문)', '배기량 (cc)', '최고속도 (km/h)', '승차인원', '제원 종합(재조사)', '재조사 제원·기타 정보', '기타 제원·근거')
PERIODS = (YEAR, '연도 기준', '생산기간 표시(~)', '판매기간 표시(~)', '생산 기간 원문형', '출처 명시 모델 활동기간(판매 미확정)', '연도 차이·불일치 범위(~)', '판매기간 검증 상태')
STATUS = ('출처 재접속 상태', '개별 출처 대조 상태', '병합 상태', '재조사 범위·남은 확인', '누락 항목(후속 조사)', '국적 기준', '관련 조사 ID')
SOURCES = ('출처 URL', '추가 출처 URL', '재조사 추가 URL', '사진·자료 페이지 URL', '사진 직접 URL')


def norm(value):
    return ''.join(c for c in unicodedata.normalize('NFKC', str(value or '')).casefold() if c.isalnum())


def year_num(value):
    s = str(value or '').strip()
    return int(float(s)) if re.fullmatch(r'\d{4}(?:\.0+)?', s) else None


def name_keys(names, makers):
    result = {norm(n) for n in names if norm(n)}
    return result | {n[len(m):] for n in result for m in makers if m and n.startswith(m) and len(n)>len(m)}


def support_only(row):
    return '근거 전용' in row.get(KIND, '') or '보조 근거' in row.get(KIND, '') or '후보' in row.get(KIND, '')


@lru_cache(maxsize=2)
def _load(path, size, mtime):
    with gzip.open(path, 'rt', encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        if not {ID, NAME, NAME_KO, MAKER, COUNTRY, YEAR, KIND}.issubset(reader.fieldnames or ()):
            raise ValueError('고전차 조사 시트의 필수 열이 없습니다.')
        rows = tuple(dict(r) for r in reader)
    if any(None in row or not row.get(ID) for row in rows) or len({r[ID] for r in rows}) != len(rows):
        raise ValueError('고전차 조사 시트의 행 형식 또는 조사 ID가 올바르지 않습니다.')
    index = defaultdict(list)
    for row in rows:
        m = norm(row.get(MAKER))
        if m and not support_only(row):
            for n in name_keys((row.get(NAME), row.get(NAME_KO)), {m}):
                index[(m, n)].append(row)
    return rows, dict(index)


def load(root):
    path = Path(root) / DATA_NAME
    if not path.is_file():
        return (), {}
    stat = path.stat()
    return _load(str(path), stat.st_size, stat.st_mtime_ns)


def matching(root, record, country_name):
    """Exact maker, unshortened model name, recorded year, and known country only.
    Results are related research evidence, never a canonical vehicle-ID merge.
    """
    _, index = load(root)
    makers = {norm(record.get(k)) for k in ('maker_key','maker_ko','maker')}
    makers.discard('')
    names = name_keys((record.get('raw_model'), record.get('raw_name'), record.get('model_ko')), makers)
    y = year_num(record.get('year'))
    country = norm(country_name)
    if not y or not makers or not names or not country or country in {norm('국적 확인 중'),norm('국가명 확인 중'), 'unknown'}:
        return []
    out = {}
    for m in makers:
        for n in names:
            for row in index.get((m,n), ()):
                if year_num(row.get(YEAR)) == y and norm(row.get(COUNTRY)) == country:
                    out[row[ID]] = row
    return list(out.values())


def search_rows(rows, query='', country='', kind='', year=''):
    terms = [norm(x) for x in str(query).split() if norm(x)]
    y = year_num(year)
    for row in rows:
        if country and row.get(COUNTRY) != country: continue
        if kind and row.get(KIND) != kind: continue
        if y and year_num(row.get(YEAR)) != y: continue
        searchable = norm(' '.join(str(row.get(k) or '') for k in (ID, NAME, NAME_KO, MAKER, COUNTRY, YEAR, KIND, '제작자·설계자', '차체·용도')))
        if all(t in searchable for t in terms): yield row


def _values(row, keys):
    return [{'항목': k, '내용': row[k]} for k in keys if row.get(k)]


def _show_fields(st, row, keys):
    # Render source data as text; never interpolate it into unsafe HTML.
    for k in keys:
        if row.get(k):
            st.caption(k)
            st.text(str(row[k]))


def _show_sources(st, row):
    urls = set()
    for key in SOURCES:
        for raw in re.findall(r'https?://[^\s<>"\x27;,|]+', row.get(key, '')):
            url = raw.rstrip(').]')
            try:
                u = urlsplit(url)
                if u.scheme not in ('https','http') or not u.netloc or u.username or u.password: continue
            except ValueError:
                continue
            if url in urls: continue
            urls.add(url)
            st.link_button(key, url)
    if not urls: st.caption('출처 링크 미확인')


def _show_detail(st, row):
    st.subheader(row.get(NAME_KO) or row.get(NAME) or row[ID])
    st.caption(' · '.join(str(row.get(k)) for k in (ID, NAME, MAKER, COUNTRY, KIND) if row.get(k)))
    st.info('원자료 조사 기록입니다. 제작·기록연도와 판매·생산기간은 서로 다르며, 후보와 보조 근거는 차량 수에 포함하지 않습니다.')
    from photo_registry import render as render_verified_photo
    render_verified_photo(st, Path(__file__).resolve().parent, research_id=row[ID], detail=True)
    _show_fields(st,row,PERIODS)
    h,s,p = st.tabs(['역사','제원','출처·검증 상태'])
    with h:
        _show_fields(st,row,HISTORY)
    with s:
        _show_fields(st,row,SPECS)
    with p:
        _show_fields(st,row,STATUS)
        _show_sources(st,row)
    with st.expander('전체 조사 항목 (원본 53개 열)'):
        st.dataframe([{'항목':k,'내용':v or '미확인'} for k,v in row.items()],hide_index=True,width='stretch')
        for k,v in row.items():
            if v and len(v)>160:
                st.caption(k);st.text(v)


def render_browser(root):
    import streamlit as st
    st.title('고전차 상세 조사 자료')
    try: rows, _ = load(root)
    except (OSError, ValueError, csv.Error) as e:
        st.warning('고전차 조사 파일을 읽지 못했습니다.');st.caption(str(e));return
    if not rows:
        st.info('고전차 조사 자료가 아직 연결되지 않았습니다.');return
    st.caption(f'누적 조사 기록 {len(rows):,}건 · 차량 후보와 보조 근거 포함 · 고유 차량 수가 아닙니다.')
    q = st.text_input('고전차·제조사·조사 ID 검색', key='classic_q')
    a,b,c = st.columns(3)
    with a: country=st.selectbox('제조사 국적·자료상 국가',['']+sorted({r[COUNTRY] for r in rows if r[COUNTRY]}),format_func=lambda x:x or '모든 국가',key='classic_country')
    with b: kind=st.selectbox('기록 구분',['']+sorted({r[KIND] for r in rows if r[KIND]}),format_func=lambda x:x or '전체 기록',key='classic_kind')
    with c: year=st.text_input('제작·확인연도 (선택)',key='classic_year',placeholder='예: 1908')
    if year and year_num(year) is None:
        st.warning('연도는 네 자리 숫자로 입력하세요.');return
    result=list(search_rows(rows,q,country,kind,year))
    st.caption(f'검색 결과 {len(result):,}건')
    if not result: return
    page_count=(len(result)+19)//20
    # Key includes filters so page cannot remain out of bounds after filtering.
    import hashlib
    marker=hashlib.sha256(repr((q,country,kind,year)).encode()).hexdigest()[:12]
    page=st.number_input('페이지',min_value=1,max_value=max(1,page_count),value=1,step=1,key='classic_page_'+marker) if page_count>1 else 1
    subset=result[(int(page)-1)*20:int(page)*20]
    labels={r[ID]:' · '.join(str(r.get(k) or '') for k in (NAME_KO,NAME,YEAR,ID)) for r in subset}
    st.dataframe([{k:r.get(k,'') for k in (ID,NAME_KO,MAKER,COUNTRY,YEAR,KIND,'출처 재접속 상태')} for r in subset],hide_index=True,width='stretch')
    choice=st.selectbox('자세히 볼 조사 기록',list(labels),format_func=labels.get,key='classic_record_'+marker+'_'+str(page))
    if choice: _show_detail(st,next(r for r in subset if r[ID]==choice))


def render_related(rows, section):
    import streamlit as st
    if not rows:return
    st.markdown('**고전차 조사 보완 자료**')
    st.caption('제조사·모델명·기록연도·국가가 일치하는 관련 자료입니다. 정본 차량 ID 및 세부 형식의 동일 여부는 아직 검증되지 않았으므로 기존 제원이나 판매기간을 덮어쓰지 않습니다.')
    for row in rows:
        title=' · '.join(str(row.get(k) or '') for k in (NAME_KO, YEAR, ID))
        with st.expander(title):
            _show_fields(st,row,PERIODS)
            _show_fields(st,row,HISTORY if section=='history' else SPECS)
            _show_fields(st,row,STATUS)
            _show_sources(st,row)
            if section=='history':
                st.caption('전체 조사 자료는 탐색 화면의 고전차 상세 조사 자료에서 확인할 수 있습니다.')


def filtered_rows(root, query='', year=None, unknown=False, countries=None, makers=()):
    rows, _ = load(root)
    country_keys = None if countries is None else {norm(c) for c in countries}
    maker_keys = {norm(m) for m in makers if norm(m)}
    for row in search_rows(rows, query):
        if unknown and year_num(row.get(YEAR)) is not None: continue
        if year is not None and year_num(row.get(YEAR)) != year: continue
        if country_keys is not None and norm(row.get(COUNTRY)) not in country_keys: continue
        if maker_keys and norm(row.get(MAKER)) not in maker_keys: continue
        yield row


def render_filtered(root, query='', year=None, unknown=False, countries=None, makers=()):
    import streamlit as st
    import hashlib
    try:
        result = list(filtered_rows(root, query, year, unknown, countries, makers))
    except (OSError, ValueError, csv.Error):
        st.warning('고전차 조사 자료를 읽지 못했습니다.')
        return
    if not result:
        return
    marker = hashlib.sha256(repr((query,year,unknown,countries,makers)).encode()).hexdigest()[:12]
    with st.expander(f'이 검색 조건의 고전차 조사 자료 {len(result):,}건', expanded=True):
        st.caption('제작·확인연도 기준입니다. 기존 차량 카드와 중복될 수 있어 차량 수에 더하지 않습니다. 후보와 보조 근거는 정본 차량이 아닙니다.')
        pages = (len(result)+19)//20
        page = st.number_input('조사 자료 페이지', min_value=1, max_value=pages, value=1, step=1, key='classic_inline_page_'+marker) if pages>1 else 1
        subset = result[(int(page)-1)*20:int(page)*20]
        st.dataframe([{k:r.get(k,'') for k in (NAME_KO,NAME,MAKER,COUNTRY,YEAR,KIND)} for r in subset], hide_index=True, width='stretch')
        labels = {r[ID]:f"{r.get(NAME_KO) or r.get(NAME) or r[ID]} · {r[ID]}" for r in subset}
        selected = st.selectbox('고전차 상세 정보 보기', list(labels), index=None, format_func=labels.get, key='classic_inline_detail_'+marker+'_'+str(page))
        if selected is not None:
            _show_detail(st, next(r for r in subset if r[ID]==selected))
