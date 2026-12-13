"""Read-only vehicle search and optional, separately supplied detail records."""
from __future__ import annotations
import functools,gzip,hashlib,json,math,os,re,shutil,sqlite3,tempfile,urllib.parse
from pathlib import Path
from contextlib import contextmanager
from threading import RLock
ROOT=Path(__file__).resolve().parents[1]
_REFS=Path(__file__).with_name('catalog_data')
_BUILD_LOCK = RLock()

@functools.lru_cache(maxsize=1)
def _database_cache_dir():
 # Keep unpacked databases on the deployment filesystem when it is writable.
 # /tmp can be memory-backed on hosted deployments.
 configured = os.environ.get('AUTOVERSE_CACHE_DIR')
 directories = (Path(configured).expanduser(),) if configured else (
     ROOT / '.autoverse-runtime', Path(tempfile.gettempdir())
 )
 for directory in directories:
  try:
   directory = directory.resolve()
   directory.mkdir(parents=True, exist_ok=True)
   with tempfile.TemporaryFile(dir=directory):
    pass
   return directory
  except OSError:
   if configured:
    raise
 raise OSError('탐색 자료를 풀어 둘 폴더를 만들 수 없습니다.')

def _build_once(build):
 cached = functools.lru_cache(maxsize=1)(build)
 @functools.wraps(build)
 def guarded():
  with _BUILD_LOCK:
   return cached()
 return guarded

def _configure_sqlite(db, *schemas):
 db.execute('PRAGMA temp_store=FILE')
 for schema in schemas:
  db.execute(f'PRAGMA {schema}.cache_size=-2048')
  db.execute(f'PRAGMA {schema}.mmap_size=0')

_DATA_STAGING=None
_DATA_ERROR=None
def _deployment_data():
 """Read either a normal data folder or the original split upload folders."""
 global _DATA_STAGING,_DATA_ERROR
 if os.environ.get('AUTOVERSE_DATA_DIR'):
  return Path(os.environ['AUTOVERSE_DATA_DIR']).resolve()
 roots=[]
 direct=ROOT/'data'
 if direct.is_dir():roots.append(direct.resolve())
 # GitHub may contain the numbered upload folders themselves, optionally
 # inside one extra folder created when extracting the download.
 candidates=list(ROOT.glob('*/data'))+list(ROOT.glob('*/*/data'))
 for path in sorted(candidates):
  if not path.is_dir():continue
  if not ((path/'catalog_manifest.json').is_file() or
          (path/'maps/manifest.json').is_file() or
          any(path.glob('catalog.sqlite.gz.part*'))):continue
  resolved=path.resolve()
  if resolved not in roots:roots.append(resolved)
 if not roots:return direct.resolve()
 if len(roots)==1:return roots[0]
 # Build a read-only view without changing any uploaded file. Hard links
 # avoid duplicating the data on the same filesystem; copy only if needed.
 _DATA_STAGING=tempfile.TemporaryDirectory(prefix='autoverse_data_view_', dir=_database_cache_dir())
 merged=Path(_DATA_STAGING.name)
 for source in roots:
  for path in sorted(source.rglob('*')):
   if not path.is_file() or not path.resolve().is_relative_to(source):continue
   relative=path.relative_to(source);target=merged/relative
   if target.exists():
    identical=target.stat().st_size==path.stat().st_size
    if identical:
     with target.open('rb') as a,path.open('rb') as b:
      identical=hashlib.file_digest(a,'sha256').digest()==hashlib.file_digest(b,'sha256').digest()
    if not identical:_DATA_ERROR='서로 다른 버전의 탐색 자료가 중복되어 있습니다: '+relative.as_posix()
    continue
   target.parent.mkdir(parents=True,exist_ok=True)
   try:os.link(path,target)
   except OSError:shutil.copyfile(path,target)
 return merged
DATA=_deployment_data()
@functools.lru_cache(maxsize=1)
def manifest():
 if _DATA_ERROR:raise ValueError(_DATA_ERROR)
 return json.loads((DATA/'catalog_manifest.json').read_text(encoding='utf-8'))
@_build_once
def database_path():
 m=_base_manifest();digest=m['sqlite_sha256'];dest=_database_cache_dir()/('autoverse_catalog_'+digest[:20]+'.sqlite')
 if dest.exists() and dest.stat().st_size==m['sqlite_bytes']:
  with dest.open('rb') as cached:
   if hashlib.file_digest(cached,'sha256').hexdigest()==digest:return dest
 with tempfile.TemporaryDirectory(prefix='autoverse_unpack_', dir=_database_cache_dir()) as temporary:
  compressed=Path(temporary)/'catalog.gz';output=Path(temporary)/'catalog.sqlite'
  with compressed.open('wb') as out:
   for part in m['parts']:
    name=part['file']
    if Path(name).name!=name:raise ValueError('검색 자료 경로가 올바르지 않습니다.')
    path=DATA/name;h=hashlib.sha256()
    with path.open('rb') as f:
     while block:=f.read(1024*1024):h.update(block);out.write(block)
    if h.hexdigest()!=part['sha256']:raise ValueError('검색 자료 파일이 손상되었습니다: '+name)
  h=hashlib.sha256()
  with gzip.open(compressed,'rb') as src,output.open('wb') as out:
   while block:=src.read(1024*1024):h.update(block);out.write(block)
  if h.hexdigest()!=digest:raise ValueError('검색 자료 무결성 검사를 통과하지 못했습니다.')
  # os.replace is atomic; concurrent readers only see a complete database.
  os.replace(output,dest)
 return dest
@contextmanager
def connection():
 con=sqlite3.connect(database_path().as_uri()+'?mode=ro&immutable=1',uri=True);con.row_factory=sqlite3.Row
 try:yield con
 finally:con.close()
def normalize(q):return re.sub(r'[^a-z0-9가-힣ㄱ-ㅎ]','',str(q or '').lower())
BASE=' FROM vehicles v JOIN models n ON n.model_id=v.model_id JOIN makers m ON m.maker_id=n.maker_id '
FIELDS='v.vehicle_id,v.year,v.year_kind,v.year_label_ko,v.source_kind,n.name_ko AS model_ko,m.name_ko AS maker_ko,m.maker_key,m.origin_code'
def conditions(query='',year=None,countries=None,maker=None,strict_model=False,unknown_year=False):
 clauses=[];values=[];q=normalize(query)
 if year is not None:clauses.append('v.year=?');values.append(int(year))
 if unknown_year:clauses.append('v.year IS NULL')
 if countries is not None:
  if not countries:clauses.append('0')
  else:clauses.append('COALESCE(m.origin_code,\'UNKNOWN\') IN ('+','.join('?' for _ in countries)+')');values.extend(countries)
 if maker:clauses.append('m.maker_key=?');values.append(maker)
 if strict_model:clauses.append("v.year_kind='model'")
 if q:clauses.append('(n.search_text LIKE ? ESCAPE \'\\\' OR n.initials LIKE ? ESCAPE \'\\\' OR m.search_text LIKE ? ESCAPE \'\\\')');values.extend(['%'+q+'%']*3)
 return (' WHERE '+' AND '.join(clauses)) if clauses else '',values
def search(query='',year=None,countries=None,maker=None,strict_model=False,unknown_year=False,page=1,page_size=18):
 countries=tuple(countries) if countries is not None else None;where,values=conditions(query,year,countries,maker,strict_model,unknown_year)
 page=max(1,int(page));page_size=min(60,max(1,int(page_size)))
 with connection() as con:
  total=con.execute('SELECT COUNT(*)'+BASE+where,values).fetchone()[0];pages=max(1,(total+page_size-1)//page_size);page=min(page,pages)
  rows=con.execute('SELECT '+FIELDS+BASE+where+' ORDER BY m.name_ko,n.name_ko,v.year DESC,v.vehicle_id LIMIT ? OFFSET ?',values+[page_size,(page-1)*page_size]).fetchall()
 return {'total':total,'page':page,'pages':pages,'rows':[dict(r) for r in rows]}
@functools.lru_cache(maxsize=24)
def country_counts(query='',year=None,strict_model=False,unknown_year=False):
 where,values=conditions(query,year,None,None,strict_model,unknown_year)
 with connection() as con:rows=con.execute("SELECT COALESCE(m.origin_code,'UNKNOWN') AS code,COUNT(*) AS n"+BASE+where+' GROUP BY m.origin_code',values).fetchall()
 return {r['code']:r['n'] for r in rows}
@functools.lru_cache(maxsize=24)
def maker_options(query='',year=None,countries=None,strict_model=False,unknown_year=False):
 where,values=conditions(query,year,countries,None,strict_model,unknown_year)
 with connection() as con:rows=con.execute('SELECT DISTINCT m.maker_key,m.name_ko'+BASE+where+' ORDER BY m.name_ko',values).fetchall()
 return [dict(r) for r in rows]
def vehicle(vehicle_id):
 with connection() as con:row=con.execute('SELECT '+FIELDS+BASE+' WHERE v.vehicle_id=?',(vehicle_id,)).fetchone()
 return dict(row) if row else None
@functools.lru_cache(maxsize=2)
def map_for_year(year):
 index=json.loads((DATA/'maps/manifest.json').read_text());row=index.get(str(int(year)))
 if not row:raise ValueError('해당 연도의 지도 자료가 없습니다.')
 path=DATA/'maps'/row['file']
 if hashlib.sha256(path.read_bytes()).hexdigest()!=row['sha256']:raise ValueError('지도 자료 무결성 검사를 통과하지 못했습니다.')
 return json.loads(gzip.decompress(path.read_bytes()))
@functools.lru_cache(maxsize=1)
def country_names():return json.loads((DATA/'countries_ko.json').read_text())
def country_name(code):return '국적 확인 중' if code=='UNKNOWN' or not code else country_names().get(code,'국가명 확인 중')
def load_details(vehicle_id):
 if not re.fullmatch('[A-Za-z0-9_-]{1,90}',vehicle_id):return {}
 path=DATA/'details'/(vehicle_id+'.json')
 if not path.exists():return {}
 if path.stat().st_size>2*1024*1024:raise ValueError('상세 자료 파일 크기가 너무 큽니다.')
 data=json.loads(path.read_text(encoding='utf-8'))
 if not isinstance(data,dict):raise ValueError('상세 자료는 객체 형식이어야 합니다.')
 if data.get('vehicle_id')!=vehicle_id or data.get('schema_version')!=1:raise ValueError('상세 자료의 차량 식별번호 또는 형식이 일치하지 않습니다.')
 for key in ('photos','specifications','sources'):
  if key in data and not isinstance(data[key],list):raise ValueError('상세 자료 목록 형식이 잘못되었습니다: '+key)
 if data.get('history_ko') is not None and not isinstance(data['history_ko'],str):raise ValueError('역사 자료는 문장 형식이어야 합니다.')
 return data

def photo_location(photo):
 location=photo.get('path') or photo.get('url')
 if not location:return None
 if '://' in location:
  u=urllib.parse.urlparse(location)
  if u.scheme!='https' or not u.hostname or u.hostname in ['localhost','127.0.0.1','::1'] or u.username or u.password:return None
  return location
 path=(DATA/location).resolve()
 if not path.is_relative_to(DATA) or path.suffix.lower() not in ['.png','.jpg','.jpeg','.webp'] or not path.is_file():return None
 return str(path)

# Verified historical corrections are embedded in main.py. Uploaded data stays intact.
_HISTORY_SCHEMA='verified-history-1'
_HISTORY=[
 {'key':'cugnot-1769','vehicle_id':'AV-B37281F7F3534DEDEEB5','maker':'cugnot',
  'name_ko':'퀴뇨 증기자동차 1차 시제차','aliases':['Cugnot','Fardier de Cugnot','퀴뇨 증기차'],
  'history_ko':'1769년에 시험된 퀴뇨의 첫 증기자동차 시제차입니다. 프랑스의 니콜라 조제프 퀴뇨가 개발했습니다. 박물관에 보존된 1770~1771년의 두 번째 차량과 구분합니다.',
  'sources':[{'label_ko':'프랑스 공예박물관 · 퀴뇨 증기차','url':'https://www.arts-et-metiers.net/musee/fardier-vapeur'},
             {'label_ko':'프랑스 역사자동차연맹 · 퀴뇨','url':'https://www.ffve.org/carte/fardier-cugnot'}]},
 {'key':'willys-mb','maker':'willys','raw_name':'MB','name_ko':'엠비','aliases':['Willys MB','윌리스 엠비'],
  'ranges':[[1941,1945]],'year_kind':'production',
  'history_ko':'제조사의 역사 자료에 생산 시기가 1941~1945년으로 제시된 윌리스 엠비 군용차입니다. 해당 기간의 각 연도에서 검색됩니다. 이는 개별 차량의 등록연도나 매년 새로 출시된 모델을 뜻하지 않습니다.',
  'sources':[{'label_ko':'지프 제조사 역사 · 1941~1945년 윌리스 엠비','url':'https://www.jeep.com/history/1940s.html'}]},
 {'key':'peugeot-vlv','vehicle_id':'AV-C9A021C19E97DA50C702','maker':'peugeot','name_ko':'브이엘브이',
  'aliases':['Peugeot VLV','푸조 브이엘브이'],'ranges':[[1941,1945]],'year_kind':'production',
  'history_ko':'푸조의 전기자동차 브이엘브이입니다. 제조사의 2020년 7월 자료는 1941년 6월~1943년 2월 생산으로 설명합니다. 다른 제조사 자료에는 종료연도가 1945년으로도 적혀 있습니다. 출처 간 종료연도 차이는 그대로 기록하고, 검색에는 공식 자료가 제시한 가장 넓은 1941~1945년을 포함합니다. 1944~1945년의 생산 여부는 자료별로 차이가 있습니다.',
  'sources':[{'label_ko':'푸조 제조사 · 1941년 6월~1943년 2월 생산 자료','url':'https://www.media.stellantis.com/em-en/peugeot/press/from-the-peugeot-vlv-to-the-new-peugeot-e-2008-the-tale-of-an-electric-revolution'},
             {'label_ko':'푸조 제조사 · 종료연도가 다르게 표기된 자료','url':'https://www.media.stellantis.com/em-en/peugeot/press/peugeot-celebrates-electricity-on-the-peugeot-adventure-stand-at-retromobile'}]},
 {'key':'mercedes-170v-prewar','maker':'mercedesbenz','raw_name':'170 V (W 136, pre-war)',
  'name_ko':'170 브이 (더블유 136, 전쟁 이전형)','aliases':['Mercedes-Benz 170 V','벤츠 170V','W136'],
  'ranges':[[1936,1942]],'year_kind':'production',
  'history_ko':'메르세데스 벤츠 공식 기록보관소가 1936~1942년형으로 구분하는 전쟁 이전의 170 브이입니다. 1942년 11월까지 생산된 것으로 확인됩니다. 전쟁 후 생산된 같은 이름의 차량과 구분하며 1943년 이후로 이 생산 기간을 연장하지 않습니다.',
  'sources':[{'label_ko':'메르세데스 벤츠 기록보관소 · 170 브이, 1936~1942년','url':'https://mercedes-benz-publicarchive.com/marsClassic/en/instance/ko/170-V-W-136-1936---1942.xhtml?oid=4278'}]},
 {'key':'ford-v8-superdeluxe-1942','maker':'ford','raw_name':'V-8 Super DeLuxe (1942)',
  'name_ko':'브이8 수퍼 디럭스 (1942년형)','aliases':['Ford V8 Super Deluxe','포드 수퍼 디럭스'],
  'ranges':[[1942,1942]],'year_kind':'manufacture',
  'history_ko':'헨리 포드 박물관에 1942년 제작으로 기록된 포드 브이8 수퍼 디럭스 세단입니다. 전시 차량은 전쟁 후 1946년형 부품으로 일부 개조되었으므로 그 상태의 사진을 원래 1942년형 외관으로 단정하지 않습니다.',
  'sources':[{'label_ko':'헨리 포드 박물관 · 1942년 제작 수퍼 디럭스','url':'https://www.thehenryford.org/collections/explore/artifact/247093'}]}
]
_base_manifest=manifest
_base_database_path=database_path
_base_load_details=load_details
_base_map_for_year=map_for_year

def _history_initials(text):
 initials='ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ'
 return ''.join(initials[(ord(ch)-0xac00)//588] if 0xac00<=ord(ch)<=0xd7a3 else ch for ch in text if ch.isalnum())

@_build_once
def database_path():
 base=_base_database_path()
 fingerprint=hashlib.sha256((_HISTORY_SCHEMA+json.dumps(_HISTORY,ensure_ascii=False,sort_keys=True)).encode()).hexdigest()
 dest=_database_cache_dir()/('autoverse_history_'+_base_manifest()['sqlite_sha256'][:12]+'_'+fingerprint[:20]+'.sqlite')
 if dest.is_file():
  with sqlite3.connect(dest.as_uri()+'?mode=ro',uri=True) as db:
   if db.execute('SELECT fingerprint FROM history_meta').fetchone()==(fingerprint,):return dest
 with tempfile.TemporaryDirectory(prefix='autoverse_history_build_', dir=_database_cache_dir()) as temporary:
  output=Path(temporary)/'catalog.sqlite';shutil.copyfile(base,output)
  with sqlite3.connect(output) as db:
   db.execute('CREATE TABLE history_meta(fingerprint TEXT NOT NULL)')
   db.execute('INSERT INTO history_meta VALUES(?)',(fingerprint,))
   db.execute('CREATE TABLE history_details(vehicle_id TEXT PRIMARY KEY,payload TEXT NOT NULL)')
   for entry in _HISTORY:
    maker=db.execute('SELECT maker_id FROM makers WHERE maker_key=?',(entry['maker'],)).fetchone()
    if not maker:raise ValueError('역사 자료의 제조사 연결을 확인해야 합니다.')
    maker_id=maker[0];reference=None
    if entry.get('vehicle_id'):
     reference=db.execute('SELECT model_id FROM vehicles WHERE vehicle_id=?',(entry['vehicle_id'],)).fetchone()
     if not reference:raise ValueError('역사 자료의 원본 차량 식별번호가 없습니다.')
    else:
     reference=db.execute('SELECT model_id FROM models WHERE maker_id=? AND raw_name=?',(maker_id,entry['raw_name'])).fetchone()
    search='|'.join(normalize(value) for value in [entry['name_ko'],entry.get('raw_name',''),*entry.get('aliases',[])])
    if reference:
     model_id=reference[0]
     db.execute("UPDATE models SET maker_id=?,name_ko=?,search_text=search_text||'|'||?,initials=? WHERE model_id=?",(maker_id,entry['name_ko'],search,_history_initials(entry['name_ko']),model_id))
    else:
     model_id=db.execute('INSERT INTO models(maker_id,raw_name,name_ko,search_text,initials) VALUES(?,?,?,?,?)',(maker_id,entry['raw_name'],entry['name_ko'],search,_history_initials(entry['name_ko']))).lastrowid
    ids=[entry['vehicle_id']] if entry.get('vehicle_id') else []
    for start,end in entry.get('ranges',[]):
     for year in range(start,end+1):
      existing=db.execute('SELECT vehicle_id FROM vehicles WHERE model_id=? AND year=?',(model_id,year)).fetchall()
      if existing:ids.extend(row[0] for row in existing);continue
      identifier='AVH-'+hashlib.sha256((entry['key']+':'+str(year)).encode()).hexdigest()[:24]
      kind=entry['year_kind']
      label=(f'확인된 생산 기간 {start}~{end}년' if kind=='production' else '확인된 제작연도')
      db.execute('INSERT INTO vehicles VALUES(?,?,?,?,?,?,?)',(identifier,model_id,year,kind,label,'historical',''))
      ids.append(identifier)
    for identifier in set(ids):
     detail={'schema_version':1,'vehicle_id':identifier,'history_ko':entry['history_ko'],'sources':entry['sources']}
     db.execute('INSERT OR REPLACE INTO history_details VALUES(?,?)',(identifier,json.dumps(detail,ensure_ascii=False)))
   db.commit()
   if db.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise ValueError('역사 자료 반영 후 무결성 검사를 통과하지 못했습니다.')
  os.replace(output,dest)
 return dest

@functools.lru_cache(maxsize=1)
def manifest():
 result=json.loads(json.dumps(_base_manifest()))
 with connection() as db:
  result['records']=db.execute('SELECT COUNT(*) FROM vehicles').fetchone()[0]
  result['models']=db.execute('SELECT COUNT(*) FROM models').fetchone()[0]
  result['historical_records']=db.execute("SELECT COUNT(*) FROM vehicles WHERE source_kind='historical'").fetchone()[0]
  result['year_counts']={str(row[0]) if row[0] is not None else 'unknown':row[1] for row in db.execute('SELECT year,COUNT(*) FROM vehicles GROUP BY year')}
  result['country_coverage']={row[0]:row[1] for row in db.execute("SELECT COALESCE(m.origin_code,'UNKNOWN'),COUNT(*) FROM vehicles v JOIN models n ON n.model_id=v.model_id JOIN makers m ON m.maker_id=n.maker_id GROUP BY m.origin_code")}
  result['source_kind_counts']={row[0]:row[1] for row in db.execute('SELECT source_kind,COUNT(*) FROM vehicles GROUP BY source_kind')}
  result['year_kind_counts']={row[0]:row[1] for row in db.execute('SELECT year_kind,COUNT(*) FROM vehicles GROUP BY year_kind')}
 return result

def load_details(vehicle_id):
 if not re.fullmatch('[A-Za-z0-9_-]{1,90}',vehicle_id):return {}
 with connection() as db:row=db.execute('SELECT payload FROM history_details WHERE vehicle_id=?',(vehicle_id,)).fetchone()
 verified=json.loads(row[0]) if row else {}
 return {**verified,**_base_load_details(vehicle_id)}

def map_for_year(year):
 year=int(year);index=json.loads((DATA/'maps/manifest.json').read_text())
 if str(year) in index:return _base_map_for_year(year)
 # Some newly verified production years have no exact boundary file. Show
 # the actual reference year explicitly; do not invent a historical border.
 available=sorted(int(key) for key in index)
 reference=min(available,key=lambda candidate:(abs(candidate-year),candidate))
 result=dict(_base_map_for_year(reference));result['boundary_year']=reference
 return result


"""Existing-ID data attachment. Source observations never create guessed vehicles."""
import lzma

_pre_integration_database_path=database_path
_pre_integration_manifest=manifest
_pre_integration_load_details=load_details
_pre_integration_conditions=conditions

@functools.lru_cache(maxsize=1)
def integrated_manifest():
 for directory in [ROOT,DATA]:
  path=directory/'autoverse_records_manifest.json'
  if path.is_file():
   value=json.loads(path.read_text(encoding='utf-8'))
   if value.get('schema_version')!=1:raise ValueError('추가 자료 버전이 맞지 않습니다.')
   return value,directory
 return None,None

@_build_once
def integrated_database_path():
 info,directory=integrated_manifest()
 if not info:return None
 digest=info['sqlite_sha256']
 dest=_database_cache_dir()/('autoverse_records_'+digest+'.sqlite')
 if dest.is_file()and dest.stat().st_size==info['sqlite_bytes']:return dest
 source=directory/'autoverse_records.sqlite.xz'
 if not source.is_file():raise ValueError('autoverse_records.sqlite.xz 파일을 main.py와 같은 위치에 올려 주세요.')
 with source.open('rb')as f:
  if hashlib.file_digest(f,'sha256').hexdigest()!=info['packed_sha256']:raise ValueError('추가 자료 파일이 손상되었습니다.')
 with tempfile.TemporaryDirectory(prefix='autoverse_records_', dir=_database_cache_dir())as temporary:
  output=Path(temporary)/'records.sqlite';h=hashlib.sha256()
  with lzma.open(source,'rb')as src,output.open('wb')as dst:
   while block:=src.read(1024*1024):h.update(block);dst.write(block)
  if h.hexdigest()!=digest:raise ValueError('추가 자료 압축 해제 결과가 일치하지 않습니다.')
  os.replace(output,dest)
 return dest

def _updated_year_kind(basis,year):
 if year is None:return 'unknown'
 text=str(basis or '').lower()
 registration=any(v in text for v in ['등록','registration','first_use','최초 사용'])
 model=any(v in text for v in ['모델 연식','모델연식','model_year','model year'])
 not_model=any(v in text for v in ['모델 연식 아님','모델연식 아님','모델 연식·출시연도와 별개','not model'])
 if model and not not_model and not registration and' / 'not in text:return 'model'
 if registration:return 'mixed'if model else'registration'
 if '세대'in text:return 'generation'
 if any(v in text for v in ['공개','출시','도입','발표','시작일','성립']):return 'introduction'
 if any(v in text for v in ['제조','생산','제작']):return 'manufacture'
 if 'approval'in text or'형식승인'in text:return 'approval'
 return 'observation'

@_build_once
def database_path():
 base=_pre_integration_database_path()
 extra=integrated_database_path()
 if extra is None:return base
 info,_=integrated_manifest()
 fingerprint=hashlib.sha256((str(base)+info['sqlite_sha256']+'vehicle-records-1').encode()).hexdigest()
 dest=_database_cache_dir()/('autoverse_linked_'+fingerprint+'.sqlite')
 if dest.is_file():return dest
 with tempfile.TemporaryDirectory(prefix='autoverse_attach_', dir=_database_cache_dir())as temporary:
  output=Path(temporary)/'catalog.sqlite';shutil.copyfile(base,output)
  with sqlite3.connect(output)as db,sqlite3.connect(extra.as_uri()+'?mode=ro&immutable=1',uri=True)as values:
   _configure_sqlite(db, 'main')
   _configure_sqlite(values, 'main')
   db.execute('PRAGMA journal_mode=OFF')
   db.execute('PRAGMA synchronous=OFF')
   db.execute('ALTER TABLE vehicles ADD COLUMN origin_override TEXT')
   def updates():
    for vid,year,basis,code in values.execute('SELECT vehicle_id,stored_year,year_basis,country_code FROM records'):
     yield year,_updated_year_kind(basis,year),basis or'연도 미확인',code or'UNKNOWN',vid
   db.executemany('UPDATE vehicles SET year=?,year_kind=?,year_label_ko=?,origin_override=? WHERE vehicle_id=?',updates())
   db.execute('CREATE INDEX idx_integrated_country ON vehicles(origin_override,year)')
   db.execute('CREATE TABLE integrated_release(fingerprint TEXT NOT NULL)')
   db.execute('INSERT INTO integrated_release VALUES(?)',(fingerprint,));db.commit()
  os.replace(output,dest)
 return dest

_EFFECTIVE_ORIGIN="COALESCE(v.origin_override,m.origin_code,'UNKNOWN')"
if integrated_manifest()[0]:
 FIELDS='v.vehicle_id,v.year,v.year_kind,v.year_label_ko,v.source_kind,n.name_ko AS model_ko,m.name_ko AS maker_ko,m.maker_key,'+_EFFECTIVE_ORIGIN+' AS origin_code'

def conditions(query='',year=None,countries=None,maker=None,strict_model=False,unknown_year=False):
 where,values=_pre_integration_conditions(query,year,countries,maker,strict_model,unknown_year)
 if integrated_manifest()[0]:where=where.replace("COALESCE(m.origin_code,'UNKNOWN')",_EFFECTIVE_ORIGIN)
 return where,values

@functools.lru_cache(maxsize=24)
def country_counts(query='',year=None,strict_model=False,unknown_year=False):
 where,values=conditions(query,year,None,None,strict_model,unknown_year)
 expression=_EFFECTIVE_ORIGIN if integrated_manifest()[0]else"COALESCE(m.origin_code,'UNKNOWN')"
 with connection()as con:
  rows=con.execute('SELECT '+expression+' AS code,COUNT(*) AS n'+BASE+where+' GROUP BY '+expression,values).fetchall()
 return {row['code']:row['n']for row in rows}

@functools.lru_cache(maxsize=1)
def manifest():
 result=_pre_integration_manifest()
 info,_=integrated_manifest()
 if info:
  result['country_coverage']=country_counts()
  result['integrated_statistics']=info.get('statistics',{})
  result['integrated_data_date']=info.get('data_date','')
 return result

@functools.lru_cache(maxsize=512)
def _integrated_record(vehicle_id):
 path=integrated_database_path()
 if path is None:return None
 with sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)as db:
  db.row_factory=sqlite3.Row
  row=db.execute('''SELECT r.*,s.payload AS specs,h.payload AS history,
   a.payload AS source_urls,b.payload AS country_sources,c.payload AS year_sources
   FROM records r LEFT JOIN spec_sets s ON s.id=r.spec_id
   LEFT JOIN history_sets h ON h.id=r.history_id
   LEFT JOIN source_sets a ON a.id=r.sources_id
   LEFT JOIN source_sets b ON b.id=r.country_source_id
   LEFT JOIN source_sets c ON c.id=r.year_source_id WHERE r.vehicle_id=?''',(vehicle_id,)).fetchone()
 return dict(row)if row else None

def load_details(vehicle_id):
 previous=_pre_integration_load_details(vehicle_id)
 row=_integrated_record(vehicle_id)
 if not row:return previous
 result=dict(previous)
 if row['specs']:
  existing=previous.get('specifications',[])
  added=json.loads(row['specs'])
  if isinstance(added,list):
   result['specifications']=(existing if isinstance(existing,list) else [])+added
 history=json.loads(row['history'])if row['history']else{}
 if history.get('history_ko')and not result.get('history_ko'):
  result['history_ko']=history['history_ko']
  result['history_scope_ko']='모델 계보에 대한 역사 설명입니다. 개별 차량의 세대나 연식을 새로 확정한 자료는 아닙니다.'
 sources=[x for x in previous.get('sources',[])if isinstance(x,dict)]
 for field,label in [('source_urls','제원 원자료'),('country_sources','제조사 국적 근거'),('year_sources','연도 근거')]:
  for url in json.loads(row[field]or'[]'):sources.append({'label_ko':label,'url':url})
 for url in history.get('sources',[]):sources.append({'label_ko':'자동차 역사 원자료','url':url})
 seen=set();result['sources']=[]
 for source in sources:
  url=source.get('url','')
  if not url.startswith('https://')or url in seen:continue
  seen.add(url);result['sources'].append(source)
 result['vehicle_id']=vehicle_id;result['schema_version']=1
 if row['country']and not row['country_code']:
  result['origin_note_ko']='제조사 국적 원자료: '+row['country']+' (지도에는 단일 국가로 배정하지 않았습니다.)'
 return result


# AUTOVERSE: all-model display-level deduplication. Original vehicle_id rows remain intact.
# A source occurrence is NOT a display vehicle. Generation/FL signals split a group only
# when two explicitly distinguishable generations/versions coexist in the same model year.
import unicodedata
from contextlib import contextmanager as _av_contextmanager

_AV_SUFFIX = re.compile(
 r'(?<!\w)(?:hybrid|plug[ -]?in|phev|mhev|hev|bev|ev|electric|diesel|gasoline|petrol|lpg|cng|'
 r'2wd|4wd|awd|fwd|rwd|dct|cvt|a[ /-]?t|m[ /-]?t|automatic|manual|'
 r't[ -]?gdi|gdi|crdi|tdi|tsi|turbo|mpi|gpl|hdi|bluehdi|puretech|ecoboost|'
 r'prestige|noblesse|signature|inspiration|exclusive|premium|luxury|limited|'
 r'standard|business|executive|elegance|comfort|trend|active|base|'
 r'gt[ -]?line|n[ -]?line|x[ -]?line|s[ -]?line|sport[ -]?package|'
 r'long[ -]?range|performance|sel|se|le|lx|ex|sx|xle|xse|'
 r'\d[.,]\d\s*(?:litre|liter|liters|l|t|리터)?|\d{2,4}\s*(?:hp|ps|bhp|kw|마력))(?=\W|$)|'
 r'(?:하이브리드|플러그인하이브리드|전기차?|가솔린|휘발유|디젤|경유|'
 r'사륜구동|이륜구동|자동변속기|수동변속기|터보|프레스티지|노블레스|'
 r'시그니처|인스퍼레이션|익스클루시브|프리미엄|럭셔리|스탠다드|'
 r'트렌디|스타일|베이직|스마트|모던|스포츠패키지|컴포트|어스|웨이브|에어)', re.I)
_AV_PRE = re.compile(r'\b(?:pre[ -]?(?:facelift|face[ -]?lift)|before[ -]?facelift)\b|변경전|부분변경이전',re.I)
_AV_FL = re.compile(r'\b(?:facelift|face[ -]?lift|lci|f[ /-]?l)\b|페이스리프트|부분변경',re.I)
_AV_GEN = re.compile(
 r'(?<![a-z0-9])(?:sg2|cn7|nx4|nx5|nq5|dl3|gl3|dn8|bn7|gn7|'
 r'\b(?:sl|ql|de|ad|md|lf|yf|tf|jf|ja|sk3|sp2|sp3|nm|ka4|mq4)\b|'
 r'[efg]\d{2}|w\d{3}|\bmk\s*(?:[ivx]+|\d+)\b|'
 r'\bgen(?:eration)?\s*[1-9]\b)(?![a-z0-9])|[1-9]세대',re.I)
_AV_BODY = re.compile(r'(?<!\w)(?:suv|sedan|hatchback|fastback|crossover|estate|wagon|touring|coupe|mpv|cabrio|cabriolet|roadster|convertible)(?!\w)',re.I)
_AV_ROMAN = re.compile(r'(?<![a-z0-9])(?:ii|iii|iv|v|vi|vii|viii|ix)(?![a-z0-9])',re.I)
_AV_YEAR = re.compile(r'(?<!\d)(?:19[0-9]{2}|20[0-9]{2})(?!\d)')
_AV_PREFIX = re.compile(r'\b(?:the[ -]+(?:all[ -]+)?new|all[ -]+new|new|my|model[ -]?year)\b|(?:더\s*뉴|올\s*뉴|디\s*올\s*뉴|신형)',re.I)
_AV_MAKER_WORDS = {
 'kia':['kia','기아','kia motors'], 'hyundai':['hyundai','현대','hyundai motor'],
 'bmw':['bmw','비엠더블유'], 'genesis':['genesis','제네시스'],
 'mercedesbenz':['mercedes-benz','mercedes','benz','메르세데스벤츠','벤츠'],
 'toyota':['toyota','토요타','도요타'], 'honda':['honda','혼다'],
 'audi':['audi','아우디'], 'volkswagen':['volkswagen','vw','폭스바겐'],
 'tesla':['tesla','테슬라'], 'ford':['ford','포드']}
# Only confirmed common market-language spellings are mapped to the same display label.
_AV_ROOT_ALIAS = {
 '니로':'niro','니로플러스':'niroplus', '셀토스':'seltos','스포티지':'sportage',
 '쏘렌토':'sorento','모닝':'picanto','피칸토':'picanto',
 '아반떼':'elantra','엘란트라':'elantra','쏘나타':'sonata',
 '투싼':'tucson','그랜저':'grandeur','싼타페':'santafe',
 '카니발':'carnival','봉고':'bongo','레이':'ray','코나':'kona',
 'k3':'k3','k5':'k5','k8':'k8','k9':'k9',
 '아이오닉5':'ioniq5','아이오닉6':'ioniq6','아이오닉9':'ioniq9',
 '모델3':'model3','모델y':'modely','모델s':'models',
 'gv70':'gv70','gv80':'gv80','g70':'g70','g80':'g80','g90':'g90',
}
_AV_ALIAS_NAMES = sorted(_AV_ROOT_ALIAS, key=len,reverse=True)

def _av_nfkc(s):
 return unicodedata.normalize('NFKC',str(s or '')).strip().lower()

def _av_scrub(text,maker=''):
 s=_av_nfkc(text)
 s=re.split(r'\s*[·•|]\s*',s,1)[0]
 s=_AV_YEAR.sub(' ',s)
 s=_AV_PREFIX.sub(' ',s)
 s=_AV_BODY.sub(' ',s)
 # Edition/generation Roman numerals are not model names after a model token.
 if len(s.split())>1:s=_AV_ROMAN.sub(' ',s)
 s=_AV_GEN.sub(' ',s)
 s=_AV_PRE.sub(' ',s)
 s=_AV_FL.sub(' ',s)
 s=_AV_SUFFIX.sub(' ',s)
 # Any leftover engine code/power in parentheses should not become a model name.
 s=re.sub(r'\([^)]*(?:\d[.,]\d|hp|ps|kw|마력|engine|엔진)[^)]*\)',' ',s,flags=re.I)
 s=re.sub(r'(?<!\w)\d+(?:cv|ch|bhp|hp|ps|kw|마력)(?!\w)',' ',s,flags=re.I)
 for w in _AV_MAKER_WORDS.get(str(maker or '').lower().replace('-','').replace('_',''),[]):
  s=re.sub(r'^\s*'+re.escape(w)+r'(?=\W|$)',' ',s,flags=re.I)
 return re.sub(r'[^a-z0-9가-힣]+','',s)

@functools.lru_cache(maxsize=2048)
def _av_root(maker,raw,ko):
 a=_av_scrub(raw,maker)
 b=_av_scrub(ko,maker)
 # Known Korean native label matches its official international model spelling.
 for val in (a,b):
  if val in _AV_ROOT_ALIAS:return _AV_ROOT_ALIAS[val]
 # English source names usually supply the most consistent cross-market key.
 # Strip the manufacturer prefix and residual configuration suffix above.
 return a or b or normalize(raw or ko)

@functools.lru_cache(maxsize=2048)
def _av_gen(raw,ko):
 s=_av_nfkc(raw)+' '+_av_nfkc(ko)
 x=_AV_GEN.search(s)
 return re.sub(r'\s+','',x.group(0)) if x else ''

@functools.lru_cache(maxsize=2048)
def _av_facelift(raw,ko):
 s=_av_nfkc(raw)+' '+_av_nfkc(ko)
 return 'pre' if _AV_PRE.search(s) else 'fl' if _AV_FL.search(s) else ''

@functools.lru_cache(maxsize=2048)
def _av_display(text,raw,maker):
 s=str(text or raw or '').strip()
 # Display the chosen record's trimmed label without hiding its source ID.
 s=_AV_YEAR.sub(' ',s)
 s=_AV_PREFIX.sub(' ',s)
 s=_AV_BODY.sub(' ',s)
 # Edition/generation Roman numerals are not model names after a model token.
 if len(s.split())>1:s=_AV_ROMAN.sub(' ',s)
 s=_AV_GEN.sub(' ',s)
 s=_AV_SUFFIX.sub(' ',s)
 s=re.sub(r'\([^)]*(?:\d[.,]\d|hp|ps|kw|마력)[^)]*\)',' ',s,flags=re.I)
 s=re.sub(r'\s+',' ',s).strip(' ·•|,()[]')
 return s or str(text or raw or '')

_av_prev_connection=connection
_av_base=BASE
@functools.lru_cache(maxsize=1)
def _av_index_path():
 """Once per deployed catalog, build a small reusable, atomic SQLite search index."""
 source=database_path()
 stat=source.stat()
 fingerprint=hashlib.sha256((str(source.resolve())+':'+str(stat.st_size)+':'+str(stat.st_mtime_ns)+':nation-universal-v3').encode()).hexdigest()[:24]
 target=_database_cache_dir()/('autoverse_display_index_'+fingerprint+'.sqlite')
 if target.is_file():
  try:
   with sqlite3.connect(target.as_uri()+'?mode=ro&immutable=1',uri=True) as c:
    if c.execute("SELECT fingerprint FROM av_meta").fetchone()==(fingerprint,):return target
  except (sqlite3.Error,OSError):pass
 with tempfile.TemporaryDirectory(prefix='autoverse_display_build_') as d:
  output=Path(d)/'display.sqlite'
  with sqlite3.connect(output) as dest, _av_prev_connection() as original:
   dest.execute('PRAGMA synchronous=OFF')
   dest.execute('PRAGMA journal_mode=OFF')
   dest.execute('CREATE TABLE vehicle_keys(vehicle_id TEXT PRIMARY KEY,root TEXT NOT NULL,gen TEXT,face TEXT,origin TEXT NOT NULL,brand TEXT NOT NULL)')
   cursor=original.execute('SELECT v.vehicle_id,m.maker_key,n.raw_name,n.name_ko,m.origin_code'+_av_base)
   dest.executemany('INSERT INTO vehicle_keys VALUES(?,?,?,?,?,?)',(
      (vid,_av_root(maker,raw,ko),_av_gen(raw,ko),_av_facelift(raw,ko),_av_maker_origin(maker,origin),_av_brand_for_record(maker,raw,ko))
      for vid,maker,raw,ko,origin in cursor))
   dest.execute('CREATE INDEX ix_av_keys_root ON vehicle_keys(root)')
   dest.execute('CREATE TABLE av_meta(fingerprint TEXT NOT NULL)')
   dest.execute('INSERT INTO av_meta VALUES(?)',(fingerprint,))
   dest.commit()
  os.replace(output,target)
 return target

@_av_contextmanager
def connection():
 with _av_prev_connection() as con:
  idx=_av_index_path()
  con.execute('ATTACH DATABASE ? AS av_idx',(idx.as_uri()+'?mode=ro&immutable=1',))
  _configure_sqlite(con, 'main', 'av_idx')
  yield con

# Original schema and original vehicle IDs are not modified.
BASE=_av_base+' JOIN av_idx.vehicle_keys k ON k.vehicle_id=v.vehicle_id '
FIELDS='v.vehicle_id,v.year,v.year_kind,v.year_label_ko,v.source_kind,n.name_ko AS model_ko,m.name_ko AS maker_ko,k.brand AS maker_key,k.origin AS origin_code'
_AV_FIELDS=FIELDS+',n.raw_name AS raw_model,k.root AS av_root,k.gen AS av_gen,k.face AS av_face,k.body AS av_body'
def _av_cte(where):
 return ('WITH filtered AS (SELECT '+_AV_FIELDS+BASE+where+'),'
  'signals AS (SELECT maker_key,av_root,year,COUNT(DISTINCT NULLIF(av_gen,\'\')) AS gen_types,'
  'COUNT(DISTINCT NULLIF(av_face,\'\')) AS face_types FROM filtered GROUP BY maker_key,av_root,year),'
  'named AS (SELECT f.*,'
  " CASE WHEN s.gen_types>1 THEN COALESCE(NULLIF(f.av_gen,''),'unverified') ELSE '' END AS kept_gen,"
  " CASE WHEN s.face_types>1 THEN COALESCE(NULLIF(f.av_face,''),'unverified') ELSE '' END AS kept_face,"
  " CASE WHEN f.year IS NULL THEN f.vehicle_id ELSE '' END AS unknown_id "
  'FROM filtered f JOIN signals s ON f.maker_key=s.maker_key AND f.av_root=s.av_root '
  'AND (f.year=s.year OR (f.year IS NULL AND s.year IS NULL))),'
  'ranked AS (SELECT named.*,'
  'ROW_NUMBER() OVER (PARTITION BY maker_key,av_root,year,kept_gen,kept_face,unknown_id '
  "ORDER BY CASE WHEN year_kind='model' THEN 0 ELSE 1 END,"
  " CASE WHEN source_kind='master' THEN 0 ELSE 1 END,LENGTH(model_ko),vehicle_id) AS rn,"
  'COUNT(*) OVER (PARTITION BY maker_key,av_root,year,kept_gen,kept_face,unknown_id) AS linked_record_count '
  'FROM named) ')

def search(query='',year=None,countries=None,maker=None,strict_model=False,unknown_year=False,page=1,page_size=18):
 countries=tuple(countries) if countries is not None else None
 where,values=conditions(query,year,countries,maker,strict_model,unknown_year)
 page=max(1,int(page))
 cte=_av_cte(where)
 with connection() as con:
  total=con.execute(cte+'SELECT COUNT(*) FROM ranked WHERE rn=1',values).fetchone()[0]
  page_size=max(1,total) if page_size is None else min(60,max(1,int(page_size)))
  pages=max(1,(total+page_size-1)//page_size)
  page=min(page,pages)
  rows=con.execute(cte+'SELECT ranked.vehicle_id,ranked.year,year_kind,year_label_ko,source_kind,model_ko,raw_model,'
      'maker_ko,maker_key,origin_code,'
      'kept_gen,kept_face,av_body,av_root,av_group,first_year,last_year,known_year_count,'
      'source_count AS linked_record_count FROM ranked JOIN av_idx.cards ON cards.group_id=av_group WHERE rn=1 '
      'ORDER BY maker_ko,model_ko,ranked.year DESC,ranked.vehicle_id LIMIT ? OFFSET ?',values+[page_size,(page-1)*page_size]).fetchall()
 result=[]
 for r in rows:
  entry=dict(r)
  entry['model_ko']=_av_display(entry['model_ko'],entry['raw_model'],entry['maker_key'])
  result.append(entry)
 return {'total':total,'page':page,'pages':pages,'rows':result}

@functools.lru_cache(maxsize=24)
def country_counts(query='',year=None,strict_model=False,unknown_year=False):
 where,values=conditions(query,year,None,None,strict_model,unknown_year)
 cte=_av_cte(where)
 with connection() as con:
  rows=con.execute(cte+"SELECT COALESCE(origin_code,'UNKNOWN') AS code,COUNT(*) AS n "
                   'FROM ranked WHERE rn=1 GROUP BY COALESCE(origin_code,\'UNKNOWN\')',values).fetchall()
 return {r['code']:r['n'] for r in rows}

@functools.lru_cache(maxsize=8)
def duplicate_diagnostics(year, maker_key, name_pairs):
 """Exact displayed vs source counts for a few selected model names, using deployed catalog."""
 year=int(year)
 results=[]
 for english,korean in name_pairs:
  where,vals=conditions('',year,None,maker_key,False,False)
  suffix=' AND (LOWER(n.raw_name) LIKE ? OR LOWER(n.name_ko) LIKE ? OR LOWER(n.search_text) LIKE ?)'
  qs=('%'+english.lower()+'%','%'+korean.lower()+'%','%'+english.lower()+'%')
  with connection() as con:
   row=con.execute(_av_cte(where+suffix)+'SELECT COUNT(*) raw,COUNT(DISTINCT CASE WHEN rn=1 THEN vehicle_id END) shown '
      'FROM ranked',vals+list(qs)).fetchone()
  results.append({'모델':korean,'원자료 기록':row['raw'],'화면 표시 차량':row['shown']})
 return results

@functools.lru_cache(maxsize=16)
def duplicate_hotspots(year,limit=30):
 """Audit all brands, not only Kia: source rows vs distinct display models."""
 where,values=conditions('',int(year),None,None,False,False)
 sql=(_av_cte(where)+
  'SELECT maker_ko AS 제조사,MIN(model_ko) AS 대표명,year AS 연도,'
  'SUM(linked_record_count) AS 원자료,COUNT(*) AS 표시차량,'
  'SUM(linked_record_count)-COUNT(*) AS 통합기록 '
  'FROM ranked WHERE rn=1 GROUP BY maker_key,av_root,year '
  'HAVING SUM(linked_record_count)>COUNT(*) ORDER BY 통합기록 DESC LIMIT ?')
 with connection() as con:rows=con.execute(sql,values+[int(limit)]).fetchall()
 return [dict(x) for x in rows]


# Universally applied display/nationality integrity fixes (not per-example patches).
_AV_ISO_MAP = {'ABW': 'AW', 'AFG': 'AF', 'AGO': 'AO', 'AIA': 'AI', 'ALA': 'AX', 'ALB': 'AL', 'AND': 'AD', 'ARE': 'AE', 'ARG': 'AR', 'ARM': 'AM', 'ASM': 'AS', 'ATA': 'AQ', 'ATF': 'TF', 'ATG': 'AG', 'AUS': 'AU', 'AUT': 'AT', 'AZE': 'AZ', 'BDI': 'BI', 'BEL': 'BE', 'BEN': 'BJ', 'BES': 'BQ', 'BFA': 'BF', 'BGD': 'BD', 'BGR': 'BG', 'BHR': 'BH', 'BHS': 'BS', 'BIH': 'BA', 'BLM': 'BL', 'BLR': 'BY', 'BLZ': 'BZ', 'BMU': 'BM', 'BOL': 'BO', 'BRA': 'BR', 'BRB': 'BB', 'BRN': 'BN', 'BTN': 'BT', 'BVT': 'BV', 'BWA': 'BW', 'CAF': 'CF', 'CAN': 'CA', 'CCK': 'CC', 'CHE': 'CH', 'CHL': 'CL', 'CHN': 'CN', 'CIV': 'CI', 'CMR': 'CM', 'COD': 'CD', 'COG': 'CG', 'COK': 'CK', 'COL': 'CO', 'COM': 'KM', 'CPV': 'CV', 'CRI': 'CR', 'CUB': 'CU', 'CUW': 'CW', 'CXR': 'CX', 'CYM': 'KY', 'CYP': 'CY', 'CZE': 'CZ', 'DEU': 'DE', 'DJI': 'DJ', 'DMA': 'DM', 'DNK': 'DK', 'DOM': 'DO', 'DZA': 'DZ', 'ECU': 'EC', 'EGY': 'EG', 'ERI': 'ER', 'ESH': 'EH', 'ESP': 'ES', 'EST': 'EE', 'ETH': 'ET', 'FIN': 'FI', 'FJI': 'FJ', 'FLK': 'FK', 'FRA': 'FR', 'FRO': 'FO', 'FSM': 'FM', 'GAB': 'GA', 'GBR': 'GB', 'GEO': 'GE', 'GGY': 'GG', 'GHA': 'GH', 'GIB': 'GI', 'GIN': 'GN', 'GLP': 'GP', 'GMB': 'GM', 'GNB': 'GW', 'GNQ': 'GQ', 'GRC': 'GR', 'GRD': 'GD', 'GRL': 'GL', 'GTM': 'GT', 'GUF': 'GF', 'GUM': 'GU', 'GUY': 'GY', 'HKG': 'HK', 'HMD': 'HM', 'HND': 'HN', 'HRV': 'HR', 'HTI': 'HT', 'HUN': 'HU', 'IDN': 'ID', 'IMN': 'IM', 'IND': 'IN', 'IOT': 'IO', 'IRL': 'IE', 'IRN': 'IR', 'IRQ': 'IQ', 'ISL': 'IS', 'ISR': 'IL', 'ITA': 'IT', 'JAM': 'JM', 'JEY': 'JE', 'JOR': 'JO', 'JPN': 'JP', 'KAZ': 'KZ', 'KEN': 'KE', 'KGZ': 'KG', 'KHM': 'KH', 'KIR': 'KI', 'KNA': 'KN', 'KOR': 'KR', 'KWT': 'KW', 'LAO': 'LA', 'LBN': 'LB', 'LBR': 'LR', 'LBY': 'LY', 'LCA': 'LC', 'LIE': 'LI', 'LKA': 'LK', 'LSO': 'LS', 'LTU': 'LT', 'LUX': 'LU', 'LVA': 'LV', 'MAC': 'MO', 'MAF': 'MF', 'MAR': 'MA', 'MCO': 'MC', 'MDA': 'MD', 'MDG': 'MG', 'MDV': 'MV', 'MEX': 'MX', 'MHL': 'MH', 'MKD': 'MK', 'MLI': 'ML', 'MLT': 'MT', 'MMR': 'MM', 'MNE': 'ME', 'MNG': 'MN', 'MNP': 'MP', 'MOZ': 'MZ', 'MRT': 'MR', 'MSR': 'MS', 'MTQ': 'MQ', 'MUS': 'MU', 'MWI': 'MW', 'MYS': 'MY', 'MYT': 'YT', 'NAM': 'NA', 'NCL': 'NC', 'NER': 'NE', 'NFK': 'NF', 'NGA': 'NG', 'NIC': 'NI', 'NIU': 'NU', 'NLD': 'NL', 'NOR': 'NO', 'NPL': 'NP', 'NRU': 'NR', 'NZL': 'NZ', 'OMN': 'OM', 'PAK': 'PK', 'PAN': 'PA', 'PCN': 'PN', 'PER': 'PE', 'PHL': 'PH', 'PLW': 'PW', 'PNG': 'PG', 'POL': 'PL', 'PRI': 'PR', 'PRK': 'KP', 'PRT': 'PT', 'PRY': 'PY', 'PSE': 'PS', 'PYF': 'PF', 'QAT': 'QA', 'REU': 'RE', 'ROU': 'RO', 'RUS': 'RU', 'RWA': 'RW', 'SAU': 'SA', 'SDN': 'SD', 'SEN': 'SN', 'SGP': 'SG', 'SGS': 'GS', 'SHN': 'SH', 'SJM': 'SJ', 'SLB': 'SB', 'SLE': 'SL', 'SLV': 'SV', 'SMR': 'SM', 'SOM': 'SO', 'SPM': 'PM', 'SRB': 'RS', 'SSD': 'SS', 'STP': 'ST', 'SUR': 'SR', 'SVK': 'SK', 'SVN': 'SI', 'SWE': 'SE', 'SWZ': 'SZ', 'SXM': 'SX', 'SYC': 'SC', 'SYR': 'SY', 'TCA': 'TC', 'TCD': 'TD', 'TGO': 'TG', 'THA': 'TH', 'TJK': 'TJ', 'TKL': 'TK', 'TKM': 'TM', 'TLS': 'TL', 'TON': 'TO', 'TTO': 'TT', 'TUN': 'TN', 'TUR': 'TR', 'TUV': 'TV', 'TWN': 'TW', 'TZA': 'TZ', 'UGA': 'UG', 'UKR': 'UA', 'UMI': 'UM', 'URY': 'UY', 'USA': 'US', 'UZB': 'UZ', 'VAT': 'VA', 'VCT': 'VC', 'VEN': 'VE', 'VGB': 'VG', 'VIR': 'VI', 'VNM': 'VN', 'VUT': 'VU', 'WLF': 'WF', 'WSM': 'WS', 'YEM': 'YE', 'ZAF': 'ZA', 'ZMB': 'ZM', 'ZWE': 'ZW', 'UK': 'GB', 'EL': 'GR', 'XKX': 'XK', 'XK': 'XK', 'KOS': 'XK', 'ROM': 'RO', 'GRE': 'GR', 'GER': 'DE', 'SLO': 'SI', 'SUI': 'CH', 'BUL': 'BG', 'RSA': 'ZA', 'UAE': 'AE', 'KSA': 'SA', 'ENG': 'GB', 'SCO': 'GB', 'WAL': 'GB', 'NIR': 'GB'}
_AV_KNOWN_BRANDS = {'kia': 'KR', 'hyundai': 'KR', 'genesis': 'KR', 'ssangyong': 'KR', 'kgm': 'KR', 'daewoo': 'KR', 'renaultkorea': 'KR', 'bmw': 'DE', 'audi': 'DE', 'volkswagen': 'DE', 'vw': 'DE', 'mercedesbenz': 'DE', 'mercedes': 'DE', 'porsche': 'DE', 'opel': 'DE', 'maybach': 'DE', 'smart': 'DE', 'renault': 'FR', 'peugeot': 'FR', 'citroen': 'FR', 'dsautomobiles': 'FR', 'alpine': 'FR', 'bugatti': 'FR', 'dacia': 'RO', 'skoda': 'CZ', 'seat': 'ES', 'cupra': 'ES', 'jaguar': 'GB', 'landrover': 'GB', 'rollsroyce': 'GB', 'mini': 'GB', 'mg': 'GB', 'lotus': 'GB', 'mclaren': 'GB', 'astonmartin': 'GB', 'bentley': 'GB', 'vauxhall': 'GB', 'rover': 'GB', 'triumph': 'GB', 'morgan': 'GB', 'volvo': 'SE', 'polestar': 'SE', 'saab': 'SE', 'koenigsegg': 'SE', 'fiat': 'IT', 'ferrari': 'IT', 'lamborghini': 'IT', 'maserati': 'IT', 'alfaromeo': 'IT', 'lancia': 'IT', 'abarth': 'IT', 'pagani': 'IT', 'ford': 'US', 'tesla': 'US', 'chevrolet': 'US', 'cadillac': 'US', 'jeep': 'US', 'dodge': 'US', 'chrysler': 'US', 'ram': 'US', 'lincoln': 'US', 'buick': 'US', 'gmc': 'US', 'rivian': 'US', 'lucid': 'US', 'toyota': 'JP', 'lexus': 'JP', 'honda': 'JP', 'acura': 'JP', 'nissan': 'JP', 'infiniti': 'JP', 'subaru': 'JP', 'mazda': 'JP', 'suzuki': 'JP', 'mitsubishi': 'JP', 'isuzu': 'JP', 'daihatsu': 'JP', 'byd': 'CN', 'geely': 'CN', 'chery': 'CN', 'greatwall': 'CN', 'haval': 'CN', 'nio': 'CN', 'xpeng': 'CN', 'li': 'CN', 'zeekr': 'CN', 'hongqi': 'CN', 'holden': 'AU', 'tata': 'IN', 'mahindra': 'IN', 'maruti': 'IN', 'proton': 'MY', 'perodua': 'MY'}
_AV_MAKER_NAMES = {'kia': '기아', 'hyundai': '현대', 'genesis': '제네시스', 'ssangyong': '쌍용', 'kgm': 'KGM', 'bmw': 'BMW', 'audi': '아우디', 'volkswagen': '폭스바겐', 'vw': '폭스바겐', 'mercedesbenz': 'Mercedes-Benz', 'mercedes': 'Mercedes-Benz', 'porsche': '포르쉐', 'opel': '오펠', 'maybach': 'Mercedes-Maybach', 'smart': 'smart', 'renault': '르노', 'peugeot': '푸조', 'citroen': '시트로엥', 'dsautomobiles': 'DS Automobiles', 'alpine': '알핀', 'bugatti': '부가티', 'dacia': '다치아', 'skoda': 'Škoda', 'seat': 'SEAT', 'cupra': 'CUPRA', 'jaguar': '재규어', 'landrover': 'Land Rover', 'rollsroyce': 'Rolls-Royce', 'mini': 'MINI', 'mg': 'MG', 'lotus': 'Lotus', 'mclaren': 'McLaren', 'astonmartin': 'Aston Martin', 'bentley': 'Bentley', 'vauxhall': 'Vauxhall', 'rover': 'Rover', 'triumph': 'Triumph', 'morgan': 'Morgan', 'volvo': '볼보', 'polestar': 'Polestar', 'saab': 'Saab', 'koenigsegg': 'Koenigsegg', 'fiat': 'FIAT', 'ferrari': '페라리', 'lamborghini': '람보르기니', 'maserati': '마세라티', 'alfaromeo': 'Alfa Romeo', 'lancia': 'Lancia', 'abarth': 'Abarth', 'pagani': 'Pagani', 'ford': '포드', 'tesla': '테슬라', 'chevrolet': '쉐보레', 'cadillac': '캐딜락', 'jeep': 'Jeep', 'dodge': 'Dodge', 'chrysler': 'Chrysler', 'ram': 'RAM', 'lincoln': 'Lincoln', 'buick': 'Buick', 'gmc': 'GMC', 'rivian': 'Rivian', 'lucid': 'Lucid', 'toyota': '토요타', 'lexus': '렉서스', 'honda': '혼다', 'acura': 'Acura', 'nissan': '닛산', 'infiniti': 'Infiniti', 'subaru': '스바루', 'mazda': 'Mazda', 'suzuki': '스즈키', 'mitsubishi': '미쓰비시', 'isuzu': '이스즈', 'daihatsu': '다이하쓰', 'byd': 'BYD', 'geely': 'Geely', 'chery': 'Chery', 'greatwall': 'GWM', 'haval': 'Haval', 'nio': 'NIO', 'xpeng': 'XPENG', 'zeekr': 'ZEEKR', 'hongqi': '홍치', 'holden': 'Holden', 'tata': 'Tata', 'mahindra': 'Mahindra', 'maruti': 'Maruti Suzuki', 'proton': 'Proton', 'perodua': 'Perodua'}

def _av_maker_token(s):
 return re.sub(r'[^a-z0-9]','',str(s or '').casefold())

def _av_country_code(value):
 code=str(value or '').strip().upper()
 if code in ('','UNKNOWN','UNK','N/A','NONE','NULL','ZZ','XX','-','?'):
  return 'UNKNOWN'
 code=_AV_ISO_MAP.get(code,code)
 return code if re.fullmatch(r'[A-Z]{2}',code) else 'UNKNOWN'

def _av_maker_origin(maker,existing):
 return _AV_KNOWN_BRANDS.get(_av_maker_token(maker)) or _av_country_code(existing)

def _av_maker_name(maker,display):
 mk=_av_maker_token(maker)
 if mk in _AV_MAKER_NAMES:return _AV_MAKER_NAMES[mk]
 # Unknown/non-Latin maker names stay unchanged rather than inventing translations.
 return str(display or maker or '제조사 미확인')

# All 249 ISO countries use one normalization; flags for non-ISO region are retained unassigned.


_av_old_scrub=_av_scrub
def _av_scrub(text,maker=''):
 text=re.sub(r'(?<![a-z0-9])\d[.,]\d\s*[dti](?![a-z])',' ',str(text or ''),flags=re.I)
 text=re.sub(r'(?<![a-z0-9])(?:xdrive|sdrive|4matic|quattro|4motion)\s*\d{1,3}[a-z]*',' ',text,flags=re.I)
 root=_av_old_scrub(text,maker)
 # Engine suffixes such as 2.0d, 1.5T, 30d, xDrive30d are configurations, not model names.
 root=re.sub(r'(?<![a-z0-9])\d[.,]\d\s*[dti](?![a-z])','',root)
 root=re.sub(r'(?:xdrive|sdrive|4matic|quattro|4motion)\d{1,3}[a-z]*$','',root)
 # Retain X5 and 3008 model name numbers, do not strip stand-alone numeric names.
 token=_av_maker_token(maker)
 if token and root.startswith(token) and len(root)>len(token)+1:
  root=root[len(token):]
 return root
# do not change the semantically meaningful separate variants like Niro Plus.


_av_source_conditions = conditions
def conditions(query='',year=None,countries=None,maker=None,strict_model=False,unknown_year=False):
 where,values=_av_source_conditions(query,year,countries,maker,strict_model,unknown_year)
 for expression in (_EFFECTIVE_ORIGIN,"COALESCE(m.origin_code,'UNKNOWN')"):
  where=where.replace(expression,'k.origin')
 where=where.replace('m.maker_key=?','k.brand=?')
 if countries is not None and countries:
  start=1 if year is not None else 0
  values[start:start+len(countries)]=[_av_country_code(c) for c in countries]
 return where,values

_av_source_maker_options=maker_options
def maker_options(query='',year=None,countries=None,strict_model=False,unknown_year=False):
 rows=_av_source_maker_options(query,year,countries,strict_model,unknown_year)
 return [dict(row, name_ko=_av_maker_name(row['maker_key'],row['name_ko'])) for row in rows]

_av_source_vehicle=vehicle
def vehicle(vehicle_id):
 row=_av_source_vehicle(vehicle_id)
 if row:row['maker_ko']=_av_maker_name(row['maker_key'],row['maker_ko'])
 return row

# Country names in Korean follow current ISO territory names; map geography is unmodified.
@functools.lru_cache(maxsize=1)
def _av_territory_labels():
 from babel import Locale
 return Locale.parse('ko').territories

def country_name(code):
 code=_av_country_code(code)
 if code=='UNKNOWN':return '국적 확인 중'
 official={'GB':'영국','KR':'대한민국','US':'미국','FR':'프랑스','SI':'슬로베니아','XK':'코소보', 'TW':'대만','HK':'홍콩','MO':'마카오'}
 if code in official:return official[code]
 try: return _av_territory_labels().get(code) or country_names().get(code,'국가명 확인 중')
 except Exception:return country_names().get(code,'국가명 확인 중')

def _map_with_separate_properties(data):
 return {**data, 'features': [
     {**feature, 'properties': dict(feature.get('properties') or {})}
     for feature in data.get('features', ())
 ]}

_av_source_map_for_year=map_for_year
def map_for_year(year):
 data=_map_with_separate_properties(_av_source_map_for_year(year))
 for feature in data.get('features',[]):
  p=feature.get('properties') or {}
  codes=[_av_country_code(c) for c in p.get('country_codes',[])]
  codes=list(dict.fromkeys(c for c in codes if c!='UNKNOWN'))
  if codes:p['country_codes']=codes
  # Historical empires/territories retain their period-specific names.
  if int(year)>=2025 and len(codes)==1:
   name=country_name(codes[0])
   if name!='국가명 확인 중':p['name_ko']=name
 return data

# Format names consistently on results without changing search aliases in SQLite.
_av_old_search=search
def search(query='',year=None,countries=None,maker=None,strict_model=False,unknown_year=False,page=1,page_size=18):
 result=_av_old_search(query,year,countries,maker,strict_model,unknown_year,page,page_size)
 for row in result['rows']:
  row['maker_ko']=_av_maker_name(row['maker_key'],row['maker_ko'])
  raw=str(row.get('raw_model') or '')
  displayed=str(row.get('model_ko') or '')
  # Preserve important alphanumeric model identifiers (X5, i4, EV6, CX-5, 3008).
  raw=re.sub(r'(?<![a-z0-9])\d[.,]\d\s*[dti](?![a-z])',' ',raw,flags=re.I)
  raw=re.sub(r'(?<![a-z0-9])(?:xdrive|sdrive|4matic|quattro|4motion)\s*\d{1,3}[a-z]*',' ',raw,flags=re.I)
  core=_av_display(raw,raw,row['maker_key'])
  is_code=bool(re.search(r'(?i)\b(?:[a-z]{0,3}[- ]?\d{1,4}|\d{3,4}|[a-z]{1,3}[- ]?[a-z0-9]*\d)\b',core))
  if is_code and not re.search(r'\d{2,4}\s*(?:hp|ps|kw)',core,re.I):
   if core and len(core)<=35:row['model_ko']=core
  elif not displayed.strip():row['model_ko']=core or raw
 return result



# AUTOVERSE full-model identity + linked-record detail aggregation, v4.
# Keep raw vehicle IDs and the source catalog immutable.
# Configuration labels (wheel size, drivetrain, tire, options) are not new cars.
_AV_CONFIG_NOTE = re.compile(
 r'(?i)\b(?:\d{1,2}\s*(?:inch(?:es)?|in\.?|인치|\")\s*(?:alloy\s*)?(?:wheel\s*s?|rim\s*s?|휠|타이어)?|'
 r'(?:wheel\s*size|rim\s*size|휠\s*크기|wheel\s*diameter)\s*[:=]?\s*\d{1,2}\s*(?:in(?:ch)?|인치)?|'
 r'(?:with\s*)?(?:\d{1,2}\s*(?:inch|in)\s*)?(?:alloy\s*)?(?:wheel\s*s?|rim\s*s?)\s*(?:package|option)|'
 r'(?:tire|tyre|wheel)\s*package|\d{3}\s*/\s*\d{2}\s*r\d{2})\b|'
 r'\b(?:19|20|21|22)\s*인치(?:\s*(?:휠|타이어))?', re.I)
_AV_CONFIG_EXTRAS = re.compile(
 r'(?i)(?<![a-z0-9])(?:dual\s*motor|single\s*motor|rear\s*wheel\s*drive|'
 r'all\s*wheel\s*drive|front\s*wheel\s*drive|long\s*range|standard\s*range|'
 r'sport\s*edition|launch\s*edition|first\s*edition|'
 r'\d{1,3}\s*(?:kwh|kwh battery)|\d{1,3}\s*kw\s*motor)(?![a-z0-9])', re.I)
_AV_REMOVE_INSIDE_PARENS = re.compile(
 r'(?i)^\s*(?:\d{1,2}\s*(?:inch|inches|in|인치)|'
 r'\d{2,3}\s*kw|\d[.,]\d\s*(?:l|t|liter)|'
 r'(?:19|20|21|22)\s*인치|'
 r'wheel|tire|tyre|rim|awd|fwd|rwd|4wd|2wd|'
 r'hev|phev|bev|ev|hybrid|electric|diesel|gasoline|petrol|'
 r'performance|long\s*range|standard\s*range|'
 r'\d{2,3}\s*(?:hp|ps|kw)).*$',re.I)

def _av_clean_variant_name(s):
 s=str(s or '')
 # Keep parenthesized actual independent model names; remove only configuration parentheses.
 s=re.sub(r'\(([^)]*)\)',lambda m:' ' if _AV_REMOVE_INSIDE_PARENS.match(m.group(1)) else m.group(0),s)
 s=_AV_CONFIG_NOTE.sub(' ',s)
 s=_AV_CONFIG_EXTRAS.sub(' ',s)
 s=re.sub(r'\b(?:18|19|20|21|22)\s*(?:inch|in|인치)\s*(?:wheel|휠|타이어)s?\b',' ',s,flags=re.I)
 return re.sub(r'\s+',' ',s).strip(' ·•|,()[]')

# Reuse existing normalization logic for every manufacturer. Non-configuration model
# identifiers such as EV6, i4, X5, and 3008 are deliberately not removed.
_av_scrub_before_v4=_av_scrub
def _av_scrub(text,maker=''):
 return _av_scrub_before_v4(_av_clean_variant_name(text),maker)

_av_display_before_v4=_av_display
def _av_display(text,raw,maker):
 return _av_display_before_v4(_av_clean_variant_name(text),_av_clean_variant_name(raw),maker)

# A few non-semantic catalog suffixes require *explicit* model label aliases.
# Never discard "Fe" globally: Santa Fe is a genuine, different model name.
_AV_ROOT_ALIAS.update({'nirofe':'niro', '니로fe':'niro'})

# Index fingerprint changes on deployment even when source catalog does not.
_av_index_path_original=_av_index_path
@functools.lru_cache(maxsize=1)
def _av_index_path():
 # Existing index builder uses _av_scrub and _av_display dynamically. Change its
 # target filename via the source-code version salt, without replacing raw DB.
 return _av_index_path_v4()

@_build_once
def _av_index_path_v4():
 source=database_path();stat=source.stat()
 salt='av-v7-market-alias-historical-labels-20261109'
 fingerprint=hashlib.sha256((str(source.resolve())+':'+str(stat.st_size)+':'+str(stat.st_mtime_ns)+':'+salt).encode()).hexdigest()[:24]
 target=_database_cache_dir()/('autoverse_display_index_'+fingerprint+'.sqlite')
 if target.is_file():
  try:
   with sqlite3.connect(target.as_uri()+'?mode=ro&immutable=1',uri=True) as c:
    if c.execute('SELECT fingerprint FROM av_meta').fetchone()==(fingerprint,):return target
  except (sqlite3.Error,OSError):pass
 with tempfile.TemporaryDirectory(prefix='autoverse_display_v4_') as d:
  output=Path(d)/'display.sqlite'
  with sqlite3.connect(output) as dest,_av_prev_connection() as original:
   dest.execute('PRAGMA synchronous=OFF');dest.execute('PRAGMA journal_mode=OFF')
   dest.execute('CREATE TABLE vehicle_keys(vehicle_id TEXT PRIMARY KEY,root TEXT NOT NULL,gen TEXT,face TEXT,origin TEXT NOT NULL,brand TEXT NOT NULL)')
   cursor=original.execute('SELECT v.vehicle_id,m.maker_key,n.raw_name,n.name_ko,m.origin_code'+_av_base)
   dest.executemany('INSERT INTO vehicle_keys VALUES(?,?,?,?,?,?)',(
     (vid,_av_root(maker,raw,ko),_av_gen(raw,ko),_av_facelift(raw,ko),_av_maker_origin(maker,origin),_av_brand_for_record(maker,raw,ko))
     for vid,maker,raw,ko,origin in cursor))
   dest.execute('CREATE INDEX ix_av_root_year ON vehicle_keys(root,origin)')
   dest.execute('CREATE TABLE av_meta(fingerprint TEXT NOT NULL)')
   dest.execute('INSERT INTO av_meta VALUES(?)',(fingerprint,));dest.commit()
  os.replace(output,target)
 return target

@functools.lru_cache(maxsize=8)
def _av_group_members(vehicle_id):
 """Return originals represented by a displayed vehicle, preserving gen/FL signals."""
 with connection() as con:
  target=con.execute('SELECT v.year,k.brand,k.root,k.gen,k.face FROM vehicles v '
   'JOIN models n ON n.model_id=v.model_id JOIN av_idx.vehicle_keys k ON k.vehicle_id=v.vehicle_id '
   'WHERE v.vehicle_id=?',(vehicle_id,)).fetchone()
  if not target:return ()
  if target['year'] is None:return ((vehicle_id,'',''),)
  candidates=con.execute('SELECT v.vehicle_id,k.gen,k.face,n.raw_name,n.name_ko FROM vehicles v '
   'JOIN models n ON n.model_id=v.model_id JOIN av_idx.vehicle_keys k ON k.vehicle_id=v.vehicle_id '
   'WHERE v.year=? AND k.brand=? AND k.root=? '
   'ORDER BY v.vehicle_id',(target['year'],target['brand'],target['root'])).fetchall()
  gens={r['gen'] for r in candidates if r['gen']}
  faces={r['face'] for r in candidates if r['face']}
  matched=[(r['vehicle_id'],r['raw_name'],r['name_ko']) for r in candidates
   if (len(gens)<=1 or r['gen']==target['gen']) and
      (len(faces)<=1 or r['face']==target['face'])]
  return tuple(matched) if matched else ((vehicle_id,'',''),)

_AV_FUEL_TEXT={
 'gasoline':'휘발유','petrol':'휘발유','benzin':'휘발유','gas':'휘발유',
 'diesel':'경유','diesel fuel':'경유','lpg':'LPG','cng':'CNG',
 'electric':'전기','electricity':'전기','battery electric':'전기',
 'bev':'전기','ev':'전기','hev':'하이브리드','hybrid':'하이브리드',
 'phev':'플러그인 하이브리드','plug-in hybrid':'플러그인 하이브리드',
 'hydrogen':'수소','fuel cell':'수소(연료전지)','petrol/electric':'휘발유·전기',
 'gasoline/electric':'휘발유·전기','diesel/electric':'경유·전기',
 '휘발유':'휘발유','가솔린':'휘발유','경유':'경유','디젤':'경유',
 '전기':'전기','전기차':'전기','하이브리드':'하이브리드',
 '플러그인하이브리드':'플러그인 하이브리드',
}

def _av_is_fuel_field(label):
 s=re.sub(r'[^a-z0-9가-힣]','',str(label or '').casefold())
 return s in ('연료','연료종류','연료유형','연료구분','동력원','fuel','fueltype','fuelkind','fuelcategory','fuelsource')

def _av_fuel_word(value, spec=None):
 raw=str(value or '').strip();key=re.sub(r'\s+',' ',raw.casefold())
 if key in _AV_FUEL_TEXT:return _AV_FUEL_TEXT[key]
 # No universal numeric fuel codebook exists. Honour explicit source codebook
 # when supplied; otherwise mark the original code as unresolved.
 if re.fullmatch(r'\d+(?:\.0+)?',raw):
  book=(spec or {}).get('codebook') or (spec or {}).get('enum_map') or {}
  if isinstance(book,dict) and (raw in book or str(int(float(raw))) in book):
   return _av_fuel_word(book.get(raw,book.get(str(int(float(raw))))),{})
  return '원자료 코드 '+raw+' (정의 미확인)'
 return raw

def _av_fuels_in_name(name):
 s=str(name or '').casefold();out=[]
 # Named variants are evidence of marketed powertrain; not a decoded fuel enum.
 for pat,label in [(r'\bphev\b|plug[ -]?in\s*hybrid|플러그인\s*하이브리드','플러그인 하이브리드'),
  (r'\bhev\b|\bmhev\b|\bhybrid\b|하이브리드','하이브리드'),
  (r'\bbev\b|\bev\b|\belectric\b|전기차','전기'),
  (r'\bdiesel\b|\btdi\b|\bcrdi\b|경유|디젤','경유'),
  (r'\bgasoline\b|\bpetrol\b|\bgdi\b|휘발유|가솔린','휘발유')]:
  if re.search(pat,s):out.append(label)
 return out

def _av_number(value):
 if isinstance(value,bool):return None
 if isinstance(value,(int,float)):
  f=float(value);return f if math.isfinite(f) else None
 s=str(value or '').strip()
 if not s:return None
 s=re.sub(r'(?<=\d),(?=\d{3}(?:\D|$))','',s)
 try:
  if re.fullmatch(r'[-+]?(?:\d+(?:\.\d*)?|\.\d+)',s):
   f=float(s)
   return f if math.isfinite(f) else None
 except (ValueError,OverflowError):pass
 return None

def _av_numeric_endpoints(spec):
 nums=[]
 for field in ('min','max'):
  f=_av_number(spec.get(field))
  if f is not None:nums.append(f)
 v=spec.get('value')
 f=_av_number(v)
 if f is not None:nums.append(f)
 elif isinstance(v,str):
  parts=re.split(r'\s*[~～–—]\s*|\s+-\s+',v.strip(),maxsplit=1)
  if len(parts)==2:
   first,last=map(_av_number,parts)
   if first is not None and last is not None:nums.extend((first,last))
 return nums

def _av_format_number(v):
 return f'{int(v):,}' if float(v).is_integer() else f'{v:,.6f}'.rstrip('0').rstrip('.')

_AV_SPEC_LABELS={
 'overalllength':'전장','차량길이':'전장',
 'overallwidth':'전폭','차량너비':'전폭',
 'overallheight':'전고','차량높이':'전고',
 'wheelbase':'축거','축간거리':'축거',
 'curbweight':'공차중량','kerbweight':'공차중량',
 'displacement':'배기량','엔진배기량':'배기량',
 'maximumtorque':'최대토크','maxtorque':'최대토크',
 'maximumpower':'최고출력','maxpower':'최고출력','최대출력':'최고출력',
 'drivetrain':'구동방식','drivetype':'구동방식','구동방식':'구동방식',
}
_AV_SPEC_UNITS={
 '밀리미터':'mm','미터':'m','킬로그램':'kg','킬로와트':'kW',
 '킬로와트시':'kWh','㎜':'mm','㎏':'kg','kw':'kW','kwh':'kWh',
 '㎤':'cc','cm3':'cc','cm³':'cc','cc':'cc','n·m':'N·m','nm':'N·m',
}

def _av_merge_specs(all_specs,model_names):
 grouped={}
 for spec in all_specs:
  if not isinstance(spec,dict):continue
  label=str(spec.get('label_ko') or '').strip()
  if not label:continue
  label=_AV_SPEC_LABELS.get(normalize(label),label)
  unit=str(spec.get('unit') or spec.get('unit_ko') or '').strip()
  unit=_AV_SPEC_UNITS.get(unit.casefold(),unit)
  fuel=_av_is_fuel_field(label)
  key=('연료', '') if fuel else (label,unit)
  cell=grouped.setdefault(key,{'label_ko':key[0],'unit':key[1],'numbers':[],'texts':[]})
  val=spec.get('value')
  if fuel:
   if val is not None:cell['texts'].append(_av_fuel_word(val,spec))
  else:
   nums=_av_numeric_endpoints(spec)
   if nums:cell['numbers'].extend(nums)
   elif val is not None and str(val).strip():cell['texts'].append(str(val).strip())
 variant_fuels=[]
 for name in model_names:variant_fuels.extend(_av_fuels_in_name(name))
 if variant_fuels:
  cell=grouped.setdefault(('연료',''),{'label_ko':'연료','unit':'','numbers':[],'texts':[]})
  cell['texts'].extend(variant_fuels)
 output=[]
 for item in grouped.values():
  nums=item['numbers'];texts=list(dict.fromkeys(item['texts']))
  if nums:
   lo,hi=min(nums),max(nums)
   result=_av_format_number(lo) if lo==hi else _av_format_number(lo)+'~'+_av_format_number(hi)
   if texts:result+=', '+', '.join(texts)
  else:result=', '.join(texts) if texts else '미확인'
  output.append({'label_ko':item['label_ko'],'value':result,'unit':item['unit']})
 return output

@functools.lru_cache(maxsize=24)
def load_group_details(vehicle_id):
 """Merge source-linked facts from the same displayed model/year/gen/FL.
 Numeric specifications aggregate as min~max only within the SAME units.
 Unknown fuel code meanings are never guessed. No source database rows are deleted.
 """
 members=_av_group_members(vehicle_id)
 selected=load_details(vehicle_id)
 if not members:return selected
 result=dict(selected)
 all_specs=[];all_names=[];photos=[];sources=[];seen_photos=set();seen_sources=set();histories=[]
 for vid,raw_name,ko_name in members:
  all_names.append(raw_name);all_names.append(ko_name)
  try:detail=load_details(vid)
  except (OSError,ValueError,KeyError,json.JSONDecodeError):continue
  if not isinstance(detail,dict):continue
  all_specs.extend(detail.get('specifications',[]) if isinstance(detail.get('specifications'),list) else [])
  if detail.get('history_ko'):histories.append(str(detail['history_ko']))
  for p in detail.get('photos',[]):
   if not isinstance(p,dict):continue
   loc=p.get('path') or p.get('url')
   if loc and loc not in seen_photos and len(photos)<10:seen_photos.add(loc);photos.append(p)
  for src in detail.get('sources',[]):
   if not isinstance(src,dict):continue
   url=src.get('url')
   if url and url not in seen_sources and len(sources)<100:seen_sources.add(url);sources.append(src)
 result['specifications']=_av_merge_specs(all_specs,all_names)
 if photos:result['photos']=photos
 if sources:result['sources']=sources
 if histories:result['history_ko']=max(histories,key=lambda s:len(s))
 result['linked_original_count']=len(members)
 result['aggregation_truncated']=False
 result['origin_ids_preserved']=True
 return result


# Apply the same public-facing model name in detailed view (not just search cards).
_av_detail_vehicle_before_v4=vehicle
def vehicle(vehicle_id):
 row=_av_detail_vehicle_before_v4(vehicle_id)
 if row:
  row['model_ko']=_av_display(row.get('model_ko'),row.get('model_ko'),row.get('maker_key'))
 return row


# v5: consistent brand identities, modern country labels, and family-level RV names.
# No extra screen/list/flag is created for records lacking an English source name.
_AV_CAMPER_MAKERS = {
 'dethleffs','adria','sunliving','laika','hymer','hobby','knaus',
 'weinsberg','carado','buerstner','burstner','rapido','pilote','rollerteam',
 'benimar','chausson','challenger','eura','euramobil','mobilvetta',
 'mclouis','frankia','concorde','niesmannbischoff','sunlight',
 'autotrail','swift','bailey','eldis','autostar','phoenix','phoeni x',
 'ci','rimor','malibu','carthago',
}
_AV_BRAND_VISIBLE = {
 'fojiaxing':'Fo Jia Xing',
 'jaguarlandroverlimited':'Jaguar Land Rover',
 'jaguarlandrover':'Jaguar Land Rover',
}
_AV_CANONICAL_MODEL_LABELS = {
 ('kia','soul'):'쏘울', ('kia','niro'):'니로',
 ('kia','seltos'):'셀토스',('kia','sportage'):'스포티지',
 ('kia','sorento'):'쏘렌토',('kia','carnival'):'카니발',
 ('hyundai','sonata'):'쏘나타',('hyundai','elantra'):'아반떼',
 ('hyundai','tucson'):'투싼',('hyundai','santafe'):'싼타페',
 ('hyundai','grandeur'):'그랜저',('hyundai','kona'):'코나',
 ('hyundai','ioniq5'):'아이오닉 5',('hyundai','ioniq6'):'아이오닉 6',
 ('genesis','gv70'):'GV70',('genesis','gv80'):'GV80',
}
_AV_ROOT_ALIAS.update({
 '쏘울':'soul','소울':'soul','솔':'soul','soul':'soul',
 '솔에코다이내믹스':'soul','소울에코다이내믹스':'soul',
 'soulecodynamics':'soul',
})

def _av_is_jlr_legal(maker):
 t=_av_maker_token(maker)
 return bool(t=='jlr' or re.search(r'jaguar.*landrover|jaguar.*rover|재규어.*랜드로버|재그아.*랜드로버',t))

def _av_brand_for_record(maker,raw,ko):
 """Classify only brand-identifiable JLR legal-entity records. Others stay in source DB."""
 mk=_av_maker_token(maker)
 if not _av_is_jlr_legal(maker):return mk
 s=_av_nfkc(raw)+' '+_av_nfkc(ko)
 jaguar=bool(re.search(r'(?i)\b(jaguar|f[- ]?pace|e[- ]?pace|i[- ]?pace|f[- ]?type|xj[0-9a-z]*|xf|xe|xk[0-9a-z]*|s[- ]?type)\b|재규어|재그아',s))
 rover=bool(re.search(r'(?i)\b(land\s*rover|range\s*rover|defender|discovery|freelander|evoque|velar|lr[234])\b|랜드\s*로버|디스커버리|디펜더|레인지\s*로버',s))
 # Don't let the manufacturer's name itself classify both brands; examine the model text only.
 if jaguar and not rover:return 'jaguar'
 if rover and not jaguar:return 'landrover'
 return 'jlr_unclassified'

def _av_camper_family(text,maker):
 """Plan/bed/layout suffixes are variants, not distinct motorhome nameplate families."""
 if _av_maker_token(maker) not in _AV_CAMPER_MAKERS:return str(text or '')
 s=str(text or '').strip()
 # E.g. JUST GO T6615, JUST GO T45 -> JUST GO (verified Dethleffs family).
 # E.g. Coral XL 670 SL -> Coral XL. Avoid removing names consisting only of digits.
 if re.search(r'(?i)\b(?:just\s*go|coral(?:\s*xl)?|matrix|compact|ecovip|kosmo|sky\s*wave|sun\s*living)\b',s):
  s=re.sub(r'(?i)\s+(?:T\s*\d{2,5}|[LP]\s*\d{3,5}|\d{3,5})(?:\s+[A-Z]{1,4}|\s+\d[A-Z]?)?\s*$', '', s)
 elif len(s.split())>=3:
  s=re.sub(r'(?i)\s+(?:T\s*\d{2,5}|[LP]\s*\d{3,5}|\d{3,5})(?:\s+[A-Z]{1,4})?\s*$', '', s)
 return s.strip()

_av_scrub_before_v5=_av_scrub
def _av_scrub(text,maker=''):
 s=_av_camper_family(text,maker)
 if _av_maker_token(maker)=='kia':
  s=re.sub(r'(?i)\b(?:eco\s*dynamics|eco\s*dynamic)\b|에코\s*다이내믹스',' ',s)
 return _av_scrub_before_v5(s,maker)

_av_display_before_v5=_av_display
def _av_display(text,raw,maker):
 s=_av_camper_family(text,maker)
 s=_av_display_before_v5(s,_av_camper_family(raw,maker),maker)
 if _av_maker_token(maker)=='kia':
  s=re.sub(r'(?i)\b(?:eco\s*dynamics|eco\s*dynamic)\b|에코\s*다이내믹스',' ',s)
 return re.sub(r'\s+',' ',s).strip()

def _av_final_model_name(maker,display,raw):
 key=_av_root(maker,raw,display)
 if (maker,key) in _AV_CANONICAL_MODEL_LABELS:return _AV_CANONICAL_MODEL_LABELS[(maker,key)]
 if _av_maker_token(maker) in _AV_CAMPER_MAKERS and re.search('[A-Za-z]',str(raw or '')):
  return _av_display(raw,raw,maker) or str(display or raw)
 korean_count=sum('가'<=ch<='힣' for ch in str(display or ''))
 if korean_count>=6 and re.search('[A-Za-z]',str(raw or '')):
  return _av_display(raw,raw,maker) or str(display or raw)
 return _av_display(display,raw,maker) or str(display or raw)

_av_maker_name_before_v5=_av_maker_name
def _av_maker_name(maker,display):
 mk=_av_maker_token(maker)
 if mk in _AV_BRAND_VISIBLE:return _AV_BRAND_VISIBLE[mk]
 value=_av_maker_name_before_v5(maker,display)
 if sum('가'<=ch<='힣' for ch in str(value))>=6 and re.fullmatch(r'[a-z0-9_-]+',str(maker or ''),re.I):
  return mk.upper() if len(mk)<=5 else mk[:1].upper()+mk[1:]
 return value

# Stable national-brand filters. Raw source rows remain available in the original database.
_av_conditions_before_v5=conditions
def conditions(query='',year=None,countries=None,maker=None,strict_model=False,unknown_year=False):
 where,values=_av_conditions_before_v5(query,year,countries,maker,strict_model,unknown_year)
 # Prevent discontinued marque registration/observation dates from masquerading as new model years.
 add=("(k.brand <> 'jlr_unclassified')",
      "NOT (k.brand='holden' AND v.year>2020)",
      "NOT (k.brand='delorean' AND v.year>1982)")
 where+=(' AND ' if where else ' WHERE ')+' AND '.join(add)
 return where,values

@functools.lru_cache(maxsize=24)
def maker_options(query='',year=None,countries=None,strict_model=False,unknown_year=False):
 countries=tuple(countries) if countries is not None else None
 where,values=conditions(query,year,countries,None,strict_model,unknown_year)
 with connection() as con:
  rows=con.execute('SELECT k.brand AS maker_key,MIN(m.name_ko) AS maker_display '+BASE+where+
                   ' GROUP BY k.brand ORDER BY maker_display',values).fetchall()
 return [{'maker_key':r['maker_key'],'name_ko':_av_maker_name(r['maker_key'],r['maker_display'])} for r in rows]

_av_search_before_v5=search
def search(query='',year=None,countries=None,maker=None,strict_model=False,unknown_year=False,page=1,page_size=18):
 countries=tuple(countries) if countries is not None else None
 result=_av_search_before_v5(query,year,countries,maker,strict_model,unknown_year,page,page_size)
 for row in result['rows']:
  row['maker_ko']=_av_maker_name(row['maker_key'],row['maker_ko'])
  row['model_ko']=_av_final_model_name(row['maker_key'],row['model_ko'],row.get('raw_model',''))
 return result

_av_vehicle_before_v5=vehicle
def vehicle(vehicle_id):
 row=_av_vehicle_before_v5(vehicle_id)
 if row:
  with connection() as con:
   r=con.execute('SELECT n.raw_name FROM vehicles v JOIN models n ON v.model_id=n.model_id WHERE v.vehicle_id=?',(vehicle_id,)).fetchone()
  row['model_ko']=_av_final_model_name(row['maker_key'],row['model_ko'],r['raw_name'] if r else '')
  row['maker_ko']=_av_maker_name(row['maker_key'],row['maker_ko'])
 return row

_av_map_for_year_before_v5=map_for_year
def map_for_year(year):
 # A map feature sometimes has the correct name but no modern ISO code. Repair the
 # explicit geographic state, without assigning colonies or overseas territories to FR.
 data=_av_map_for_year_before_v5(year)
 for feature in data.get('features',[]):
  p=feature.get('properties') or {}
  name=str(p.get('name_ko') or p.get('name') or p.get('name_en') or '').strip()
  english=str(p.get('name') or p.get('name_en') or '').strip()
  codes=[_av_country_code(c) for c in p.get('country_codes',[])]
  codes=list(dict.fromkeys(c for c in codes if c!='UNKNOWN'))
  fr=bool(re.match(r'^(프랑스(?!령|어|계|만|계곡)|불란서)(?:\s|$|제|왕|공|제국)',name) or
    re.fullmatch(r'(?i)(?:France|French (?:Fifth|Fourth|Third|Second|First) Republic|French Republic|Kingdom of France|French Empire|First French Empire|Second French Empire)',english))
  gb=bool(re.search(r'(?:그레이트\s*브리튼|그레이트브리튼|영국|연합왕국)',name) or
    re.fullmatch(r'(?i)(?:Great Britain|Kingdom of Great Britain|United Kingdom(?: of Great Britain(?: and Ireland)?)?)',english))
  if fr and 'FR' not in codes:codes.append('FR')
  if gb and 'GB' not in codes and int(year)>=1707:codes.append('GB')
  if codes:p['country_codes']=codes
  if len(codes)==1 and codes[0]=='FR' and fr:p['name_ko']='프랑스'
  if int(year)>=1801 and len(codes)==1 and codes[0]=='GB' and gb:p['name_ko']='영국'
 return data


# V6: market-specific names, localized labels and regional identity.
# This section is intentionally data-preserving. Only the derived presentation index
# and result rows are changed, never the raw SQLite catalogue.
_AV_MODEL_BRAND_NAMES = {
 # Domestic names are canonical for models actually sold in Korea.
 ('kia','picanto'):'모닝',('kia','cerato'):'K3',('kia','optima'):'K5',
 ('kia','cadenza'):'K7',('kia','quoris'):'K9',('kia','sedona'):'카니발',
 ('kia','rondo'):'카렌스',('kia','borrego'):'모하비',
 ('kia','stonic'):'스토닉',('kia','xceed'):'XCeed',
 ('kia','telluride'):'텔루라이드',('kia','soul'):'쏘울',
 ('hyundai','sonata'):'쏘나타',('hyundai','verna'):'베르나',
 ('hyundai','venue'):'베뉴',('hyundai','bayon'):'BAYON',
 ('hyundai','santacruz'):'SANTA CRUZ',('hyundai','stargazer'):'STARGAZER',
 ('hyundai','inster'):'INSTER',('hyundai','creta'):'CRETA',
 ('hyundai','aura'):'AURA',('hyundai','exter'):'EXTER',
 ('hyundai','hb20s'):'HB20S',('hyundai','alcazar'):'ALCAZAR',
 ('hyundai','elexio'):'ELEXIO',
}
_AV_KOREAN_BAD_ROMANIZATION = {
 '소너트':('hyundai','sonata'), '소나트':('hyundai','sonata'),
 '솔':('kia','soul'),'쎄라토':('kia','cerato'),'세라토':('kia','cerato'),
 '에스티오엔아이씨':('kia','stonic'), '엑스씨이이디':('kia','xceed'),
 '텔어아이드':('kia','telluride'), '텔루라이드':('kia','telluride'),
 '버너':('hyundai','verna'),'벤우':('hyundai','venue'),
 '비에이와이오엔':('hyundai','bayon'), '샌터크루즈':('hyundai','santacruz'),
 '샌터 크루즈':('hyundai','santacruz'),'스타르게이저':('hyundai','stargazer'),
 '아이엔에스티이아르':('hyundai','inster'),
 '씨아르이티에이':('hyundai','creta'),
 '오러':('hyundai','aura'), '이엑스티이아르':('hyundai','exter'),
 '에이치비20에스':('hyundai','hb20s'), '에이치비 20 에스':('hyundai','hb20s'),
 '알커자':('hyundai','alcazar'), '이엘이엑스아이오':('hyundai','elexio'),
 '쏘나타':('hyundai','sonata'),
 '피칸토':('kia','picanto'), '모닝':('kia','picanto'),
 '씨드':('kia','ceed'), '엑씨드':('kia','xceed'),
}
_AV_MARKET_ALIASES = {
 'kia':{
  'morning':'picanto','picanto':'picanto','morningurban':'picanto',
  'cerato':'cerato','forte':'cerato','k3':'cerato',
  'optima':'optima','k5':'optima',
  'cadenza':'cadenza','k7':'cadenza',
  'k900':'quoris','quoris':'quoris','k9':'quoris',
  'sedona':'sedona','carnival':'sedona',
  'rondo':'rondo','carens':'rondo',
  'borrego':'borrego','mohave':'borrego',
  'xceed':'xceed','xcee d':'xceed',
 },
 'hyundai':{
  'sonata':'sonata','소너트':'sonata',
  'avante':'elantra','elantra':'elantra','아반떼':'elantra',
  'accent':'verna','verna':'verna',
  'hb20s':'hb20s','hb20':'hb20',
 },
}
_AV_STRIPPER = re.compile(r'[^a-z0-9가-힣]',re.I)
_AV_BRAND_LEGAL_ALIASES = {
 'kiamotors':'kia','kiacorporation':'kia','kiamotorscorporation':'kia',
 'kiamotorsamerica':'kia','kiamotorsindia':'kia','kiaindia':'kia',
 'hyundaimotor':'hyundai','hyundaimotors':'hyundai',
 'hyundaimotorcompany':'hyundai','hyundaimotorindia':'hyundai',
 'hyundaimotorsindia':'hyundai',
 'bmwag':'bmw','volkswagenag':'volkswagen',
 'mercedesbenzag':'mercedesbenz','aud iag':'audi',
 'peugeotautomobiles':'peugeot','automobilespeugeot':'peugeot',
 'citroencars':'citroen','automobilescitroen':'citroen',
}

_av_maker_token_v5=_av_maker_token
def _av_maker_token(s):
 import unicodedata
 z=unicodedata.normalize('NFKD',str(s or ''))
 z=''.join(c for c in z if not unicodedata.combining(c))
 return re.sub(r'[^a-z0-9]','',z.casefold())

_av_brand_for_record_v5=_av_brand_for_record
def _av_brand_for_record(maker,raw,ko):
 prev=_av_brand_for_record_v5(maker,raw,ko)
 return _AV_BRAND_LEGAL_ALIASES.get(prev,prev)

_av_root_v5=_av_root
@functools.lru_cache(maxsize=2048)
def _av_root(maker,raw,ko):
 brand=_av_brand_for_record(maker,raw,ko)
 original=_av_root_v5(maker,raw,ko)
 original=_AV_STRIPPER.sub('',original.casefold())
 # Explicitly recognized corrupt syllable-by-syllable transliterations.
 for candidate in (ko,raw):
  normalized=_AV_STRIPPER.sub('',str(candidate or '').casefold())
  mapping=_AV_KOREAN_BAD_ROMANIZATION.get(normalized)
  if mapping and mapping[0]==brand:
   return _AV_MARKET_ALIASES.get(brand,{}).get(mapping[1],mapping[1])
 table=_AV_MARKET_ALIASES.get(brand,{})
 if original in table:return table[original]
 # Some source models include a marque prefix; old scrub handles most of these.
 tokens=[_AV_STRIPPER.sub('',str(v or '').casefold()) for v in (raw,ko)]
 for token in tokens:
  if token in table:return table[token]
 return original

_av_scrub_v5=_av_scrub
def _av_scrub(text,maker=''):
 s=_av_scrub_v5(text,maker)
 # Dedicated to RV layout variants, not generic numeric passenger-car names.
 if _av_maker_token(maker) in _AV_CAMPER_MAKERS:
  s=re.sub(r'(?:[tlp]?\d{3,5}[a-z]{0,3})$','',s)
 return s

_av_final_model_name_v5=_av_final_model_name
def _av_final_model_name(maker,display,raw):
 brand=_AV_BRAND_LEGAL_ALIASES.get(_av_maker_token(maker),_av_maker_token(maker))
 key=_av_root(brand,raw,display)
 label=_AV_MODEL_BRAND_NAMES.get((brand,key))
 if label:return label
 return _av_final_model_name_v5(brand,display,raw)

_av_maker_name_v5=_av_maker_name
def _av_maker_name(maker,display):
 brand=_AV_BRAND_LEGAL_ALIASES.get(_av_maker_token(maker),_av_maker_token(maker))
 known=_AV_MAKER_NAMES.get(brand)
 if known:return known
 v=_av_maker_name_v5(maker,display)
 if sum('가'<=c<='힣' for c in v)>=6:
  # No additional warning, category or unknown-name list is generated.
  return re.sub(r'[_\-]+',' ',str(maker)).strip().title() or v
 return v

# Add search aliases to the same SQL predicate, if the query equals a known
# model name (e.g. Picanto must find domestic-only Morning records too).
_av_conditions_v5=conditions
def conditions(query='',year=None,countries=None,maker=None,strict_model=False,unknown_year=False):
 where,values=_av_conditions_v5(query,year,countries,maker,strict_model,unknown_year)
 q=normalize(query)
 target=None
 for brand,mappings in _AV_MARKET_ALIASES.items():
  if q in mappings:target=(brand,mappings[q]);break
  bad=_AV_KOREAN_BAD_ROMANIZATION.get(q)
  if bad and bad[0]==brand:target=(brand,mappings.get(bad[1],bad[1]));break
 if not target:return where,values
 phrase="(n.search_text LIKE ? ESCAPE '\\' OR n.initials LIKE ? ESCAPE '\\' OR m.search_text LIKE ? ESCAPE '\\')"
 if phrase not in where:return where,values
 where=where.replace(phrase,'('+phrase+' OR (k.brand=? AND k.root=?))')
 values.extend(target)
 return where,values

# The canonical map label logic intentionally applies to all post-1800 years;
# it does not replace names of unrelated historic states or overseas holdings.
_av_map_for_year_v5=map_for_year
def map_for_year(year):
 return _av_map_for_year_v5(year)


# V7: historically correct Korean domestic model names. For example the
# 2004 Cerato must NOT be relabelled as K3 (introduced years later).
def _av_local_model_label(maker,raw,ko,year):
 brand=_AV_BRAND_LEGAL_ALIASES.get(_av_maker_token(maker),_av_maker_token(maker))
 key=_av_root(brand,raw,ko)
 try:year=int(year)
 except (ValueError,TypeError):year=None
 if brand=='kia' and key=='cerato':
  if year is None:return '세라토 / 포르테 / K3'
  if year<2008:return '세라토'
  if year<2012:return '포르테'
  return 'K3'
 if brand=='kia' and key=='optima':
  if year is None:return '옵티마 / 로체 / K5'
  if year<2006:return '옵티마'
  if year<2010:return '로체'
  return 'K5'
 if brand=='hyundai' and key=='elantra' and year is not None and year<=1995:
  return '엘란트라'
 return _av_final_model_name(brand,ko,raw)

_av_search_v6=search
def search(query='',year=None,countries=None,maker=None,strict_model=False,unknown_year=False,page=1,page_size=18):
 result=_av_search_v6(query,year,countries,maker,strict_model,unknown_year,page,page_size)
 for row in result['rows']:
  row['model_ko']=_av_local_model_label(row['maker_key'],row.get('raw_model'),row.get('model_ko'),row.get('year'))
 return result

_av_vehicle_v6=vehicle
def vehicle(vehicle_id):
 row=_av_vehicle_v6(vehicle_id)
 if row:
  with connection() as con:
   raw=con.execute('SELECT n.raw_name FROM vehicles v JOIN models n ON v.model_id=n.model_id '
                   'WHERE v.vehicle_id=?',(vehicle_id,)).fetchone()
  row['model_ko']=_av_local_model_label(row['maker_key'],raw['raw_name'] if raw else '',row['model_ko'],row.get('year'))
 return row

# V8: GLOBAL (not Korea-only) model identity and year-dependent corporate identity.
# Treat raw rows as observations: never delete them. Canonical presentation and
# counts are derived from the same per-vehicle index, regardless of country.
_AV_GLOBAL_LEGAL_BRANDS={
 'kiamotors':'kia','kiacorporation':'kia','bmwag':'bmw',
 'audiag':'audi',
 'volkswagenag':'volkswagen','vw':'volkswagen',
 'mercedesbenzag':'mercedesbenz','mercedes':'mercedesbenz',
 'fordmotorcompany':'ford','fordmotorco':'ford',
 'toyotamotorcorporation':'toyota','toyotamotor':'toyota',
 'hondamotorco':'honda','hondamotor':'honda',
 'nissanmotor':'nissan','nissanmotorco':'nissan',
 'mazdamotorcorporation':'mazda','mazdamotor':'mazda',
 'subarucorporation':'subaru','fujiheavyindustries':'subaru',
 'opelautomobilegmbh':'opel','opelautomobile':'opel',
 'skodaauto':'skoda','skodaautoas':'skoda',
 'seat sa':'seat','seatsa':'seat',
 'peugeotautomobiles':'peugeot','automobilespeugeot':'peugeot',
 'automobilescitroen':'citroen','citroencars':'citroen',
 'hyundaimotorcompany':'hyundai','hyundaimotor':'hyundai',
 'hyundaimotors':'hyundai',
 'ssangyongmotorcompany':'ssangyong','ssangyongmotor':'ssangyong',
 'ssangyongmotors':'ssangyong',
 'kgmobility':'kgm','kgmobilitycorporation':'kgm','kgmotors':'kgm',
 'renaultsamsungmotors':'renaultsamsung','renaultsamsungmotor':'renaultsamsung',
 'renaultkoreamotors':'renaultkorea','renaultkorea':'renaultkorea',
 'samsungmotors':'samsungmotors',
}
_AV_MARKET_ALIASES.update({
 'toyota':{'vitz':'yaris','yaris':'yaris'},
 'honda':{'jazz':'fit','fit':'fit'},
 'mazda':{'demio':'mazda2','mazda2':'mazda2','axela':'mazda3','mazda3':'mazda3',
          'atenza':'mazda6','mazda6':'mazda6'},
 'nissan':{'dualis':'qashqai','qashqai':'qashqai'},
 'subaru':{'xv':'crosstrek','crosstrek':'crosstrek','xvcrosstrek':'crosstrek'},
 'volkswagen':{'rabbit':'golf','golf':'golf','golfgti':'golf','golfgtd':'golf',
               'golfgte':'golf','golfr':'golf','golfrline':'golf'},
 'peugeot':{'e208':'208','208':'208','e2008':'2008','2008':'2008',
            'e308':'308','308':'308'},
 'opel':{'corsae':'corsa','corsa':'corsa'},
 'skoda':{'octaviars':'octavia','octavia':'octavia'},
 'seat':{'leonfr':'leon','leon':'leon'},
 'mini':{'cooperse':'cooper','cooper':'cooper'},
})
_AV_MAKER_WORDS.update({
 'ssangyong':['ssangyong','ssang yong','쌍용','kgm','kg mobility','kg모빌리티'],
 'kgm':['ssangyong','ssang yong','쌍용','kgm','kg mobility','kg모빌리티'],
 'renaultsamsung':['renault samsung','renaultsamsung','르노삼성','삼성자동차'],
 'renaultkorea':['renault korea','renault korea motors','르노코리아','르노코리아자동차','르노삼성'],
 'volkswagen':['volkswagen','폭스바겐','vw'],
 'mazda':['mazda','마쓰다','마쯔다','마즈다'],
 'toyota':['toyota','도요타','토요타'],
 'honda':['honda','혼다'],
 'nissan':['nissan','닛산'],
 'subaru':['subaru','스바루'],
 'peugeot':['peugeot','푸조'],
 'ford':['ford','포드'],
 'skoda':['skoda','스코다'],
 'opel':['opel','오펠'],
})
_AV_KNOWN_BRANDS.update({
 'renaultsamsung':'KR','renaultkorea':'KR','samsungmotors':'KR',
 'kgmobility':'KR','ssangyongmotor':'KR',
 'fiat':'IT','ford':'US',
})
_AV_MAKER_NAMES.update({'renaultsamsung':'르노삼성','renaultkorea':'르노코리아','samsungmotors':'삼성자동차',
                        'ssangyong':'쌍용','kgm':'KGM'})

# These aliases are approved pairs of market names under the SAME manufacturer.
# Different marques, model lines and generations must not be joined by fuzzy name.
def _av_canonical_brand_year(maker,raw,ko,year):
 mk=_av_maker_token(maker)
 if re.search('쌍용|ssang',str(maker),re.I):mk='ssangyong'
 if re.search(r'kg\s*모빌리티|kg\s*mobility',str(maker),re.I):mk='kgm'
 if re.search('르노삼성|renault.?samsung',str(maker),re.I):mk='renaultsamsung'
 if re.search('르노코리아|renault.?korea',str(maker),re.I):mk='renaultkorea'
 mk=_AV_GLOBAL_LEGAL_BRANDS.get(mk,mk)
 # JLR corporate-name logic remains in force; the auto brands do not merge.
 if _av_is_jlr_legal(maker):return _av_brand_for_record(maker,raw,ko)
 if mk in ('ssangyong','kgm'):
  return 'kgm' if year is not None and int(year)>=2023 else 'ssangyong'
 if mk=='renault' and re.search(r'(?i)(?:^|\W)(?:sm[3567]|qm[356]|xm3)(?:\W|$)',str(raw or '')+' '+str(ko or '')):
  mk='renaultsamsung'
 if mk=='samsungmotors' and year is not None and int(year)<2000:return 'samsungmotors'
 if mk in ('renaultsamsung','renaultkorea','samsungmotors'):
  return 'renaultkorea' if year is not None and int(year)>=2022 else 'renaultsamsung'
 return mk

# Manufacturer legal-name variations should not become part of model identity.
# Only strip a recognized prefix when it is a separate word, never substrings
# within a real model name (e.g. MINI Clubman or Range Rover).
_AV_GLOBAL_MODEL_PREFIXES={
 'kgm':['KG Mobility','KG모빌리티','KGM','SsangYong','Ssang Yong','쌍용'],
 'ssangyong':['KG Mobility','KG모빌리티','KGM','SsangYong','Ssang Yong','쌍용'],
 'renaultsamsung':['Renault Samsung Motors','Renault Samsung','르노삼성자동차','르노삼성','Samsung Motors','삼성자동차','Renault'],
 'renaultkorea':['Renault Korea Motors','Renault Korea','르노코리아자동차','르노코리아','Renault Samsung','르노삼성','Renault'],
 'samsungmotors':['Samsung Motors','Samsung','삼성자동차'],
 'bmw':['BMW'], 'mercedesbenz':['Mercedes-Benz','Mercedes Benz','메르세데스 벤츠','메르세데스-벤츠','벤츠'],
 'volkswagen':['Volkswagen','VW','폭스바겐'],
 'toyota':['Toyota','토요타','도요타'], 'honda':['Honda','혼다'],
 'mazda':['Mazda','마쓰다','마즈다','마쯔다'],
 'nissan':['Nissan','닛산'], 'subaru':['Subaru','스바루'],
 'peugeot':['Peugeot','푸조'], 'ford':['Ford','포드'],
 'audi':['Audi','아우디'], 'opel':['Opel','오펠'],
 'skoda':['Škoda','Skoda','스코다'], 'seat':['SEAT'],
 'mini':['MINI'], 'kia':['Kia Motors','Kia','기아'],
 'hyundai':['Hyundai Motors','Hyundai Motor','Hyundai','현대'],
 'renault':['Renault','르노'],
}
def _av_global_strip_maker(text,brand):
 s=str(text or '').strip()
 for pre in sorted(_AV_GLOBAL_MODEL_PREFIXES.get(brand,()),key=len,reverse=True):
  pattern=r'(?i)^'+re.escape(pre)+r'(?=[\s:·/\-])[\s:·/\-]+'
  new=re.sub(pattern,'',s,count=1).strip()
  if new!=s:return new
 return s

_AV_GLOBAL_OLD_ROOT=_av_root
@functools.lru_cache(maxsize=2048)
def _av_global_root(maker,raw,ko,year=None):
 brand=_av_canonical_brand_year(maker,raw,ko,year)
 # Use source maker for prefix cleanup, not presentation maker that may be renamed.
 clean_raw=_av_global_strip_maker(raw,brand)
 clean_ko=_av_global_strip_maker(ko,brand)
 before=_AV_GLOBAL_OLD_ROOT(maker,clean_raw,clean_ko)
 names=(before,_av_scrub(clean_raw,maker),_av_scrub(clean_ko,maker))
 # Marketing aliases are exact matching; no approximate string edit distances.
 alias=_AV_MARKET_ALIASES.get(brand,{})
 for name in names:
  key=re.sub(r'[^a-z0-9가-힣]','',str(name or '').casefold())
  if key in alias:return alias[key]
 if brand in ('ssangyong','kgm'):
  for name in names:
   key=re.sub(r'[^a-z0-9가-힣]','',str(name or '').casefold())
   if key in ('tivoli','티볼리'):return 'tivoli'
   if key in ('musso','무쏘','mussosports','무쏘스포츠'):return 'musso'
   if key in ('korandoturismo','코란도투리스모','turismo','stavic','스타빅'):
    return 'korandoturismo'
   if key in ('rodius','로디우스'):
    return 'korandoturismo' if year is not None and int(year)>2013 else 'rodius'
  # Preserve ACTYON SPORTS distinct from ACTYON and KORANDO distinct from TURISMO.
 if brand in ('mercedesbenz','mercedes'):
  key=re.sub(r'[^a-z0-9]','',str(before).casefold())
  m=re.fullmatch(r'(cla|cls|gla|glb|glc|gle|gls|eqe|eqs|a|b|c|e|s|g)(?:\d{2,3})(?:d|e|i|cdi|cgi|amg|4matic)?',key)
  if m:
   family=m.group(1)
   return family+'class' if family in ('a','b','c','e','s','g') else family
  if key in ('aclass','bclass','cclass','eclass','sclass','gclass'):
   return key
 if brand=='bmw':
  key=re.sub(r'[^a-z0-9]','',str(before).casefold())
  m=re.fullmatch(r'm?([1-8])(?:[0-9]{2})(?:i|d|e|x|xi|xd|is|isx)?',key)
  if m:return m.group(1)+'series'
  if re.fullmatch('[1-8]series',key):return key
 return before

# Every entry uses the same precomputed global key, including the country map,
# manufacturer dropdown, nameplate list and linked specification aggregation.
@_build_once
def _av_index_path_v4():
 source=database_path();stat=source.stat()
 salt='av-v8-world-all-brands-temporal-families-20261109'
 fingerprint=hashlib.sha256((str(source.resolve())+':'+str(stat.st_size)+':'+str(stat.st_mtime_ns)+':'+salt).encode()).hexdigest()[:24]
 target=_database_cache_dir()/('autoverse_display_index_'+fingerprint+'.sqlite')
 if target.is_file():
  try:
   with sqlite3.connect(target.as_uri()+'?mode=ro&immutable=1',uri=True) as c:
    if c.execute('SELECT fingerprint FROM av_meta').fetchone()==(fingerprint,):return target
  except (sqlite3.Error,OSError):pass
 with tempfile.TemporaryDirectory(prefix='autoverse_global_index_') as d:
  output=Path(d)/'display.sqlite'
  with sqlite3.connect(output) as dest,_av_prev_connection() as original:
   dest.execute('PRAGMA synchronous=OFF');dest.execute('PRAGMA journal_mode=OFF')
   dest.execute('CREATE TABLE vehicle_keys(vehicle_id TEXT PRIMARY KEY,root TEXT NOT NULL,gen TEXT,face TEXT,origin TEXT NOT NULL,brand TEXT NOT NULL)')
   cursor=original.execute('SELECT v.vehicle_id,v.year,m.maker_key,n.raw_name,n.name_ko,m.origin_code'+_av_base)
   def identities():
    for vid,year,maker,raw,ko,origin in cursor:
     brand=_av_canonical_brand_year(maker,raw,ko,year)
     # Preserve vehicle IDs and original data even when displayed manufacturer changes.
     country=_AV_KNOWN_BRANDS.get(brand) or _av_maker_origin(maker,origin)
     yield vid,_av_global_root(maker,raw,ko,year),_av_gen(raw,ko),_av_facelift(raw,ko),country,brand
   dest.executemany('INSERT INTO vehicle_keys VALUES(?,?,?,?,?,?)',identities())
   dest.execute('CREATE INDEX ix_av_root_year ON vehicle_keys(root,origin)')
   dest.execute('CREATE INDEX ix_av_brand_root ON vehicle_keys(brand,root)')
   dest.execute('CREATE TABLE av_meta(fingerprint TEXT NOT NULL)')
   dest.execute('INSERT INTO av_meta VALUES(?)',(fingerprint,));dest.commit()
  os.replace(output,target)
 return target

# Year-dependent Korean display names. Do not label 2004 Cerato as K3 or
# translate unknown international models into fabricated Korean spellings.
_AV_OLD_LOCAL_LABEL=_av_local_model_label
def _av_global_model_label(maker,raw,ko,year):
 brand=_AV_GLOBAL_LEGAL_BRANDS.get(_av_maker_token(maker),_av_maker_token(maker))
 key=_av_global_root(brand,raw,ko,year)
 if brand in ('ssangyong','kgm'):
  label={'tivoli':'티볼리','musso':'무쏘','rodius':'로디우스',
         'korandoturismo':'코란도 투리스모','korando':'코란도',
         'torres':'토레스','rexton':'렉스턴'}.get(key)
  if label:return label
 if brand in ('renaultsamsung','renaultkorea'):
  if key in ('sm3','sm5','sm6','sm7','qm3','qm5','qm6','xm3'):
   return key.upper()
 if brand=='bmw' and re.fullmatch('[1-8]series',key):return key[0]+'시리즈'
 if brand=='mercedesbenz' and key in ('aclass','bclass','cclass','eclass','sclass','gclass'):
  return key[0].upper()+'-클래스'
 known={
  ('toyota','yaris'):'야리스',('honda','fit'):'피트',
  ('mazda','mazda2'):'Mazda2',('mazda','mazda3'):'Mazda3',('mazda','mazda6'):'Mazda6',
  ('nissan','qashqai'):'캐시카이',('subaru','crosstrek'):'크로스트렉',
  ('volkswagen','golf'):'골프',('peugeot','208'):'208',('peugeot','2008'):'2008',
  ('peugeot','308'):'308',('opel','corsa'):'코르사',
  ('skoda','octavia'):'Octavia',('seat','leon'):'Leon',('mini','cooper'):'Cooper'
 }
 if (brand,key) in known:return known[(brand,key)]
 return _AV_OLD_LOCAL_LABEL(brand,raw,ko,year)

_AV_SEARCH_V7=search
def search(query='',year=None,countries=None,maker=None,strict_model=False,unknown_year=False,page=1,page_size=18):
 result=_AV_SEARCH_V7(query,year,countries,maker,strict_model,unknown_year,page,page_size)
 for row in result['rows']:
  brand=row['maker_key']
  row['maker_ko']=_av_maker_name(brand,row['maker_ko'])
  if brand=='renaultkorea' and row.get('year') in (2022,2023):row['maker_ko']='르노코리아자동차'
  row['model_ko']=_av_global_model_label(brand,row.get('raw_model'),row.get('model_ko'),row.get('year'))
 return result

_AV_VEHICLE_V7=vehicle
def vehicle(vehicle_id):
 row=_AV_VEHICLE_V7(vehicle_id)
 if row:
  with connection() as con:
   r=con.execute('SELECT n.raw_name FROM vehicles v JOIN models n ON v.model_id=n.model_id WHERE v.vehicle_id=?',(vehicle_id,)).fetchone()
  row['model_ko']=_av_global_model_label(row['maker_key'],r['raw_name'] if r else '',row.get('model_ko'),row.get('year'))
  row['maker_ko']=_av_maker_name(row['maker_key'],row.get('maker_ko'))
  if row['maker_key']=='renaultkorea' and row.get('year') in (2022,2023):row['maker_ko']='르노코리아자동차'
 return row

# The main screen uses the integrated manufacturer key (k.brand), not the
# incoming manufacturer's old legal entity name.
@functools.lru_cache(maxsize=24)
def maker_options(query='',year=None,countries=None,strict_model=False,unknown_year=False):
 countries=tuple(countries) if countries is not None else None
 where,values=conditions(query,year,countries,None,strict_model,unknown_year)
 with connection() as con:
  rows=con.execute('SELECT k.brand AS maker_key,MIN(m.name_ko) AS maker_display '+BASE+where+
                   ' GROUP BY k.brand ORDER BY maker_display',values).fetchall()
 return [{'maker_key':r['maker_key'],
          'name_ko':('르노코리아자동차' if r['maker_key']=='renaultkorea' and year in (2022,2023)
                     else maker_display_label(r['maker_key'],r['maker_display'],year))} for r in rows]

# Search for any established foreign/domestic name also locates the entire
# canonical model family. Matching aliases are an addition, not a replacement.
_AV_CONDITIONS_V7=conditions
def conditions(query='',year=None,countries=None,maker=None,strict_model=False,unknown_year=False):
 where,values=_AV_CONDITIONS_V7(query,year,countries,maker,strict_model,unknown_year)
 normalized=normalize(query)
 for brand,aliases in _AV_MARKET_ALIASES.items():
  if normalized in aliases:
   expr="(n.search_text LIKE ? ESCAPE '\\' OR n.initials LIKE ? ESCAPE '\\' OR m.search_text LIKE ? ESCAPE '\\')"
   if expr in where:
    where=where.replace(expr,'('+expr+' OR (k.brand=? AND k.root=?))')
    values.extend((brand,aliases[normalized]))
   break
 # Observed old model names (overseas variants) are preserved in source but
 # cannot appear as separate late-year display entries if explicitly ended.
 where+=(' AND ' if where else ' WHERE ')+"NOT (k.brand IN ('ssangyong','kgm') AND v.year>2013 AND k.root='rodius')"
 return where,values

# A territory code can contain multiple source aliases. Standardize the
# mainland UK label for the whole 1801+ interval, not just 2024/2025.
_AV_WORLD_MAP_BEFORE_V8=map_for_year
@functools.lru_cache(maxsize=2)
def map_for_year(year):
 data=_AV_WORLD_MAP_BEFORE_V8(year)
 if int(year)>=1801:
  uk_names={'그레이트브리튼 왕국','그레이트 브리튼 왕국','그레이트브리튼','연합왕국',
            'Kingdom of Great Britain','Great Britain',
            'United Kingdom','United Kingdom of Great Britain and Northern Ireland'}
  for feature in data.get('features',[]):
   p=feature.get('properties') or {}
   if 'GB' in p.get('country_codes',[]) and (
      str(p.get('name_ko') or '').strip() in uk_names or
      str(p.get('name') or p.get('name_en') or '').strip() in uk_names):
    p['name_ko']='영국'
 return data

# V9: stable, catalog-wide vehicle identities for every brand and every view.
# All original vehicle_id rows, model data, and source files are read-only.
# The deduplication group is materialized ONCE (per source catalog hash), not
# recomputed from the subset currently matching a search query.
_AV_V9_IDENTITY_VERSION = 'v9-stable-year-brand-model-generation-facelift-p2-20261109'

def _av_contextual_generation(maker,raw,ko):
    if _av_maker_token(maker)=='hyundai':
        chassis = re.search(r'(?<![a-z0-9])(?:mx5|sx2)(?![a-z0-9])',_av_nfkc(raw)+' '+_av_nfkc(ko))
        if chassis:
            return chassis.group()
    generation = _av_gen(raw,ko)
    ordinal = re.fullmatch(r'(?:gen(?:eration)?([1-9])|([1-9])세대|mk([1-9]))',generation)
    if ordinal:
        generation='gen'+next(value for value in ordinal.groups() if value)
    brand=_av_maker_token(maker)
    equivalents={
        ('kia','niro','gen1'):'de', ('kia','niro','gen2'):'sg2',
        ('hyundai','elantra','gen7'):'cn7', ('hyundai','grandeur','gen7'):'gn7',
    }
    if (brand,generation) in {('kia','gen1'),('kia','gen2'),('hyundai','gen7')}:
        root=_av_global_root(brand,raw,ko)
        generation=equivalents.get((brand,root,generation),generation)
    brand = _av_maker_token(maker)
    # 'SL', 'QL', 'DE' and similar tokens are platform codes for some
    # Hyundai/Kia vehicles, but denote layouts/trims for other manufacturers.
    # E.g. Adria Coral XL 670 SL must NOT be a different generation from 650 DK.
    korean_platforms = {'sl','ql','de','ad','md','lf','yf','tf','jf','ja',
                        'sk3','sp2','sp3','nm','ka4','mq4','cn7','nx4','nx5',
                        'nq5','dl3','gl3','dn8','bn7','gn7','sg2'}
    if generation in korean_platforms and brand not in {'kia','kiamotors','hyundai',
                'hyundaimotor','genesis','ssangyong','kgm','kgmobility'}:
        return ''
    return generation


# V11: synthetic source identifiers such as Raw748750097bdb42d9 are not car makers.
# Recognize only hashed Raw-prefixed IDs, never the legitimate marque named RAW.
_AV_RAW_MAKER_RE = re.compile(r'(?i)^raw[\s_-]?(?=[a-z0-9]*[0-9])[a-z0-9]{10,}$')

def _av_is_raw_maker_id(value):
    s = unicodedata.normalize('NFKC', str(value or '')).strip()
    return bool(_AV_RAW_MAKER_RE.fullmatch(s))

_AV_V11_BRAND_WORDS = {
    'hyundai':('hyundai','hyundai motor','현대자동차','현대'),
    'kia':('kia motors','kia','기아자동차','기아'),
    'genesis':('genesis','제네시스'),
    'kgm':('kg mobility','kgm','kg모빌리티'),
    'ssangyong':('ssangyong','쌍용자동차','쌍용'),
    'toyota':('toyota','토요타','도요타'),
    'lexus':('lexus','렉서스'),
    'honda':('honda','혼다'),
    'nissan':('nissan','닛산'),
    'mazda':('mazda','마쓰다','마즈다'),
    'subaru':('subaru','스바루'),
    'mitsubishi':('mitsubishi','미쓰비시'),
    'suzuki':('suzuki','스즈키'),
    'bmw':('bmw',),
    'mercedesbenz':('mercedes-benz','mercedes benz','벤츠','메르세데스벤츠'),
    'audi':('audi','아우디'),
    'volkswagen':('volkswagen','폭스바겐'),
    'porsche':('porsche','포르쉐'),
    'ford':('ford','포드'),
    'chevrolet':('chevrolet','쉐보레'),
    'cadillac':('cadillac','캐딜락'),
    'jeep':('jeep','지프'),
    'tesla':('tesla','테슬라'),
    'renault':('renault','르노'),
    'peugeot':('peugeot','푸조'),
    'citroen':('citroen','citroën','시트로엥'),
    'volvo':('volvo','볼보'),
    'jaguar':('jaguar','재규어'),
    'landrover':('land rover','랜드로버'),
    'mini':('mini','미니'),
    'fiat':('fiat','피아트'),
    'alfa':('alfa romeo','알파로메오'),
    'ferrari':('ferrari','페라리'),
    'lamborghini':('lamborghini','람보르기니'),
    'byd':('byd','비야디'),
}

def _av_v11_identify_brand(display_name, raw_model, model_ko):
    """Assign a Raw-ID only from an explicit manufacturer label/prefix.

    A matching standalone model name is NOT sufficient identification: many
    manufacturers use identical or near-identical model names.
    """
    display = unicodedata.normalize('NFKC',str(display_name or '')).strip().casefold()
    if display and not _av_is_raw_maker_id(display):
        normal = re.sub(r'[\s._-]+',' ',display).strip()
        for brand,names in _AV_V11_BRAND_WORDS.items():
            if normal in names:return brand
    for label in (raw_model,model_ko):
        text = unicodedata.normalize('NFKC',str(label or '')).strip().casefold()
        for brand,names in _AV_V11_BRAND_WORDS.items():
            for name in sorted(names,key=len,reverse=True):
                if text.startswith(name) and len(text)>len(name) and text[len(name)] in ' \t-:./':
                    if len(re.sub(r'\W+','',text[len(name):]))>=2:
                        return brand
    return None

# Keep incomplete source observations searchable without showing a fabricated
# manufacturer. Their raw identifiers are retained in the separate index's
# root field so two unrelated unknown makers are never merged together.
_AV_V11_UNRESOLVED_MAKER = 'unidentified'
_AV_V9_IDENTITY_VERSION = 'v11-raw-id-make-recovery-unknown-isolation-20261109'

@_build_once
def _av_index_path_v4():
    source = database_path()
    stat = source.stat()
    fingerprint = hashlib.sha256(
        f'{source.resolve()}:{stat.st_size}:{stat.st_mtime_ns}:{_AV_V9_IDENTITY_VERSION}'.encode()
    ).hexdigest()[:24]
    target = _database_cache_dir() / f'autoverse_display_index_{fingerprint}.sqlite'
    if target.is_file():
        try:
            with sqlite3.connect(target.as_uri() + '?mode=ro&immutable=1', uri=True) as con:
                correct = con.execute('SELECT fingerprint FROM av_meta').fetchone() == (fingerprint,)
                columns = {r[1] for r in con.execute('PRAGMA table_info(vehicle_keys)')}
                if correct and 'group_id' in columns:
                    return target
        except (sqlite3.Error, OSError):
            pass

    with tempfile.TemporaryDirectory(prefix='autoverse_stable_id_build_') as temporary:
        output = Path(temporary) / 'vehicle_index.sqlite'
        with sqlite3.connect(output) as dest, _av_prev_connection() as original:
            dest.execute('PRAGMA synchronous=OFF')
            dest.execute('PRAGMA journal_mode=OFF')
            dest.execute('CREATE TABLE vehicle_keys ('
                         'vehicle_id TEXT PRIMARY KEY, root TEXT NOT NULL, gen TEXT NOT NULL, '
                         'face TEXT NOT NULL, origin TEXT NOT NULL, brand TEXT NOT NULL, '
                         'year INTEGER, group_id TEXT)')
            cursor = original.execute(
                'SELECT v.vehicle_id,v.year,m.maker_key,n.raw_name,n.name_ko,m.origin_code,m.name_ko' + _av_base
            )
            def identities():
                for vehicle_id, year, maker, raw, ko, previous_origin, maker_display in cursor:
                    fake = _av_is_raw_maker_id(maker) or _av_is_raw_maker_id(maker_display)
                    verified = _av_v11_identify_brand(maker_display,raw,ko) if fake else None
                    if fake and not verified:
                        brand = _AV_V11_UNRESOLVED_MAKER
                        origin = 'UNKNOWN'
                        # Preserve distinct unknown source identifiers, rather
                        # than collapsing every unknown source into one model.
                        source_key = re.sub(r'[^a-z0-9]','',str(maker).casefold())
                        root = 'rawsource:' + source_key + ':' + (_av_global_root(maker,raw,ko,year) or str(vehicle_id))
                    else:
                        brand = verified or _av_canonical_brand_year(maker, raw, ko, year)
                        origin = _AV_KNOWN_BRANDS.get(brand) or _av_maker_origin(maker, previous_origin)
                        root = _av_global_root(brand if verified else maker, raw, ko, year)
                        if not root:
                            root = 'unidentified:' + str(vehicle_id)
                    yield (vehicle_id, root, _av_contextual_generation(brand, raw, ko), _av_facelift(raw, ko),
                           origin, brand, year, None)
            dest.executemany('INSERT INTO vehicle_keys VALUES (?,?,?,?,?,?,?,?)', identities())
            dest.execute('CREATE INDEX ix_vehicle_signal ON vehicle_keys(brand,root,year)')
            dest.execute('CREATE TEMP TABLE signals AS '
                         'SELECT brand,root,year,COUNT(DISTINCT gen) gen_variants,'
                         'COUNT(DISTINCT face) face_variants '
                         'FROM vehicle_keys WHERE year IS NOT NULL GROUP BY brand,root,year')
            dest.execute('CREATE INDEX ix_signals ON signals(brand,root,year)')
            scan = dest.execute('SELECT k.vehicle_id,k.brand,k.root,k.year,k.gen,k.face,'
                                'COALESCE(s.gen_variants,1),COALESCE(s.face_variants,1) '
                                'FROM vehicle_keys k LEFT JOIN signals s '
                                'ON s.brand=k.brand AND s.root=k.root AND s.year=k.year')
            while True:
                batch = scan.fetchmany(4096)
                if not batch:
                    break
                updates = []
                for vid,brand,root,year,gen,face,gen_variants,face_variants in batch:
                    if year is None:
                        # Unknown year may mix different generations; preserve it as unknown.
                        group_id = json.dumps(['unverified-year',vid],ensure_ascii=False,separators=(',',':'))
                    else:
                        # Only distinguish a version attribute if multiple values actually
                        # coexist in this model year. An explicit FL vs no FL is DISTINCT.
                        group_id = json.dumps([
                            brand,root,int(year),
                            gen if gen_variants > 1 else '',
                            face if face_variants > 1 else '',
                        ],ensure_ascii=False,separators=(',',':'))
                    updates.append((group_id,vid))
                dest.executemany('UPDATE vehicle_keys SET group_id=? WHERE vehicle_id=?',updates)
            scan.close()
            dest.execute('DROP TABLE signals')
            dest.execute('CREATE INDEX ix_vehicle_group ON vehicle_keys(group_id)')
            dest.execute('CREATE INDEX ix_vehicle_brand_origin ON vehicle_keys(brand,origin,year)')
            dest.execute('CREATE TABLE av_meta(fingerprint TEXT NOT NULL)')
            dest.execute('INSERT INTO av_meta VALUES (?)',(fingerprint,))
            dest.commit()
        # Atomic rename ensures incomplete builds never become the active index.
        os.replace(output,target)
    return target


def _av_cte(where):
    """One identity per displayed model, independent of matching search terms.

    Using the same group_id in search, country counts, and detail aggregation
    avoids the previous subset-dependent generation/facelift grouping.
    """
    return (
        'WITH filtered AS (SELECT ' + _AV_FIELDS +
        ',k.group_id AS av_group ' + BASE + where + '),'
        'ranked AS (SELECT filtered.*,'
        'ROW_NUMBER() OVER (PARTITION BY av_group '
        "ORDER BY year IS NULL,CASE WHEN year_kind='model' THEN 0 ELSE 1 END,"
        "CASE WHEN source_kind='master' THEN 0 ELSE 1 END,"
        'year DESC,LENGTH(model_ko),vehicle_id) AS rn,'
        'COUNT(*) OVER (PARTITION BY av_group) AS linked_record_count,'
        "COALESCE(NULLIF(av_gen,''),'unverified') AS kept_gen,"
        "COALESCE(NULLIF(av_face,''),'unverified') AS kept_face "
        'FROM filtered) '
    )


@functools.lru_cache(maxsize=8)
def _av_group_members(vehicle_id):
    """Details use exactly the same ID as search, never a second heuristic."""
    with connection() as con:
        row = con.execute('SELECT group_id FROM av_idx.vehicle_keys WHERE vehicle_id=?',
                          (vehicle_id,)).fetchone()
        if not row:
            return ()
        members = con.execute(
            'SELECT v.vehicle_id,n.raw_name,n.name_ko FROM av_idx.vehicle_keys k '
            'JOIN vehicles v ON v.vehicle_id=k.vehicle_id '
            'JOIN models n ON n.model_id=v.model_id '
            'WHERE k.group_id=? ORDER BY v.vehicle_id', (row['group_id'],)
        ).fetchall()
        return tuple((r['vehicle_id'],r['raw_name'],r['name_ko']) for r in members)


# Stable representative: an arbitrary spelling is not allowed to become a new
# display entity. Every result still retains all source model names via its ID.
# Keep the existing local year-dependent display names and search aliases.

# V10 — manufacturer-scoped Korean / English model identity reconciliation.
# Display names never define vehicle identity. This layer enriches V9's stable
# group key, without editing vehicle_id, source records or linked specifications.
# No approximate/fuzzy matching: a near-spelling is not evidence of same model.
_AV_V9_IDENTITY_VERSION = 'v10-global-bilingual-source-bridges-20261109'

# Fields: brand | canonical root | Korean name | other approved Korean/English aliases.
# The catalog is intentionally brand-scoped: e.g. Jazz, Soul and Crown cannot
# collapse into another manufacturer's model by sharing a generic word.
_AV_V10_MODEL_DATA = r'''
toyota|camry|캠리
toyota|corolla|코롤라
toyota|corollacross|코롤라 크로스
toyota|rav4|라브4|라브 4|알에이브이4
toyota|prius|프리우스
toyota|yaris|야리스|비츠|Vitz
toyota|yariscross|야리스 크로스
toyota|highlander|하이랜더
toyota|landcruiser|랜드크루저|랜드 크루저
toyota|supra|수프라
toyota|crown|크라운
toyota|tacoma|타코마
toyota|tundra|툰드라
toyota|4runner|포러너|4러너
toyota|sienna|시에나
toyota|alphard|알파드
toyota|vellfire|벨파이어
toyota|hilux|하이럭스
toyota|ch-r|씨에이치알|C-HR
toyota|mirai|미라이
toyota|bz4x|비지포엑스|bZ4X
toyota|gr86|지알86|GR86
toyota|86|토요타86
toyota|century|센추리
toyota|avensis|아벤시스
toyota|aqua|아쿠아
toyota|aygo|아이고
honda|accord|어코드
honda|civic|시빅
honda|civictyper|시빅 타입 R|Civic Type R
honda|crv|씨알브이|CR-V
honda|hrv|에이치알브이|HR-V
honda|zrv|지알브이|ZR-V
honda|fit|피트|재즈|Jazz
honda|city|시티
honda|pilot|파일럿
honda|odyssey|오딧세이|오디세이
honda|insight|인사이트
honda|passport|패스포트
honda|ridgeline|릿지라인
honda|prelude|프렐류드
honda|legend|레전드
honda|nsx|엔에스엑스|NSX
honda|s2000|에스2000
honda|freed|프리드
honda|stepwgn|스텝왜건|스텝 와곤|Step WGN
nissan|altima|알티마
nissan|maxima|맥시마
nissan|sentra|센트라
nissan|versa|버사
nissan|leaf|리프
nissan|ariya|아리야
nissan|rogue|로그
nissan|qashqai|캐시카이|듀얼리스|Dualis
nissan|juke|쥬크|주크
nissan|xtrail|엑스트레일|X-Trail
nissan|murano|무라노
nissan|pathfinder|패스파인더
nissan|patrol|패트롤
nissan|navara|나바라
nissan|skyline|스카이라인
nissan|gtr|지티알|GT-R
nissan|z|페어레이디 Z|페어레이디z
mazda|mazda2|마쓰다2|마즈다2|데미오|Demio
mazda|mazda3|마쓰다3|마즈다3|악셀라|Axela
mazda|mazda6|마쓰다6|마즈다6|아텐자|Atenza
mazda|cx3|씨엑스3|CX-3
mazda|cx5|씨엑스5|CX-5
mazda|cx30|씨엑스30|CX-30
mazda|cx50|씨엑스50|CX-50
mazda|cx60|씨엑스60|CX-60
mazda|cx90|씨엑스90|CX-90
mazda|mx5|엠엑스5|MX-5|로드스터|Roadster
subaru|impreza|임프레자
subaru|legacy|레거시
subaru|outback|아웃백
subaru|forester|포레스터
subaru|crosstrek|크로스트렉|XV|엑스브이
subaru|brz|비알지|BRZ
subaru|wrx|더블유알엑스|WRX
subaru|solterra|솔테라
mitsubishi|outlander|아웃랜더
mitsubishi|eclipsecross|이클립스 크로스
mitsubishi|lancer|랜서
mitsubishi|pajero|파제로
mitsubishi|triton|트라이톤
suzuki|swift|스위프트
suzuki|jimny|짐니
suzuki|vitara|비타라
suzuki|ignis|이그니스
lexus|es|이에스|ES
lexus|is|아이에스|IS
lexus|ls|엘에스|LS
lexus|rx|알엑스|RX
lexus|nx|엔엑스|NX
lexus|ux|유엑스|UX
lexus|gx|지엑스|GX
lexus|lx|엘엑스|LX
lexus|rc|알씨|RC
lexus|lc|엘씨|LC
bmw|x1|엑스1|엑스원|X1
bmw|x2|엑스2|엑스투|X2
bmw|x3|엑스3|엑스쓰리|X3
bmw|x4|엑스4|엑스포|X4
bmw|x5|엑스5|엑스파이브|X5
bmw|x6|엑스6|엑스식스|X6
bmw|x7|엑스7|엑스세븐|X7
bmw|3series|3시리즈|삼시리즈|3 Series|3-Series
bmw|5series|5시리즈|오시리즈|5 Series|5-Series
bmw|7series|7시리즈|칠시리즈|7 Series|7-Series
bmw|1series|1시리즈|1 Series
bmw|2series|2시리즈|2 Series
bmw|4series|4시리즈|4 Series
bmw|6series|6시리즈|6 Series
bmw|8series|8시리즈|8 Series
bmw|i3|아이3|i3
bmw|i4|아이4|i4
bmw|i5|아이5|i5
bmw|i7|아이7|i7
bmw|ix|아이엑스|iX
bmw|ix1|아이엑스1|iX1
mercedesbenz|aclass|A클래스|A-Class|에이클래스
mercedesbenz|bclass|B클래스|B-Class|비클래스
mercedesbenz|cclass|C클래스|C-Class|씨클래스
mercedesbenz|eclass|E클래스|E-Class|이클래스
mercedesbenz|sclass|S클래스|S-Class|에스클래스
mercedesbenz|gclass|G클래스|G-Class|지클래스
mercedesbenz|cla|씨엘에이|CLA
mercedesbenz|cls|씨엘에스|CLS
mercedesbenz|gla|지엘에이|GLA
mercedesbenz|glb|지엘비|GLB
mercedesbenz|glc|지엘씨|GLC
mercedesbenz|gle|지엘이|GLE
mercedesbenz|gls|지엘에스|GLS
mercedesbenz|eqe|이큐이|EQE
mercedesbenz|eqs|이큐에스|EQS
mercedesbenz|eqa|이큐에이|EQA
mercedesbenz|eqb|이큐비|EQB
mercedesbenz|vclass|V클래스|V-Class
volkswagen|golf|골프
volkswagen|polo|폴로
volkswagen|passat|파사트
volkswagen|tiguan|티구안
volkswagen|touareg|투아렉
volkswagen|jetta|제타
volkswagen|arteon|아테온
volkswagen|touran|투란
volkswagen|beetle|비틀
volkswagen|troc|티록|T-Roc
volkswagen|tcross|티크로스|T-Cross
volkswagen|id3|아이디3|ID.3
volkswagen|id4|아이디4|ID.4
volkswagen|id5|아이디5|ID.5
volkswagen|id7|아이디7|ID.7
audi|a3|에이3|A3
audi|a4|에이4|A4
audi|a5|에이5|A5
audi|a6|에이6|A6
audi|a7|에이7|A7
audi|a8|에이8|A8
audi|q2|큐2|Q2
audi|q3|큐3|Q3
audi|q4|큐4|Q4
audi|q5|큐5|Q5
audi|q6|큐6|Q6
audi|q7|큐7|Q7
audi|q8|큐8|Q8
audi|tt|티티|TT
audi|r8|알8|R8
porsche|911|구일일|911
porsche|boxster|박스터
porsche|cayman|카이맨
porsche|cayenne|카이엔
porsche|macan|마칸
porsche|panamera|파나메라
porsche|taycan|타이칸
volvo|xc40|엑스씨40|XC40
volvo|xc60|엑스씨60|XC60
volvo|xc90|엑스씨90|XC90
volvo|s60|에스60|S60
volvo|s90|에스90|S90
volvo|v60|브이60|V60
volvo|v90|브이90|V90
ford|mustang|머스탱
ford|mustangmache|머스탱 마하-E|Mustang Mach-E
ford|explorer|익스플로러
ford|expedition|익스페디션
ford|bronco|브롱코
ford|broncosport|브롱코 스포츠|Bronco Sport
ford|escape|이스케이프
ford|focus|포커스
ford|fiesta|피에스타
ford|fusion|퓨전
ford|taurus|토러스
ford|ranger|레인저
ford|maverick|매버릭
ford|f150|에프150|F-150
ford|edge|엣지
ford|mondeo|몬데오
chevrolet|spark|스파크
chevrolet|malibu|말리부
chevrolet|cruze|크루즈
chevrolet|trax|트랙스
chevrolet|trailblazer|트레일블레이저|트레일 블레이저
chevrolet|equinox|이쿼녹스
chevrolet|traverse|트래버스
chevrolet|tahoe|타호
chevrolet|suburban|서버번
chevrolet|silverado|실버라도
chevrolet|camaro|카마로
chevrolet|corvette|콜벳
jeep|wrangler|랭글러
jeep|cherokee|체로키
jeep|grandcherokee|그랜드 체로키
jeep|compass|컴패스
jeep|renegade|레니게이드
jeep|gladiator|글래디에이터
tesla|model3|모델3|Model 3
tesla|modely|모델y|모델와이|Model Y
tesla|models|모델s|모델에스|Model S
tesla|modelx|모델x|모델엑스|Model X
tesla|cybertruck|사이버트럭|사이버 트럭
hyundai|sonata|쏘나타|소나타|소너트
hyundai|elantra|아반떼|엘란트라|Elantra|Avante
hyundai|tucson|투싼
hyundai|santafe|싼타페|Santa Fe
hyundai|grandeur|그랜저|Azera|아제라
hyundai|palisade|팰리세이드
hyundai|kona|코나
hyundai|venue|베뉴|벤우
hyundai|casper|캐스퍼
hyundai|ioniq5|아이오닉5|아이오닉 5|Ioniq 5
hyundai|ioniq6|아이오닉6|아이오닉 6|Ioniq 6
hyundai|ioniq9|아이오닉9|아이오닉 9|Ioniq 9
hyundai|accent|엑센트|액센트
hyundai|verna|베르나|버너
hyundai|stargazer|스타게이저|스타르게이저
hyundai|bayon|바이온|비에이와이오엔
hyundai|creta|크레타|씨아르이티에이
hyundai|exter|엑스터|이엑스티이아르
hyundai|elexio|일렉시오|이엘이엑스아이오
hyundai|santacruz|산타크루즈|샌터 크루즈
hyundai|alcazar|알카자르|알커자
hyundai|aura|아우라|오러
hyundai|inster|인스터|아이엔에스티이아르
kia|picanto|모닝|피칸토|Morning|Picanto
kia|niro|니로|Niro
kia|niroplus|니로 플러스|Niro Plus
kia|seltos|셀토스
kia|sportage|스포티지
kia|sorento|쏘렌토
kia|carnival|카니발|Sedona|세도나
kia|soul|쏘울|솔
kia|stonic|스토닉|에스티오엔아이씨
kia|ceed|씨드|Ceed|Cee'd
kia|xceed|엑씨드|엑스씨이이디|XCeed
kia|telluride|텔루라이드|텔어아이드
kia|cerato|세라토|쎄라토|Forte|포르테|K3
kia|optima|옵티마|로체|K5
kia|quoris|K9|K900|Quoris
kia|cadenza|카덴자|K7
kia|carens|카렌스|Rondo|론도
kia|mohave|모하비|Borrego|보레고
genesis|g70|지70|G70
genesis|g80|지80|G80|Electrified G80
genesis|g90|지90|G90
genesis|gv70|지브이70|GV70|Electrified GV70
genesis|gv80|지브이80|GV80
ssangyong|tivoli|티볼리|Tivoli
ssangyong|korando|코란도|Korando
ssangyong|korandoturismo|코란도 투리스모|Korando Turismo|로디우스|Rodius|Stavic
ssangyong|rexton|렉스턴|Rexton
kgm|tivoli|티볼리|Tivoli
kgm|korando|코란도|Korando
kgm|korandoturismo|코란도 투리스모|Korando Turismo|로디우스|Rodius|Stavic
kgm|rexton|렉스턴|Rexton
kgm|torres|토레스|Torres
kgm|musso|무쏘|Musso
renaultsamsung|sm3|에스엠3|SM3
renaultsamsung|sm5|에스엠5|SM5
renaultsamsung|sm6|에스엠6|SM6
renaultsamsung|sm7|에스엠7|SM7
renaultsamsung|qm3|큐엠3|QM3
renaultsamsung|qm5|큐엠5|QM5
renaultsamsung|qm6|큐엠6|QM6
renaultsamsung|xm3|엑스엠3|XM3
renaultkorea|sm3|에스엠3|SM3
renaultkorea|sm5|에스엠5|SM5
renaultkorea|sm6|에스엠6|SM6
renaultkorea|qm6|큐엠6|QM6
renaultkorea|xm3|엑스엠3|XM3
renault|clio|클리오
renault|captur|캡처|캡쳐
renault|megane|메간|메간느
renault|arkana|아르카나
renault|koleos|콜레오스
renault|scenic|세닉
renault|twingo|트윙고
peugeot|208|이백팔|e-208|e208
peugeot|2008|이천팔|e-2008|e2008
peugeot|308|삼백팔|e-308|e308
peugeot|3008|삼천팔
peugeot|5008|오천팔
citroen|c3|씨3|C3
citroen|c4|씨4|C4
citroen|c5|씨5|C5
citroen|berlingo|베를링고
citroen|c5aircross|C5 에어크로스|C5 Aircross
'''

# Brand canonicalization for legal company names must happen before language
# canonicalization, but do not fuse unrelated acquired brands.
_AV_GLOBAL_LEGAL_BRANDS.update({
    'toyotamotor':'toyota','toyotamotorcorporation':'toyota',
    'hondamotor':'honda','hondamotorcompany':'honda',
    'volkswagenag':'volkswagen','mercedesbenzgroup':'mercedesbenz',
    'fordmotor':'ford','fordmotorcompany':'ford',
    'generalchevrolet':'chevrolet','chevroletmotor':'chevrolet',
    'teslamotors':'tesla','lexusdivision':'lexus',
})

def _av_v10_token(text):
    norm=unicodedata.normalize('NFKD',str(text or '').casefold())
    norm=unicodedata.normalize('NFKC',''.join(c for c in norm if not unicodedata.combining(c)))
    return re.sub(r'[^a-z0-9가-힣]','',norm)

def _av_v10_build_aliases():
    alias={}; labels={}; collisions=[]
    for line in _AV_V10_MODEL_DATA.splitlines():
        if not line.strip() or line.startswith('#'):continue
        brand,root,*forms=[s.strip() for s in line.split('|')]
        labels[(brand,root)]=forms[0] if forms else root
        for form in (root,*forms):
            key=(brand,_av_v10_token(form))
            existing=alias.get(key)
            if existing is not None and existing!=root:
                collisions.append((key,existing,root))
                continue
            alias[key]=root
    if collisions:raise RuntimeError('Ambiguous bilingual model labels: '+repr(collisions[:8]))
    return alias,labels

_AV_V10_ALIASES,_AV_V10_LABELS=_av_v10_build_aliases()
_AV_V10_SOURCE_BRIDGES={}
_AV_V10_OLD_GLOBAL_ROOT=_av_global_root

@functools.lru_cache(maxsize=2048)
def _av_global_root(maker,raw,ko,year=None):
    brand=_av_canonical_brand_year(maker,raw,ko,year)
    original=_AV_V10_OLD_GLOBAL_ROOT(maker,raw,ko,year)
    if brand in ('ssangyong','kgm') and original in ('rodius','korandoturismo'):
        # Keep pre-2013 Rodius distinct from the later Korando Turismo.
        return original
    # Prioritize official/raw model name; translated short labels are only a
    # fallback when the raw name itself is Korean or missing. This protects
    # distinct derivatives (Camry vs hypothetical Camry Cross) if a source
    # incorrectly gives both the same Korean subtitle.
    cleaned_raw=_av_global_strip_maker(raw,brand)
    raw_has_latin=bool(re.search('[a-z]',cleaned_raw,re.I))
    candidates=[original,cleaned_raw]
    if not raw_has_latin:candidates.append(_av_global_strip_maker(ko,brand))
    for value in candidates:
        key=_av_v10_token(_av_scrub(value,brand))
        match=_AV_V10_ALIASES.get((brand,key))
        if match:return match
    # One-to-one paired source translations are used only when the original
    # source is Korean-only. The corresponding English record already has
    # the international source-model spelling as its key.
    for value in candidates:
        key=_av_v10_token(_av_scrub(value,brand))
        match=_AV_V10_SOURCE_BRIDGES.get((brand,key))
        if match:return match
    return original


def _av_v10_source_bridges(original_db):
    # A bilingual pair from one source record is the strongest *available*
    # catalog evidence; avoid generic descriptions and conflicting pairs.
    pairs={}; reverse={}
    cursor=original_db.execute('SELECT DISTINCT m.maker_key,n.raw_name,n.name_ko '
                               'FROM models n JOIN makers m ON m.maker_id=n.maker_id')
    for maker,raw,ko in cursor:
        brand=_av_canonical_brand_year(maker,raw,ko,None)
        r=_av_v10_token(_av_scrub(_av_global_strip_maker(raw,brand),brand))
        k=_av_v10_token(_av_scrub(_av_global_strip_maker(ko,brand),brand))
        if not (re.search('[a-z]',r) and re.search('[가-힣]',k)) or not (2<=len(r)<=35 and 2<=len(k)<=35):continue
        if r==k or k in ('자동차','승용차','승합차','상용차','모델','기타','차량'):continue
        pair=(brand,k); back=(brand,r)
        if pair not in pairs:pairs[pair]=r
        elif pairs[pair]!=r:pairs[pair]=None
        if back not in reverse:reverse[back]=k
        elif reverse[back]!=k:reverse[back]=None
    bridge={}
    # Require both sides to be one-to-one within the brand. Never infer
    # across a partially translated multi-model label.
    for (brand,k),r in pairs.items():
        if r is None or reverse.get((brand,r))!=k:continue
        canonical=_AV_V10_ALIASES.get((brand,r),r)
        if (brand,k) in _AV_V10_ALIASES and _AV_V10_ALIASES[(brand,k)]!=canonical:continue
        if (brand,r) in _AV_V10_ALIASES and _AV_V10_ALIASES[(brand,r)]!=canonical:continue
        bridge[(brand,k)]=canonical
    return bridge

# Source-bridge discovery belongs in the index build, once per catalog revision.
# The V9 stable index groups are reused unchanged by search, map counts and details.
_AV_V10_V9_INDEX_SOURCE=None
_AV_V10_V9_INDEX=_av_index_path_v4
@_build_once
def _av_index_path_v4():
    global _AV_V10_SOURCE_BRIDGES
    if not _AV_V10_SOURCE_BRIDGES:
        with _av_prev_connection() as con:
            _AV_V10_SOURCE_BRIDGES=_av_v10_source_bridges(con)
        _av_global_root.cache_clear()
    return _AV_V10_V9_INDEX()

_AV_V10_OLD_GLOBAL_LABEL=_av_global_model_label
def _av_global_model_label(maker,raw,ko,year):
    brand=_av_canonical_brand_year(maker,raw,ko,year)
    root=_av_global_root(maker,raw,ko,year)
    if brand=='kia' and root in ('cerato','optima'):
        return _AV_V10_OLD_GLOBAL_LABEL(maker,raw,ko,year)
    if brand=='mazda' and root in ('mazda2','mazda3','mazda6'):
        return 'M'+root[1:]
    if brand=='mercedesbenz' and root in ('aclass','bclass','cclass','eclass','sclass','gclass'):
        return root[0].upper()+'-클래스'
    if brand=='peugeot' and root in ('208','2008','308','3008','5008'):
        return root
    if brand in ('ssangyong','kgm') and root=='rodius':
        return '로디우스'
    if brand in ('renaultsamsung','renaultkorea') and root in ('sm3','sm5','sm6','sm7','qm3','qm5','qm6','xm3'):
        return root.upper()
    translated=_av_v10_token(_av_scrub(_av_global_strip_maker(ko,brand),brand))
    if (re.search('[a-z]',str(raw or ''),re.I) and
        (brand,translated) in _AV_V10_ALIASES and
        _AV_V10_ALIASES[(brand,translated)]!=root):
        # A misleading Korean subtitle must not rename a distinct model.
        return _av_display(_av_global_strip_maker(raw,brand),raw,brand)
    if (brand,root) in _AV_V10_LABELS:
        # Preserve the more familiar domestic name where one exists.
        # Overseas-only labels with awkward Korean transliterations are instead
        # displayed as official romanized model names.
        label=_AV_V10_LABELS[(brand,root)]
        if (brand,root) in {('ssangyong','korandoturismo'),('kgm','korandoturismo'),
                            ('chevrolet','trailblazer'),('jeep','grandcherokee')}:
            return label
        if sum('가'<=c<='힣' for c in label)>=6:
            # Honor the user-facing rule: avoid awkward long phonetic spellings.
            long_english={
                ('toyota','yariscross'):'Yaris Cross',
                ('toyota','corollacross'):'Corolla Cross',
                ('ford','broncosport'):'Bronco Sport',
                ('jeep','grandcherokee'):'Grand Cherokee',
                ('honda','civictyper'):'Civic Type R',
                ('hyundai','santacruz'):'SANTA CRUZ',
            }
            if (brand,root) in long_english:return long_english[(brand,root)]
            english=_av_global_strip_maker(raw,brand)
            if english and re.search('[a-z]',english,re.I):
                return _av_display(english,english,brand)
        return label
    return _AV_V10_OLD_GLOBAL_LABEL(maker,raw,ko,year)

# Build the search predicate afresh from the existing non-query filters.
# This avoids parameter-position bugs when several older alias patches have
# already wrapped the LIKE expression with their own placeholders.
_AV_V10_PREV_CONDITIONS=conditions
def conditions(query='',year=None,countries=None,maker=None,strict_model=False,unknown_year=False):
    where,values=_AV_V10_PREV_CONDITIONS('',year,countries,maker,strict_model,unknown_year)
    q=normalize(query)
    if not q:return where,values
    clause="(n.search_text LIKE ? ESCAPE '\\' OR n.initials LIKE ? ESCAPE '\\' OR m.search_text LIKE ? ESCAPE '\\'"
    additions=[]
    brand_constraint=_av_canonical_brand_year(maker,'','',year) if maker else None
    def add(brand,root):
        if brand_constraint is not None and brand_constraint!=brand:return
        pair=(brand,root)
        if pair not in additions:additions.append(pair)
    for (brand,alias),root in _AV_V10_ALIASES.items():
        if alias==q:add(brand,root)
    for (brand,alias),root in _AV_V10_SOURCE_BRIDGES.items():
        if alias==q:add(brand,root)
    # Search-only Korean display aliases; never consumed by identity resolution.
    for (brand,alias),root in _AV19_DISPLAY_SEARCH_ONLY.items():
        if alias==q:add(brand,root)
    for brand,names in _AV_MARKET_ALIASES.items():
        if q in names:add(brand,names[q])
    bad=_AV_KOREAN_BAD_ROMANIZATION.get(q)
    if bad:add(bad[0],_AV_MARKET_ALIASES.get(bad[0],{}).get(bad[1],bad[1]))
    for brand,root in additions:
        clause+=' OR (k.brand=? AND k.root=?)'
    clause+=')'
    values=list(values)+['%'+q+'%']*3+[value for pair in additions for value in pair]
    return where+(' AND ' if where else ' WHERE ')+clause,values

# V11 public labels: no synthetic IDs in car cards, detail or maker chooser.
_AV_V11_PREVIOUS_MAKER_NAME = _av_maker_name
def _av_maker_name(maker,display):
    if (str(maker or '') == _AV_V11_UNRESOLVED_MAKER or
        _av_is_raw_maker_id(maker) or _av_is_raw_maker_id(display)):
        # A confirmed real brand is handled by the known maker-name table.
        name = _AV_MAKER_NAMES.get(_av_maker_token(maker))
        return name or '제조사 미확인'
    return _AV_V11_PREVIOUS_MAKER_NAME(maker,display)

# Search text should not expose a fake maker key as a literal brand name.
# This does not delete or change any original model or source row.


# V12: conservative full-name model family normalization.
# No first-word deduplication. Only anchored, whitelisted *trailing* equipment,
# trim, year-label and marketing text is removed, after marque-prefix removal.
# Keep source vehicle IDs and make/generation/facelift/model-year group boundaries.
_AV_V12_CORE_PREVIOUS = _av_global_root
_AV_V9_IDENTITY_VERSION = 'v12-safe-complete-name-trim-suffix-20261109'

_AV_V12_TRAILING_PATTERNS = (
    # Documentation/model-year suffixes are not a separate nameplate.
    re.compile(r'(?i)(?:[\s,:;/()\[\]-]+|^)(?:MY[\s-]?(?:19|20)?\d{2}|MODEL[\s-]?YEAR[\s-]?(?:19|20)?\d{2})\s*$'),
    # Sales packages: anchored to the end, NOT arbitrary middle words.
    re.compile(r'(?i)(?:[\s,:;/()\[\]-]+|^)(?:X[\s-]?PRO(?:[\s-]+PRESTIGE)?|XRT(?:[\s-]+PRO)?|GT[\s-]?LINE|N[\s-]?LINE|S[\s-]?LINE|R[\s-]?LINE|BLACK[\s-]?EDITION|SX[\s-]?PRESTIGE)\s*$'),
    # Blue / stop-start / ISG variants as used in EPA/market catalogues.
    re.compile(r'(?i)(?:[\s,:;/()\[\]-]+|^)(?:W\s*/\s*STOP[\s/-]?START|WITH[\s-]+STOP[\s/-]?START|STOP[\s/-]?START|NON[\s-]?ISG|ISG|BLUE)\s*$'),
)

# Some terms are defensibly a marketing package only for select brands.
# This prevents accidental shortening of other marques' legitimate base models.
_AV_V12_PACKAGE_BRANDS = {'hyundai','kia','genesis','kgm','ssangyong'}


def _av_v12_clean_base_name(text,brand):
    s=unicodedata.normalize('NFKC',str(text or '')).strip()
    s=_av_global_strip_maker(s,brand)
    # Preserve original Romanization, multi-word model name, and all unknown
    # name suffixes. Only remove a known *entire suffix* (never startswith).
    if brand in _AV_V12_PACKAGE_BRANDS:
        for _ in range(4):
            before=s
            for pattern in _AV_V12_TRAILING_PATTERNS:
                s=pattern.sub('',s).strip(' \t,;:/-()[]')
            if before==s:break
    return s or _av_global_strip_maker(text,brand)


@functools.lru_cache(maxsize=2048)
def _av_global_root(maker,raw,ko,year=None):
    brand=_av_canonical_brand_year(maker,raw,ko,year)
    cleaned_raw=_av_v12_clean_base_name(raw,brand)
    cleaned_ko=_av_v12_clean_base_name(ko,brand)
    # Protect entire distinct multi-token names: Santa Fe != Santa Cruz,
    # Niro != Niro Plus, Yaris != Yaris Cross. Prior resolver accepts full name.
    result=_AV_V12_CORE_PREVIOUS(brand,cleaned_raw,cleaned_ko,year)
    return result


# Invalidate any pre-V12 precomputed index; the V11 index builder reads the
# V12 identity/version string dynamically at execution time.
# V10's bilingual source-pair resolver also observes this override at build.
_AV_V12_CORE_PREVIOUS.cache_clear()

# V13 — Recover synthetic RawXXXX manufacturer keys using independently
# named maker records + unique model evidence from the preserved Phase1 catalog.
# Every original vehicle_id and name is preserved. Never overwrite source DB.
import zlib as _av13_zlib
_AV13_MAKER_SOURCE = (_REFS / 'maker_evidence.zlib').read_bytes()

@functools.lru_cache(maxsize=1)
def _av13_evidence():
    return json.loads(_av13_zlib.decompress(_AV13_MAKER_SOURCE))

def _av13_word(s):
    return re.sub(r'[^a-z0-9가-힣]','',unicodedata.normalize('NFKC',str(s or '')).casefold())

def _av13_find_explicit_prefix(s):
    """A known manufacturer in an explicit first phrase, not any first word.
    E.g. FIAT/NIESMANN+BISCHOFF ARTO → body maker Niesmann+Bischoff.
    Does NOT make 'Santa Fe' equal to 'Santa Cruz'.
    """
    if not s or _av_is_raw_maker_id(s):return None
    evidence=_av13_evidence()['name_keys']
    text=unicodedata.normalize('NFKC',str(s)).strip()
    # Max 4 leading terms. A company name can contain +, / or dashes.
    chunks=text.split()
    prefix_candidates=[]
    for i in range(1,min(5,len(chunks))+1):
        pre=' '.join(chunks[:i]);key=_av13_word(pre)
        if key in evidence:
            prefix_candidates.append((len(key),evidence[key]))
        # A name can contain a slash company/chassis prefix.
        for frag in re.split(r'[/:]',pre):
            key=_av13_word(frag)
            if len(key)>=5 and key in evidence:
                prefix_candidates.append((len(key),evidence[key]))
    if prefix_candidates:
        return max(prefix_candidates,key=lambda x:x[0])[1]
    return None

def _av13_unique_model_brand(s):
    """Manufacturer must be unique for the *full model spelling* across the
    Phase1 branded reference records. No fuzzy/shared-first-token joining.
    """
    key=_av13_word(s)
    if not key:return None
    reference=_av13_evidence()['model_keys']
    return reference.get(key)

_AV13_PREVIOUS_IDENTIFY_BRAND=_av_v11_identify_brand

def _av_v11_identify_brand(display_name,raw_model,model_ko):
    """Evidence waterfall for placeholder makers.
    1. Explicit manufacturer display when not synthetic.
    2. Explicit manufacturer prefix in raw/model Korean text.
    3. Unique whole-model identity from 397,548 historical source records.
    Never rely on place of registration, first model word or guessed spelling.
    """
    ev=_av13_evidence()['name_keys']
    display=str(display_name or '').strip()
    if display and not _av_is_raw_maker_id(display):
        found=ev.get(_av13_word(display))
        if found:return found
    explicit=[]
    for candidate in (raw_model,model_ko):
        brand=_av13_find_explicit_prefix(candidate)
        if brand:explicit.append(brand)
    if explicit:
        if len(set(explicit))==1:return explicit[0]
        return None
    model_brands=[_av13_unique_model_brand(s) for s in (raw_model,model_ko)]
    model_brands=[b for b in model_brands if b]
    if model_brands:
        return model_brands[0] if len(set(model_brands))==1 else None
    # Retain the previously verified small-maker proof, never infer by a bare
    # shared model prefix or a nationality inferred from an importing country.
    return _AV13_PREVIOUS_IDENTIFY_BRAND(display_name,raw_model,model_ko)

# Brand aliases and user-facing spellings from confirmed trade names.
_AV13_DATA=_av13_evidence()
for _canon,_nice in _AV13_DATA['labels'].items():
    if _canon in {'niesmannbischoff','dethleffs','hymer','adria','buerstner',
                  'knaus','tabbert','weinsberg','morelo','hobby','lmc','carado',
                  'laika','sunlight','crosscamp','eriba','etrusco','poessl',
                  'rollerteam','carthago','capron','westfalia','winnebago',
                  'renaultsamsung','renaultkorea','sunliving','rapido','mclouis'}:
        _AV_MAKER_NAMES[_canon]=_nice
_AV_KNOWN_BRANDS.update(_AV13_DATA['origins'])
_AV_GLOBAL_LEGAL_BRANDS.update({
    'burstner':'buerstner', 'buerstnergmbh':'buerstner',
    'adriamobil':'adria','niesmannbischoffgmbh':'niesmannbischoff',
    'fiatniesmannbischoff':'niesmannbischoff',
    'fiatdethleffs':'dethleffs','fiathymer':'hymer',
    'fiatadria':'adria','fiatlmc':'lmc',
})
for _brand,_variants in {
    'niesmannbischoff':['Niesmann+Bischoff','Niesmann-Bischoff','Niesmann Bischoff',
                        'Niesmannbischoff','Fiat/Niesmann+Bischoff'],
    'dethleffs':['Dethleffs','Fiat-Dethleffs','Ford-Dethleffs'],
    'adria':['Adria Mobil','Adria','Fiat-Adria'],
    'hymer':['Hymer','Fiat-Hymer','Ford-Hymer'],
    'buerstner':['Bürstner','Burstner','Buerstner','Fiat-Burstner'],
    'knaus':['Knaus','Fiat-Knaus'],
    'lmc':['LMC','Fiat-LMC'],
    'sunlight':['Sunlight'],
    'rollerteam':['Roller Team'],
    'carthago':['Carthago'],
}.items():
    _AV_GLOBAL_MODEL_PREFIXES.setdefault(_brand,[])
    for _variant in _variants:
        if _variant not in _AV_GLOBAL_MODEL_PREFIXES[_brand]:
            _AV_GLOBAL_MODEL_PREFIXES[_brand].append(_variant)

# Hash-version changes force the active app to rebuild indexes for ALL rows,
# not to reuse the previous blanket unidentified classifications.
_AV_V9_IDENTITY_VERSION='v13-evidence-based-raw-maker-recovery-v1-20261109'

@functools.lru_cache(maxsize=1)
def manufacturer_recovery_diagnostics():
    """One-pass live catalog statistics, not a synthetic fixture count."""
    with connection() as con:
        return [dict(r) for r in con.execute(
            "SELECT k.brand,COUNT(*) AS rows,COUNT(DISTINCT k.root) AS models "
            "FROM av_idx.vehicle_keys k GROUP BY k.brand ORDER BY rows DESC LIMIT 300"
        )]

# V14: recover a synthetic maker identity using OTHER vehicles assigned to the
# same original maker key. Never expose fabricated RawNNN IDs as manufacturers.
# A model's provenance is preserved; this is a read-only display index overlay.
from collections import defaultdict as _av14_defaultdict

_AV_V9_IDENTITY_VERSION = 'v14-raw-maker-cluster-consensus-20261109'
_AV14_MAKER_GROUP_HINTS = {}
_AV14_MAKER_GROUP_EVIDENCE = {}
_AV14_MAKER_GROUP_CONFLICTS = {}
_AV14_PREV_IDENTITY = _av_v11_identify_brand
_AV14_PREV_INDEX = _av_index_path_v4

def _av14_key(text):
    return re.sub(r'[^a-z0-9가-힣]', '', unicodedata.normalize('NFKC', str(text or '')).casefold())

def _av14_reconcile_source_makers(original):
    """Inspect ALL distinct source model identities before indexing records.

    We never infer the manufacturer from import-market country, shared first
    model word, image appearances, or mere name similarity.
    Each synthetic maker key gets a consensus only if every independently
    identifiable model on that source maker agrees on the same manufacturer.
    """
    groups = _av14_defaultdict(lambda: _av14_defaultdict(set))
    origin_conflicts = _av14_defaultdict(set)
    scanned = 0
    sql = ('SELECT DISTINCT m.maker_key,m.name_ko,m.origin_code,n.raw_name,n.name_ko '
           'FROM models n JOIN makers m ON m.maker_id=n.maker_id')
    for fake,display,origin,raw,ko in original.execute(sql):
        if not (_av_is_raw_maker_id(fake) or _av_is_raw_maker_id(display)):
            continue
        scanned += 1
        # The exact model can be identified independently from the model
        # reference. Explicit *maker* prefixes are especially strong evidence.
        explicit = {_av13_find_explicit_prefix(z) for z in (raw,ko)} - {None}
        inferred = {_av13_unique_model_brand(z) for z in (raw,ko)} - {None}
        brands = explicit if explicit else inferred
        if len(brands) != 1:
            if len(brands)>1:
                origin_conflicts[str(fake)].update(brands)
            continue
        brand = next(iter(brands))
        # A registered vehicle's import country is never a maker's nationality.
        # This field is manufacturer origin when independently established;
        # treat conflicting codes as review signals, not forced assignments.
        model_identity = tuple(sorted({_av14_key(x) for x in (raw,ko) if x}))
        groups[str(fake)][brand].add(model_identity)
    result = {}
    report = {}
    for raw in set(groups) | set(origin_conflicts):
        brand_models = groups.get(raw, {})
        report[raw] = {brand:len(models) for brand,models in brand_models.items()}
        if raw in origin_conflicts or len(brand_models) != 1:
            continue
        brand = next(iter(brand_models))
        if not brand or brand == 'unidentified':
            continue
        # One independently unique whole-model name is evidence of maker
        # identity for other records sharing this *exact* source maker key.
        result[raw] = brand
    return result, report, {key:sorted(values) for key,values in origin_conflicts.items()}, scanned

def _av_v11_identify_brand(display_name, raw_model, model_ko):
    # Exact and explicit per-model proof always overrides cluster-level clues;
    # conflicts are excluded from source consensus entirely.
    found = _AV14_PREV_IDENTITY(display_name,raw_model,model_ko)
    if found:
        return found
    # Brand propagation is only used for genuinely hashed maker IDs; the
    # caller retrieves by the original maker_key in the index construction.
    return None

# The previous index builder gets its 'verified' key via _av_v11_identify_brand,
# but that interface does not receive raw maker_key. Instead we wrap it during
# indexing using a bounded context from the source maker's display label.
_AV14_LOCAL_SOURCE_MAKER = None

def _av14_choose_brand(source_maker,display_name,raw_model,model_ko):
    direct = _AV14_PREV_IDENTITY(display_name,raw_model,model_ko)
    group = _AV14_MAKER_GROUP_HINTS.get(str(source_maker))
    if direct and group and direct != group:
        return direct  # never overwrite independent evidence
    return direct or group

# Replace the final low-level V11 constructor with an exact copy that supplies
# original maker_key to the cluster-aware resolver (and adds an audit table).
def _av14_build_index():
    source=database_path()
    stat=source.stat()
    fingerprint=hashlib.sha256(
        f'{source.resolve()}:{stat.st_size}:{stat.st_mtime_ns}:{_AV_V9_IDENTITY_VERSION}'.encode()
    ).hexdigest()[:24]
    target=_database_cache_dir() / f'autoverse_display_index_{fingerprint}.sqlite'
    if target.is_file():
        try:
            with sqlite3.connect(target.as_uri()+'?mode=ro&immutable=1',uri=True) as con:
                if (con.execute('SELECT fingerprint FROM av_meta').fetchone()==(fingerprint,)
                    and 'group_id' in {r[1] for r in con.execute('PRAGMA table_info(vehicle_keys)')}):
                    return target
        except (sqlite3.Error,OSError):pass
    with tempfile.TemporaryDirectory(prefix='autoverse_identity_', dir=_database_cache_dir()) as temp:
        output=Path(temp)/'vehicle_index.sqlite'
        with sqlite3.connect(output,uri=True) as dest,_av_prev_connection() as original:
            _configure_sqlite(dest, 'main')
            _configure_sqlite(original, 'main')
            dest.execute('PRAGMA synchronous=OFF')
            dest.execute('PRAGMA journal_mode=OFF')
            dest.execute('CREATE TABLE vehicle_keys ('
                         'vehicle_id TEXT PRIMARY KEY, root TEXT NOT NULL, gen TEXT NOT NULL,'
                         'face TEXT NOT NULL, origin TEXT NOT NULL, brand TEXT NOT NULL,'
                         'year INTEGER, group_id TEXT, body TEXT NOT NULL)')
            global _AV14_MAKER_GROUP_HINTS, _AV14_MAKER_GROUP_EVIDENCE, _AV14_MAKER_GROUP_CONFLICTS
            (_AV14_MAKER_GROUP_HINTS,_AV14_MAKER_GROUP_EVIDENCE,
             _AV14_MAKER_GROUP_CONFLICTS,scanned) = _av14_reconcile_source_makers(original)
            cursor=original.execute(
                'SELECT v.vehicle_id,v.year,m.maker_key,n.raw_name,n.name_ko,m.origin_code,m.name_ko,v.year_kind,v.source_markets' + _av_base
            )
            def identities():
                for vid,year,maker,raw,ko,previous_origin,display,year_kind,market in cursor:
                    fake = _av_is_raw_maker_id(maker) or _av_is_raw_maker_id(display)
                    verified = ('adriausa1921' if fake and year in (1921,1922) and _av14_key(raw)=='adria' else
                                _av14_choose_brand(maker,display,raw,ko) if fake else None)
                    if fake and not verified:
                        brand='unidentified'
                        origin='UNKNOWN'
                        sourcekey=re.sub(r'[^a-z0-9]','',str(maker).casefold())
                        root,body=_av_name_identity(_av_maker_token(maker),raw,ko,year)
                        root='rawsource:'+sourcekey+':'+(root or str(vid))
                    else:
                        brand=verified or _av_canonical_brand_year(maker,raw,ko,year)
                        # Recovered manufacturer keys must also pass exact legal-name alias reconciliation.
                        brand=_AV19_BRAND_KEYS.get(_av_v10_token(brand),brand)
                        origin=_AV_KNOWN_BRANDS.get(brand) or _av_maker_origin(maker,previous_origin)
                        root,body=_av_name_identity(brand,raw,ko,year)
                        if not root:root='unidentified:'+str(vid)
                    gen,stage=_av_market_version(brand,root,raw,ko,year,year_kind,market)
                    yield (vid,root,gen,stage,origin,brand,year,None,body)
            dest.executemany('INSERT INTO vehicle_keys VALUES (?,?,?,?,?,?,?,?,?)',identities())
            _av_reconcile_trim_roots(dest)
            dest.execute('CREATE INDEX ix_v14_model ON vehicle_keys(brand,root,year)')
            from itertools import groupby
            scan=dest.execute('SELECT k.vehicle_id,k.year,k.brand,k.root,k.body,k.gen,k.face,'
                              'v.year_kind,v.source_markets FROM vehicle_keys k JOIN source.vehicles v '
                              'ON v.vehicle_id=k.vehicle_id ORDER BY k.brand,k.root,k.year')
            updates=[]
            for _,family in groupby(scan,key=lambda row:(row[2],row[3])):
                updates.extend(_av_assign_card_ids(list(family)))
                if len(updates)>=4096:
                    dest.executemany('UPDATE vehicle_keys SET body=?,gen=?,face=?,group_id=? WHERE vehicle_id=?',updates)
                    updates.clear()
            dest.executemany('UPDATE vehicle_keys SET body=?,gen=?,face=?,group_id=? WHERE vehicle_id=?',updates)
            scan.close()
            dest.execute('CREATE TABLE cards AS SELECT group_id,MIN(year) first_year,MAX(year) last_year,'
                         'COUNT(DISTINCT year) known_year_count,COUNT(*) source_count '
                         'FROM vehicle_keys GROUP BY group_id')
            dest.execute('CREATE UNIQUE INDEX ix_cards_group ON cards(group_id)')
            dest.execute('CREATE INDEX ix_v14_group ON vehicle_keys(group_id)')
            dest.execute('CREATE INDEX ix_v14_country ON vehicle_keys(brand,origin,year)')
            dest.execute('CREATE TABLE av_meta(fingerprint TEXT NOT NULL)')
            dest.execute('INSERT INTO av_meta VALUES (?)',(fingerprint,))
            dest.execute('CREATE TABLE manufacturer_recovery_audit(raw_maker_key TEXT PRIMARY KEY, '
                         'recovered_brand TEXT, evidence TEXT, conflicts TEXT)')
            makerkeys=set(_AV14_MAKER_GROUP_HINTS)|set(_AV14_MAKER_GROUP_EVIDENCE)|set(_AV14_MAKER_GROUP_CONFLICTS)
            dest.executemany('INSERT INTO manufacturer_recovery_audit VALUES (?,?,?,?)',[
                (mk,_AV14_MAKER_GROUP_HINTS.get(mk),
                 json.dumps(_AV14_MAKER_GROUP_EVIDENCE.get(mk,{}),ensure_ascii=False),
                 json.dumps(_AV14_MAKER_GROUP_CONFLICTS.get(mk,[]),ensure_ascii=False))
                for mk in sorted(makerkeys)])
            dest.commit()
        os.replace(output,target)
    return target

# Retain V10's one-to-one bilingual source-bridge initialization.
@_build_once
def _av_index_path_v4():
    global _AV_V10_SOURCE_BRIDGES
    if not _AV_V10_SOURCE_BRIDGES:
        with _av_prev_connection() as con:
            _AV_V10_SOURCE_BRIDGES=_av_v10_source_bridges(con)
        _av_global_root.cache_clear()
    result=_av14_build_index()
    # Build-time memoization is disposable; the stable index is on disk.
    for name in ('_av_global_root','_av_name_identity','_av_body_head','_av_known_trim_root','_av16_exact_key','_av19_prefixes','_av19_prefix_patterns'):
        clear=getattr(globals().get(name),'cache_clear',None)
        if clear:clear()
    import gc
    gc.collect()
    return result

@functools.lru_cache(maxsize=1)
def maker_recovery_full_report():
    """Exact figures of the data actually installed for this Streamlit app."""
    with connection() as con:
        total=con.execute('SELECT COUNT(*) FROM av_idx.vehicle_keys').fetchone()[0]
        missing=con.execute("SELECT COUNT(*) FROM av_idx.vehicle_keys WHERE brand='unidentified'").fetchone()[0]
        unresolved=con.execute('SELECT COUNT(DISTINCT m.maker_key) FROM av_idx.vehicle_keys k '
                               'JOIN vehicles v ON v.vehicle_id=k.vehicle_id '
                               'JOIN models n ON n.model_id=v.model_id '
                               'JOIN makers m ON m.maker_id=n.maker_id '
                               "WHERE k.brand='unidentified'").fetchone()[0]
        recovered=con.execute('SELECT COUNT(*) FROM av_idx.manufacturer_recovery_audit '
                              'WHERE recovered_brand IS NOT NULL').fetchone()[0]
        examples=[dict(x) for x in con.execute(
            'SELECT m.maker_key,n.raw_name,n.name_ko,COUNT(*) n '
            'FROM av_idx.vehicle_keys k JOIN vehicles v ON v.vehicle_id=k.vehicle_id '
            'JOIN models n ON n.model_id=v.model_id '
            'JOIN makers m ON m.maker_id=n.maker_id '
            "WHERE k.brand='unidentified' GROUP BY m.maker_key,n.raw_name,n.name_ko "
            'ORDER BY n DESC LIMIT 120')]
        return {'source_vehicle_records':total,'unresolved_records':missing,
                'resolved_records':total-missing,'unresolved_source_makers':unresolved,
                'recovered_raw_maker_groups':recovered,
                'unresolved_samples':examples}

# V15: independently sourced, EXACT model-to-builder evidence. Never match by first word.
# The original maker IDs, vehicle IDs and raw data are preserved.
_AV15_EXACT_MODELS = {
    '4strokerumen': 'fourstroke',
    'abtaudittr': 'abtsportsline',
    'aerolaz': 'laz',
    'angkor333': 'nheanphaloek',
    'arashaf10': 'arashmotorcompany',
    'apalstalker': 'apalrussia',
    'avatrvisionxpectra': 'avatr',
    'belgees50': 'belgee',
    'belgeex50': 'belgee',
    'belgeex70': 'belgee',
    'boldmencr4': 'boldmen',
    'corbellatimissile': 'corbellati',
    'caricemk1': 'carice',
    'cugnotsteamdraycnam106': 'nicolasjosephcugnot',
    'avtorosshaman': 'avtoros',
    'bovensiepenspider': 'bovensiepen',
    'bollorebluetram': 'bollore',
    'equusbass770': 'equusautomotive',
    'bruntonstalker': 'bruntonautomotive',
    'farizonfengrui': 'farizon',
    'exeedsterraet': 'exeed',
}
_AV15_SOURCES = {
    'fourstroke': 'https://globalautoindex.com/news_no-1223/',
    'abtsportsline': 'https://www.abt-america.com/motorsport/history',
    'laz': 'https://wikibus.blob.core.windows.net/sources256/Laz%20AeroLAZ.pdf',
    'nheanphaloek': 'https://thebettercambodia.com/nhean-phaloek-and-his-cambodias-locally-made-first-electric-car/',
    'arashmotorcompany': 'https://www.ncgcam.com/media/75443/ncg-cam-solutions-newsletter_2024.pdf',
    'apalrussia': 'https://auta5p.eu/lang/en/katalog/auto.php?idf=Apal-21541-Stalker-18091',
    'avatr': 'https://www.sttinfo.fi/tiedote/71434951/avatr-presents-the-avatr-vision-xpectra-at-iaa-mobility-2025-emotive-luxury-revolutionises-the-industry?lang=en&publisherId=69821500',
    'belgee': 'https://belgee.ru/about-belgee/',
    'boldmen': 'https://www.boldmen.de/en/boldmen-cr-4/',
    'corbellati': 'https://www.corbellati.com/specifications',
    'carice': 'https://nltimes.nl/2014/06/18/new-dutch-car-brand-debuts-electric-roadster',
    'nicolasjosephcugnot': 'https://commons.wikimedia.org/wiki/Category:Fardier_de_Cugnot_-_CnAM_106',
    'avtoros':'https://avtoros.com/en/about_company/',
    'bovensiepen':'https://www.bovensiepen.com/en/',
    'bollore':'https://www.bollore.com/bollo-content/uploads/2019/05/bollore_ddr_2018_gb_mel.pdf',
    'equusautomotive':'https://www.topgear.com/car-news/usa/equus-reveals-bass-770',
    'bruntonautomotive':'https://en.wikipedia-on-ipfs.org.ipns.s402.de/wiki/Brunton_Stalker',
    'farizon':'https://farizonauto.co.uk/about-farizon',
    'exeed':'https://edrive.am/en/make/exeed/sterra-et',
    'adriausa1921':'https://en.wikipedia.org/wiki/Adria_(automobile)',
}
_AV_MAKER_NAMES.update({
    'fourstroke':'Four Stroke',
    'abtsportsline':'ABT Sportsline',
    'laz':'LAZ',
    'nheanphaloek':'Nhean Phaloek (개인 제작)',
    'arashmotorcompany':'Arash Motor Company',
    'apalrussia':'APAL (러시아)',
    'avatr':'AVATR',
    'belgee':'Belgee',
    'boldmen':'BOLDMEN',
    'corbellati':'Corbellati',
    'carice':'Carice',
    'nicolasjosephcugnot':'니콜라 조제프 퀴뇨 (개인 제작)',
    'avtoros':'AVTOROS',
    'bovensiepen':'Bovensiepen',
    'bollore':'Bolloré',
    'equusautomotive':'Equus Automotive',
    'bruntonautomotive':'Brunton Automotive',
    'farizon':'Farizon',
    'exeed':'EXEED',
    'adriausa1921':'Adria (미국 자동차, 1921–1922)',
})
_AV_KNOWN_BRANDS.update({
    'abtsportsline':'DE', 'laz':'UA',
    'nheanphaloek':'KH', 'arashmotorcompany':'GB',
    'apalrussia':'RU',
    'avatr':'CN','belgee':'BY','boldmen':'DE','corbellati':'IT',
    'carice':'NL','nicolasjosephcugnot':'FR',
    'avtoros':'RU','bovensiepen':'DE','bollore':'FR',
    'equusautomotive':'US','bruntonautomotive':'US',
    'farizon':'CN','exeed':'CN','adriausa1921':'US',
    # 4 Stroke Rumen is documented as a French-built project, but until the
    # company's original home country is independently established, leave
    # nationality unknown rather than substituting factory location.
})

def _av15_verified_model_brand(raw,ko):
    matches = {
        _AV15_EXACT_MODELS[_av14_key(x)]
        for x in (raw,ko)
        if _av14_key(x) in _AV15_EXACT_MODELS
    }
    return next(iter(matches)) if len(matches) == 1 else None

_AV15_PREV_CHOOSE_BRAND=_av14_choose_brand

def _av14_choose_brand(source_maker,display_name,raw_model,model_ko):
    exact=_av15_verified_model_brand(raw_model,model_ko)
    previous=_AV15_PREV_CHOOSE_BRAND(source_maker,display_name,raw_model,model_ko)
    # Contradictory independent evidence must never be silently overwritten.
    if exact and previous and exact != previous:
        return None
    return exact or previous

_AV15_PREV_RECONCILE=_av14_reconcile_source_makers

def _av14_reconcile_source_makers(original):
    resolved,evidence,conflicts,scanned=_AV15_PREV_RECONCILE(original)
    additions={}
    # Cross-check independently verified model names against every other
    # model assigned to the same source maker key, before propagating.
    query=('SELECT DISTINCT m.maker_key,m.name_ko,n.raw_name,n.name_ko '
           'FROM models n JOIN makers m ON m.maker_id=n.maker_id')
    for maker,display,raw,ko in original.execute(query):
        if not (_av_is_raw_maker_id(maker) or _av_is_raw_maker_id(display)):
            continue
        verified=_av15_verified_model_brand(raw,ko)
        if not verified:continue
        additions.setdefault(str(maker),set()).add(verified)
    for maker,found in additions.items():
        base=resolved.get(maker)
        previous_brands=set(evidence.get(maker,{}))
        if (maker in conflicts or len(found) > 1 or (base and base not in found)
                or (previous_brands and previous_brands != found)):
            resolved.pop(maker,None)
            conflicts[maker]=sorted(set(conflicts.get(maker,[])) | found | previous_brands | ({base} if base else set()))
            continue
        verified=next(iter(found))
        resolved[maker]=verified
        evidence.setdefault(maker,{})[verified]=evidence.get(maker,{}).get(verified,0)+1
    return resolved,evidence,conflicts,scanned

_AV_V9_IDENTITY_VERSION='v15-specific-verified-makers-20261109'

# V16: Restore maker identity BEFORE display from same installed catalog evidence.
# This repairs V11's synthetic Raw->unidentified transition for records whose
# exact model has a single, independently known manufacturer in original data.
# Never merge brands from a shared first word, chassis, country or trim alone.
from collections import defaultdict as _av16_defaultdict

_AV_V9_IDENTITY_VERSION='v16-source-maker-restoration-20261109'
_AV16_RECORD_PROOF={}
_AV16_REFERENCE_STATS={}
_AV16_PREVIOUS_RECONCILE=_av14_reconcile_source_makers
_AV16_PREVIOUS_CHOOSE=_av14_choose_brand
_AV16_PREVIOUS_LABEL=_av_maker_name
_AV16_STOP_MODEL_KEYS={
 'car','auto','automobile','truck','van','bus','motorhome','camper',
 'roadster','suv','sedan','coupe','cabrio','electric','hybrid','special',
 'model','unknown','notavailable','other','commercialvehicle','conceptcar',
 'prototype','passengercar','passengervehicle','vehicle','minibus',
 '자동차','승용차','승합차','기타','미확인','모델','전기차','화물차',
}

def _av16_exact_key(s):
    return _av14_key(s)

@functools.lru_cache(maxsize=4096)
def _av16_reference_brand(maker,display):
    # A legal maker key or an independently catalogued company name counts as
    # evidence. A Raw hash, a company-less placeholder, or a model substring
    # is NEVER a manufacturer reference.
    if _av_is_raw_maker_id(maker):
        return None
    known=_av13_evidence()['name_keys']
    # The original maker_key can still be a real brand even when name_ko
    # was overwritten with a Raw hash by an earlier import.
    readable=(maker,) if _av_is_raw_maker_id(display) else (maker,display)
    found={known.get(_av16_exact_key(x)) for x in readable}-{None}
    canonical=_av_canonical_brand_year(maker,'','',None)
    if canonical in _AV_KNOWN_BRANDS:
        found.add(canonical)
    return next(iter(found)) if len(found)==1 else None

def _av16_scan_known_makers(original):
    """Whole-model, cross-manufacturer collision-aware evidence from live DB.

    A source's maker is authoritative only if that maker is identifiable by
    non-synthetic original maker fields. Each entire model spelling must be
    unique across all such manufacturers to be eligible for a Raw lookup.
    """
    refs={}
    def remember(key,brand):
        if key not in refs:refs[key]=brand
        elif refs[key]!=brand:refs[key]=None
    scan=original.execute('SELECT DISTINCT m.maker_key,m.name_ko,n.raw_name,n.name_ko '
        'FROM models n JOIN makers m ON m.maker_id=n.maker_id')
    examples=0
    for maker,display,raw,ko in scan:
        brand=_av16_reference_brand(maker,display)
        if not brand:continue
        examples+=1
        # Full names including multi-word Santa Fe/Cruz and Yaris/Cross are
        # kept separate. No startswith matching or model-suffix guessing.
        for name in (raw,ko):
            key=_av16_exact_key(name)
            if 5<=len(key)<=75 and key not in _AV16_STOP_MODEL_KEYS and len(set(key))>=3:
                remember(key,brand)
            # A verified original company-prefix can be removed at the
            # boundary, never a bare prefix lacking brand proof.
            no_maker=_av_global_strip_maker(name,brand)
            key=_av16_exact_key(no_maker)
            if 5<=len(key)<=75 and key not in _AV16_STOP_MODEL_KEYS and len(set(key))>=3:
                remember(key,brand)
    ambiguous=[k for k,v in refs.items() if v is None]
    for key in ambiguous:del refs[key]
    return refs,{'reference_maker_models':examples,
                   'unique_full_model_spellings':len(refs),
                   'ambiguous_full_model_spellings':len(ambiguous)}

def _av14_reconcile_source_makers(original):
    global _AV16_RECORD_PROOF,_AV16_REFERENCE_STATS
    prior,evidence,conflicts,scanned=_AV16_PREVIOUS_RECONCILE(original)
    lookup,stats=_av16_scan_known_makers(original)
    _AV16_REFERENCE_STATS=stats
    record_proof={}
    proof_counts={}
    by_maker=_av16_defaultdict(set)
    raw_key_count=0
    sql='SELECT DISTINCT m.maker_key,m.name_ko,n.raw_name,n.name_ko FROM models n JOIN makers m ON m.maker_id=n.maker_id'
    for maker,display,raw,ko in original.execute(sql):
        if not (_av_is_raw_maker_id(maker) or _av_is_raw_maker_id(display)):
            continue
        raw_key_count+=1
        # Existing source display can legitimately contain a known maker even
        # if m.maker_key is RawHEX. Do not lose that field in display transform.
        named=(None if _av_is_raw_maker_id(display) else _av13_evidence()['name_keys'].get(_av16_exact_key(display)))
        model_candidates={lookup[_av16_exact_key(x)] for x in (raw,ko)
                          if _av16_exact_key(x) in lookup}
        matched={named} if named else model_candidates
        if len(matched)==1:
            found=next(iter(matched))
            # Explicit, contradictory model/maker fields are never overwritten.
            if model_candidates and model_candidates!={found}:
                conflicts.setdefault(str(maker),[])
                conflicts[str(maker)]=sorted(set(conflicts[str(maker)])|model_candidates|{found})
                continue
            key=(str(maker),_av16_exact_key(raw),_av16_exact_key(ko))
            if key not in record_proof:
                proof_counts[str(maker)]=proof_counts.get(str(maker),0)+1
            record_proof[key]=found
            by_maker[str(maker)].add(found)
        elif len(matched)>1:
            by_maker[str(maker)].update(matched)
    for maker,brands in by_maker.items():
        previous=prior.get(maker)
        prior_evidence=set(evidence.get(maker,{}))
        bad=conflicts.get(maker)
        if len(brands)!=1 or bad or (previous and previous not in brands) or (prior_evidence and prior_evidence!=brands):
            prior.pop(maker,None)
            conflicts[maker]=sorted(set(conflicts.get(maker,[]))|brands|prior_evidence|({previous} if previous else set()))
            continue
        found=next(iter(brands))
        prior[maker]=found
        evidence.setdefault(maker,{})[found]=proof_counts[maker]
    _AV16_RECORD_PROOF=record_proof
    stats.update({'raw_models_scanned':raw_key_count,
                  'raw_models_cross_source_match':len(record_proof),
                  'raw_makers_with_source_proof':len(by_maker),
                  'raw_makers_recovered_by_consensus':len([x for x in by_maker if x in prior])})
    return prior,evidence,conflicts,scanned

def _av14_choose_brand(source_maker,display_name,raw_model,model_ko):
    # First use V15's validated company/model resolution; only then the
    # current deployment catalog's unambiguous original maker-reference data.
    base=_AV16_PREVIOUS_CHOOSE(source_maker,display_name,raw_model,model_ko)
    source=_av16_reference_brand(source_maker,display_name)
    if source and not _av_is_raw_maker_id(source_maker):
        return source
    key=(str(source_maker),_av16_exact_key(raw_model),_av16_exact_key(model_ko))
    extra=_AV16_RECORD_PROOF.get(key)
    if base and extra and base!=extra:return None
    return base or extra

# V11 treated *the raw display string itself* as an overriding reason to
# return '제조사 미확인', even when k.brand had been successfully recovered.
# The resolved k.brand must be primary; source display can be a Raw hash.
def _av_maker_name(maker,display):
    key=_av_maker_token(maker)
    known=_AV_MAKER_NAMES.get(key)
    if known and maker!='unidentified':return known
    if maker=='unidentified':
        # The index should have already resolved verified entries. Never claim
        # an inferred brand here or alter the SQL grouping silently.
        return '제조사 미확인'
    if _av_is_raw_maker_id(maker) or _av_is_raw_maker_id(display):
        if not _av_is_raw_maker_id(display):
            matched=_av13_evidence()['name_keys'].get(_av16_exact_key(display))
            if matched and matched in _AV_MAKER_NAMES:
                return _AV_MAKER_NAMES[matched]
        return '제조사 미확인'
    return _AV16_PREVIOUS_LABEL(maker,display)

def maker_recovery_cross_source_stats():
    with connection(): pass
    return dict(_AV16_REFERENCE_STATS)

# Resolve a trim only when the full remaining suffix is a known configuration.
# This preserves standalone families such as Bronco Sport and Mustang Mach-E.
_AV_GLOBAL_MODEL_PREFIXES.update({
    'chevrolet':['Chevrolet','쉐보레','셰보레'],
    'jeep':['Jeep','지프'],
    'honda':['Honda','혼다'],
})
for _brand, _root_key, _names in (
    ('hyundai','ioniq3',('아이오닉 3','IONIQ 3')),
    ('hyundai','ioniq5robotaxi',('아이오닉 5 로보택시','Ioniq 5 Robo taxi')),
    ('kia','k4',('K4',)),
    ('kia','k4sportswagon',('K4 Sportswagon',)),
    ('chevrolet','blazer',('블레이저','브레이저','Blazer')),
    ('chevrolet','colorado',('콜로라도','Colorado')),
    ('jeep','avenger',('어벤저','Avenger')),
    ('jeep','grandcherokeel',('그랜드 체로키 L','Grand Cherokee L')),
    ('jeep','grandwagoneer',('그랜드 왜고니어','Grand Wagoneer')),
    ('jeep','grandwagoneerl',('그랜드 왜고니어 L','Grand Wagoneer L')),
    ('jeep','recon',('리콘','Recon')),
    ('honda','prologue',('프롤로그','Prologue')),
    ('mercedesbenz','aclass',('A-클래스','A-Class','A-Klasse')),
    ('mercedesbenz','bclass',('B-클래스','B-Class','B-Klasse')),
    ('mercedesbenz','cclass',('C-클래스','C-Class','C-Klasse')),
    ('mercedesbenz','eclass',('E-클래스','E-Class','E-Klasse')),
    ('mercedesbenz','sclass',('S-클래스','S-Class','S-Klasse')),
    ('mercedesbenz','gclass',('G-클래스','G-Class','G-Klasse')),
    ('mercedesbenz','sl',('SL', 'SL-Class')),
    *(('mercedesbenz',name,(name.upper(),name.upper()+'-Class')) for name in
      ('cla','cle','gla','glb','glc','gle','gls','eqa','eqb','eqe','eqs') if name not in ('eqe','eqs')),

    ('volkswagen','atlascrosssport',('Atlas Cross Sport',)),
    ('volkswagen','atlas',('Atlas',)),
    ('volkswagen','idbuzz',('ID. Buzz',)),
    ('volkswagen','idbuzzcargo',('ID. Buzz Cargo',)),
    ('volkswagen','id7tourer',('ID.7 Tourer',)),
    ('volkswagen','id3neo',('ID.3 Neo',)),
    ('volkswagen','taos',('Taos',)),
    ('volkswagen','idpolo',('ID. Polo',)),
    *(('volkswagen',f'id{n}',(f'ID.{n}',)) for n in (3,4,5,7)),
    *(('kia',f'ev{n}',(f'EV{n}',)) for n in (2,3,4,5,6,9)),
    *(('bmw',f'x{n}',(f'X{n}',)) for n in range(1,8)),
    *(('bmw',f'i{n}',(f'i{n}',)) for n in (4,5,7)),
    *(('bmw',f'ix{n}',(f'iX{n}',)) for n in (1,2,3,5)),
    *(('bmw',name,(name.upper(),)) for name in ('ix','xm','m2','m3','m4','m5','m8','z4')),
):
    _AV_V10_LABELS.setdefault((_brand,_root_key),_names[0])
    for _name in _names:
        _AV_V10_ALIASES.setdefault((_brand,_av_v10_token(_name)),_root_key)

# The normalized suffix vocabulary recognizes complete words/phrases. Keep
# names with unknown suffixes separate unless a known base + trim matches.
_AV_TRIM_TERMS = r'''
    [24]wd|[fr]wd|awd|4x4|4motion|4matic(?:plus)?|quattro|ffv|flexfuel|
    xdrive\d{0,2}[a-z]?|sdrive\d{0,2}[a-z]?|
    phev|mhev|hev|bev|ev|e[- ]?(?:hybrid|fcev)|electric|hybrid|diesel|gasoline|
    plug[- ]?in\s+hybrid|tdi|tsi|gdi|crdi|cvt|dct|turbo|i[- ]?mmd|
    \d[.,]\d\s*[lt]?|\d{1,3}(?:[.,]\d+)?\s*(?:kwh|kw|hp|ps)|
    \d{1,2}\s*(?:at|mt|dct)|m[5-9]|[245]\s*(?:dr|doors?)|
    \d{2}\s*(?:inch(?:es)?|in|인치)(?:\s*(?:wheels?|tires?|tyres?|휠|타이어))?|
    mud\s+terrain\s+tires?|(?:with\s+)?sport(?:\s+mode|\s*/\s*off\s*road)|charger|
    \bmy\s*(?:20)?\d{2}\b|\b(?:18|19|20)\d{2}\b|
    (?:standard|std|extended|ext|max|long)\s+range|
    (?:with(?:out)?|w)\s*(?:/\s*)?dms|without\s+dms|
    gt[- ]line|n[- ]line|r[- ]line|s[- ]line|x[- ]line|
    base|standard|prestige|premium|signature|exclusive|inspiration|
    luxury|limited|comfortline|highline|execline|business|elegan[ct]e|
    performance|edition|(?:se|sel|le|xle|lx|ex|sx|s|xse|lt|rs)|
    하이브리드|플러그인\s*하이브리드|전기차?|이브이|일렉트릭|가솔린|휘발유|디젤|
    사륜구동|이륜구동|전륜구동|후륜구동|프레스티지|프리미엄|인스퍼레이션|시그니처|노블레스
'''
_AV_BRAND_TRIM_TERMS = {
    'hyundai':r'n|xrt|calligraphy|blue|non[- ]isg|w\s*/\s*stop[- ]start',
    'kia':r'gt|light|wind|land|gt[- ]line|x[- ]pro(?:\s+prestige)?|fe|에프이|along\s+with\s+stop[- ]start',
    'honda':r'type\s+r|si|sport(?:[- ]l)?|touring|elite|black|trailsport|advance|crosstar|sedan|hatchback',
    'volkswagen':r'gtx|gti|gli|r|pro\s+s|pro|pure|kr|lr|perf|sport|prem|peak\s+edition|kombi|ehybrid',
    'chevrolet':r'zr1x|zr1|z06|zr2|bison|e[- ]ray|grand\s+sport|carbon\s+aero|ss|wt|hd',
    'ford':r'raptor(?:\s+r)?|badlands|outer\s+banks|sasquatch|tremor|lariat|lobo|gt|rally|dark\s+horse|gtd|extended',
    'jeep':r'4xe|classic|sahara|rubicon|willys|moab|overland|limited\s+x',
    'mercedesbenz':r'\d{2,3}(?:\s*(?:de|d|e|i))?|4\s*matic(?:\s*plus)?|sedan|roadster|coupe|with\s+eq\s+tech(?:nology)?|eq\s*boost|s\s+e\s+performance',
    'bmw':r'm\s*sport|m\s*xdrive|competition|cs|label|(?:m|edrive|xdrive)\s*\d{2}[ide]?|\d{2}[ide]?(?:\s+xdrive)?',
}
_AV_TRIM_TOKEN = re.compile(r'[a-z0-9가-힣]+',re.I)
_AV_TRIM_GENERATION = re.compile(r'(?i)\b(?:nx4|nx5|mq4|mx5|sx2|sg2|cn7|gn7|ka4|nq5|dn8|gl3|dl3|sp2|sp3)\b')
_AV_PROTECTED_ROOTS = {
    ('kia','niroplus'), ('kia','xceed'), ('kia','k4sportswagon'), ('kia','ev5plus'),
    ('hyundai','ioniq5robotaxi'), ('hyundai','santafexl'),
    ('ford','mustangmache'), ('ford','broncosport'),
    ('volkswagen','atlascrosssport'), ('volkswagen','idbuzzcargo'), ('volkswagen','id3neo'),
    ('chevrolet','trailblazer'), ('toyota','corollacross'), ('toyota','yariscross'),
}

def _av_trim_name_index():
    index={}
    for (brand,alias),root in _AV_V10_ALIASES.items():
        if len(alias)<2 or root=='civictyper':
            continue
        index.setdefault(brand,{}).setdefault(alias[0],{})[alias]=root
    return index

_AV_TRIM_MODELS=_av_trim_name_index()
_AV_TRIM_PATTERNS={
    brand:re.compile(r'(?:(?:'+_AV_TRIM_TERMS+r'|'+_AV_BRAND_TRIM_TERMS.get(brand,r'(?!)')+
                     r')(?:[\s/(),:;|·•+*\[\]._-]+|$))+',re.I|re.X)
    for brand in _AV_TRIM_MODELS
}
_AV_TRIM_ROOT_ALIASES = {
    ('kia','nirofe'):'niro', ('kia','니로에프이'):'niro',
    ('kia','니로일렉트릭'):'niro', ('kia','니로이브이'):'niro',
    ('hyundai','elantran'):'elantra', ('hyundai','avanten'):'elantra',
    ('hyundai','아반떼n'):'elantra', ('hyundai','아반떼엔'):'elantra',
    ('hyundai','ioniq5n'):'ioniq5', ('hyundai','ioniq6n'):'ioniq6',
    ('hyundai','아이오닉5n'):'ioniq5', ('hyundai','아이오닉6n'):'ioniq6',
    ('hyundai','아이오닉5엔'):'ioniq5', ('hyundai','아이오닉6엔'):'ioniq6',
    ('hyundai','konan'):'kona', ('honda','civictyper'):'civic',
    ('honda','cr'):'crv', ('honda','hr'):'hrv',
    ('kia','sportagemy26'):'sportage',
    ('mercedesbenz','claclass'):'cla', ('mercedesbenz','glaclass'):'gla',
    ('mercedesbenz','glbclass'):'glb', ('mercedesbenz','glcclass'):'glc',
    ('mercedesbenz','gleclass'):'gle', ('mercedesbenz','glsclass'):'gls',

}

@functools.lru_cache(maxsize=2048)
def _av_known_trim_root(brand,name):
    models=_AV_TRIM_MODELS.get(brand)
    if not models or not name:
        return None
    text=_av_global_strip_maker(_av_nfkc(name),brand)
    # Split only an explicit name/specification separator.
    text=re.split(r'\s*[·•|*]\s*',text,maxsplit=1)[0]
    if brand=='mercedesbenz':
        # AMG power outputs can be appended to a letter-coded model.
        # Keep AMG GT and Maybach as distinct nameplates.
        text=re.sub(r'^amg\s+(?!gt\b)', '', text)
        coded=re.fullmatch(r'(a|b|c|e|g|s|sl|cla|cle|gla|glb|glc|gle|gls)\s*(?=\d{2,3}(?!\d))(.+)',text)
        if coded and _AV_TRIM_PATTERNS[brand].fullmatch(coded[2]):
            root=coded[1]
            return root+'class' if len(root)==1 else root
    text=_AV_TRIM_GENERATION.sub(' ',_AV_FL.sub(' ',_AV_PRE.sub(' ',text)))
    words=list(_AV_TRIM_TOKEN.finditer(text))
    if not words:
        return None
    roots=models.get(words[0].group()[0],{})
    key=''
    best=None
    for word in words:
        key+=word.group()
        root=roots.get(key)
        if not root:
            continue
        tail=text[word.end():].strip(' \t/(),:;[]+._-')
        if not tail or _AV_TRIM_PATTERNS[brand].fullmatch(tail):
            best=root
        elif root=='niro' and re.match(r'^(?:fe|에프이|이브이|일렉트릭|\d[.,]\d)(?=\W|$)',tail):
            # The older Korean nameplate source transliterates the full
            # engine/gearbox description after an explicit Niro variant.
            if re.search(r'\d[.,]\d.*(?:지디아이|\bgdi\b|에이티|\b[1-9]at\b)',tail):
                best=root
    return best

_AV_ROOT_BEFORE_TRIMS=_av_global_root
@functools.lru_cache(maxsize=2048)
def _av_global_root(maker,raw,ko,year=None):
    brand=_av_canonical_brand_year(maker,raw,ko,year)
    original=_AV_ROOT_BEFORE_TRIMS(brand,raw,ko,year)
    explicit=_AV_TRIM_ROOT_ALIASES.get((brand,original))
    if explicit:
        return explicit
    if (brand,original) in _AV_PROTECTED_ROOTS:
        return original
    if (brand,original) in _AV_V10_LABELS:
        return original
    return _av_known_trim_root(brand,raw) or original

_AV_V9_IDENTITY_VERSION='v17-model-trim-identity-20261114-r3'

# Body, generation and facelift belong in the vehicle identity. Years describe
# appearances of that identity in the source catalogue.
_AV_GLOBAL_MODEL_PREFIXES.update({
    'porsche':['Porsche','포르쉐','포르셰'],
    'polestar':['Polestar','폴스타'],
    'ferrari':['Ferrari','페라리'],
})
for _brand,_label in {**_AV13_DATA['labels'],**_AV_MAKER_NAMES}.items():
    if len(_brand)<3 or len(_label)<2 or '(' in _label or _brand=='unidentified':
        continue
    _prefixes=_AV_GLOBAL_MODEL_PREFIXES.setdefault(_brand,[])
    for _prefix in (_brand,_label):
        if _prefix not in _prefixes:
            _prefixes.append(_prefix)
_AV_TRIM_PATTERNS['porsche']=re.compile(
    r'(?:(?:'+_AV_TRIM_TERMS+r'|[24]s?|gts|turbo\s+s|turbo\s+gt|turbo|'
    r'e[- ]?hybrid|(?:performance|perf\.?)\s+battery(?:\s+plus)?|'
    r'range\s+setup|all[- ]season(?:\s+tires?)?|ms|aero\s+design\s+wheels?)'
    r'(?:[\s/(),:;|·•+*\[\]._-]+|$))+',re.I|re.X
)
_AV_BODY_WORDS = {
    'wagon': r'station[ -]?wagon|sports[ -]?wagon|estate|touring[ -]?sports|sport[ -]?wagon|wagen|wagon|왜건|웨건|스테이션\s*왜건',
    'sedan': r'sedan|saloon|세단',
    'hatchback': r'hatchback|해치백',
    'fastback': r'fastback|liftback|패스트백|리프트백',
    'coupe': r'coup[eé]|쿠페',
    'convertible': r'convertible|cabriolet|cabrio|roadster|drophead|컨버터블|카브리올레|로드스터',
    'suv': r'crossover|suv|스포츠\s*유틸리티',
    'pickup': r'pick[ -]?up(?:[ -]?truck)?|픽업(?:트럭)?',
    'mpv': r'mpv|minivan|미니밴',
    'van': r'panel[ -]?van|cargo[ -]?van|van|밴',
    'chassis': r'cab[ -]?chassis|chassis[ -]?cab|섀시캡',
}
_AV_BODY_LABELS = dict(zip(_AV_BODY_WORDS,(
    '왜건','세단','해치백','패스트백','쿠페','컨버터블','SUV',
    '픽업','MPV','밴','섀시캡'
)))
_AV_BODY_WORD = re.compile(
    r'(?<![\w-])(?:'+ '|'.join(f'(?P<{k}>{v})' for k,v in _AV_BODY_WORDS.items()) + r')(?!\w)', re.I
)
_AV_BODY_BY_NAME = {
    ('kia','k4sportswagon'):('k4','wagon'),
    ('volkswagen','id7tourer'):('id7','wagon'),
    ('volkswagen','idbuzzcargo'):('idbuzz','van'),
    ('mercedesbenz','eqeclass'):('eqe','suv'),
    ('mercedesbenz','eqsclass'):('eqs','suv'),
}
_AV_BODY_DEFAULT = {
    ('kia','ev5'):'suv', ('kia','k4'):'sedan',
    ('genesis','g70'):'sedan', ('genesis','gv80'):'suv',
    ('honda','accord'):'sedan', ('honda','civic'):'sedan',
    ('hyundai','elantra'):'sedan', ('hyundai','grandeur'):'sedan',
    ('hyundai','ioniq5'):'suv', ('hyundai','sonata'):'sedan',
    ('toyota','corolla'):'sedan', ('volkswagen','golf'):'hatchback',
    ('skoda','octavia'):'fastback', ('kia','ceed'):'hatchback',
    ('chevrolet','camaro'):'coupe',
    ('porsche','cayenne'):'suv', ('porsche','taycan'):'sedan',
}
_AV_EXACT_ROOTS = {
    ('kia','ev5plus'):'ev5', ('kia','이브이5플러스'):'ev5',
    ('kia','이브이5'):'ev5', ('kia','k4hatchback'):'k4',
    ('kia','k4hatch'):'k4',
    ('hyundai','ioniq5robotaxi'):'ioniq5',
    ('hyundai','쏘나타디엣지'):'sonata', ('hyundai','sonatatheedge'):'sonata',
}
_AV_V10_LABELS[('kia','ev5')]='EV5'
_AV_V10_ALIASES.update({
    ('kia','ev5plus'):'ev5', ('kia','이브이5플러스'):'ev5', ('kia','이브이5'):'ev5',
})
for _number in range(1,8):
    _model=f'polestar{_number}'
    _AV_V10_LABELS[('polestar',_model)]=f'폴스타 {_number}'
    for _alias in (_model,f'폴스타{_number}'):
        _AV_V10_ALIASES[('polestar',_alias)]=_model
_AV_V10_LABELS[('ferrari','f80')]='F80'
_AV_V10_ALIASES[('ferrari','f80')]='f80'
_AV_V10_ALIASES[('ferrari','에프80')]='f80'
_AV_POLESTAR_TRIM = re.compile(
    r'(?:(?:'+_AV_TRIM_TERMS+r'|dual\s+motor|single\s+motor|performance\s+pack|'
    r'\d{2}"(?:\s+wheels?)?)(?:[\s/(),:;|·•+*\[\]._-]+|$))+',re.I|re.X
)
_AV_FAMILY_GENS = {
    ('kia','niro'):('de','sg2'), ('kia','carnival'):('kvii','vq','yp','ka4'),
    ('kia','sportage'):('nb7','km','sl','ql','nq5'), ('kia','seltos'):('sp2','sp3'),
    ('kia','sorento'):('bl','xm','um','mq4'),
    ('hyundai','elantra'):('j1','j2','xd','hd','md','ad','cn7'),
    ('hyundai','sonata'):('yf','lf','dn8'), ('hyundai','santafe'):('sm','cm','dm','tm','mx5'),
    ('hyundai','grandeur'):('xg','tg','hg','ig','gn7'),
    ('hyundai','tucson'):('jm','lm','tl','nx4','nx5'), ('hyundai','kona'):('os','sx2'),
    ('hyundai','ioniq5'):('ne',), ('kia','ev5'):('ov','ov1'),
    ('jeep','wrangler'):('yj','tj','jk','jl'),
    ('chevrolet','camaro'):(),
    ('honda','civic'):(),
    ('volkswagen','golf'):(),
}
_AV_GEN_CODE = {
    key:re.compile(r'(?<![\w])(?:'+'|'.join(sorted(codes,key=len,reverse=True))+r')(?![\w])')
    for key,codes in _AV_FAMILY_GENS.items() if codes
}
_AV_ORDINAL_GEN = re.compile(
    r'(?<!\w)(?:gen(?:eration)?[ -]*(\d{1,2})|mk[ -]*(\d{1,2}|viii|vii|vi|iv|iii|ii|ix|x|v|i))(?!\w)|(?<!\d)(\d{1,2})\s*세대'
)
_AV_ROMAN_GENERATIONS=dict(zip(('i','ii','iii','iv','v','vi','vii','viii','ix','x'),map(str,range(1,11))))
_AV_GENERATION_ALIASES = {
    ('kia','niro','1'):'de', ('kia','niro','2'):'sg2', ('kia','ev5','1'):'ov1',
    ('kia','carnival','3'):'yp', ('kia','carnival','4'):'ka4',
    ('kia','sorento','3'):'um', ('kia','sorento','4'):'mq4',
    ('kia','sportage','3'):'sl', ('kia','sportage','4'):'ql', ('kia','sportage','5'):'nq5',
    ('hyundai','grandeur','6'):'ig', ('hyundai','grandeur','7'):'gn7',
    ('hyundai','elantra','5'):'md', ('hyundai','elantra','6'):'ad', ('hyundai','elantra','7'):'cn7',
    ('hyundai','santafe','4'):'tm', ('hyundai','santafe','5'):'mx5',
    ('hyundai','kona','1'):'os', ('hyundai','kona','2'):'sx2',
    ('hyundai','tucson','3'):'tl', ('hyundai','tucson','4'):'nx4',
    ('hyundai','sonata','6'):'yf', ('hyundai','sonata','7'):'lf', ('hyundai','sonata','8'):'dn8',
}
_AV_FACELIFT_NUMBER = re.compile(r'(?<!\w)(?:face[ -]?lift[ -]*|lci[ -]+|f[ /-]l[ -]*|fl[ -]+)(\d)(?!\w)|(?<!\d)(\d)\s*차\s*(?:부분\s*변경|페이스리프트)')
_AV_BUILD_GENERATION = re.compile(r'(?<!\w)(?:[efg]\d{2}|w\d{3})(?!\w)')
_AV_NAME_BREAK = re.compile(r'\s*[·•|*]\s*')
_AV_BODY_QUERY = {normalize(label):body for body,label in _AV_BODY_LABELS.items()}
_AV_VERIFIED_KOREAN_VERSIONS = {
    # Hyundai domestic heritage pages, Hyundai Motor Group 2023 Seoul Mobility
    # Show release, and Kia's Sportage model history. A worldwide registration
    # year or a source maker's nationality alone is not a model-year signal.
    ('hyundai','elantra'):((2018,'ad','fl'),(2020,'cn7',''),(2023,'cn7','fl')),
    ('hyundai','grandeur'):((2016,'ig',''),(2019,'ig','fl'),(2022,'gn7','')),
    ('hyundai','sonata'):((2019,'dn8',''),(2023,'dn8','fl')),
    ('kia','niro'):((2016,'de',''),(2019,'de','fl'),(2022,'sg2',''),(2026,'sg2','fl')),
    ('kia','sportage'):((1993,'nb7',''),(1998,'nb7','fl'),(2004,'km',''),
                        (2010,'sl',''),(2015,'ql',''),(2018,'ql','fl'),
                        (2021,'nq5',''),(2024,'nq5','fl')),
}
_AV_CONFIRMED_VERSION_NAMES={
    ('hyundai','elantra','더뉴아반떼'):('cn7','fl'),
    ('hyundai','sonata','쏘나타디엣지'):('dn8','fl'),
    ('hyundai','sonata','sonatatheedge'):('dn8','fl'),
}

def _av_market_version(brand,root,raw,ko,year,year_kind,market):
    gen,stage=_av_version(brand,root,raw,ko)
    if stage or year is None:return gen,stage
    timeline=_AV_VERIFIED_KOREAN_VERSIONS.get((brand,root))
    if not timeline:return gen,stage
    label=_av_v10_token(_av_global_strip_maker(_AV_NAME_BREAK.split(_av_nfkc(raw),maxsplit=1)[0],brand))
    if (brand,root)==('kia','niro'):
        if label in {'더뉴니로','thenewniro'}:
            if year>=2026 and gen in {'','sg2'}:return 'sg2','fl'
            if 2019<=year<=2021 and gen in {'','de'}:return 'de','fl'
        if not gen:
            if 2016<=year<2022:
                gen='de'
            elif year==2022 and year_kind=='model' and market=='US':
                gen='de'
            elif year>=2023 and year_kind in {'model','generation','introduction'}:
                gen='sg2'
        if gen and year_kind=='model' and market=='US' and year>=2027 and gen=='sg2':
            return gen,'fl'
    named=_AV_CONFIRMED_VERSION_NAMES.get((brand,root,label))
    # The marketing prefix can repeat over multiple generations; date must
    # agree with the specific named version before it determines identity.
    if named and year>=2023 and (not gen or gen==named[0]):
        return named
    if year_kind=='generation':
        matches=(entry for entry in timeline if entry[0]==year)
    elif year_kind=='model' and market=='KR':
        matches=(entry for entry in reversed(timeline) if entry[0]<year)
        # A domestic model year at the launch boundary can include both
        # versions, so require direct generation/facelift evidence for it.
        if any(entry[0]==year for entry in timeline):return gen,stage
    else:
        return gen,stage
    match=next(matches,None)
    return (match[1],match[2]) if match and (not gen or gen==match[1]) else (gen,stage)

@functools.lru_cache(maxsize=2048)
def _av_body_head(brand, raw, korean):
    name=_av_global_strip_maker(_AV_NAME_BREAK.split(_av_nfkc(raw or korean),maxsplit=1)[0],brand)
    # Multiword vehicle body descriptions take precedence over the word "van".
    if brand=='skoda':
        name=re.sub(r'\bcombi\b','wagon',name)
    if brand in {'bmw','audi','volkswagen','mercedesbenz'}:
        name=re.sub(r'\b(?:touring|avant|variant|t[- ]modell)\b','wagon',name)
    if brand=='honda' and re.match(r'(?:civic|시빅)\b',name):
        if re.search(r'\bfl5\b',name):
            name=re.sub(r'\bfl5\b','hatchback',name)
        name=re.sub(r'\b(?:5dr|type\s+r)\b','hatchback',name)
        name=re.sub(r'\b4dr\b','sedan',name)
    if brand=='volkswagen' and re.match(r'(?:golf|골프)\b',name):
        name=re.sub(r'\b(?:gti|gt[ -]?d|gte)\b','hatchback',name)
    if brand=='genesis':
        name=re.sub(r'\bshooting[ -]*brake\b|슈팅\s*브레이크','wagon',name)
    if brand=='porsche':
        name=re.sub(r'\b(?:cross|sport)\s+turismo\b','wagon',name)
        if re.search(r'\bcayenne\s+turbo\s+gt\b',name):
            name=name+' coupe'
    matches=list(_AV_BODY_WORD.finditer(name))
    if not matches:
        return name,''
    kinds={m.lastgroup for m in matches}
    precedence=('chassis','pickup','convertible','wagon','hatchback','fastback','sedan','coupe','mpv','van','suv')
    body=next(kind for kind in precedence if kind in kinds)
    stripped=_AV_BODY_WORD.sub(' ',name).strip(' ._-()')
    return stripped or name,body

@functools.lru_cache(maxsize=2048)
def _av_name_identity(brand,raw,ko,year):
    head,body=_av_body_head(brand,raw,ko)
    root=_av_global_root(brand,raw,ko,year)
    if brand=='polestar':
        label=re.sub(r'^(?:(?:polestar|폴스타)\s+)+','',head)
        model=re.fullmatch(r'([1-7])(?:\s+(.+))?',label)
        if model:
            tail=model[2]
            if not tail or _AV_POLESTAR_TRIM.fullmatch(tail.strip(' ()')):
                return 'polestar'+model[1],body
    if brand=='ferrari' and _av_v10_token(head) in {'f80','에프80'}:
        return 'f80',body
    explicit=_AV_BODY_BY_NAME.get((brand,root))
    if explicit:
        return explicit
    root=_AV_EXACT_ROOTS.get((brand,root),root)
    if body or brand=='porsche' or _AV_FACELIFT_NUMBER.search(head) or _AV_ORDINAL_GEN.search(head):
        # Strip explicit identity markers before normalizing trim descriptions.
        words=_AV_ORDINAL_GEN.sub(' ',_AV_FACELIFT_NUMBER.sub(' ',head))
        stripped=_av_global_root(brand,words,'',year)
        root=_AV_EXACT_ROOTS.get((brand,stripped),stripped) or root
    if (brand,root) not in _AV_FAMILY_GENS:
        # A chassis code alone does not identify a model. Only accept a code
        # attached to one of this manufacturer's known model families.
        for (maker,family),code in _AV_GEN_CODE.items():
            if maker!=brand or not root.startswith(family):continue
            found=code.search(head)
            if found:
                stripped=head[:found.start()]+' '+head[found.end():]
                model=_av_global_root(brand,stripped,'',year)
                if model==family:
                    root=family
                    break
    return root,body

@functools.lru_cache(maxsize=2048)
def _av_version(brand,root,raw,ko):
    names=' '.join(_AV_NAME_BREAK.split(_av_nfkc(s),maxsplit=1)[0] for s in (raw,ko))
    chassis=_AV_GEN_CODE.get((brand,root))
    found=chassis.search(names) if chassis else None
    gen=found.group() if found else ''
    if brand=='honda' and root=='civic' and re.search(r'(?<!\w)fl5(?!\w)',names):
        gen='gen11'
    if brand=='kia' and root=='ev5' and gen=='ov':
        gen='ov1'
    if not gen:
        ordinal=_AV_ORDINAL_GEN.search(names)
        if ordinal:
            number=next(n for n in ordinal.groups() if n)
            number=_AV_ROMAN_GENERATIONS.get(number,number)
            gen=_AV_GENERATION_ALIASES.get((brand,root,number),'gen'+number)
        elif brand in {'bmw','mercedesbenz'}:
            # BMW E/F/G chassis notation is not Mercedes-Benz nomenclature.
            # Mercedes E63/G50/etc. may be powertrain or model codes, not
            # a chassis generation. Only explicit W-series codes qualify here.
            pattern=_AV_BUILD_GENERATION if brand=='bmw' else re.compile(r'(?<!\w)w\d{3}(?!\w)')
            chassis=pattern.search(names)
            gen=chassis.group() if chassis else ''
    facelift=_AV_FACELIFT_NUMBER.search(names)
    stage=('fl'+next(n for n in facelift.groups() if n)) if facelift else _av_facelift(raw,ko)
    if stage=='fl1':stage='fl'
    return gen,stage

# Infer an omitted body or generation only from the same family and compatible
# source evidence. Overlap stays unresolved unless there is a known default.
def _av_infer_version(rows,position,context,default=''):
    from collections import defaultdict
    observed=defaultdict(set)
    intervals={}
    for row,key in zip(rows,context):
        year,value=row[1],row[position]
        if value:
            observed[key].add(value)
            if year is not None:
                observed[(key,year)].add(value)
                lo,hi=intervals.get((key,value),(year,year))
                intervals[(key,value)]=(min(lo,year),max(hi,year))
    result=[]
    for row,key in zip(rows,context):
        year,value=row[1],row[position]
        if not value:
            choices=observed[(key,year)]
            if not choices and year is not None and len(observed[key])>1:
                choices={x for x in observed[key] if (key,x) in intervals
                         and intervals[(key,x)][0]<=year<=intervals[(key,x)][1]}
            if not choices:choices=observed[key]
            if default:
                value=default
            elif len(choices)==1:
                value=next(iter(choices))
        result.append(value)
    return result

def _av_assign_card_ids(rows):
    # Each invocation receives one normalized manufacturer + model family.
    from collections import defaultdict
    _,_,brand,root,*_=rows[0]
    family=(brand,root)
    default_body=_AV_BODY_DEFAULT.get(family,'')
    bodies=_av_infer_version(rows,4,['']*len(rows),default_body)
    # Avoid inferring a generation from an unrelated year or registration.
    gens=[row[5] for row in rows]
    same_year=defaultdict(set)
    for row,body in zip(rows,bodies):
        _,year,_,_,_,gen,_,kind,market=row
        if gen and year is not None and market and kind in {'model','generation','introduction','production','manufacture'}:
            same_year[(body,year,market,kind)].add(gen)
    for i,(row,body) in enumerate(zip(rows,bodies)):
        _,year,_,_,_,gen,_,kind,market=row
        options=same_year.get((body,year,market,kind),set())
        if not gen and len(options)==1:gens[i]=next(iter(options))
    launches=defaultdict(dict)
    earliest={}
    for row,body in zip(rows,bodies):
        _,year,_,_,_,gen,_,kind,market=row
        if gen and year is not None and kind in {'introduction','generation'}:
            earliest[(body,gen)]=min(earliest.get((body,gen),year),year)
            if market:
                starts=launches[(body,market)]
                starts[gen]=min(starts.get(gen,year),year)
    for i,(row,body,gen) in enumerate(zip(rows,bodies,gens)):
        _,year,_,_,_,explicit,_,kind,market=row
        started=earliest.get((body,gen))
        if gen and not explicit and year is not None and started is not None and year<started-1:
            gen=gens[i]=''
        if gen or year is None or kind not in {'model','generation','introduction'}:continue
        starts=launches.get((body,market),{})
        # Only bracket years between documented launches for the same
        # body and market. Transition years can contain both generations.
        if len(starts)<2 or year in starts.values():continue
        earlier=[(start,version) for version,start in starts.items() if start<year]
        if earlier and year<max(starts.values()):
            latest=max(start for start,_ in earlier)
            options={version for start,version in earlier if start==latest}
            if len(options)==1:gens[i]=next(iter(options))
    dated=defaultdict(set)
    first_facelift={}
    for row,body,gen in zip(rows,bodies,gens):
        year,stage=row[1],row[6]
        if stage and year is not None and gen and row[7] in {'model','generation','introduction','production','manufacture'} and row[8]:
            dated[(body,gen,year,row[7],row[8])].add(stage)
            if stage!='pre':
                key=(body,gen)
                first_facelift[key]=min(year,first_facelift.get(key,year))
    for row,body,gen in zip(rows,bodies,gens):
        vid,year,_,_,_,_,stage=row[:7]
        if stage=='pre':
            stage=''
        elif not stage and year is not None and gen and row[7] in {'model','generation','introduction','production','manufacture'} and row[8]:
            known=dated[(body,gen,year,row[7],row[8])]
            # An unchanged facelift identity can absorb model years sharing
            # explicit same-year facelift evidence after its first observation.
            if len(known)==1 and 'pre' not in known and year>first_facelift.get((body,gen),year):
                stage=next(iter(known))
        group=json.dumps([brand,root,body,gen,stage],ensure_ascii=False,separators=(',',':'))
        yield (body,gen,stage,group,vid)

# Reuse explicitly recognized trim phrasing for brands outside the curated
# alias list, but require an exact supported base name in that same catalogue.
_AV_GENERIC_TRIM = re.compile(r'(?:(?:'+_AV_TRIM_TERMS+r')(?:[\s/(),:;|·•+*\[\]._-]+|$))+',re.I|re.X)
_AV_GUARDED_NAME = re.compile(r'(?i)\b(?:concept|prototype|replica|kit\s*car|look|제작|콘셉트|컨셉|프로토타입)\b')

def _av_observed_base(brand,root,name,roots):
    if (brand,root) in _AV_PROTECTED_ROOTS or (brand,root) in _AV_V10_LABELS:
        return root
    if brand=='unidentified' or _AV_GUARDED_NAME.search(name):
        return root
    pattern=_AV_TRIM_PATTERNS.get(brand,_AV_GENERIC_TRIM)
    words=list(_AV_TRIM_TOKEN.finditer(name))
    key=''
    best=root
    for word in words[:-1]:
        key+=word.group()
        if len(key)<3:continue
        alias=_AV_V10_ALIASES.get((brand,key),key)
        if alias not in roots or alias==root:continue
        tail=name[word.end():].strip(' \t/(),:;[]+._-')
        if tail and pattern.fullmatch(tail):
            best=alias
    return best

def _av_reconcile_trim_roots(index):
    """Scan every source row for exact in-brand model plus configuration."""
    from collections import defaultdict
    names=defaultdict(set)
    for brand,root in index.execute('SELECT DISTINCT brand,root FROM vehicle_keys'):
        names[brand].add(root)
    with_change=[]
    changed_count=0
    index.execute('CREATE TEMP TABLE trim_root_changes(vid TEXT PRIMARY KEY,root TEXT,gen TEXT,face TEXT)')
    index.execute('ATTACH DATABASE ? AS source',(database_path().as_uri()+'?mode=ro&immutable=1',))
    _configure_sqlite(index, 'source')
    cursor=index.execute('SELECT k.vehicle_id,k.brand,k.root,n.raw_name,n.name_ko,k.year,v.year_kind,v.source_markets '
                         'FROM vehicle_keys k JOIN source.vehicles v ON v.vehicle_id=k.vehicle_id '
                         'JOIN source.models n ON n.model_id=v.model_id')
    for vid,brand,root,raw,ko,year,kind,market in cursor:
        if brand=='unidentified' or root in {'','unknown'}:continue
        head,_=_av_body_head(brand,raw,ko)
        model=_av_observed_base(brand,root,head,names[brand])
        if model==root:continue
        gen,stage=_av_market_version(brand,model,raw,ko,year,kind,market)
        with_change.append((vid,model,gen,stage))
        changed_count+=1
        if len(with_change)>=2048:
            index.executemany('INSERT INTO trim_root_changes VALUES (?,?,?,?)',with_change)
            with_change.clear()
    cursor.close()
    index.executemany('INSERT INTO trim_root_changes VALUES (?,?,?,?)',with_change)
    index.execute('UPDATE vehicle_keys AS k SET (root,gen,face)=(SELECT root,gen,face FROM trim_root_changes WHERE vid=k.vehicle_id) '
                  'WHERE vehicle_id IN (SELECT vid FROM trim_root_changes)')
    index.execute('CREATE TABLE identity_audit(metric TEXT PRIMARY KEY,value INTEGER)')
    index.execute("INSERT INTO identity_audit VALUES('additional_trim_matches',?)",(changed_count,))
    index.execute('DROP TABLE trim_root_changes')


_AV_BODY_CONDITIONS=conditions
_AV_EXACT_MODEL_SEARCH = {
    **{alias:('kia','ev5') for alias in ('ev5','ev5plus','이브이5','이브이5플러스')},
    **{alias:('kia','k4') for alias in ('k4','케이4')},
}
def conditions(query='',year=None,countries=None,maker=None,strict_model=False,unknown_year=False):
    name,sep,body=str(query or '').strip().rpartition(' ')
    shape=_AV_BODY_QUERY.get(normalize(body)) if sep else None
    q=normalize(name if shape else query)
    # Short known identifiers also occur inside unrelated vehicle codes.
    exact=_AV_EXACT_MODEL_SEARCH.get(q)
    if exact and maker in (None,'',exact[0]):
        where,values=_AV_BODY_CONDITIONS('',year,countries,maker,strict_model,unknown_year)
        where+=(' AND ' if where else ' WHERE ')+'k.brand=? AND k.root=?'
        values=list(values)+list(exact)
        return (where+' AND k.body=?',values+[shape]) if shape else (where,values)
    if not shape:
        return _AV_BODY_CONDITIONS(query,year,countries,maker,strict_model,unknown_year)
    where,values=_AV_BODY_CONDITIONS(name,year,countries,maker,strict_model,unknown_year)
    return where+(' AND ' if where else ' WHERE ')+'k.body=?',values+[shape]

_AV_YEAR_SPAN_SEARCH=search
def _search_cards(query='',year=None,countries=None,maker=None,strict_model=False,unknown_year=False,page=1,page_size=18):
    result=_AV_YEAR_SPAN_SEARCH(query,year,countries,maker,strict_model,unknown_year,page,page_size)
    rows=[]
    for row in result['rows']:
        maker=maker_display_label(row['maker_key'],row['maker_ko'],row.get('year'))
        label=normalize_catalog_model(row['maker_key'],row['av_root'],_av_card_model_name(row['maker_key'],row['av_root'],row['model_ko']),row.get('raw_model'),maker)
        rows.append({**row,'model_ko':label,'maker_ko':maker})
    return {**result,'rows':rows}

_cached_search_page = functools.lru_cache(maxsize=12)(_search_cards)

def search(query='',year=None,countries=None,maker=None,strict_model=False,unknown_year=False,page=1,page_size=18):
    countries = tuple(countries) if countries is not None else None
    lookup = _search_cards if page_size is None else _cached_search_page
    return lookup(query,year,countries,maker,strict_model,unknown_year,page,page_size)

def _av_card_model_name(brand,root,label):
    if (brand,root) in {('kia','cerato'),('kia','optima'),('ssangyong','korandoturismo')}:
        return label
    return _AV_V10_LABELS.get((brand,root),label)

def identity_badges(record):
    body=_AV_BODY_LABELS.get(record.get('av_body'),'')
    generation=record.get('kept_gen','')
    stage=record.get('kept_face','')
    version='부분변경'+(' '+stage[2:]+'차' if stage.startswith('fl') and stage[2:] else '') if stage.startswith('fl') else ''
    if generation=='unverified':generation=''
    elif generation.startswith('gen'):generation=generation[3:]+'세대'
    else:generation=generation.upper()
    return [text for text in (body,generation,version) if text]

def identity_year_label(record):
    first,last=record.get('first_year'),record.get('last_year')
    if first is None:return '연도 미확인'
    if first==last:return f'{first}년 자료'
    return f'{first}~{last}년 자료'

def classification_counts():
    with connection() as con:
        raw,groups,unclassified=con.execute(
            "SELECT COUNT(*),COUNT(DISTINCT group_id),"
            "SUM(CASE WHEN brand='unidentified' THEN 1 ELSE 0 END) FROM av_idx.vehicle_keys"
        ).fetchone()
        extra=con.execute("SELECT value FROM av_idx.identity_audit WHERE metric='additional_trim_matches'").fetchone()[0]
    return {'원자료':raw,'차량 카드':groups,'제조사 미확인 원자료':unclassified,'추가로 통합한 트림 표기 원자료':extra}

_AV_BODY_VEHICLE=vehicle
def vehicle(vehicle_id):
    row=_AV_BODY_VEHICLE(vehicle_id)
    if not row:return None
    with connection() as con:
        info=con.execute('SELECT k.root av_root,k.gen kept_gen,k.face kept_face,k.body av_body,'
                         'k.group_id av_group,c.first_year,c.last_year,c.known_year_count '
                         'FROM av_idx.vehicle_keys k JOIN av_idx.cards c ON c.group_id=k.group_id '
                         'WHERE k.vehicle_id=?',(vehicle_id,)).fetchone()
    row['maker_ko']=maker_display_label(row['maker_key'],row['maker_ko'],row.get('year'))
    if info:
        row.update(dict(info))
        row['model_ko']=_av_card_model_name(row['maker_key'],row['av_root'],row['model_ko'])
    return row

_AV_V9_IDENTITY_VERSION='v18-vehicle-body-and-version-20261115-r8'

# Calendar-year evidence accompanies the research catalog. Source model-year
# tags are retained as citations, never used as calendar-year sales keys.
import zlib as _sale_zlib
from collections import Counter as _SaleCounter, defaultdict as _SaleBuckets

_SALE_DATA = json.loads(_sale_zlib.decompress((_REFS / 'sale_evidence.zlib').read_bytes()))
_SALE_FIELDS = ('brand', 'root', 'label', 'body', 'year', 'origin', 'market',
                'url', 'units', 'generation', 'model_year', 'date')
_SALE_BODIES = {**_AV_BODY_LABELS, 'hardtop': '하드톱', 'mpv': 'MPV', 'pickup': '픽업',
                'suv': 'SUV', 'chassis': '섀시', 'bus': '버스', 'truck': '트럭'}
_SALE_MARKETS = {'EU': '유럽', 'GLOBAL': '글로벌', 'RELEASE': '제조사 출시 기록'}
_SALE_BRANDS = {'chery': '체리', 'changan': '창안', 'cupra': '쿠프라', 'deepal': '디팔',
                'geely': '지리', 'greatwall': '그레이트월', 'haval': '하발', 'jaecoo':'재쿠',
                'mahindra': '마힌드라', 'omoda':'오모다', 'vinfast':'빈패스트', 'xiaomi':'샤오미'}
_SALE_EXACT_GROUPS = _SALE_DATA.get('links', {})
_SALE_PERIODS = _SALE_DATA.get('periods', {})
_SALE_SPECIFICATIONS = _SALE_DATA.get('specs', {})


# Manufacturer price lists document market availability, without unit counts.
_KR_KGM_MODELS = 'https://www.kg-mobility.com/pr/model'
_KR_KGM_MUSSO_2025 = 'https://www.kg-mobility.com/br/news/press-release/0000000405'
_KR_KGM_MUSSO_2026 = 'https://www.kg-mobility.com/attached/contents/display/file/200000200010009/20260930235631587_DTUhhe.pdf'
_KR_GENESIS_QUOTE = 'https://www.genesis.com/kr/ko/shopping/quote.html'
_KR_CHEVROLET_PRICE = 'https://www.chevrolet.co.kr/finance/type-price'
_KR_RENAULT_MODELS = 'https://cdn.renault.co.kr/ko/main/main.jsp'
_KR_RENAULT_PRICE = 'https://cdn.renault.co.kr/upload/asset/price/price_rkm_202610.pdf'
_KR_KIA_SEDAN = 'https://www.kia.com/kr/vehicles/sedan'
_KR_KIA_EV = 'https://www.kia.com/kr/vehicles/ev'
_KR_PRICE_EVIDENCE = (
    ('kgm', 'tivoli', '티볼리', 'suv', 2026, 'KR', _KR_KGM_MODELS),
    ('kgm', 'musso', '무쏘', 'pickup', 2026, 'KR', _KR_KGM_MUSSO_2026),
    ('kgm', 'mussosports', '무쏘 스포츠', 'pickup', 2025, 'KR', _KR_KGM_MUSSO_2025),
    ('kgm', 'mussoev', '무쏘 EV', 'pickup', 2026, 'KR', _KR_KGM_MODELS),
    ('kgm', 'torres', '토레스', 'suv', 2026, 'KR', _KR_KGM_MODELS),
    ('kgm', 'torres', '토레스 밴', 'van', 2026, 'KR', _KR_KGM_MODELS),
    ('kgm', 'actyon', '액티언', 'suv', 2026, 'KR', _KR_KGM_MODELS),
    ('kgm', 'rexton', '렉스턴 뉴 아레나', 'suv', 2026, 'KR', _KR_KGM_MODELS),
    ('genesis', 'g70', 'G70', 'sedan', 2026, 'KR', _KR_GENESIS_QUOTE),
    ('genesis', 'g70', 'G70 슈팅 브레이크', 'wagon', 2026, 'KR', _KR_GENESIS_QUOTE),
    ('genesis', 'g80', 'G80', 'sedan', 2026, 'KR', _KR_GENESIS_QUOTE),
    ('genesis', 'g90', 'G90', 'sedan', 2026, 'KR', _KR_GENESIS_QUOTE),
    ('genesis', 'gv60', 'GV60', 'suv', 2026, 'KR', _KR_GENESIS_QUOTE),
    ('genesis', 'gv70', 'GV70', 'suv', 2026, 'KR', _KR_GENESIS_QUOTE),
    ('genesis', 'gv80', 'GV80', 'suv', 2026, 'KR', _KR_GENESIS_QUOTE),
    ('genesis', 'gv80', 'GV80 쿠페', 'coupe', 2026, 'KR', _KR_GENESIS_QUOTE),
    ('renaultkorea', 'grandkoleos', '그랑 콜레오스', 'suv', 2026, 'KR', _KR_RENAULT_PRICE),
    ('renaultkorea', 'filante', '필랑트', 'suv', 2026, 'KR', _KR_RENAULT_MODELS),
    ('renaultkorea', 'arkana', '아르카나', 'suv', 2026, 'KR', _KR_RENAULT_PRICE),
    ('chevrolet', 'trailblazer', '트레일블레이저', 'suv', 2026, 'US', _KR_CHEVROLET_PRICE),
    ('chevrolet', 'trax', '트랙스 크로스오버', '', 2026, 'US', _KR_CHEVROLET_PRICE),
    ('chevrolet', 'colorado', '콜로라도', 'pickup', 2026, 'US', _KR_CHEVROLET_PRICE),
    ('kia', 'morning', '모닝', 'hatchback', 2026, 'KR', _KR_KIA_SEDAN),
    ('kia', 'ray', '레이', 'hatchback', 2026, 'KR', _KR_KIA_SEDAN),
    ('kia', 'k8', 'K8', 'sedan', 2026, 'KR', _KR_KIA_SEDAN),
    ('kia', 'k9', 'K9', 'sedan', 2026, 'KR', _KR_KIA_SEDAN),
    ('kia', 'ev4', 'EV4', 'sedan', 2026, 'KR', _KR_KIA_EV),
    ('kia', 'bongo', '봉고 III', 'truck', 2026, 'KR', _KR_KIA_EV),
    ('kia', 'tasman', '타스만', 'pickup', 2026, 'KR', 'https://www.kia.com/kr/vehicles/tasman/price'),
    ('kia', 'pv5', 'PV5 패신저', 'mpv', 2026, 'KR', 'https://www.kia.com/kr/vehicles/pv5-passenger/price/pv5-passenger'),
    ('hyundai', 'grandeur', '그랜저', 'sedan', 2026, 'KR', 'https://www.hyundai.com/kr/ko/e/vehicles/the-new-grandeur/price'),
    ('hyundai', 'nexo', '넥쏘', 'suv', 2026, 'KR', 'https://www.hyundai.com/kr/ko/e/vehicles/nexo/price'),
    ('hyundai', 'porter', '포터 II', 'truck', 2026, 'KR', 'https://www.hyundai.com/contents/repn-car/catalog/porter2-2026-price.pdf'),
    ('hyundai', 'st1', 'ST1', 'van', 2026, 'KR', 'https://www.hyundai.com/contents/repn-car/html/homepage/price/st1-cargo_2027_price.content'),
    ('hyundai', 'staria', '스타리아', 'mpv', 2026, 'KR', 'https://org1.hyundai.com/kr/ko/e/all-vehicles'),
)
_SALE_PRICE_SOURCES = frozenset(row[-1] for row in _KR_PRICE_EVIDENCE if row[-1] != _KR_KGM_MUSSO_2025)


# Explicit source spellings retain the manufacturer and the model family.
# Door counts do not introduce another hatchback or sedan model.
_SALE_SOURCE_IDENTITIES = {
    ('mazda', '2'): ('mazda2', ''),
    ('mazda', '3'): ('mazda3', ''),
    ('subaru', 'forestereboxer'): ('forester', ''),
    ('renault', 'kangooze'): ('kangoo', ''),
    ('renault', 'kwidetech'): ('kwid', ''),
    ('renault', 'masteretechelectrico'): ('master', ''),
    ('chevrolet', 'chevy3ptas'): ('chevy', 'hatchback'),
    ('chevrolet', 'chevy4ptas'): ('chevy', 'sedan'),
    ('chevrolet', 'chevy5ptas'): ('chevy', 'hatchback'),
    ('chevrolet', 'corvette2pts'): ('corvette', 'convertible'),
    ('chevrolet', 'sonic5pts'): ('sonic', 'hatchback'),
    ('chevrolet', 'luvchasiscabina'): ('luv', 'chassis'),
    ('ford', 'ikonhatch'): ('ikon', 'hatchback'),
    ('nissan', 'almera4pts'): ('almera', 'sedan'),
    ('nissan', 'platina4pts'): ('platina', 'sedan'),
    ('nissan', 'sentra4pts'): ('sentra', 'sedan'),
    ('nissan', 'tsuru4pts'): ('tsuru', 'sedan'),
    ('volkswagen', 'crafterchasis'): ('crafter', 'chassis'),
    ('changan', 'hunterchasis'): ('hunter', 'chassis'),
}
_SALE_DISPLAY_NAMES = {
    ('mazda', 'mazda2'): '마쓰다2', ('mazda', 'mazda3'): '마쓰다3',
    ('mazda', 'mx5'): 'MX-5', ('mazda', 'cx3'): 'CX-3',
    ('mazda', 'cx30'): 'CX-30', ('mazda', 'cx5'): 'CX-5',
    ('mazda', 'cx50'): 'CX-50', ('mazda', 'cx70'): 'CX-70',
    ('mazda', 'cx90'): 'CX-90', ('subaru', 'brz'): 'BRZ',
    ('subaru', 'wrx'): 'WRX', ('kia', 'k3bl7'): 'K3',
}


def _sale_identity(record):
    root = record['root']
    brand = record['brand']
    if root == 'k3bl7':
        return root
    root = _SALE_SOURCE_IDENTITIES.get((brand, root), (root, ''))[0]
    return _AV_V10_ALIASES.get((brand, root), root)

def _sale_version(item):
    token = item['generation']
    if not token:
        return '', ''
    if isinstance(token, int):
        key = (item['brand'], _sale_identity(item), str(token))
        return _AV_GENERATION_ALIASES.get(key, 'gen'+str(token)), ''
    parts = token.lower().split(' ', 1)
    return parts[0], parts[1] if len(parts)>1 else ''

def _sale_market_name(code):
    return _SALE_MARKETS.get(code) or country_name(code)

def _sale_rank(item):
    gen, face = _sale_version(item)
    ordinal = re.fullmatch(r'gen(\d+)', gen)
    number = int(ordinal[1]) if ordinal else 0
    for (brand, root, candidate), code in _AV_GENERATION_ALIASES.items():
        if (brand, root, code)==(item['brand'], _sale_identity(item), gen):
            number = int(candidate)
            break
    facelift = int(face[2:] or '1') if re.fullmatch(r'fl\d*', face) else 0
    return (number, facelift, item['date'] or '', bool(item['generation']), item['market']=='KR',
            bool(item['units']), bool(item['body']))

def _sale_card_key(scope, brand, root, year, body):
    label='|'.join(map(str, (scope, brand, root, year, body)))
    return 'AVSALE-'+hashlib.sha256(label.encode()).hexdigest()[:24]

def _sale_terms(brand, root, names, maker, body):
    maker_aliases = _maker_display_search_terms(brand) | {normalize(maker)}
    words = {normalize(name) for name in (*names, root, brand)} | maker_aliases
    words.update(alias for (b, alias), target in _AV_V10_ALIASES.items()
                 if b == brand and target == root)
    for term in tuple(words):
        words.update(prefix+term for prefix in maker_aliases if prefix+term)
    label = normalize(_SALE_BODIES.get(body, ''))
    if body:
        words.update(term+suffix for term in tuple(words) for suffix in {normalize(body), label} if term)
    return tuple(sorted(word for word in words if word))

@functools.lru_cache(maxsize=1)
def _sale_cards():
    families = _SaleBuckets(list)
    for values in _SALE_DATA['records']:
        item = dict(zip(_SALE_FIELDS, values))
        source_identity = _SALE_SOURCE_IDENTITIES.get((item['brand'], item['root']))
        if source_identity and source_identity[1]:
            item['body'] = source_identity[1]
        scope = 'release' if item['market']=='RELEASE' else 'sale'
        families[(scope, item['brand'], _sale_identity(item), item['year'])].append(item)
    for brand, root, label, body, year, origin, url in _KR_PRICE_EVIDENCE:
        values = (brand, root, label, body, year, origin, 'KR', url, 0, '', '', '')
        item = dict(zip(_SALE_FIELDS, values))
        families[('sale', brand, _sale_identity(item), year)].append(item)
    cards = {}
    for (scope, brand, root, year), items in families.items():
        bodies = {item['body'] for item in items if item['body']}
        shapes = bodies or {''}
        for body in sorted(shapes):
            exact = [item for item in items if item['body']==body]
            family = [item for item in items if not item['body']] if body else []
            # Preserve independently evidenced versions in a transition year.
            # Unversioned annual totals stay family evidence; do not assign them
            # to every generation as independently confirmed sales.
            versioned = [item for item in exact if _sale_version(item)[0]]
            primary = _sale_version(max(versioned or exact, key=_sale_rank))
            variants = sorted({_sale_version(item) for item in versioned}) if versioned else [('', '')]
            generic = [item for item in exact if not _sale_version(item)[0]]
            common = list(family)
            for gen, face in variants:
                exact = [item for item in versioned if _sale_version(item)==(gen,face)] if versioned else generic
                best = max(exact, key=_sale_rank)
                family = common + (generic if versioned else [])
                maker = maker_display_label(brand, _SALE_BRANDS.get(brand) or brand.upper(), year)
                all_names = {item['label'] for item in (*exact, *family)}
                label = _av_card_model_name(brand, root, best['label'])
                label = _SALE_DISPLAY_NAMES.get((brand, root), label)
                korean_price = next((item for item in exact if item['url'] in _SALE_PRICE_SOURCES), None)
                if korean_price:
                    label = korean_price['label']
                label = normalize_catalog_model(brand, root, label, best['label'], maker)
                if brand == 'kgm' and root in ('musso', 'mussosports') and body == 'pickup':
                    all_names.update(('렉스턴 스포츠', '렉스턴 스포츠 칸', '무쏘 스포츠', '무쏘 칸', 'Rexton Sports'))
                identifier = _sale_card_key(scope, brand, root, year, body)
                if (gen, face) != primary:
                    identifier = 'AVSALE-'+hashlib.sha256((identifier+'|'+gen+'|'+face).encode()).hexdigest()[:24]
                cards[identifier] = {
                    'vehicle_id':identifier, 'year':year, 'sale_year':year if scope=='sale' else None,
                    'origin_code':best['origin'], 'model_ko':label, 'maker_key':brand, 'maker_ko':maker,
                    'av_root':root, 'av_body':body, 'kept_gen':gen, 'kept_face':face,
                    'source_kind':'calendar_sale' if scope=='sale' else 'manufacturer_release',
                    'first_year':year, 'last_year':year, 'raw_model':best['label'],
                    'scope':scope, '_items':tuple(exact), '_family':tuple(family),
                    '_terms':_sale_terms(brand, root, (*all_names, label,
                        'K3' if root=='k3bl7' else root), maker, body),
                }
    return cards

def _sale_matches(record, query):
    if not query:
        return True
    body_filter = next((shape for term, shape in _SALE_QUERY_SUFFIXES
                        if query.endswith(term) and len(query)>len(term)), '')
    if body_filter:
        if record['av_body']!=body_filter:
            return False
    if len(query)<=3 and query.isascii():
        return query in record['_terms']
    return any(query in term for term in record['_terms'])

_SALE_QUERY_SUFFIXES = sorted({(normalize(name), shape) for shape, name in _SALE_BODIES.items()}
                              | {(normalize(shape), shape) for shape in _SALE_BODIES},
                              key=lambda pair:-len(pair[0]))

@functools.lru_cache(maxsize=16)
def _sale_filtered(query='', year=None, countries=None, maker=None, scope='sale'):
    query=normalize(query)
    return tuple(row for row in _sale_cards().values()
                 if row['scope']==scope and (year is None or row['year']==year)
                 and (countries is None or row['origin_code'] in countries)
                 and (not maker or row['maker_key']==maker)
                 and _sale_matches(row,query))

def sales_search(query='', year=None, countries=None, maker=None, scope='sale', page=1, page_size=18):
    rows=_sale_filtered(query,year,countries,maker,scope)
    pages=max(1, math.ceil(len(rows)/page_size))
    page=max(1,min(pages,page))
    rows=sorted(rows,key=lambda row:(-row['year'], row['maker_ko'], row['model_ko'],
                                    row['av_root'],row['av_body']))
    return {'rows':rows[(page-1)*page_size:page*page_size], 'total':len(rows), 'page':page, 'pages':pages}

def sales_country_counts(query='', year=None, scope='sale'):
    return dict(_SaleCounter(row['origin_code'] for row in _sale_filtered(query,year,scope=scope)))

def sales_maker_options(query='', year=None, countries=None, scope='sale'):
    names={row['maker_key']:row['maker_ko'] for row in _sale_filtered(query,year,countries,scope=scope)}
    return [{'maker_key':key,'name_ko':names[key]} for key in sorted(names,key=lambda key:names[key])]

def _annual_identity(row):
    return (row['origin_code'], row['maker_key'], row['av_root'])


def _annual_compatible(record, sale):
    unknown = (None, '', 'unverified')
    for key in ('av_body', 'kept_gen', 'kept_face'):
        a, b = record.get(key), sale.get(key)
        if a not in unknown and b not in unknown and a != b:
            return False
    return True


def _merge_annual_cards(recorded, sales, linked_groups):
    by_identity = _SaleBuckets(list)
    merged = {row['vehicle_id']: row for row in recorded}
    for row in recorded:
        by_identity[_annual_identity(row)].append(row)
    sale_bodies = _SaleBuckets(set)
    for sale in sales:
        if sale['av_body']:
            sale_bodies[_annual_identity(sale)].add(sale['av_body'])
    for sale in sales:
        identity = _annual_identity(sale)
        candidates = [row for row in by_identity.get(identity, ()) if _annual_compatible(row, sale)]
        exact_group = linked_groups.get(sale['vehicle_id'])
        matches = [row for row in candidates if row.get('av_group') == exact_group] if exact_group else []
        if not matches and sale['av_body']:
            exact_body = [row for row in candidates if row['av_body'] == sale['av_body']]
            if exact_body:
                candidates = exact_body
            elif len(sale_bodies[identity]) > 1:
                # An unclassified record cannot stand for several known bodies.
                candidates = []
        if not matches:
            matches = candidates
        if len(matches) == 1:
            row = matches[0]
            previous = merged[row['vehicle_id']].get('annual_sale_id')
            # Do not let a second independently evidenced version overwrite
            # the first on an ambiguous registration record.
            if previous and previous != sale['vehicle_id']:
                merged[sale['vehicle_id']] = sale
            else:
                merged[row['vehicle_id']] = {**row, 'annual_sale_id': sale['vehicle_id']}
        elif not matches:
            merged[sale['vehicle_id']] = sale
        elif sale.get('kept_gen'):
            # Multiple raw candidates cannot establish a unique match;
            # retain the exact calendar evidence instead of silently dropping it.
            merged[sale['vehicle_id']] = sale
        # Ambiguous evidence remains searchable in the confirmed-sales view.
    return tuple(sorted(merged.values(), key=lambda row: (
        row['maker_ko'], row['model_ko'], row['av_body'], row['vehicle_id']
    )))


@functools.lru_cache(maxsize=2)
def annual_records(query, year, strict_model=False):
    recorded = search(query, year, None, None, strict_model, False, 1, None)['rows']
    sales = () if strict_model else _sale_filtered(query, year)
    references = {sale['vehicle_id']: _SALE_EXACT_GROUPS[sale['vehicle_id']]
                  for sale in sales if sale['vehicle_id'] in _SALE_EXACT_GROUPS}
    linked_groups = {}
    if references:
        with connection() as con:
            for sale_id, source_id in references.items():
                link = con.execute('SELECT group_id FROM av_idx.vehicle_keys WHERE vehicle_id=?', (source_id,)).fetchone()
                if link:
                    linked_groups[sale_id] = link[0]
    return _merge_annual_cards(recorded, sales, linked_groups)


def annual_country_counts(query, year, strict_model=False):
    return dict(_SaleCounter(row['origin_code'] for row in annual_records(query, year, strict_model)))


def annual_maker_options(query, year, countries=None, strict_model=False):
    names = {row['maker_key']: row['maker_ko'] for row in annual_records(query, year, strict_model)
             if countries is None or row['origin_code'] in countries}
    return [{'maker_key': key, 'name_ko': name} for key, name in sorted(names.items(), key=lambda item: item[1])]


def annual_search(query, year, countries=None, maker=None, strict_model=False, page=1, page_size=18):
    rows = [row for row in annual_records(query, year, strict_model)
            if (countries is None or row['origin_code'] in countries) and (not maker or row['maker_key'] == maker)]
    pages = max(1, math.ceil(len(rows) / page_size))
    page = max(1, min(page, pages))
    return {'rows': rows[(page-1)*page_size:page*page_size], 'total': len(rows), 'page': page, 'pages': pages}


def sales_years():
    return {row['year'] for row in _sale_cards().values()}

def sales_totals():
    rows=tuple(_sale_cards().values())
    sales=[row for row in rows if row['scope']=='sale']
    return {'판매 확인 카드':len(sales), '제조사 브랜드':len({row['maker_key'] for row in sales}),
            '제조사 출시 카드':len(rows)-len(sales)}

_SALE_OLD_VEHICLE=vehicle
_SALE_OLD_DETAILS=load_details
_SALE_OLD_GROUP=load_group_details
_SALE_OLD_BADGES=identity_badges
_SALE_OLD_YEARS=identity_year_label

def vehicle(vehicle_id):
    if vehicle_id.startswith('AVSALE-'):
        return _sale_cards().get(vehicle_id)
    return _SALE_OLD_VEHICLE(vehicle_id)

def identity_badges(record):
    if record.get('scope') not in ('sale','release'):
        return _SALE_OLD_BADGES(record)
    badges=[_SALE_BODIES.get(record['av_body'], '')]
    badges.extend(_SALE_OLD_BADGES({**record,'av_body':''}))
    return [badge for badge in badges if badge]

def identity_year_label(record):
    if record.get('scope')=='sale':
        return str(record['year'])+'년 판매'
    if record.get('scope')=='release':
        return str(record['year'])+'년 출시'
    return _SALE_OLD_YEARS(record)

def load_details(vehicle_id):
    if vehicle_id.startswith('AVSALE-'):
        reference=_SALE_EXACT_GROUPS.get(vehicle_id)
        return _SALE_OLD_DETAILS(reference) if reference else {}
    return _SALE_OLD_DETAILS(vehicle_id)

@functools.lru_cache(maxsize=24)
def load_group_details(vehicle_id):
    if not vehicle_id.startswith('AVSALE-'):
        return _SALE_OLD_GROUP(vehicle_id)
    card=_sale_cards().get(vehicle_id)
    if card is None:
        return {}
    reference=_SALE_EXACT_GROUPS.get(vehicle_id)
    result=dict(_SALE_OLD_GROUP(reference)) if reference else {}
    specification_key='|'.join((card['maker_key'],card['av_root'],card['kept_gen'],
                                card['kept_face'],card['av_body']))
    verified=_SALE_SPECIFICATIONS.get(specification_key,{})
    if verified:
        result['specifications']=_av_merge_specs(
            list(result.get('specifications',[]))+verified.get('specifications',[]), [])
    sources={s.get('url'):s for s in result.get('sources',[]) if isinstance(s,dict) and s.get('url')}
    sources.update({source['url']:source for source in verified.get('sources',[])})
    evidence=[]
    # Keep totals from different authorities separate even for the same market.
    for item, family in [(row,False) for row in card['_items']]+[(row,True) for row in card['_family']]:
        market=_sale_market_name(item['market'])
        label=('모델 전체 · ' if family else '')+market
        amount=f"{item['units']:,}대" if item['units'] else ''
        period=_SALE_PERIODS.get(item['url']+'|'+str(item['year']))
        partial_october=('inegi.org.mx' in item['url'] or '302927617' in item['url'])
        if period and amount:
            amount+=f' ({period[0]}~{period[1]}월)'
        elif item['year']==2026 and partial_october and amount:
            amount+=' (1~10월)'
        if item['model_year']:
            amount=' · '.join(part for part in (amount, str(item['model_year'])+'년식') if part)
        if item['date']:
            amount=' · '.join(part for part in (amount,item['date']) if part)
        if not amount and not family:
            if item['url'] in _SALE_PRICE_SOURCES:
                amount='공식 판매 라인업·가격표'
            else:
                amount='판매 확인' if card['scope']=='sale' else '출시 확인'
        if amount and (label,amount,item['url']) not in evidence:
            evidence.append((label,amount,item['url']))
        sources[item['url']]={'url':item['url'],'label_ko':label+' · 원본 자료'}
    result['calendar_evidence']=tuple(evidence)
    result['sources']=list(sources.values())
    return result

_SALE_EXACT_GROUPS.update({'AVSALE-85e3137ad857596fc139f9ce': 'AV-68AA3BBCD382B3416445', 'AVSALE-3d1240454b733601bc0c0383': 'AV-6E14FDDFDFB103DB4F6B', 'AVSALE-bff8973b83ea4ca522b15a2c': 'AV-8FE6BCD343689C9C4321'})

# The deployment index contains source ranges and their provenance. Source
# registrations and approvals do not create calendar-year sales entries.
import lzma

@functools.lru_cache(maxsize=1)
def research_manifest():
    for directory in (ROOT / 'research_data', DATA / 'research'):
        path = directory / 'manifest.json'
        if path.is_file():
            return directory, json.loads(path.read_text(encoding='utf-8'))

    # GitHub's flat upload puts the manifest beside the compressed parts.
    path = ROOT / 'manifest.json'
    if path.is_file():
        info = json.loads(path.read_text(encoding='utf-8'))
        if isinstance(info, dict) and {'fields', 'parts', 'sqlite_sha256', 'sqlite_bytes'} <= info.keys():
            if info['parts'] and all(part['file'].startswith('research.sqlite.') for part in info['parts']):
                return ROOT, info
    return None, {}


@_build_once
def _research_database():
    directory, info = research_manifest()
    if not info:
        return None
    identity = info['sqlite_sha256']
    target = _database_cache_dir() / ('autoverse_research_'+identity+'.sqlite')
    if target.is_file() and target.stat().st_size == info['sqlite_bytes']:
        return target
    with tempfile.TemporaryDirectory(prefix='autoverse_research_', dir=target.parent) as stage:
        packed = Path(stage) / 'research.gz'
        working = Path(stage) / 'research.sqlite'
        with packed.open('wb') as result:
            for part in info['parts']:
                path = directory / Path(part['file']).name
                if not path.is_file():
                    raise ValueError('조사 자료 업로드 누락 '+path.name)
                with path.open('rb') as source:
                    digest = hashlib.sha256()
                    while block := source.read(1024*1024):
                        digest.update(block)
                        result.write(block)
                if digest.hexdigest() != part['sha256']:
                    raise ValueError('조사 자료 파일 손상 '+path.name)
        decompress = lzma.open if info.get('compression')=='xz' else gzip.open
        with decompress(packed,'rb') as source, working.open('wb') as result:
            shutil.copyfileobj(source,result,1024*1024)
        with working.open('rb') as source:
            if hashlib.file_digest(source,'sha256').hexdigest() != identity:
                raise ValueError('조사 자료 무결성 확인 실패')
        os.replace(working,target)
    return target


@contextmanager
def _research_connection():
    path = _research_database()
    if not path:
        yield None
        return
    db = sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)
    db.row_factory = sqlite3.Row
    try:
        _configure_sqlite(db, 'main')
        yield db
    finally:
        db.close()


def _research_like(query):
    return '%'+normalize(query).replace('_','\\_')+'%'


@functools.lru_cache(maxsize=16)
def research_search(query='', source='', page=1, identity=(), page_size=20):
    clauses, params = [], []
    if identity:
        clauses += ['brand=?','family=?']
        params += list(identity)
    elif query:
        brands = _AV_PRESENTATION_BRAND_QUERY.get(normalize(query))
        if brands:
            clauses.append('(search_text LIKE ? OR brand IN ('+','.join('?' for _ in brands)+'))')
            params.extend([_research_like(query), *sorted(brands)])
        else:
            clauses.append('search_text LIKE ?')
            params.append(_research_like(query))
    if source:
        clauses.append('source=?')
        params.append(source)
    where = ' WHERE '+' AND '.join(clauses) if clauses else ''
    with _research_connection() as db:
        if db is None:
            return 0, (), 1
        total = db.execute('SELECT count(*) FROM observations'+where,params).fetchone()[0]
        page = max(1,min(page,max(1,(total+page_size-1)//page_size)))
        rows = db.execute('SELECT id,brand,maker,model,body,generation,recorded_year,report_year,market,year_basis,source,n '
                          'FROM observations'+where+' ORDER BY id LIMIT ? OFFSET ?',[*params,page_size,(page-1)*page_size])
        return total,tuple(dict(row) for row in rows),page


@functools.lru_cache(maxsize=24)
def research_record(record_id):
    with _research_connection() as db:
        if db is None:
            return None
        row = db.execute('SELECT * FROM observations WHERE id=?',(record_id,)).fetchone()
        if row is None:
            return None
        details = dict(row)
        _, info = research_manifest()
        details['specifications'] = _research_specs(json.loads(row['specs']),info,False)
        return details


def _research_specs(values, info, compact):
    output = []
    for index, (lo,hi) in values:
        label, unit = info['fields'][index]
        output.append({'label_ko':label,'unit':unit,'value':_av_format_number(lo) if lo==hi else
                       _av_format_number(lo)+'~'+_av_format_number(hi)} if compact else
                      {'항목':label,'단위':unit,'값':_av_format_number(lo) if lo==hi else
                       _av_format_number(lo)+'~'+_av_format_number(hi)})
    return output


@functools.lru_cache(maxsize=32)
def _research_exact(vehicle_id):
    if not vehicle_id.startswith('AV-'):
        return {}
    with _research_connection() as db:
        if db is None:
            return {}
        row = db.execute('SELECT specs,fuel,urls,has_unsourced FROM exact_specs WHERE vehicle_id=?',(vehicle_id,)).fetchone()
        if row is None:
            return {}
        _, info = research_manifest()
        specs = _research_specs(json.loads(row['specs']),info,True)
        if row['fuel']:
            specs.append({'label_ko':'연료','value':row['fuel'],'unit':''})
        return {'specifications':specs,'sources':[{'url':url,'label_ko':'1·2단계 제원 원자료'}
                                                 for url in json.loads(row['urls'])],
                'research_unsourced':bool(row['has_unsourced'])}


_group_before_research = load_group_details


@functools.lru_cache(maxsize=16)
def load_group_details(vehicle_id):
    data = _group_before_research(vehicle_id)
    if not research_manifest()[1]:
        return data
    if vehicle_id.startswith('AVSALE-'):
        member = _SALE_EXACT_GROUPS.get(vehicle_id)
        if not member:
            return data
        exact = load_group_details(member)
    else:
        ids = tuple(row[0] for row in _av_group_members(vehicle_id)) or (vehicle_id,)
        observations = [_research_exact(identifier) for identifier in ids]
        exact = {'specifications': [v for item in observations for v in item.get('specifications',())],
                 'sources': [v for item in observations for v in item.get('sources',())],
                 'research_unsourced':any(item.get('research_unsourced') for item in observations)}
    if not exact.get('specifications') and not exact.get('sources'):
        return data
    summary = dict(data)
    summary['specifications'] = _av_merge_specs([*data.get('specifications',()),*exact.get('specifications',())],())
    summary['sources'] = list({item['url']:item for item in (*data.get('sources',()),*exact.get('sources',()))
                               if isinstance(item,dict) and item.get('url')}.values())
    summary['research_unsourced'] = bool(exact.get('research_unsourced'))
    return summary

# Display names confirmed in Korean manufacturer, importer, association, or
# automotive coverage. These labels do not change manufacturer identities.
_AV_KOREAN_MAKER_DISPLAY = {
    'abarth': '아바스',
    'acura': '아큐라',
    'adria': '아드리아',
    'alfaromeo': '알파 로메오',
    'astonmartin': '애스턴마틴',
    'bentley': '벤틀리',
    'buick': '뷰익',
    'chery': '체리',
    'chrysler': '크라이슬러',
    'cupra': '쿠프라',
    'dodge': '닷지',
    'fiat': '피아트',
    'geely': '지리자동차',
    'haval': '하발',
    'holden': '홀덴',
    'infiniti': '인피니티',
    'knaus': '크나우스',
    'koenigsegg': '코닉세그',
    'lancia': '란치아',
    'landrover': '랜드로버',
    'leapmotor': '립모터',
    'lincoln': '링컨',
    'lotus': '로터스',
    'lucid': '루시드',
    'mahindra': '마힌드라',
    'maruti': '마루티 스즈키',
    'mazda': '마쓰다',
    'maybach': '메르세데스-마이바흐',
    'mclaren': '맥라렌',
    'mercedes': '메르세데스-벤츠',
    'mercedesbenz': '메르세데스-벤츠',
    'nio': '니오',
    'pagani': '파가니',
    'perodua': '페로두아',
    'polestar': '폴스타',
    'proton': '프로톤',
    'ram': '램',
    'rivian': '리비안',
    'rollsroyce': '롤스로이스',
    'saab': '사브',
    'seat': '세아트',
    'skoda': '스코다',
    'tabbert': '타버트',
    'tata': '타타',
    'vauxhall': '복스홀',
    'weinsberg': '바인스버그',
    'xpeng': '샤오펑',
    'zeekr': '지커',
}

# These shorter Latin marks are widely displayed in Korea. Jeep is explicitly
# retained. Korean names here are for search only.
_AV_KEEP_LATIN_MAKER_DISPLAY = {
    'jeep': 'Jeep',
    'bmw': 'BMW',
    'mini': 'MINI',
    'byd': 'BYD',
    'gmc': 'GMC',
    'kgm': 'KGM',
    'mg': 'MG',
    'greatwall': 'GWM',
    'dsautomobiles': 'DS Automobiles',
}
_AV_KOREAN_MAKER_ALIASES = {
    'jeep': ('지프',),
    'bmw': ('비엠더블유',),
    'mini': ('미니',),
    'byd': ('비야디',),
    'gmc': ('지엠씨', '지엠시'),
    'kgm': ('케이지모빌리티', '케이지엠', 'KG모빌리티'),
    'mg': ('엠지',),
    'greatwall': ('GWM', '그레이트월', '장성자동차'),
    'dsautomobiles': ('DS', '디에스'),
    'mazda': ('마쯔다', '마즈다'),
    'acura': ('아쿠라',),
    'mercedesbenz': ('Mercedes', '벤츠'),
    'maybach': ('Maybach', '마이바흐'),
    'geely': ('지리',),
    'chery': ('체리자동차',),
    'tata': ('타타자동차',),
    'lotus': ('로투스',),
    'skoda': ('Skoda', 'Škoda', '슈코다'),
    'maruti': ('Maruti Suzuki', '마루티'),
    'weinsberg': ('바인스베르크',),
}
_AV_DISPLAY_BRANDS = {**_AV_KOREAN_MAKER_DISPLAY, **_AV_KEEP_LATIN_MAKER_DISPLAY}


def maker_display_label(brand, fallback, year=None):
    if brand == 'renaultkorea' and year in (2022, 2023):
        return '르노코리아자동차'
    return _AV_DISPLAY_BRANDS.get(brand) or _av_maker_name(brand, fallback)


def _maker_display_search_terms(brand):
    values = (brand, _AV_MAKER_NAMES.get(brand, ''), _AV_DISPLAY_BRANDS.get(brand, ''),
              *_AV_KOREAN_MAKER_ALIASES.get(brand, ()))
    return {normalize(value) for value in values if value}


_AV_PRESENTATION_BRAND_QUERY = {}
for _brand in _AV_DISPLAY_BRANDS:
    for _term in _maker_display_search_terms(_brand):
        _AV_PRESENTATION_BRAND_QUERY.setdefault(_term, set()).add(_brand)

_AV_MAKER_QUERY_CONDITIONS = conditions


def conditions(query='', year=None, countries=None, maker=None, strict_model=False, unknown_year=False):
    brands = _AV_PRESENTATION_BRAND_QUERY.get(normalize(query))
    if not brands:
        return _AV_MAKER_QUERY_CONDITIONS(query, year, countries, maker, strict_model, unknown_year)
    where, args = _AV_MAKER_QUERY_CONDITIONS('', year, countries, maker, strict_model, unknown_year)
    where += (' AND ' if where else ' WHERE ') + 'k.brand IN (' + ','.join('?' for _ in brands) + ')'
    return where, [*args, *sorted(brands)]



# V19: Korean-readable catalogue names and exact marque aliases.
# Original SQLite observations, vehicle IDs, source URLs and photos are unchanged.
# Do not merge generations, facelifts, bodies, concepts or unknown manufacturers
# just because the visible text is similar.
_AV19_NAMES = {
    'volkswagen': {
        'taigun': '타이군', 'virtus': '비르투스', 'vento': '벤토',
        'teramont': '테라몬트', 'atlas': '아틀라스', 'tavendor': '타벤더',
        'amarok': '아마록', 'caddy': '캐디', 'transporter': '트랜스포터',
        'multivan': '멀티밴', 'caravelle': '카라벨', 'california': '캘리포니아',
        'crafter': '크래프터', 'sagitar': '사지타', 'lavida': '라비다',
        'santana': '산타나', 'scirocco': '시로코', 'phaeton': '페이톤',
        'eos': '이오스', 'bora': '보라', 'lupo': '루포', 'fox': '폭스',
        'up': 'up!', 'idbuzz': 'ID. Buzz', 'ventjet7': 'Ventje T7',
        'ventjet6': 'Ventje T6', 'ventjeid': 'Ventje ID',
    },
    'toyota': {'fortuner': '포튜너', 'innova': '이노바', 'rush': '러시',
               'voxy': '복시', 'noah': '노아', 'estima': '에스티마',
               'celica': '셀리카', 'mr2': 'MR2', 'starlet': '스타렛',
               'tercel': '터셀', 'carina': '카리나', 'corona': '코로나'},
    'honda': {'integra': '인테그라', 'stream': '스트림', 'shuttle': '셔틀',
              'vezel': '베젤', 'brio': '브리오', 'mobilio': '모빌리오',
              'amaze': '어메이즈', 'elevate': '엘리베이트'},
    'nissan': {'silvia': '실비아', 'sunny': '써니', 'bluebird': '블루버드',
               'primera': '프리메라', 'pulsar': '펄사', 'micra': '마이크라',
               'march': '마치', 'serena': '세레나', 'elgrand': '엘그란드',
               'teana': '티아나', 'tiida': '티이다', 'note': '노트',
               'kicks': '킥스', 'terrano': '테라노'},
    'ford': {'escort': '에스코트', 'capri': '카프리', 'sierra': '시에라',
             'puma': '푸마', 'kuga': '쿠가', 'ecosport': '에코스포츠',
             'transit': '트랜짓', 'tourneo': '투어네오', 'crownvictoria': '크라운 빅토리아',
             'thunderbird': '썬더버드', 'falcon': '팔콘'},
    'chevrolet': {'impala': '임팔라', 'caprice': '카프리스', 'aveo': '아베오',
                  'sonic': '소닉', 'captiva': '캡티바', 'orlando': '올란도',
                  'colorado': '콜로라도', 'blazer': '블레이저', 'bolt': '볼트',
                  'volt': '볼트', 'epica': '에피카', 'lacetti': '라세티'},
    'renault': {'espace': '에스파스', 'laguna': '라구나', 'talisman': '탈리스만',
                'fluence': '플루언스', 'latitude': '래티튜드', 'kangoo': '캉구',
                'master': '마스터', 'trafic': '트래픽', 'austral': '오스트랄',
                'rafale': '라팔', 'zoe': '조에', 'symbioz': '심비오즈'},
    'fiat': {'panda': '판다', 'punto': '푼토', 'tipo': '티포', 'uno': '우노',
             'doblo': '도블로', 'ducato': '두카토'},
    'skoda': {'octavia': '옥타비아', 'fabia': '파비아', 'superb': '수퍼브',
              'kodiaq': '코디악', 'karoq': '카록', 'kamiq': '카믹',
              'scala': '스칼라', 'enyaq': '엔야크'},
    'seat': {'ibiza': '이비자', 'leon': '레온', 'arona': '아로나',
             'ateca': '아테카', 'alhambra': '알함브라'},
    'dacia': {'duster': '더스터', 'sandero': '산데로', 'logan': '로간',
              'jogger': '조거', 'spring': '스프링'},
    'suzuki': {'swift': '스위프트', 'jimny': '짐니', 'vitara': '비타라',
               'ignis': '이그니스', 'alto': '알토', 'wagonr': '왜건 R',
               'baleno': '발레노', 'celerio': '셀레리오', 'ertiga': '에르티가'},
    'mitsubishi': {'delica': '델리카', 'mirage': '미라지', 'galant': '갤랑',
                   'eclipse': '이클립스', 'colt': '콜트', 'xpander': '엑스팬더'},
    'subaru': {'ascent': '어센트', 'levorg': '레보그', 'baja': '바하'},
    'mazda': {'rx7': 'RX-7', 'rx8': 'RX-8', 'cx7': 'CX-7', 'cx9': 'CX-9',
              'cx80': 'CX-80', 'mx30': 'MX-30', 'premacy': '프레마시'},
    'jeep': {'wagoneer': '왜고니어', 'grandwagoneer': '그랜드 왜고니어',
             'avenger': '어벤저', 'commander': '커맨더'},
    'landrover': {'defender': '디펜더', 'discovery': '디스커버리',
                  'freelander': '프리랜더', 'rangerover': '레인지로버',
                  'rangeroverevoque': '레인지로버 이보크',
                  'rangerovervelar': '레인지로버 벨라'},
    'jaguar': {'ftype': 'F-TYPE', 'etype': 'E-TYPE', 'fpace': 'F-PACE',
               'epace': 'E-PACE', 'ipace': 'I-PACE', 'xe': 'XE', 'xf': 'XF', 'xj': 'XJ'},
    'hyundai': {'i10': 'i10', 'i20': 'i20', 'i30': 'i30', 'i40': 'i40',
                'atos': '아토스', 'getz': '겟츠', 'matrix': '매트릭스',
                'terracan': '테라칸', 'galloper': '갤로퍼', 'dynasty': '다이너스티',
                'equus': '에쿠스', 'starex': '스타렉스', 'staria': '스타리아'},
    'kia': {'pride': '프라이드', 'rio': '리오', 'sephia': '세피아',
            'shuma': '슈마', 'spectra': '스펙트라', 'lotze': '로체',
            'opirus': '오피러스', 'clarus': '크레도스', 'borrego': '모하비'},
}
# Volt and Bolt are different model families. Keep their original marks
# rather than create a Korean alias that would collapse them.
_AV19_NAMES['chevrolet'].update({'bolt': '볼트 EV', 'volt': '볼트(Volt)'})
_AV19_BRAND_LABELS = {
    'rover':'로버', 'triumph':'트라이엄프', 'morgan':'모건',
    'smart':'스마트', 'alpine':'알핀', 'dacia':'다치아', 'isuzu':'이스즈',
    'daihatsu':'다이하쓰', 'changan':'창안', 'hongqi':'홍치',
    'vinfast':'빈패스트', 'xiaomi':'샤오미', 'baic':'베이징자동차',
    'foton':'포톤', 'jac':'JAC', 'dongfeng':'둥펑', 'maxus':'맥서스',
    'jetour':'제투어', 'deepal':'디팔', 'omoda':'오모다', 'jaecoo':'재쿠',
    'oldsmobile':'올즈모빌', 'pontiac':'폰티액', 'plymouth':'플리머스',
    'mercury':'머큐리', 'saturn':'새턴', 'hummer':'허머',
    'packard':'팩커드', 'studebaker':'스터드베이커', 'hudson':'허드슨',
    'austin':'오스틴', 'wolseley':'울즐리', 'humber':'험버',
    'tatra':'타트라', 'lada':'라다', 'moskvich':'모스크비치',
    'gaz':'GAZ', 'uaz':'UAZ', 'datsun':'닷선', 'scion':'사이언',
    'scania':'스카니아', 'man':'MAN', 'iveco':'이베코',
    'daf':'DAF', 'kenworth':'켄워스', 'peterbilt':'피터빌트',
    'freightliner':'프레이트라이너', 'mack':'맥', 'hino':'히노',
    'ashokleyland':'아쇼크 레일랜드', 'force':'포스 모터스',
    'saic':'상하이자동차', 'faw':'제일자동차',
}
_AV_DISPLAY_BRANDS.update(_AV19_BRAND_LABELS)

# Only unambiguous, exact alternate spellings of the SAME manufacturer.
# Corporate groups/sub-brands and chronological renamings remain independent.
_AV19_BRAND_KEYS = {
    '폭스바겐':'volkswagen', '폭스바겐자동차':'volkswagen', 'volkswagenag':'volkswagen', 'vw':'volkswagen',
    '메르세데스벤츠':'mercedesbenz', '벤츠':'mercedesbenz', 'mercedesbenzag':'mercedesbenz',
    '현대자동차':'hyundai', '현대':'hyundai', 'hyundaimotorcompany':'hyundai',
    '기아자동차':'kia', '기아':'kia', 'kiacorporation':'kia',
    '쉐보레':'chevrolet', '시보레':'chevrolet',
    '도요타':'toyota', '토요타':'toyota', '토요타자동차':'toyota',
    '닛산':'nissan', '혼다':'honda', '아우디':'audi', '포르쉐':'porsche',
    '마쓰다':'mazda', '마즈다':'mazda', '마쯔다':'mazda',
    '스코다':'skoda', '슈코다':'skoda', '스바루':'subaru',
    '미쓰비시':'mitsubishi', '미츠비시':'mitsubishi', '스즈키':'suzuki',
    '랜드로버':'landrover', '재규어':'jaguar', '롤스로이스':'rollsroyce',
    '르노':'renault', '푸조':'peugeot', '시트로엥':'citroen',
    '지프':'jeep', '테슬라':'tesla', '볼보':'volvo', '포드':'ford',
    '피아트':'fiat', '알파로메오':'alfaromeo', '페라리':'ferrari',
    '람보르기니':'lamborghini', '마세라티':'maserati', '렉서스':'lexus',
}
_AV19_BRAND_KEYS.update({
    _av_v10_token(name): brand for brand, name in _AV19_BRAND_LABELS.items()
    if name and _av_v10_token(name) not in ('man', 'force')
})
_AV19_PREV_BRAND = _av_canonical_brand_year

def _av_canonical_brand_year(maker, raw, ko, year):
    key = _av_v10_token(maker)
    canonical = _AV19_PREV_BRAND(_AV19_BRAND_KEYS.get(key, maker), raw, ko, year)
    return canonical or key or 'unidentified'

# Register bilingual names only if the existing catalogue has no conflicting
# family mapping. Keep already-established family roots and historical aliases.
_AV19_LABELS = {}
for _brand, _models in _AV19_NAMES.items():
    for _root, _label in _models.items():
        _canonical = _AV_V10_ALIASES.get((_brand, _av_v10_token(_root)), _root)
        # Never let an alternate market name replace an existing family label.
        if _canonical != _root:
            continue
        _translated = _av_v10_token(_label)
        _collision = _AV_V10_ALIASES.get((_brand, _translated))
        if _collision not in (None, _canonical):
            continue
        if (_brand, _canonical) in _AV_V10_LABELS:
            continue
        _AV19_LABELS[(_brand, _canonical)] = _label
        _AV_V10_ALIASES.setdefault((_brand, _av_v10_token(_root)), _canonical)
        # "Volt" and "Bolt" must never share a bare Korean alias.
        if (_brand, _root) not in {('chevrolet','bolt'), ('chevrolet','volt')}:
            _AV_V10_ALIASES.setdefault((_brand, _translated), _canonical)
        _AV_V10_LABELS.setdefault((_brand, _canonical), _label)

_AV19_OLD_STRIP = _av_global_strip_maker

@functools.lru_cache(maxsize=512)
def _av19_prefixes(brand, display=''):
    values = {
        brand, display, _AV_MAKER_NAMES.get(brand, ''),
        _AV_DISPLAY_BRANDS.get(brand, ''),
        *_AV_GLOBAL_MODEL_PREFIXES.get(brand, ()),
        *_AV_KOREAN_MAKER_ALIASES.get(brand, ()),
        *_AV_V11_BRAND_WORDS.get(brand, ()),
    }
    values.update(key for key, target in _AV19_BRAND_KEYS.items() if target == brand)
    return sorted((str(v).strip() for v in values if v and len(str(v).strip()) >= 2),
                  key=lambda v: (-len(v), v.casefold()))

@functools.lru_cache(maxsize=512)
def _av19_prefix_patterns(brand, display=''):
    return tuple(
        re.compile(r'(?i)^' + r'[\s\-]*'.join(re.escape(p) for p in re.split(r'[\s\-]+', prefix))
                   + r'[\s:·/|_\-–—]+')
        for prefix in _av19_prefixes(brand, display)
    )

def _av19_strip(text, brand, display=''):
    value = str(text or '').strip()
    if brand in (None, '', 'unidentified') or not value:
        return value
    # Repeated leading marque names only. No substring removal and no suffix
    # stripping, which would corrupt genuine historical/model names.
    for _ in range(8):
        before = value
        for pattern in _av19_prefix_patterns(brand, display):
            match = pattern.match(value)
            if match and value[match.end():].strip():
                value = value[match.end():].strip()
                break
        if value == before:
            break
    return value

def _av_global_strip_maker(text, brand):
    return _av19_strip(_AV19_OLD_STRIP(text, brand), brand)

_AV19_PREV_MAKER_DISPLAY = maker_display_label

def maker_display_label(brand, fallback, year=None):
    canonical = _AV19_BRAND_KEYS.get(_av_v10_token(brand), brand)
    label = _AV19_PREV_MAKER_DISPLAY(canonical, fallback, year)
    # Remove doubled maker labels without changing the maker ID.
    if canonical not in ('', 'unidentified'):
        shortened = _av19_strip(label, canonical)
        if shortened != label and _av_v10_token(shortened) in _maker_display_search_terms(canonical):
            label = shortened
    return label

_AV19_PREV_CARD_LABEL = _av_card_model_name

def normalize_catalog_model(brand, root, label, raw='', maker=''):
    brand = _AV19_BRAND_KEYS.get(_av_v10_token(brand), brand)
    clean = _av19_strip(label, brand, maker)
    original = _av19_strip(raw, brand, maker)
    key = _AV_V10_ALIASES.get((brand, _av_v10_token(root)), root)
    if brand == 'mazda' and key in ('2', '3', '6'):
        key = 'mazda' + key
    # Full-name matching only when no trustworthy root was provided.
    if not key:
        key = _AV_V10_ALIASES.get((brand, _av_v10_token(original or clean)), '')
    preferred = _AV19_LABELS.get((brand, key))
    # Do not discard an explicit non-trim variant name or a concept designation.
    # Existing card identities carry body/generation/facelift separately.
    if preferred and not _AV_GUARDED_NAME.search(' '.join((clean, original))):
        return preferred
    return clean or original or str(label or raw or root or '모델명 미확인')

def _av_card_model_name(brand, root, label):
    name = _AV19_PREV_CARD_LABEL(brand, root, label)
    return normalize_catalog_model(brand, root, name)

_AV19_PREV_VEHICLE = vehicle

def vehicle(vehicle_id):
    row = _AV19_PREV_VEHICLE(vehicle_id)
    if not row:
        return row
    maker = maker_display_label(row['maker_key'], row.get('maker_ko'), row.get('year'))
    model = normalize_catalog_model(row['maker_key'], row.get('av_root'), row.get('model_ko'),
                                    row.get('raw_model'), maker)
    return {**row, 'maker_ko': maker, 'model_ko': model}

# Refresh exact bilingual search keys and the stable identity index.
for _brand in _AV_DISPLAY_BRANDS:
    for _term in _maker_display_search_terms(_brand):
        _AV_PRESENTATION_BRAND_QUERY.setdefault(_term, set()).add(_brand)
for _term, _brand in _AV19_BRAND_KEYS.items():
    _AV_PRESENTATION_BRAND_QUERY.setdefault(normalize(_term), set()).add(_brand)
_AV_V9_IDENTITY_VERSION = 'v20-source-year-market-version-20261207-r1'
# Mazda's numbered nameplates must retain the same identity after stripping the marque.
for _number in ('2', '3', '6'):
    _AV_V10_ALIASES.setdefault(('mazda', _number), 'mazda'+_number)


# V19.3: search the exact combined manufacturer and model label.
# Newly displayed Korean labels must be searchable with or without the marque.
# Restrict to exact scoped aliases; never guess a different family by substring.
_AV19_COMBINED_QUERY = {}
for (_brand, _alias), _root in _AV_V10_ALIASES.items():
    for _maker_term in _maker_display_search_terms(_brand):
        _combined = normalize(_maker_term + _alias)
        if _combined:
            _AV19_COMBINED_QUERY.setdefault(_combined, set()).add((_brand, _root))

_AV19_PREV_CONDITIONS = conditions

def conditions(query='', year=None, countries=None, maker=None, strict_model=False, unknown_year=False):
    matches = _AV19_COMBINED_QUERY.get(normalize(query), ())
    if maker:
        canonical = _av_canonical_brand_year(maker, '', '', year)
        matches = [pair for pair in matches if pair[0] == canonical]
    if len(matches) != 1:
        return _AV19_PREV_CONDITIONS(query, year, countries, maker, strict_model, unknown_year)
    brand, root = next(iter(matches))
    where, values = _AV19_PREV_CONDITIONS('', year, countries, maker, strict_model, unknown_year)
    return where + (' AND ' if where else ' WHERE ') + 'k.brand=? AND k.root=?', [*values, brand, root]


# Production hosting: use the exact, prebuilt SQLite files instead of running
# the whole-catalog identity reconciliation inside the Streamlit process.
# The build worker uses the same source code and the same checked-in data.
_LOCAL_DATABASE_PATH=database_path
_LOCAL_DISPLAY_INDEX=_av_index_path_v4
_PUBLIC_BUILD_REPO='jixoz09-beep/perfect-project'

def _prebuilt_tag():
    digest=hashlib.sha256()
    for path in (ROOT/'catalog.py',ROOT/'autoverse_records_manifest.json',
                 DATA/'catalog_manifest.json',_REFS/'maker_evidence.zlib',
                 _REFS/'sale_evidence.zlib'):
        digest.update(path.name.encode())
        with path.open('rb') as f:
            digest.update(hashlib.file_digest(f,'sha256').digest())
    return 'catalog-db-'+digest.hexdigest()[:24]

def _use_prebuilt():
    return os.environ.get('AUTOVERSE_BUILD_LOCAL')!='1' and (ROOT/'autoverse_records_manifest.json').is_file()

# Last confirmed complete, schema-compatible deployment (521730 original
# observations). Keep the immutable pair together; never build a large index
# in the hosted app merely because a newer release has not arrived yet.
_PREBUILT_SAFE_RELEASE = {
    'tag':'catalog-db-e05380ac6a68177cd763d2bf',
    'records':521730,
    'files':{
        'catalog':{'bytes':158580736,'sha256':'1d10de721c07aafad00e6cd30b35c61d29008941187b76b84977f6b7536ce0c5'},
        'index':{'bytes':144429056,'sha256':'1993f6d8f562362c68b35fd2134d125486ac1f783ecf74885fe5b4d694a0c31b'},
    },
}

def _read_release_manifest(tag):
    import urllib.request
    url='https://github.com/'+_PUBLIC_BUILD_REPO+'/releases/download/'+tag+'/build-manifest.json'
    request=urllib.request.Request(url,headers={'User-Agent':'AUTOVERSE-catalog/1'})
    with urllib.request.urlopen(request,timeout=8) as response:
        payload=response.read(65537)
    if len(payload)>65536:raise ValueError('manifest too large')
    info=json.loads(payload)
    if info.get('tag')!=tag:raise ValueError('wrong catalog revision')
    return info

def _prebuilt_sqlite(kind,info):
    import urllib.request
    entry=info['files'][kind]
    filename=kind+'.sqlite.gz'
    expected=entry['sha256']
    size=entry['bytes']
    if not re.fullmatch('[0-9a-f]{64}',expected) or not isinstance(size,int) or not 0<size<8*1024**3:
        raise ValueError('검색 DB 배포 명세가 올바르지 않습니다.')
    dest=_database_cache_dir()/('prebuilt-'+kind+'-'+expected+'.sqlite')
    if dest.is_file() and dest.stat().st_size==size:return dest
    url='https://github.com/'+_PUBLIC_BUILD_REPO+'/releases/download/'+info['tag']+'/'+filename
    with tempfile.TemporaryDirectory(prefix='av-prebuilt-',dir=dest.parent) as tmp:
        output=Path(tmp)/'db.sqlite'
        digest=hashlib.sha256();written=0
        request=urllib.request.Request(url,headers={'User-Agent':'AUTOVERSE-catalog/1'})
        with urllib.request.urlopen(request,timeout=60) as response,gzip.GzipFile(fileobj=response) as stream,output.open('wb') as out:
            while block:=stream.read(256*1024):
                written+=len(block)
                if written>size:raise ValueError('검색 DB 크기 초과')
                digest.update(block);out.write(block)
        if written!=size or digest.hexdigest()!=expected:
            raise ValueError('검색 DB 무결성 불일치')
        with sqlite3.connect(output.as_uri()+'?mode=ro&immutable=1',uri=True) as db:
            table='vehicles' if kind=='catalog' else 'vehicle_keys'
            if not db.execute('SELECT 1 FROM '+table+' LIMIT 1').fetchone():
                raise ValueError('검색 DB가 비어 있습니다.')
        os.replace(output,dest)
    return dest

def _validate_prebuilt_pair(catalog_file,index_file,info):
    # Verify the same release has compatible schemas and counts before caching.
    with sqlite3.connect(catalog_file.as_uri()+'?mode=ro&immutable=1',uri=True) as db:
        _configure_sqlite(db,'main')
        db.execute('ATTACH DATABASE ? AS av_idx',(index_file.as_uri()+'?mode=ro&immutable=1',))
        _configure_sqlite(db,'av_idx')
        for schema,table,required in (
            ('main','vehicles',{'vehicle_id','year','year_kind','source_markets'}),
            ('main','models',{'model_id','raw_name','name_ko','maker_id'}),
            ('main','makers',{'maker_id','maker_key','origin_code','name_ko'}),
            ('av_idx','vehicle_keys',{'vehicle_id','root','brand','origin','year','group_id','body','gen','face'}),
            ('av_idx','cards',{'group_id','first_year','last_year','source_count'}),
        ):
            columns={row[1] for row in db.execute('PRAGMA '+schema+'.table_info('+table+')')}
            if not required.issubset(columns):raise ValueError('검색 DB 스키마 불일치: '+table)
        records=info['records']
        if not isinstance(records,int) or records<=0:raise ValueError('검색 DB 기록 수 오류')
        if db.execute('SELECT COUNT(*) FROM vehicles').fetchone()[0]!=records or db.execute('SELECT COUNT(*) FROM av_idx.vehicle_keys').fetchone()[0]!=records:
            raise ValueError('검색 DB 기록 수 불일치')

@_build_once
def _prebuilt_pair():
    errors=[]
    try:
        requested=_prebuilt_tag()
    except (OSError,ValueError) as exc:
        requested=''
        errors.append(str(exc))
    candidates=[]
    if requested and requested!=_PREBUILT_SAFE_RELEASE['tag']:
        try:candidates.append((_read_release_manifest(requested),False))
        except (OSError,ValueError,KeyError,TypeError) as exc:errors.append(str(exc))
    # Newer verified pair, built and published in run 47694505241.
    newer={
        'tag':'catalog-db-e14d1d78da1eba7e80f69070',
        'records':521730,
        'files':{
            'catalog':{'bytes':158580736,'sha256':'59033b488e6769dd0a38f84af34b6664bb56893e86e9e46225110430ab5b4938'},
            'index':{'bytes':143790080,'sha256':'1d8f1d46446537155e004bf1d7c34d03dbfb39b8f196abbd53d8a3c0123f18fd'},
        },
    }
    if not any(info.get('tag')==newer['tag'] for info,_ in candidates):
        candidates.append((newer,requested!=newer['tag']))
    candidates.append((_PREBUILT_SAFE_RELEASE,requested!=_PREBUILT_SAFE_RELEASE['tag']))
    for info,fallback in candidates:
        try:
            catalog_file=_prebuilt_sqlite('catalog',info)
            index_file=_prebuilt_sqlite('index',info)
            _validate_prebuilt_pair(catalog_file,index_file,info)
            return catalog_file,index_file,info,fallback
        except (OSError,ValueError,KeyError,TypeError,sqlite3.Error,EOFError) as exc:
            errors.append(info.get('tag','unknown')+': '+str(exc))
    raise ValueError('최신 및 이전 검증 검색 DB를 읽지 못했습니다. 원본 자료는 보존되어 있습니다. ('+'; '.join(errors)+')')

def _prebuilt_manifest():
    return _prebuilt_pair()[2]

def prebuilt_status():
    if not _use_prebuilt():return {'fallback':False}
    _,_,info,fallback=_prebuilt_pair()
    return {'fallback':fallback,'tag':info['tag'],'records':info['records']}

@_build_once
def database_path():
    if _use_prebuilt():return _prebuilt_pair()[0]
    return _LOCAL_DATABASE_PATH()

@_build_once
def _av_index_path_v4():
    if _use_prebuilt():return _prebuilt_pair()[1]
    return _LOCAL_DISPLAY_INDEX()



# V19.4: use conventional alphanumeric model marks, not phonetic spellings.
# The existing Korean phonetic labels remain searchable aliases. Only known,
# exact model families are affected; body and version names remain separate.
_AV19_CODE_LABELS = {}
for _brand, _codes in {
    'audi': 'A3 A4 A5 A6 A7 A8 Q2 Q3 Q4 Q5 Q6 Q7 Q8 TT R8',
    'bmw': 'X1 X2 X3 X4 X5 X6 X7 i3 i4 i5 i7 iX iX1',
    'lexus': 'ES IS LS RX NX UX GX LX RC LC',
    'volvo': 'XC40 XC60 XC90 S60 S90 V60 V90',
    'genesis': 'G70 G80 G90 GV70 GV80',
    'mercedesbenz': 'CLA CLS GLA GLB GLC GLE GLS EQE EQS EQA EQB',
    'subaru': 'BRZ WRX',
    'honda': 'CR-V HR-V ZR-V NSX S2000',
    'nissan': 'GT-R',
    'mazda': 'CX-3 CX-5 CX-30 CX-50 CX-60 CX-90 MX-5',
    'volkswagen': 'ID.3 ID.4 ID.5 ID.7',
    'ford': 'F-150',
    'porsche': '911',
    'toyota': 'RAV4 C-HR bZ4X GR86 86',
    'peugeot': '208 2008 308 3008 5008',
    'citroen': 'C3 C4 C5',
    'renaultsamsung': 'SM3 SM5 SM6 SM7 QM3 QM5 QM6 XM3',
    'renaultkorea': 'SM3 SM5 SM6 QM6 XM3',
}.items():
    for _code in _codes.split():
        _root = _AV_V10_ALIASES.get((_brand, _av_v10_token(_code)), _av_v10_token(_code))
        if (_brand, _root) in _AV_V10_LABELS:
            _AV19_CODE_LABELS[(_brand, _root)] = _code
            _AV_V10_LABELS[(_brand, _root)] = _code
            _AV_V10_ALIASES.setdefault((_brand, _av_v10_token(_code)), _root)

_AV19_NORMALIZE_BEFORE_CODES = normalize_catalog_model

def normalize_catalog_model(brand, root, label, raw='', maker=''):
    result = _AV19_NORMALIZE_BEFORE_CODES(brand, root, label, raw, maker)
    canonical = _AV19_BRAND_KEYS.get(_av_v10_token(brand), brand)
    alias = _av_v10_token(result)
    exact = _AV_V10_ALIASES.get((canonical, alias))
    expected = _AV_V10_ALIASES.get((canonical, _av_v10_token(root)), root)
    if exact and (not expected or expected == exact):
        return _AV19_CODE_LABELS.get((canonical, exact), result)
    return result

# Existing catalogue maker labels are also exact source-maker aliases. Before
# this pass, only a subset of the Korean display names were recognized by the
# identity resolver (which strips non-Latin text from its old maker token).
# Do not map a name that points to two unrelated brand keys.
_AV19_MAKER_ALIAS_CANDIDATES = {}
for _brand in set(_AV_MAKER_NAMES) | set(_AV_DISPLAY_BRANDS):
    _canonical = _AV_GLOBAL_LEGAL_BRANDS.get(_brand, _brand)
    for _name in (_AV_MAKER_NAMES.get(_brand,''), _AV_DISPLAY_BRANDS.get(_brand,''),
                  *_AV_KOREAN_MAKER_ALIASES.get(_brand,())):
        if _name and re.search('[가-힣]',_name):
            _term = _av_v10_token(_name)
            if _term:
                _AV19_MAKER_ALIAS_CANDIDATES.setdefault(_term,set()).add(_canonical)
for _term, _targets in _AV19_MAKER_ALIAS_CANDIDATES.items():
    if len(_targets)==1:
        _target=next(iter(_targets))
        _AV19_BRAND_KEYS.setdefault(_term,_target)
        _AV_PRESENTATION_BRAND_QUERY.setdefault(normalize(_term),set()).add(_target)

# Handle concatenated marque+model ONLY if the remaining text is already an
# exact model alias of that marque. Never cut arbitrary substrings.
_AV19_STRIP_BEFORE_COMPACT = _av19_strip
@functools.lru_cache(maxsize=512)
def _av19_compact_patterns(brand, display):
    return tuple(re.compile(r'(?i)^'+r'[\s\-]*'.join(re.escape(p) for p in re.split(r'[\s\-]+',prefix)))
                 for prefix in _av19_prefixes(brand,display))

def _av19_strip(text, brand, display=''):
    result = _AV19_STRIP_BEFORE_COMPACT(text,brand,display)
    if brand in (None,'','unidentified') or not result:
        return result
    complete = _AV_V10_ALIASES.get((brand,_av_v10_token(result)))
    for pattern in _av19_compact_patterns(brand,display):
        hit=pattern.match(result)
        if not hit:
            continue
        suffix=result[hit.end():].strip(' \t:-/·_|–—')
        matched=_AV_V10_ALIASES.get((brand,_av_v10_token(suffix)))
        if suffix and matched and (not complete or complete==matched):
            return suffix
    return result

# The new identity aliases and concatenated prefixes require a fresh index.
_av19_prefixes.cache_clear()
_av19_prefix_patterns.cache_clear()
for (_brand,_alias),_root in _AV_V10_ALIASES.items():
    _terms=_maker_display_search_terms(_brand)
    _terms.update(_term for _term,_target in _AV19_BRAND_KEYS.items() if _target==_brand)
    for _term in _terms:
        _AV19_COMBINED_QUERY.setdefault(normalize(_term+_alias),set()).add((_brand,_root))
_AV_V9_IDENTITY_VERSION += '-name-audit-r4'



# V19.5: corrections established by the exhaustive name audit.
# Exact same-brand model codes observed under multiple roots. All source
# observations remain immutable; only the model identity/display index changes.
_AV19_AUDITED_EXACT = {
    ('knaus','244'):'244',
    ('rapido','997m'):'997M',
    ('rapido','906'):'906',
    ('mclouis','p700'):'P700',
}
for (_brand,_root),_label in _AV19_AUDITED_EXACT.items():
    _AV_V10_LABELS[(_brand,_root)]=_label
    _AV_V10_ALIASES[(_brand,_root)]=_root
    _AV19_LABELS[(_brand,_root)]=_label
_AV19_MERCEDES_CODE=re.compile(r'(?i)^(W\s*\d{3})(?:\s+(II|III|IV))?$|^(C\s*111)\s*[-–]?\s*(I|II|III|IV)$')

def _av19_verified_code(brand,raw):
    value=_av19_strip(raw,brand)
    key=_av_v10_token(value)
    if (brand,key) in _AV19_AUDITED_EXACT:
        return key,_AV19_AUDITED_EXACT[(brand,key)]
    if brand=='mercedesbenz':
        hit=_AV19_MERCEDES_CODE.fullmatch(value)
        if hit:
            if hit[1]:
                label=re.sub(r'\s+','',hit[1]).upper()+(' '+hit[2].upper() if hit[2] else '')
            else:
                label='C111-'+hit[4].upper()
            return _av_v10_token(label),label
    return None

_AV19_IDENTITY_BEFORE_AUDIT=_av_name_identity
@functools.lru_cache(maxsize=16384)
def _av_name_identity(brand,raw,ko,year):
    root,body=_AV19_IDENTITY_BEFORE_AUDIT(brand,raw,ko,year)
    exact=_av19_verified_code(brand,raw)
    return (exact[0],body) if exact else (root,body)

_AV19_NORMALIZE_BEFORE_AUDIT=normalize_catalog_model

def normalize_catalog_model(brand,root,label,raw='',maker=''):
    exact=_av19_verified_code(brand,raw)
    if exact:
        return exact[1]
    # The source audit found chassis/experimental variant codes collapsed to
    # the manufacturer's name or a truncated Roman-numeral label.
    if brand=='mercedesbenz':
        code=re.fullmatch(r'w(\d{3})(ii|iii|iv)?|c111(i|ii|iii|iv)',str(root or ''),re.I)
        if code:
            if code[1]:return 'W'+code[1]+(' '+code[2].upper() if code[2] else '')
            return 'C111-'+code[3].upper()
        if _av_v10_token(raw)=='mercedesbenz' and str(root or '') in ('벤즈','머세이디즈벤즈','mercedesbenz'):
            return '모델명 미확인'
    if str(root or '').startswith('unidentified:'):
        return '모델명 미확인'
    if brand=='kia' and root=='k3bl7':
        return 'K3 (BL7)'
    return _AV19_NORMALIZE_BEFORE_AUDIT(brand,root,label,raw,maker)

# Source audit: two official records describe the identical January 1980
# Celica Camry launch but disagree on the root. The 1982 full model change
# stays a separate vehicle. Do not merge the later Camry into Celica Camry.
# https://global.toyota/en/newsroom/toyota/26326488.html
# https://www.toyota-global.com/company/history_of_toyota/75years/vehicle_lineage/car/id60002022/
_AV19_SALE_ID_BEFORE_AUDIT=_sale_identity
def _sale_identity(record):
    if (record['brand']=='toyota' and record['year']==1980 and
        record['root'] in ('camry','celicacamry') and
        _av_v10_token(record['label'])=='celicacamry'):
        return 'celicacamry'
    return _AV19_SALE_ID_BEFORE_AUDIT(record)
_AV_V10_LABELS[('toyota','celicacamry')]='셀리카 캠리'
_AV19_LABELS[('toyota','celicacamry')]='셀리카 캠리'
for _alias in ('celicacamry','셀리카캠리'):
    _AV_V10_ALIASES[('toyota',_alias)]='celicacamry'

# Preserve links for already distributed sale-card IDs.
for _scope in ('sale','release'):
    _old_id=_sale_card_key(_scope,'toyota','camry',1980,'sedan')
    _new_id=_sale_card_key(_scope,'toyota','celicacamry',1980,'sedan')
    if _old_id in _SALE_EXACT_GROUPS:
        _SALE_EXACT_GROUPS.setdefault(_new_id,_SALE_EXACT_GROUPS[_old_id])
for (_brand,_alias),_root in _AV_V10_ALIASES.items():
    for _term in _maker_display_search_terms(_brand):
        _AV19_COMBINED_QUERY.setdefault(normalize(_term+_alias),set()).add((_brand,_root))
_AV_V9_IDENTITY_VERSION += '-audited-exact-codes-r5'


# V19.6: exact punctuation/spacing duplicates found in the full audit.
# Do not merge generic engine designations such as xDrive30i or 2.8 IDTD.
_AV19_FORMAT_EXACT = {
    ('mercedesbenz','slc300'):('slc','convertible','SLC'),
    ('mercedesbenz','slk350'):('slk','convertible','SLK'),
    ('chevrolet','sportvank6kampeerauto'):('sportvank6kampeerauto','van','Sportvan K6'),
    ('citroen','4dsedan2cv4aza2'):('2cv4aza2','sedan','2CV 4 (AZ-A2)'),
    ('citroen','4dsedan2cv4aza22400'):('2cv4aza22400','sedan','2CV 4 (AZ-A2/2400)'),
    ('jaguar','xj6vandenplas'):('xj6vandenplas','sedan','XJ6 Vanden Plas'),
    ('buerstner','ducato23jtd250cemabt620travelvan'):('ducato23jtd250cemabt620travelvan','van','Travel Van T620'),
    ('fiat','triganofl1'):('triganofl1','','Trigano FL1'),
}
def _av19_format_exact(brand,raw):
    return _AV19_FORMAT_EXACT.get((brand,_av_v10_token(_av19_strip(raw,brand))))

_AV19_PRE_FORMAT_ID=_av_name_identity
@functools.lru_cache(maxsize=16384)
def _av_name_identity(brand,raw,ko,year):
    root,body=_AV19_PRE_FORMAT_ID(brand,raw,ko,year)
    exact=_av19_format_exact(brand,raw)
    return exact[:2] if exact else (root,body)

_AV19_PRE_FORMAT_VERSION=_av_market_version
def _av_market_version(brand,root,raw,ko,year,year_kind,market):
    gen,face=_AV19_PRE_FORMAT_VERSION(brand,root,raw,ko,year,year_kind,market)
    exact=_av19_verified_code(brand,raw)
    if brand=='mercedesbenz' and exact and re.fullmatch(r'w\d{3}',exact[0]):
        return exact[0],face
    if brand=='fiat' and _av19_format_exact(brand,raw)==_AV19_FORMAT_EXACT[('fiat','triganofl1')]:
        return gen,''
    return gen,face

_AV19_PRE_FORMAT_LABEL=normalize_catalog_model
def normalize_catalog_model(brand,root,label,raw='',maker=''):
    exact=_av19_format_exact(brand,raw)
    if exact:
        return exact[2]
    return _AV19_PRE_FORMAT_LABEL(brand,root,label,raw,maker)

for (_brand,_raw),(_root,_body,_label) in _AV19_FORMAT_EXACT.items():
    _AV_V10_ALIASES.setdefault((_brand,_raw),_root)
_AV_V9_IDENTITY_VERSION += '-verified-format-splits-r6'


# V19.7: recover explicit model names lost to drivetrain text and keep
# genuine camper layout codes. No generation or body is inferred from year.
_AV19_SOURCE_SPEC_RE = re.compile(r'(?i)(?:\b\d[.,]\d\s*(?:l\b|d\b|i\b)|\b\d+\s*(?:hp|ps|kw|kwh|at|mt|cvt)\b|\b(?:v[468]|awd|fwd|rwd)\b)')
_AV19_ENGINE_ONLY_RE = re.compile(r'(?i)^(?:\d[.,]\d\s*(?:[ldi])?\s*|v[468]\s*|(?:cyclone|ecoboost|dci|tdi|gdi|ti-vct|turbo|hybrid|diesel|petrol|4matic|awd|fwd|rwd)\s*|\d+\s*(?:at|mt|dct|cvt|hp|ps|kw)\s*|[+/·.-]\s*)+$')
_AV19_SPEC_MODELS = {
    'infiniti': ('G20','G25','G35','G37','EX','EX35','EX37','FX','FX35','FX45','FX50','J30','JX35','I30','I35','M30','M35','M37','M45','M56','Q45','Q50','Q60','Q70','QX4','QX30','QX50','QX55','QX56','QX60','QX70','QX80'),
    'lincoln': ('MKX','MKZ','MKS','MKT','MKC','Continental','Navigator','Aviator','Corsair','Nautilus','Town Car'),
    'citroen': ('2CV',),
    'tata': ('Nano','Safari','Sumo','Aria','Indica','Indigo','Tiago','Tigor','Nexon','Harrier','Punch','Altroz','Hexa'),
}
_AV19_SPEC_LABELS = {
    ('lincoln','continental'):'콘티넨탈',('lincoln','navigator'):'네비게이터',
    ('lincoln','aviator'):'에비에이터',('lincoln','corsair'):'코세어',
    ('lincoln','nautilus'):'노틸러스',('lincoln','towncar'):'타운카',
    ('tata','nano'):'나노',('tata','safari'):'사파리',('tata','sumo'):'수모',
    ('tata','aria'):'아리아',('tata','indica'):'인디카',('tata','indigo'):'인디고',
    ('tata','tiago'):'티아고',('tata','tigor'):'티고르',('tata','nexon'):'넥슨',
    ('tata','harrier'):'해리어',('tata','punch'):'펀치',('tata','altroz'):'알트로즈',
}
_AV19_SPEC_FAMILIES={}
for _brand,_names in _AV19_SPEC_MODELS.items():
    for _name in _names:
        _root=_av_v10_token(_name)
        _label=_AV19_SPEC_LABELS.get((_brand,_root),_name)
        _AV19_SPEC_FAMILIES[(_brand,_root)]=_label
        _AV_V10_LABELS.setdefault((_brand,_root),_label)
        _AV_V10_ALIASES.setdefault((_brand,_root),_root)
        _AV_V10_ALIASES.setdefault((_brand,_av_v10_token(_label)),_root)

def _av19_spec_head(brand,raw):
    if '·' not in str(raw or ''):
        return ''
    head,tail=str(raw).split('·',1)
    if not _AV19_SOURCE_SPEC_RE.search(tail):
        return ''
    head=_av19_strip(head,brand).strip()
    if brand=='tata':
        head=re.sub(r'(?i)^motors\s+','',head)
    return head

_AV19_CAMPER_BRANDS={'dethleffs','chausson','challenger','adria','knaus','hymer','buerstner','burstner','rapido','mclouis','lmc','niesmannbischoff','weinsberg','carthago','pilote','rimor','sunlight','carado','benimar','rollerteam','hobby','tabbert'}
def _av19_layout_name(brand,raw):
    if brand not in _AV19_CAMPER_BRANDS:return ''
    name=_av19_strip(raw,brand).strip()
    if not re.fullmatch(r'(?i)[a-z][a-z0-9 +./-]{0,35}\d[a-z0-9 +./-]{0,15}|\d{2,4}(?:\s+[a-z]{1,4})?',name):
        return ''
    if _AV19_SOURCE_SPEC_RE.search(name):return ''
    return name

_AV19_PRE_SPEC_ID=_av_name_identity
@functools.lru_cache(maxsize=16384)
def _av_name_identity(brand,raw,ko,year):
    root,body=_AV19_PRE_SPEC_ID(brand,raw,ko,year)
    head=_av19_spec_head(brand,raw)
    if head:
        key=_av_v10_token(head)
        if (brand,key) in _AV19_SPEC_FAMILIES:
            return _AV_V10_ALIASES.get((brand,key),key),body
    return root,body

_AV19_PRE_SPEC_LABEL=normalize_catalog_model
def normalize_catalog_model(brand,root,label,raw='',maker=''):
    result=_AV19_PRE_SPEC_LABEL(brand,root,label,raw,maker)
    head=_av19_spec_head(brand,raw)
    if head:
        key=_av_v10_token(head)
        exact=_AV19_SPEC_FAMILIES.get((brand,key))
        if exact:return exact
        # Only replace a damaged label, not an existing canonical Korean name.
        if ('·' in result or _AV19_ENGINE_ONLY_RE.fullmatch(result.strip()) or
            not re.search(r'[a-zA-Z0-9가-힣]',result)):
            return head
    layout=_av19_layout_name(brand,raw)
    if layout and (_av_v10_token(result)==_av_v10_token(brand) or
                   _av_v10_token(layout).startswith(_av_v10_token(result))):
        if _av_v10_token(layout)!=_av_v10_token(result):
            return layout
    # A missing source model is not a genuine nameplate. Preserve its ID.
    raw_clean=_av19_strip(raw,brand,maker)
    if raw and (not re.search(r'[a-zA-Z0-9가-힣]',raw_clean) or
                _av_v10_token(raw_clean)==_av_v10_token(brand)):
        if _av_v10_token(result) in ('',_av_v10_token(brand),_av_v10_token(maker)):
            return '모델명 미확인'
    return result

# Recover only records bearing an explicit verified manufacturer prefix.
# Do not apply an entire unknown-maker cluster or infer from a generic model.
# https://www.gordonmurray.com/automotive/t33
# https://www.gordonmurray.com/press/gma-makes-saudi-arabian-debut
# https://bufori.com/history/
# https://www.automotive-heritage.com/brand/179
_AV19_EXPLICIT_RECOVERY = {
    'gordonmurrayautomotive': ('GB','고든 머레이 오토모티브',r'(?i)^Gordon\s+Murray\s+Automotive\s+(?:T[.\s-]?(?:33|50)(?:s)?)(?:\s|·|$)'),
    'bufori': ('MY','부포리',r'(?i)^Bufori\s+(?:CS8|La\s+Joya|Geneva)(?:\s|·|$)'),
    'delahaye': ('FR','들라에',r'(?i)^Delahaye\s+(?:Type\s+)?\d{2,3}(?:\s|·|$)'),
}
_AV19_EXPLICIT_PATTERNS=tuple((brand,re.compile(data[2])) for brand,data in _AV19_EXPLICIT_RECOVERY.items())
for _brand,(_origin,_display,_pattern) in _AV19_EXPLICIT_RECOVERY.items():
    _AV_KNOWN_BRANDS.setdefault(_brand,_origin)
    _AV_MAKER_NAMES.setdefault(_brand,_display)
    _AV_DISPLAY_BRANDS.setdefault(_brand,_display)
    _AV19_BRAND_KEYS.setdefault(_av_v10_token(_display),_brand)
    for _term in _maker_display_search_terms(_brand):
        _AV_PRESENTATION_BRAND_QUERY.setdefault(_term,set()).add(_brand)
_AV19_PRE_EXPLICIT_CHOOSE=_av14_choose_brand
def _av14_choose_brand(source_maker,display_name,raw_model,model_ko):
    prior=_AV19_PRE_EXPLICIT_CHOOSE(source_maker,display_name,raw_model,model_ko)
    if prior:return prior
    matches=[brand for brand,pattern in _AV19_EXPLICIT_PATTERNS if pattern.search(str(raw_model or '').strip())]
    return matches[0] if len(matches)==1 else None

for (_brand,_alias),_root in _AV_V10_ALIASES.items():
    for _term in _maker_display_search_terms(_brand):
        _AV19_COMBINED_QUERY.setdefault(normalize(_term+_alias),set()).add((_brand,_root))
_AV_V9_IDENTITY_VERSION += '-spec-heads-and-explicit-maker-r7'


# V19.7a: explicit official Latin marque spellings for the recovery paths.
# The Korean label alone does not strip the multiword English prefix.
_AV_GLOBAL_MODEL_PREFIXES.setdefault('gordonmurrayautomotive',[]).extend(['Gordon Murray Automotive'])
_AV_GLOBAL_MODEL_PREFIXES.setdefault('bufori',[]).extend(['Bufori Motor Car Company','Bufori'])
_AV_GLOBAL_MODEL_PREFIXES.setdefault('delahaye',[]).extend(['Delahaye'])
_AV19_GMA_LABELS={'t33':'T.33','t33spider':'T.33 Spider','t50':'T.50','t50s':'T.50s','t50snikilauda':'T.50s Niki Lauda'}
for _root,_label in _AV19_GMA_LABELS.items():
    _AV_V10_LABELS.setdefault(('gordonmurrayautomotive',_root),_label)
    _AV_V10_ALIASES.setdefault(('gordonmurrayautomotive',_root),_root)
    _AV_V10_ALIASES.setdefault(('gordonmurrayautomotive',_av_v10_token(_label)),_root)
_av19_prefixes.cache_clear()
_av19_prefix_patterns.cache_clear()
_av19_compact_patterns.cache_clear()
_AV_V9_IDENTITY_VERSION += '-explicit-latin-prefixes'


# V19.8: audited original maker-field spellings. These are exact source key
# AND label pairs, not a guess from the model name or registration country.
# Official manufacturer/collection references:
# https://www.changan.com.cn/AboutUs/
# https://vinfastauto.us/story
# https://www.thehenryford.org/collections/explore/artifact/100434
# https://www.blue-bird.com/about-us/
# https://en.yutong.com/about/about-yutong/
# https://www.neoplan.com/global/en/
_AV19_AUDITED_MAKER_FIELDS = {
    # https://karcher.com/de/de/professional/produkte/aufsitz-aufsteh-scheuersaugmaschinen-c202
    ("raw-b8f7b3cdc53398b1","케르커"): ("karcher","DE","카처","Kärcher"), # 27 unresolved observations, audit 16020841562
    # https://www.yumpu.com/de/document/view/9429949/cristall-prospekt-2006-reisemobileindd-wiese-mobil
    ("raw-aff2d58208f3bdc9","씨아르아이에스티에이엘엘"): ("cristall","DE","크리스탈","Cristall"), # 27 unresolved observations, audit 16020841562
    # https://volunteers.britishmotormuseum.co.uk/p/1960-standard-ensign.html
    ("raw-f0f1fb986a0c0b8a","스탠더드 모터"): ("standard","GB","스탠더드","Standard Motor"), # 27 unresolved observations, audit 16020841562
    # https://groupe-pilote.com/en/our-expertise/the-groups-sites/
    ("raw-2745b58714f9454b","엠오오브이이오"): ("mooveo","FR","무베오","Mooveo"), # 48 unresolved observations, audit 16020841562
    # https://www.sor.cz/en/spolecnost/o-nas/
    ("raw-1e52933c52e7904c","소 엘아이비씨에이치에이브이와이"): ("sor","CZ","SOR","SOR Libchavy"), # 33 unresolved observations, audit 16020841562
    # https://www.polaris.com/en-us/history-timeline/
    ("raw-eaa6a0410f2c7a8d","비크터이"): ("victory","US","빅토리","Victory Motorcycles"), # 29 unresolved observations, audit 16020841562
    # https://bcsagri.com/en-001/brochures/
    ("raw-791440d02bc52509","비씨에스"): ("bcs","IT","BCS","BCS"), # 28 unresolved observations, audit 16020841562
    # https://wildaxmotorhomes.com/our-story
    ("raw-c82ea388488cc579","더블유아이엘디에이엑스"): ("wildax","GB","와일드액스","WildAx"), # 27 unresolved observations, audit 16020841562
    # https://www.goupil-ev.com/en/about-goupil/our-story
    ("raw-b1b52f8c460e2611","구펄"): ("goupil","FR","구필","Goupil"), # 27 unresolved observations, audit 16020841562
    # https://news.brp.com/news-releases/news-release-details/can-am-marks-50-years-innovation-rebellion-and-legendary/
    ("raw-a09d9ef17896ce12","비아르피"): ("canam","CA","캔암","Can-Am"), # 31 unresolved observations, audit 16020841562
    # https://jamaica.landrover.com/explore-land-rover/range-rover-classic/overview
    ("raw-4cb89186c80c6e8c","레인지로버"): ("landrover","GB","랜드로버","Land Rover"), # 107 unresolved observations, audit 16020841562
    # https://jamaica.landrover.com/explore-land-rover/range-rover-classic/overview
    ("raw-0bb3e7729d2444f4","아르에이엔지이아르오브이이아르"): ("landrover","GB","랜드로버","Land Rover"), # 57 unresolved observations, audit 16020841562
    # https://www.corporate-rapido.com/en/recreational-vehicle_our-brands_pla.phtml
    ("raw-d1584678f7f5d4dd","프라"): ("pla","IT","P.L.A.","P.L.A."), # 78 unresolved source records in audit 16009381036
    # https://www.sec.gov/Archives/edgar/data/1537332/000153733212000001/xslFormDX01/primary_doc.xml
    ("raw-22325904a356bb85","아베러 모터즈"): ("averamotors","US","아베라 모터스","Avera Motors"), # 68 unresolved source records in audit 16009381036
    # https://www.vpoc.info/princess-1100
    ("raw-33644e174f22c212","밴던 프래스"): ("vandenplas","GB","밴덴 플라스","Vanden Plas"), # 34 unresolved source records in audit 16009381036
    # https://www.westernstartrucks.com/company/
    ("raw-849430d9dc105b50","에스턴 스타"): ("westernstar","US","웨스턴 스타","Western Star"), # 42 unresolved source records in audit 16009381036
    # https://americanhistory.si.edu/collections/object/nmah_840282
    ("raw-9e7a5f2c2915628c","에시크스"): ("essex","US","에식스","Essex"), # 32 unresolved source records in audit 16009381036
    # https://dot.report/vehicle/yester-year-auto
    ("raw-47d0c1aa7293ea60","와이이에스티이아르 이 오토"): ("yesteryearauto","US","예스터 이어 오토","Yester Year Auto"), # 192 unresolved rows in audit 16009381036; source model names match
    # https://allcarindex.com/brand/united-states/classic-sports-cars-daytona
    ("raw-ebf649e59ea2d477","크래시크 스포츠 카르즈"): ("classicsportscars","US","클래식 스포츠 카스","Classic Sports Cars"), # 111 unresolved rows in audit 16009381036; source model names match
    # https://www.rte.ie/archives/2024/1013/1469915-tmc-costin-sports-car/
    ("raw-6c7be2224856135d","카스틴 스포츠 카"): ("tmccostin","IE","TMC 코스틴","Costin Sports Car"), # 74 unresolved rows in audit 16009381036; source model names match
    # https://vpic.nhtsa.dot.gov/decoder/Manufacturer/Details/?IsExport=True&id=7217
    ("raw-927ffc5c4f918b40","유케이이와이씨에이치이와이엠에이"): ("ukeycheyma","US","유키체이마","Ukeycheyma"), # 48 unresolved rows in audit 16009381036; source model names match
    # https://silodrome.com/mosler-raptor-prototype/
    ("raw-7b7f30e7e9994e6e","마서러"): ("mosler","US","모슬러","Mosler Automotive"), # 38 unresolved rows in audit 16009381036; source model names match
    # https://www.man.eu/corporate/en/about-man/history/history.html
    ("raw-29cd619067dc7152","엔이오피엘에이엔"): ("neoplan","DE","네오플란","NEOPLAN"), # 110 unresolved rows in audit 16009381036, source model samples reviewed
    # https://www.dfsk.com/
    ("raw-133f3ece43ecca1c","디에프에스케이"): ("dfsk","CN","DFSK","DFSK"), # 95 unresolved rows in audit 16009381036, source model samples reviewed
    # https://www.schaeffer.de/en/agriculture/products/
    ("raw-bbac58432bb47d4d","세퍼"): ("schaeffer","DE","셰퍼","Schäffer"), # 66 unresolved rows in audit 16009381036, source model samples reviewed
    # https://www.aixam.com/en/french-brand/history/mega-by-aixam
    ("raw-4228bcdf50c6e348","메거"): ("mega","FR","메가","MEGA"), # 52 unresolved rows in audit 16009381036, source model samples reviewed
    # https://vpic.nhtsa.dot.gov/mid/manufacturer/details/13992
    ("raw-512423cb3a4857a3","카르머"): ("karma","US","카르마","Karma Automotive"), # 47 unresolved rows in audit 16009381036, source model samples reviewed
    # https://www.shaymodelaclub.com/shay-history
    ("raw-b3163304c82369a3","세이 리프러더크선"): ("shay","US","셰이","Shay Reproduction"), # 74 unresolved rows in audit 16009381036, source model samples reviewed
    # https://www.smcptv.com/about_en/
    ("raw-b86c9d332f80d68a","에스엠씨"): ("smc","TW","SMC","Standard Motor Corporation"), # 60 unresolved rows in audit 16009381036, source model samples reviewed
    # https://ilusioncaravaning.com/en/company/about-us/
    ("raw-2b2ac6fcd7b317f1","아이엘유에스아이오엔"): ("ilusion","ES","일루시온","Ilusion"), # 34 unresolved rows in audit 16009381036, source model samples reviewed
    # https://eshp.aeontek-motor.com.tw/static/web/f_foot_en.html
    ("raw-4bb2020125bdf50c","에이이오엔"): ("aeon","TW","에이온","AEON"), # 33 unresolved rows in audit 16009381036, source model samples reviewed
    # https://vpic.nhtsa.dot.gov/decoder/Manufacturer/Details/1570
    ("raw-55a065dc146bbcf1","에스케이와이티이에이엠"): ("skyteam","CN","스카이팀","Skyteam"), # 33 unresolved rows in audit 16009381036, source model samples reviewed
    # https://www.mash-motors.fr/page/27-mash-motors
    ("raw-411e48bf85c7cd8a","매시"): ("mash","FR","매시","Mash Motorcycles"), # 31 unresolved rows in audit 16009381036, source model samples reviewed
    # https://www.rubag.ch/en/brands/rubag
    ("raw-42cc7e1105bebc28","아르유비에이지"): ("rubag","CH","루바크","RUBAG"), # 29 unresolved rows in audit 16009381036, source model samples reviewed
    # https://www.boschung.com/en/company/
    ("raw-42e113e2ed78c549","비오에스씨에이치유엔지"): ("boschung","CH","보슝","Boschung"), # 29 unresolved rows in audit 16009381036, source model samples reviewed
    # https://bravia-mobil.com/
    ("raw-d3871ef252a9316e","비아르에이브이아이에이"): ("bravia","SI","브라비아","Bravia Mobil"), # 31 unresolved rows in audit 16009381036, source model samples reviewed
    # https://www.sec.gov/Archives/edgar/data/1141263/000114420411045786/v231784_10ka.htm
    ("raw-c2f83dd94c2c2816","이브이 이너베이선즈"): ("evinnovations","US","EV 이노베이션스","EV Innovations"), # 162 unresolved source records, audit 16007686480
    # https://allcarindex.com/brand/united-states/fortunesport
    ("raw-3642d4adf53e3868","에프오아르티유엔이에스피오아르티 브이이에스"): ("fortunesport","US","포춘스포트","FortuneSport VES"), # 70 unresolved source records, audit 16007686480
    # https://www.allcarindex.com/brand/united-states/c-r-cheetah
    ("raw-2823ea1f91ebf0b9","씨 - 아르 치터 레이스 카르즈"): ("crcheetah","US","C-R 치타","C-R Cheetah Race Cars"), # 68 unresolved source records, audit 16007686480
    # https://vintranslate.com/make/international/
    ("raw-d66edb7d5d9a3c45","지유엘엘더블유아이엔지 인터내서널 모터즈,."): ("gullwinginternational","US","걸윙 인터내셔널 모터스","Gullwing International Motors"), # 60 unresolved source records, audit 16007686480
    # https://panoz.com/about/
    ("raw-eb295fa7009478a6","패나즈"): ("panoz","US","파노즈","Panoz"), # 36 unresolved source records, audit 16007686480
    # https://panoz.com/about/
    ("raw-d66fd6b43c1f0df1","패나즈 오토 디베러프먼트"): ("panoz","US","파노즈","Panoz Auto Development"), # 8 unresolved source records, audit 16007686480
    # https://group.tym.world/en/about-tym
    ("raw-3867fcfa57fe6874","티와이엠"): ("tym","KR","TYM","TYM"), # 17 unresolved source records, audit 16007686480
    # https://motomorini.eu/brand-history/
    ("raw-5dfd94558dafc29e","모토 모리니"): ("motomorini","IT","모토 모리니","Moto Morini"), # 19 unresolved source records, audit 16007686480
    # https://www.arielmotor.co.uk/our-history/
    ("raw-0a2e4da8f53ff496","에리얼"): ("ariel","GB","아리엘","Ariel"), # 21 unresolved source records, audit 16007686480
    # https://www.king-long.com/col5/list
    ("raw-382bd0bce89a003f","킹 롱 지에이먼"): ("kinglong","CN","킹롱","Xiamen King Long"), # 16 unresolved source records, audit 16007686480
    # https://www.king-long.com/col5/list
    ("raw-930971313833440f","킹 롱"): ("kinglong","CN","킹롱","King Long"), # 7 unresolved source records, audit 16007686480
    # https://www.hess-ag.ch/contact/hess-france.html?L=2
    ("raw-a9dc1f59aa334ab1","헤스"): ("hess","CH","헤스","HESS"), # 14 unresolved source records, audit 16007686480
    # https://www.audi.com/en/company-history-17227
    ("raw-db8e99671d11c86e","호르히"): ("horch","DE","호르히","Horch"), # 7 unresolved source records, audit 16007686480
    # https://www.renault-trucks.com/en/about-us
    ("raw-e2b7db718126b827","르노트럭"): ("renaulttrucks","FR","르노 트럭","Renault Trucks"), # 7 unresolved source records, audit 16007686480
    # https://www.aion.com.cn/show/about_us
    ("raw-f40748791594188d","지에이씨 에이아이오엔"): ("aion","CN","아이온","GAC Aion"), # 8 unresolved source records, audit 16007686480
    # https://www.aion.com.cn/show/about_us
    ("raw-3328d7b980873bb4","에이아이오엔"): ("aion","CN","아이온","Aion"), # 7 unresolved source records, audit 16007686480
    # Exact alias in the audited source inventory of a known marque, with conflicting model evidence preserved.
    ("raw-677dd45f2cf33285","히노 자동차"): ("hino","JP","히노","Hino Motors"), # 9 unresolved source records, audit 16007686480
    # Exact alias in the audited source inventory of a known marque, with conflicting model evidence preserved.
    ("raw-b2024e2892439254","지리 자동차"): ("geely","CN","지리","Geely Auto"), # 9 unresolved source records, audit 16007686480
    # Exact alias in the audited source inventory of a known marque, with conflicting model evidence preserved.
    ("raw-e87611de4b51aedb","지네타 카스"): ("ginetta","GB","지네타","Ginetta Cars"), # 9 unresolved source records, audit 16007686480
    # Exact alias in the audited source inventory of a known marque, with conflicting model evidence preserved.
    ("raw-f749050ef0cc2bd5","모르건 모터"): ("morgan","GB","모건","Morgan Motor"), # 9 unresolved source records, audit 16007686480
    # Exact alias in the audited source inventory of a known marque, with conflicting model evidence preserved.
    ("raw-74cb3b275cda721b","드 토마소"): ("detomaso","IT","데 토마소","De Tomaso"), # 8 unresolved source records, audit 16007686480
    # Exact alias in the audited source inventory of a known marque, with conflicting model evidence preserved.
    ("raw-b50cb59f83399fbf","매트러 스포츠"): ("matra","FR","마트라","Matra Sports"), # 8 unresolved source records, audit 16007686480
    # Exact alias in the audited source inventory of a known marque, with conflicting model evidence preserved.
    ("raw-e0665997f88ecf93","스파이커 자동차"): ("spyker","NL","스파이커","Spyker Cars"), # 8 unresolved source records, audit 16007686480
    # Exact alias in the audited source inventory of a known marque, with conflicting model evidence preserved.
    ("raw-0810f3a21d51a433","재그아 카르즈 리미티드"): ("jaguar","GB","재규어","Jaguar Cars Limited"), # 7 unresolved source records, audit 16007686480
    # Exact alias in the audited source inventory of a known marque, with conflicting model evidence preserved.
    ("raw-36a038a361df0d5b","맥 트럭"): ("mack","US","맥","Mack Trucks"), # 7 unresolved source records, audit 16007686480
    # Exact alias in the audited source inventory of a known marque, with conflicting model evidence preserved.
    ("raw-2e1e3cc182ac7e22","이아르아이비에이"): ("eriba","DE","에리바","Eriba"), # 7 unresolved source records, audit 16007686480
    # Exact alias in the audited source inventory of a known marque, with conflicting model evidence preserved.
    ("raw-a1c4cddf8882c1e8","노블 오토모티브"): ("noble","GB","노블","Noble Automotive"), # 7 unresolved source records, audit 16007686480
    # Exact alias in the audited source inventory of a known marque, with conflicting model evidence preserved.
    ("raw-efdca1557062105b","더블유이에스티에프에이엘아이에이 모벌"): ("westfalia","DE","베스트팔리아","Westfalia Mobil"), # 7 unresolved source records, audit 16007686480
    # Exact alias in the audited source inventory of a known marque, with conflicting model evidence preserved.
    ("raw-7a507006938fc4fa","에이유티오씨에이아르에이브이에이엔에스 아르아이엠오아르 에스. 피. 에이"): ("rimor","IT","리모르","Autocaravans Rimor"), # 9 unresolved source records, audit 16007686480
    # Exact alias in the audited source inventory of a known marque, with conflicting model evidence preserved.
    ("raw-b19147eec1b71271","레일랜드 모터스"): ("leyland","GB","레이랜드","Leyland Motors"), # 10 unresolved source records, audit 16007686480
    # Exact alias in the audited source inventory of a known marque, with conflicting model evidence preserved.
    ("raw-a8b81eeb64dee4ce","어메러컨 모터즈"): ("amc","US","AMC","American Motors"), # 10 unresolved source records, audit 16007686480
    # Exact alias in the audited source inventory of a known marque, with conflicting model evidence preserved.
    ("raw-6d03edb9699b5f0e","칸코르드 아르이아이에스이엠오비아이엘이"): ("concorde","DE","콩코르데","Concorde Reisemobile"), # 8 unresolved source records, audit 16007686480
    # Exact alias in the audited source inventory of a known marque, with conflicting model evidence preserved.
    ("raw-065390407ff23164","티에이치 ! 엔케이"): ("think","NO","씽크","TH!NK"), # 22 unresolved source records, audit 16007686480
    # Exact alias in the audited source inventory of a known marque, with conflicting model evidence preserved.
    ("raw-02e26bb786ae0c9e","씨아이 엠오티오아르에이치오엠이"): ("ci","IT","씨아이","CI Motorhome"), # 10 unresolved source records, audit 16007686480
    # Exact alias in the audited source inventory of a known marque, with conflicting model evidence preserved.
    ("raw-f1c1a40baf83c60c","이소타 프라스키니"): ("isottafraschini","IT","이소타 프라스키니","Isotta Fraschini"), # 8 unresolved source records, audit 16007686480
    # Exact alias in the audited source inventory of a known marque, with conflicting model evidence preserved.
    ("raw-a615f932e8e6218f","데니스 스페서러스트 비히컬즈"): ("dennis","GB","데니스","Dennis Specialist Vehicles"), # 10 unresolved source records, audit 16007686480
    # Exact alias of a pre-existing catalog brand; audited maker inventory 16007541499.
    ("raw-611c366a71c5a514","에크스캐러버"): ("excalibur","US","엑스칼리버","Excalibur"), # 35 unresolved source records
    # Exact alias of a pre-existing catalog brand; audited maker inventory 16007541499.
    ("raw-4d3beba4cd26927c","체리 자동차"): ("chery","CN","체리","Chery Automobile"), # 29 unresolved source records
    # Exact alias of a pre-existing catalog brand; audited maker inventory 16007541499.
    ("raw-22479da13c6afc24","만리장성 자동차"): ("greatwall","CN","그레이트월","Great Wall Motor"), # 26 unresolved source records
    # Exact alias of a pre-existing catalog brand; audited maker inventory 16007541499.
    ("raw-4945685e9d2cf329","둥펑 자동차"): ("dongfeng","CN","둥펑","Dongfeng Motor"), # 21 unresolved source records
    # Exact alias of a pre-existing catalog brand; audited maker inventory 16007541499.
    ("raw-e688cf7414fb701c","엠지"): ("mg","GB","MG","MG"), # 20 unresolved source records
    # Exact alias of a pre-existing catalog brand; audited maker inventory 16007541499.
    ("raw-635479629550aeac","브리스톨 자동차"): ("bristol","GB","브리스틀","Bristol Cars"), # 19 unresolved source records
    # Exact alias of a pre-existing catalog brand; audited maker inventory 16007541499.
    ("raw-29de7b7b6250f0ac","에프에스오 카르즈"): ("fso","PL","FSO","FSO Cars"), # 18 unresolved source records
    # Exact alias of a pre-existing catalog brand; audited maker inventory 16007541499.
    ("raw-bb4088e913075762","알비스 카 언드 엔저니링"): ("alvis","GB","알비스","Alvis Car and Engineering"), # 18 unresolved source records
    # Exact alias of a pre-existing catalog brand; audited maker inventory 16007541499.
    ("raw-2254fb7bb4f8147c","아우토 유니언"): ("autounion","DE","아우토 유니온","Auto Union"), # 15 unresolved source records
    # Exact alias of a pre-existing catalog brand; audited maker inventory 16007541499.
    ("raw-3da9f24cd3dca04f","비유아르에스티엔이아르 에스. 에이."): ("buerstner","DE","뷔르스트너","Bürstner"), # 15 unresolved source records
    # Exact alias of a pre-existing catalog brand; audited maker inventory 16007541499.
    ("raw-7ff1e536dfc3534e","디소토"): ("desoto","US","드소토","DeSoto"), # 15 unresolved source records
    # Exact alias of a pre-existing catalog brand; audited maker inventory 16007541499.
    ("raw-f0bb3f151e60e7f0","엠오비아이엘브이이티티에이 디자인"): ("mobilvetta","IT","모빌베타","Mobilvetta Design"), # 17 unresolved source records
    # Exact alias of a pre-existing catalog brand; audited maker inventory 16007541499.
    ("raw-1f4ae04738c55573","선라이트"): ("sunlight","DE","선라이트","Sunlight"), # 16 unresolved source records
    # Exact alias of a pre-existing catalog brand; audited maker inventory 16007541499.
    ("raw-976c2c530504e8ce","앤토니오 씨에이아르아르에이아르오"): ("antoniocarraro","IT","안토니오 카라로","Antonio Carraro"), # 12 unresolved source records
    # Exact alias of a pre-existing catalog brand; audited maker inventory 16007541499.
    ("raw-9856a3df101ae8a1","빈패스트"): ("vinfast","VN","빈패스트","VinFast"), # 12 unresolved source records
    # Exact alias of a pre-existing catalog brand; audited maker inventory 16007541499.
    ("raw-bdc5ebee6726a4fc","케이에이비이"): ("kabe","SE","카베","KABE"), # 12 unresolved source records
    # Exact alias of a pre-existing catalog brand; audited maker inventory 16007541499.
    ("raw-d6537a485b336305","보그바르트"): ("borgward","DE","보르크바르트","Borgward"), # 12 unresolved source records
    # Exact alias of a pre-existing catalog brand; audited maker inventory 16007541499.
    ("raw-ee9520c8f0052ce5","허드슨 모터 카 컴퍼니"): ("hudson","US","허드슨","Hudson Motor Car Company"), # 12 unresolved source records
    # Exact alias of a pre-existing catalog brand; audited maker inventory 16007541499.
    ("raw-7d57365a8cf7d6a8","포톤 자동차"): ("foton","CN","포톤","Foton Motor"), # 11 unresolved source records
    # Exact alias of a pre-existing catalog brand; audited maker inventory 16007541499.
    ("raw-ee59438e83dfc12a","알피느"): ("alpine","FR","알핀","Alpine"), # 11 unresolved source records
    # Exact alias of a pre-existing catalog brand; audited maker inventory 16007541499.
    ("raw-dc3fb3e2617d8956","로터스 자동차"): ("lotus","GB","로터스","Lotus Cars"), # 13 unresolved source records
    # Exact alias of a pre-existing catalog brand; audited maker inventory 16007541499.
    ("raw-dc8a64dc6e2f6611","시수 아우토"): ("sisu","FI","시수","Sisu Auto"), # 14 unresolved source records
    # Exact alias of a pre-existing catalog brand; audited maker inventory 16007541499.
    ("raw-c1d568c964353209","재그아 카르즈"): ("jaguar","GB","재규어","Jaguar Cars"), # 27 unresolved source records
    # https://www.solarisbus.com/en/about-us/company-profile
    ("raw-07a3a5b67ca848c9","솔라리스 버스 & 코치"): ("solaris","PL","솔라리스","Solaris Bus & Coach"), # 21 unresolved source records
    # https://autosan.pl/en/about-us/history/
    ("raw-d80bf7f1ba088654","에이유티오에스에이엔"): ("autosan","PL","아우토산","Autosan"), # 26 unresolved source records
    # https://www.ivecobus.com/france/Environnement-Heuliez/La-Marque
    ("raw-23dd5c91e5fb103b","율리에즈 버스"): ("heuliez","FR","윌리에즈 버스","Heuliez Bus"), # 21 unresolved source records
    # https://www.daimlertruck.com/en/newsroom/pressrelease/change-of-name-evobus-becomes-daimler-buses-the-company-will-benefit-from-brand-awareness-in-the-future-52268434
    ("raw-45c69230bbcc3168","이보버스"): ("evobus","DE","에보버스","EvoBus"), # 43 unresolved source records
    # https://italjet.com/pages/italjet-history
    ("raw-801bb210fd46a0b5","아이티에이엘제이이티"): ("italjet","IT","이탈제트","Italjet"), # 24 unresolved source records
    # https://www.merlo.com/ita/it/azienda/storia/
    ("raw-64112d4f52788ff3","메르로"): ("merlo","IT","메를로","Merlo"), # 23 unresolved source records
    # https://www.manitou.com/en-US/manitou-group
    ("raw-1bec2cd8f49ff3a7","엠에이엔아이티오유"): ("manitou","FR","마니투","Manitou"), # 18 unresolved source records
    # https://www.tadano.com/japan/company/
    ("raw-7122739ddfa1fff4","티에이디에이엔오"): ("tadano","JP","타다노","Tadano"), # 18 unresolved source records
    # https://ineosgrenadier.com/en/na/our-story
    ("raw-a9421c9c9b414658","아이엔이오에스"): ("ineos","GB","이네오스","INEOS"), # 22 unresolved source records
    # https://ineosgrenadier.com/en/na/our-story
    ("raw-de43346531a47b31","아이엔이오에스 오터모티브"): ("ineos","GB","이네오스","INEOS Automotive"), # 14 unresolved source records
    # Exact alias of a pre-existing catalog brand; audited maker inventory 16007541499.
    ("raw-28ec55260228ae2e","타이안 골던 비"): ("tgb","TW","TGB","Taiwan Golden Bee"), # 20 unresolved source records
    # https://www.knaustabbert.de/en/company/
    ("raw-89cdd4a4b6331aed","노즈 태버트"): ("knaustabbert","DE","크나우스 태버트","Knaus Tabbert"), # 89 unresolved source rows in audit artifact 16007541499
    # https://www.wirtgen-group.com/en-us/company/hamm/about-us/
    ("raw-49cca9685b4aa4f8","햄"): ("hamm","DE","함","HAMM"), # 37 unresolved source rows in audit artifact 16007541499
    # https://trigano.com/en/brand/our-activities/motorhome/caravans-international/
    ("raw-9638cac8e6cdfa86","캐러밴즈 아이엔티이아르엔에이티. 스파"): ("ci","IT","씨아이","Caravans International","CI"), # 49 unresolved source rows in audit artifact 16007541499
    # https://www.corporate-rapido.com/en/recreational-vehicle_our-brands_dreamer.phtml
    ("raw-2d354a2fb4066717","드리머"): ("dreamer","FR","드리머","Dreamer"), # 38 unresolved source rows in audit artifact 16007541499
    # https://www.corporate-rapido.com/en/recreational-vehicle_our-brands_pla.phtml
    ("raw-76ae5967d24ea17a","피. 엘. 에이."): ("pla","IT","P.L.A.","P.L.A."), # 36 unresolved source rows in audit artifact 16007541499
    # https://www.brp.com/en/our-company/about-us.html
    ("raw-942c013fadacd542","스키 - 두"): ("skidoo","CA","스키두","Ski-Doo"), # 35 unresolved source rows in audit artifact 16007541499
    # https://www.alexander-dennis.com/company/about-us/
    ("raw-7965a665163253a1","데니스"): ("dennis","GB","데니스","Dennis"), # 35 unresolved source rows in audit artifact 16007541499
    ('raw-526f000365a04c1c','창안 자동차'): ('changan','CN','창안','Changan Automobile','Changan'),
    ('raw-6fc7cb2f75b7ccc8','브이아이엔에프에이에스티'): ('vinfast','VN','빈패스트','VinFast'),
    ('raw-3c8e2f0da6f74d51','스튜더베이커'): ('studebaker','US','스터드베이커','Studebaker'),
    ('raw-4ce3126c8f2a967e','브루 버드'): ('bluebird','US','블루버드','Blue Bird Corporation','Blue Bird'),
    ('raw-82ccd7203184cd2c','와이유티오엔지'): ('yutong','CN','위통','Zhengzhou Yutong','Yutong'),
    ('raw-ec465d20c0fe3c94','네오플랜'): ('neoplan','DE','네오플란','NEOPLAN'),
    # Exact spellings in the maker inventory; acquisition does not turn
    # historic Van Hool vehicles into VDL models.
    # https://www.vdlvanhool.com/en/about-vdl-van-hool/history
    # https://vpic.nhtsa.dot.gov/mid/manufacturer/details/16928
    # https://retromobile.com/en/exhibitions-events/exhibitors-list/exhibitor/SECMA-PERFORMANCE
    # https://www.slam.org/read-watch-listen/roaring-automobile-details/
    ('raw-3c06e8108be4c270','반호르'): ('vanhool','BE','반호울','Van Hool'),
    ('raw-8b577a2e965d44cc','밴 에이치오오엘'): ('vanhool','BE','반호울','Van Hool'),
    ('raw-cc6b2aa36b7259c1','에스씨유디이아르아이에이 캐머언 그리컨하우스 (에스씨지)'): ('scuderiacameronglickenhaus','US','스쿠데리아 캐머런 글리켄하우스','Scuderia Cameron Glickenhaus','Glickenhaus','SCG'),
    ('raw-cb24f39b63ac23e1','에스이씨엠에이'): ('secma','FR','SECMA','SECMA'),
    ('raw-ed9f7cea3844678c','들라이예'): ('delahaye','FR','들라에','Delahaye'),
    # 2026-12-07: exact key + source label from completed audit 47687644152.
    # Do not assign these brands to custom-build or composite converter labels.
    # https://www.deere.com/en-us/our-company/locations
    # https://global.yamaha-motor.com/about/overview/
    # https://www.harley-davidson.com/us/en/about-us/careers/locations.html
    # https://www.piaggiogroup.com/en/group/history
    # https://www.jcb.com/en-GB/explore/insight/our-story/
    # https://www.caterpillar.com/en/news/caterpillar-faq.html
    # https://www.ducati.com/ww/en/company/who-we-are
    # https://www.fendt.com/int/about-us/facts-and-figures/
    # https://www.claas.com/en-us/about-claas/history-light
    # https://www.kymco.com/about
    # https://www.valtra.com/int/en/about-valtra.html
    ('raw-9d9274852172224e','잔 디'): ('johndeere','US','존디어','John Deere'),
    ('raw-62a56a64c1489fbe','아마하'): ('yamaha','JP','야마하','Yamaha Motor','Yamaha'),
    ('raw-1a4f9f164d6cc5c2','하르리 - 데이비드선'): ('harleydavidson','US','할리데이비슨','Harley-Davidson','Harley Davidson'),
    ('raw-a3bb81bbc20cff07','피아이에이지지아이오'): ('piaggio','IT','피아지오','Piaggio'),
    ('raw-85b48092d9562b0b','제이씨비'): ('jcb','GB','JCB','JCB'),
    ('raw-4645224745e876cb','캐터피러'): ('caterpillar','US','캐터필러','Caterpillar'),
    ('raw-6b5c94fc2e2e7339','디유씨에이티아이'): ('ducati','IT','두카티','Ducati'),
    ('raw-11f4dd67e06a1543','펜트'): ('fendt','DE','펜트','Fendt'),
    ('raw-8f0d50589fefd2cc','씨엘에이에이에스'): ('claas','DE','클라스','CLAAS'),
    ('raw-88a0a7c395dc1634','케이와이엠씨오'): ('kymco','TW','킴코','KYMCO'),
    ('raw-d695f7c42f7ac91c','브이에이엘티아르에이'): ('valtra','FI','발트라','Valtra'),
    # 2026-12-07: exact maker field pairs from audit 47687644152.
    # https://www.deutz-fahr.com/en-eu/brand-history
    # https://www.same-tractors.com/en-eu/history
    # https://career.ktm.com/en/living-in-austria/
    # https://press.piaggiogroup.com/en_EN/post/show/146743/the-history-of-aprilia.html
    # https://www.komatsu.jp/en/aboutus/profile
    # https://www.piaggiogroup.com/en/group/profile
    # https://www.indianmotorcycle.com/en-us/about/
    ("raw-2349869694bd2948","도이트스 - 파"): ("deutzfahr","DE","도이츠파","Deutz-Fahr","Deutz Fahr"),  # 325 source rows in audit
    ("raw-ff3390557335ba88","세임"): ("same","IT","SAME","SAME"),  # 217 source rows in audit
    ("raw-ea9f632950e37525","케이티엠"): ("ktm","AT","KTM","KTM"),  # 173 source rows in audit
    ("raw-804f6561c659ceb3","에이피아르아이엘아이에이"): ("aprilia","IT","아프릴리아","Aprilia"),  # 111 source rows in audit
    ("raw-7eceb604abc58ac8","코마트수"): ("komatsu","JP","고마쓰","Komatsu"),  # 95 source rows in audit
    ("raw-adb4654a8477635e","모토 구트시"): ("motoguzzi","IT","모토구찌","Moto Guzzi"),  # 92 source rows in audit
    ("raw-d3dc20aa0f3d4996","인디언"): ("indian","US","인디언 모터사이클","Indian Motorcycle","Indian"),  # 83 source rows in audit
    # https://dfwcarandtoymuseum.com/directory-cars/listing/clenet-roadster-1979/
    ("raw-5911c9f2cef77884","씨엘이엔이티"): ("clenet","US","클레네","Clénet"),  # 127 unresolved observations in completed audit
    # https://www.itineo.com/en/
    ("raw-ac5c12999d8eaad9","아이티아이엔이오"): ("itineo","FR","이티네오","Itineo"),  # 116 unresolved observations in completed audit
    # https://www.sec.gov/Archives/edgar/data/1720250/000121390026048312/R8.htm
    ("raw-33f9aeab7b5518f1","케이에이엔디아이"): ("kandi","CN","칸디","Kandi"),  # 99 unresolved observations in completed audit
    # https://www.bomag.com/ww-en/about/about-bomag/history/
    ("raw-10effe8eee8462bc","보매그"): ("bomag","DE","보막","BOMAG"),  # 71 unresolved observations in completed audit
    # https://www.cfmoto.com/introduction
    ("raw-e60d3d79275f09f8","씨에프 모토"): ("cfmoto","CN","CFMOTO","CFMOTO"),  # 69 unresolved observations in completed audit
    # https://www.cfmoto.com/introduction
    ("raw-af153799e5e7fb4f","씨에프엠오티오"): ("cfmoto","CN","CFMOTO","CFMOTO"),  # 38 unresolved observations in completed audit
    # https://www.mvagusta.com/history
    ("raw-2671051176259524","엠브이 에이지유에스티에이"): ("mvagusta","IT","MV 아구스타","MV Agusta"),  # 68 unresolved observations in completed audit
    # https://www.rimor.it/%2Ade/en/about/chi-siamo
    ("raw-07162b0df1dbcf05","아르아이엠오아르 에스. 피. 에이."): ("rimor","IT","리모르","Rimor"),  # 61 unresolved observations in completed audit
    # https://www.zetor.com/about-company
    ("raw-0ad92be303dc4353","지이티오아르"): ("zetor","CZ","제토르","Zetor"),  # 36 unresolved observations in completed audit
    # https://www.audi.com/en/company-history-17227
    ("raw-cb9a92e9fb5b1417","엔에스유 모토렌베르케"): ("nsu","DE","NSU","NSU Motorenwerke"),  # 43 unresolved observations in completed audit
    # https://www.ligier.fr/ligier-group/qui-sommes-nous/
    ("raw-4f07069e110bdc2c","엘아이지아이이아르"): ("ligier","FR","리지에","Ligier"),  # 28 unresolved observations in completed audit
    # https://www.frankia.com/en/frankia
    ("raw-4cc8840775bef7a4","에프아르에이엔케이아이에이"): ("frankia","DE","프랑키아","Frankia"),  # 54 unresolved observations in completed audit
    # https://www.britishmotormuseum.co.uk/online-collections/details-page?row_id=76417800480
    ("raw-37fa9439e4529893","울슬리 자동차"): ("wolseley","GB","울슬리","Wolseley Motors"),  # 27 unresolved observations in completed audit
    # https://media.alpinecars.com/alpine-passion-through-the-years-at-retromobile/?lang=eng
    ("raw-08ae432d561735e7","앨파인 - 러노"): ("alpine","FR","알핀","Alpine-Renault"),  # 93 unresolved observations in completed audit
    # https://jelcz.com.pl/en/about-us/
    ("raw-ae20014aceb9ed68","제이이엘씨지"): ("jelcz","PL","옐치","Jelcz"),  # 54 unresolved observations in completed audit
    # https://www.britishtransportationmuseum.org/automotive-collection-1/1967-daimler-sovereign
    ("raw-c2d09babae460484","다임러 컴퍼니"): ("daimler","GB","다임러","Daimler Company"),  # 24 unresolved observations in completed audit
    # https://www.excaliburclassics.com/the-excalibur-story/
    ("raw-d7a5ae40ea2b64eb","에크스캐러버 오터모빌"): ("excalibur","US","엑스칼리버","Excalibur Automobile"),  # 148 unresolved observations
    # https://www.nhtsa.gov/interpretations/nht93-236
    ("raw-d8fe5e2a0ddbf296","에스오엘이씨티아르아이에이"): ("solectria","US","솔렉트리아","Solectria"),  # 89 unresolved observations
    # https://www.levc.com/company/history/
    ("raw-a7fe4eefeb3ac35d","씨에이아르비오디아이이에스"): ("carbodies","GB","카바디스","Carbodies"),  # 67 unresolved observations
    # https://www.tgb.com.tw/about-us
    ("raw-3eda7e910878f07d","티지비"): ("tgb","TW","TGB","Taiwan Golden Bee"),  # 49 unresolved observations
    # https://www.ffve.org/carte/ancienne-usine-lorraine-dietrich
    ("raw-fbbf4694bbe2cd13","러에인 - 디트리크"): ("lorrainedietrich","FR","로렌 디트리히","Lorraine-Dietrich"),  # 62 unresolved observations
    # https://timdutton.com/history/
    ("raw-ca2e845a3726a20d","더턴"): ("dutton","GB","더튼","Dutton"),  # 73 unresolved observations
    # https://www.pilgrimv8.co.uk/history/
    ("raw-d08e1391c6e434d9","필그럼"): ("pilgrim","GB","필그림","Pilgrim"),  # 85 unresolved observations
    # https://trigano.com/en/brand/our-activities/motorhome/font-vendome/
    ("raw-09f1535998dfa5a3","판트 벤돔"): ("fontvendome","FR","퐁 방돔","Font Vendôme"),  # 50 unresolved observations
    # https://www.mclouis.com/mclouis/
    ("raw-83398eb07ed2d34a","엠씨 루이스 스파"): ("mclouis","IT","맥루이스","McLouis"),  # 54 unresolved observations
    # https://www.erwinhymergroup.com/de/marken/etrusco
    ("raw-8e73c01cb4889336","이티아르유에스씨오"): ("etrusco","DE","에트루스코","Etrusco"),  # 119 unresolved observations
    # https://www.theautochannel.com/news/2005/12/19/182828.html
    ("raw-4444f5fbe284b145","에이치에이엔오엠에이지 - 헨설"): ("hanomaghenschel","DE","하노마크 헨셸","Hanomag-Henschel"),  # 118 unresolved observations in audit 47690226289
    # https://www.lastrada-mobile.de/en/fahrzeuge/
    ("raw-ea2641a919ef134f","엘에이 스트라더"): ("lastrada","DE","라 스트라다","la strada"),  # 77 unresolved observations in audit 47690226289
    # https://www.husqvarna-motorcycles.com/en-se/the-brand.html
    ("raw-285575ecd60fb707","에이치유에스큐브이에이아르엔에이"): ("husqvarna","SE","허스크바나","Husqvarna"),  # 69 unresolved observations in audit 47690226289
    # https://www.tractordata.com/farm-tractors/tractor-brands/holder/holder-tractors.html
    ("raw-ff17c071b4bcac97","홀더"): ("holder","DE","홀더","Holder"),  # 64 unresolved observations in audit 47690226289
    # https://www.giottiline.com/en/who-we-are/
    ("raw-4686e6c9cfcad113","지아이오티티아이엘아이엔이"): ("giottiline","IT","조틸리네","Giottiline"),  # 62 unresolved observations in audit 47690226289
    # https://www.antoniocarraro.it/en/company/about-us
    ("raw-dbb5b0c1e5f031e1","씨에이아르아르에이아르오 에이"): ("antoniocarraro","IT","안토니오 카라로","Antonio Carraro"),  # 59 unresolved observations in audit 47690226289
    # https://www.kramer-online.com/europe/products/wheel-loaders
    ("raw-8ddc01607591fda6","크레이머"): ("kramer","DE","크라머","Kramer"),  # 58 unresolved observations in audit 47690226289
    # https://www.vdlbuscoach.com/en/about-us
    ("raw-267cd333ac09cdd1","브이디엘"): ("vdl","NL","VDL","VDL"),  # 54 unresolved observations in audit 47690226289
    # https://www.nationaltransporttrust.org.uk/news/aec-centenary
    ("raw-be08587e7b3fb387","에이이씨"): ("aec","GB","AEC","AEC"),  # 49 unresolved observations in audit 47690226289
    # https://trucksplanet.com/bremach/
    ("raw-5f50340620f384f1","비아르이엠에이씨에이치"): ("bremach","IT","브레마크","Bremach"),  # 48 unresolved observations in audit 47690226289
    # https://www.informa.es/directorio-empresas/Empresa_CARAVANAS-MONCAYO.html
    ("raw-53526293ab22b14f","몬케이오"): ("moncayo","ES","몬카요","Moncayo"),  # 106 unresolved observations in audit 47690226289
    # https://www.fleurette-constructeur.fr/en/our-story/
    ("raw-225d30a6de17bdaf","프러에트"): ("fleurette","FR","플뢰레트","Fleurette"),  # 77 unresolved observations in audit 47690226289
    # https://www.reform.at/en/company/timeline
    ("raw-9f9284ef375d1d1a","러포름"): ("reform","AT","레폼","Reform"),  # 76 unresolved observations in audit 47690226289
    # https://www.linde-mh.com/en/About-us/Company/
    ("raw-ff545e913dd67beb","린드"): ("linde","DE","린데","Linde"),  # 56 unresolved observations in audit 47690226289
    # https://www.ivecocr.cz/en/article/company-history.html
    ("raw-a7c412f0ade43318","케이에이아르오에스에이"): ("karosa","CZ","카로사","Karosa"),  # 43 unresolved observations in audit 47690226289
    # https://www.atv-linhai.com/about-us/
    ("raw-c12fe1ffb4a36f14","엘아이엔에이치에이아이"): ("linhai","CN","린하이","LINHAI"),  # 41 unresolved observations in audit 47690226289
    # https://www.gov.uk/government/news/transport-secretary-visits-leading-manufacturers-in-northern-ireland
    ("raw-77eb2f0249441244","더블유아르아이지에이치티비유에스"): ("wrightbus","GB","라이트버스","Wrightbus"),  # 40 unresolved observations in audit 47690226289
    # https://www.solarisbus.com/en/about-us/company-profile
    ("raw-61e7dd89e27a062c","소레리스"): ("solaris","PL","솔라리스","Solaris"),  # 39 unresolved observations in audit 47690226289
    # https://global.qjmotor.com/about.html
    ("raw-b2c5d36672cfbb92","큐제이엠오티오아르"): ("qjmotor","CN","QJMOTOR","QJMOTOR"),  # 34 unresolved observations in audit 47690226289
    # https://www.historicdetroit.org/buildings/hupp-motor-car-co
    ("raw-23591a4337d3c747","에이치유피엠오비아이엘이"): ("hupmobile","US","허프모빌","Hupmobile"),  # 31 unresolved observations in audit 47690226289
    # https://www.louwmanmuseum.nl/en/collections/art/motobloc-bordeaux
    ("raw-238d20ab49b1f0df","엠오티오비엘오씨"): ("motobloc","FR","모토블로크","Motobloc"),  # 29 unresolved observations in audit 47690226289
    # https://www.rewaco.com/en/about-us/
    ("raw-0de51f0f83796cfc","아르이더블유에이씨오"): ("rewaco","DE","레바코","rewaco"),  # 28 unresolved observations in audit 47690226289
    # https://vpic.nhtsa.dot.gov/decoder/Manufacturer/Details/961
    ("raw-1a6eb144fd23310e","브우얼"): ("buell","US","뷰엘","Buell"),  # 28 unresolved observations in audit 47690226289
    # https://vpic.nhtsa.dot.gov/mid/manufacturer/details/14236
    ("raw-0aae0d5086cfa52f","에스에이치아이엔이아르에이와이"): ("shineray","CN","신레이","Shineray"),  # 28 unresolved observations in audit 47690226289
    # https://www.upi.com/Archives/1987/07/01/Business-TodayNEWLNTraditional-values-are-good-business/7366552110400/
    ("raw-5463b158dd210ec6","크래시크 아르오에이디에스티이아르에스"): ("classicroadsters","US","클래식 로드스터스","Classic Roadsters"),  # 138 unresolved rows in audit 47693303305
    # https://www.aebi-schmidt.com/en/about-us/our-brands/
    ("raw-11350907107c6a3f","에이이비아이"): ("aebi","CH","아에비","Aebi"),  # 58 unresolved rows in audit 47693303305
    # https://whatclassiccar.co.uk/car-manufacturers/robin-hood/
    ("raw-ce80eed02539a26a","라번 후드"): ("robinhood","GB","로빈 후드","Robin Hood Engineering"),  # 47 unresolved rows in audit 47693303305
    # https://whatclassiccar.co.uk/car-manufacturers/dax/
    ("raw-d8f845a76d3da0c4","대크스 코브러"): ("dax","GB","닥스","Dax"),  # 44 unresolved rows in audit 47693303305
    # https://vpic.nhtsa.dot.gov/mid/manufacturer/details/16928
    ("raw-420ad8d435be0660","그리컨하우스"): ("scuderiacameronglickenhaus","US","스쿠데리아 캐머런 글리켄하우스","Glickenhaus"),  # 40 unresolved rows in audit 47693303305
    # https://www.registrostoricobianchi.it/la-bianchi/le-auto/
    ("raw-20deb183fe07521b","비앙키"): ("bianchi","IT","비앙키","Bianchi"),  # 39 unresolved rows in audit 47693303305
    # https://www.polaris.com/en-us/history-timeline/
    ("raw-ab2132d8593afc8e","포레러스"): ("polaris","US","폴라리스","Polaris"),  # 131 unresolved observations in audit 47694505307
    # https://www.thwaitesdumpers.co.uk/company/company-history/
    ("raw-ef6297dcff926fbc","티에이치더블유에이아이티이에스"): ("thwaites","GB","스웨이츠","Thwaites"),  # 66 unresolved observations in audit 47694505307
    # https://www.santanacars.com/en-gb/information/about-santana
    ("raw-84d12a2528c280d5","샌태너"): ("santana","ES","산타나 모터","Santana Motor"),  # 52 unresolved observations in audit 47694505307
    # https://swm-motorcycles.it/company/
    ("raw-4932a17053a94c22","에스더블유엠"): ("swm","IT","SWM","SWM Motorcycles"),  # 40 unresolved observations in audit 47694505307
    # https://www.deutsches-patentamt.de/english/our_office/about_us/history/30yearsofgermanunity/eastbrands/multicar/index.html
    ("raw-481e458f0e421504","엠유엘티아이씨에이아르"): ("multicar","DE","멀티카","Multicar"),  # 34 unresolved observations in audit 47694505307
    # https://static.nhtsa.gov/nhtsa/downloads/MfrMail/ORG9563.pdf
    ("raw-b7c61c80ab26349d","싱크"): ("think","NO","씽크","TH!NK"),  # 29 unresolved observations in audit 47694505307
    # https://www.hako.com/unternehmen/ueber-uns/erfolgsgeschichte
    ("raw-f1e041bcfa0dd184","에이치에이케이오"): ("hako","DE","하코","Hako"),  # 27 unresolved observations in audit 47694505307
    # https://en.deutz.com.cn/company/our-history/milestones
    ("raw-7e536b27cfb84382","엠에이지아이아르유에스 - 도이트스"): ("magirusdeutz","DE","마기루스 도이츠","Magirus-Deutz"),  # 27 unresolved observations in audit 47694505307
    # https://vpic.nhtsa.dot.gov/mid/manufacturer/details/10789
    ("raw-33cb038b47b21312","베크터 에이이아르오엠오티아이브이이"): ("vector","US","벡터","Vector Aeromotive"),  # 37 unresolved observations in audit 47694505307
    # https://www.sec.gov/Archives/edgar/data/846718/000095014408002848/g12561ke10ksb.htm
    ("raw-3fcea32fdb22252f","씨오엔에스유엘아이이아르"): ("consulier","US","콘슐리어","Consulier"),  # 34 unresolved observations in audit 47694505307
    # https://www.allcarindex.com/brand/united-states/mosler-consulier
    ("raw-7a4fcab4883d1489","씨오엔에스유엘아이이아르 지티피"): ("consulier","US","콘슐리어","Consulier GTP"),  # 36 unresolved observations in audit 47694505307
    # https://blog.le-parnass.com/catalogue_pdf/BuiltbyBinz.pdf
    ("raw-50bb17aaaab77f90","빈즈"): ("binz","DE","빈츠","BINZ"),  # 60 unresolved observations in audit 47694505307
    # Exact source fields, audited against maker inventory 47690226289.
    # https://media.cnh.com/ASIA-PACIFIC-English/new-holland-agriculture/nha-history/new-holland-agriculture-history/s/8932d30e-801c-450e-9009-5d6e4a553e54
    ("raw-f88f96e60f4d36ac","누 하런드"): ("newholland","US","뉴홀랜드","New Holland"),  # 382 previously unresolved records
    # https://www.leylandtrucksltd.co.uk/en-gb/about-leyland-trucks/leyland-history
    ("raw-6e1734ea5894f7e5","레이런드"): ("leyland","GB","레이랜드","Leyland"),  # 292 previously unresolved records
    # https://archiviostorico.sdfgroup.com/en/further-information/brands/hurlimann/
    ("raw-81ab77cbca50f75e","에이치유이아르엘아이엠에이엔엔"): ("hurlimann","CH","휠리만","Hürlimann"),  # 225 previously unresolved records
    # https://digital.library.mcgill.ca/hrcorpreports/search/detail.php?ID=347&company=Massey-Harris-Ferguson+Ltd.
    ("raw-56dcf87ad629c918","매시 - 퍼거선"): ("masseyferguson","CA","매시 퍼거슨","Massey Ferguson"),  # 205 previously unresolved records
    # https://collection.sciencemuseumgroup.org.uk/objects/co409858/the-history-of-commer-1905-1963
    ("raw-97768dad21178c9b","씨오엠엠이아르"): ("commer","GB","코머","Commer"),  # 174 previously unresolved records
    # https://wackerneusongroup.com/en/group/history
    ("raw-97e4c3ff963ffc34","애커 엔이유에스오엔"): ("wackerneuson","DE","바커 노이슨","Wacker Neuson"),  # 114 previously unresolved records
    # https://erfhistoricvehicles.co.uk/history/
    ("raw-95d33a0cd46e8991","이아르에프"): ("erf","GB","ERF","ERF"),  # 106 previously unresolved records
    # https://www.lindner-traktoren.at/en/lindner/history
    ("raw-d186c06fbb85f871","린드너"): ("lindner","AT","린드너","Lindner"),  # 85 previously unresolved records
    # https://www.iseki.co.jp/global/english/company/profile/
    ("raw-5d8ae2e07297bb1d","아이에스이케이아이"): ("iseki","JP","이세키","ISEKI"),  # 79 previously unresolved records
    # https://www.arcticcat.com/about-arctic-cat
    ("raw-0242d83db5ee4786","아르크티크 캐트"): ("arcticcat","US","아틱 캣","Arctic Cat"),  # 78 previously unresolved records
    # https://www.derbi.com/en_EN/
    ("raw-f1243cc0ffd9c40b","디이아르비아이"): ("derbi","ES","데르비","Derbi"),  # 62 previously unresolved records
    # https://desoto.org/desoto-history/
    ("raw-53d111324db846b8","디이 소토"): ("desoto","US","드소토","DeSoto"),  # 57 previously unresolved records
    # https://ksr-group.com/brand/malaguti/
    ("raw-fc7518154cbbaa8d","엠에이엘에이지유티아이"): ("malaguti","IT","말라구티","Malaguti"),  # 51 previously unresolved records
}
_AV19_AUDITED_MAKER_PAIRS = {
    (key,_av14_key(label)):data[0]
    for (key,label),data in _AV19_AUDITED_MAKER_FIELDS.items()
}
for (_source,_source_label),(_brand,_origin,_display,*_latin) in _AV19_AUDITED_MAKER_FIELDS.items():
    _AV_KNOWN_BRANDS.setdefault(_brand,_origin)
    _AV_MAKER_NAMES.setdefault(_brand,_display)
    _AV_DISPLAY_BRANDS.setdefault(_brand,_display)
    _AV_GLOBAL_MODEL_PREFIXES.setdefault(_brand,[]).extend([*_latin,_source_label])
    for _alias in (_source_label,_display,*_latin):
        _AV19_BRAND_KEYS.setdefault(_av_v10_token(_alias),_brand)
        _AV_PRESENTATION_BRAND_QUERY.setdefault(normalize(_alias),set()).add(_brand)

_AV19_PRE_AUDITED_MAKER_CHOOSE = _av14_choose_brand
def _av14_choose_brand(source_maker,display_name,raw_model,model_ko):
    prior=_AV19_PRE_AUDITED_MAKER_CHOOSE(source_maker,display_name,raw_model,model_ko)
    if prior:return prior
    brand=_AV19_AUDITED_MAKER_PAIRS.get((str(source_maker).casefold(),_av14_key(display_name)))
    if not brand:return None
    explicit={_av13_find_explicit_prefix(name) for name in (raw_model,model_ko)}-{None}
    if explicit and explicit!={brand}:return None
    return brand

_av19_prefixes.cache_clear()
_av19_prefix_patterns.cache_clear()
_av19_compact_patterns.cache_clear()
_AV_V9_IDENTITY_VERSION += '-audited-maker-fields-r8'



# V19.9: observed bilingual family splits.
# Each alias is an exact spelling seen in the naming audit. The two languages
# identify the same nameplate, not a different generation or body. Do not
# resolve an unverified year or treat similarity of model names as proof.
_AV19_BILINGUAL_ROWS = (
    ('hyundai','nexo','넥쏘',('NEXO','넥쏘')),
    ('hyundai','veracruz','베라크루즈',('Veracruz','베라크루즈')),
    ('hyundai','veloster','벨로스터',('Veloster','벨로스터','Veloster N','벨로스터 N')),
    ('hyundai','ioniq','아이오닉',('IONIQ','아이오닉')),
    ('hyundai','excel','엑셀',('Excel','엑셀')),
    ('hyundai','pony','포니',('Pony','포니')),
    ('kia','stinger','스팅어',('Stinger','스팅어','Stinger AWD','스팅어 AWD')),
    ('ssangyong','actyon','액티언',('Actyon','액티언')),
    ('kgm','actyon','액티언',('Actyon','액티언')),
    ('ssangyong','kyron','카이런',('Kyron','카이런')),
    ('kgm','kyron','카이런',('Kyron','카이런')),
    ('ssangyong','torres','토레스',('Torres','토레스')),
    ('kgm','torres','토레스',('Torres','토레스')),
    ('daewoo','nubira','누비라',('Nubira','누비라')),
    ('daewoo','lanos','라노스',('Lanos','라노스')),
    ('daewoo','lacetti','라세티',('Lacetti','라세티')),
    ('daewoo','leganza','레간자',('Leganza','레간자')),
    ('daewoo','matiz','마티즈',('Matiz','마티즈')),
    ('daewoo','magnus','매그너스',('Magnus','매그너스')),
    ('daewoo','cielo','씨에로',('Cielo','씨에로')),
    ('daewoo','evanda','에반다',('Evanda','에반다')),
    ('daewoo','espero','에스페로',('Espero','에스페로')),
    ('daewoo','statesman','스테이츠맨',('Statesman','스테이츠맨')),
    ('daewoo','winstorm','윈스톰',('Winstorm','윈스톰')),
    ('daewoo','gentra','젠트라',('Gentra','젠트라')),
    ('daewoo','tosca','토스카',('Tosca','토스카')),
    ('chevrolet','spin','스핀',('Spin','스핀')),
    ('chevrolet','matiz','마티즈',('Matiz','마티즈')),
    ('honda','beat','비트',('Beat','비트')),
    ('honda','civicdelsol','시빅 델 솔',('Civic del Sol','시빅 Del Sol','시빅 델 솔')),
    ('honda','frv','FR-V',('FR-V','FR-V MPV 1.8 AUTOMATIC')),
    ('toyota','coaster','코스터',('Coaster','코스터')),
    ('toyota','priusc','프리우스 c',('Prius c','프리우스 c')),
    ('ford','laser','레이저',('Laser','레이저')),
    ('subaru','domingo','도밍고',('Domingo','도밍고')),
    ('subaru','justy','저스티',('Justy','저스티')),
    ('renault','kadjar','카자르',('Kadjar','카자르')),
    ('renault','meganeetech','메간 E-Tech 일렉트릭',('Mégane E-Tech Electric','Megane E-Tech Electric')),
    ('renault','scenicetech','세닉 E-Tech 일렉트릭',('Scenic E-Tech Electric','세닉 E-테크')),
    ('porsche','carrera','카레라',('Carrera','카레라')),
    ('porsche','carreragt','카레라 GT',('Carrera GT','카레라 GT')),
    ('porsche','boxstert','박스터 T',('Boxster T','박스터 T')),
    ('porsche','caymanr','카이맨 R',('Cayman R','카이맨 R')),
    ('porsche','caymant','카이맨 T',('Cayman T','카이맨 T')),
    ('nissan','300zx','300ZX',('300ZX','300 지엑스')),
    ('nissan','370z','370Z',('370Z','370 지')),
    ('nissan','mid4ii','MID4-II',('MID4-II','MID4 II')),
    ('nissan','roguesport','로그 스포츠',('Rogue Sport','Rogue Sports','로그 스포츠')),
    ('volkswagen','multivan','멀티밴',('Multivan','Multi Van','멀티밴')),
    ('volkswagen','beetledune','비틀 듄',('Beetle Dune','비틀 Dune','비틀 듄')),
    ('bmw','2002','2002',('2002',)),
)
_AV_GLOBAL_MODEL_PREFIXES.setdefault('daewoo',[]).extend(['GM Daewoo','Daewoo','대우자동차','대우'])
_av19_prefixes.cache_clear()
_av19_prefix_patterns.cache_clear()
_av19_compact_patterns.cache_clear()

_AV19_EXACT_BILINGUAL = {}
_AV19_EXACT_BILINGUAL_LABELS = {}
for _brand,_root,_label,_forms in _AV19_BILINGUAL_ROWS:
    # Existing protected roots are retained; conflicting aliases are not
    # overwritten. This also protects the existing overseas-name mappings.
    _canonical = _AV_V10_ALIASES.get((_brand,_av_v10_token(_root)),_root)
    _AV19_EXACT_BILINGUAL_LABELS[(_brand,_canonical)] = _label
    _AV_V10_LABELS.setdefault((_brand,_canonical),_label)
    for _form in (_root,*_forms):
        _key = (_brand,_av_v10_token(_form))
        if _AV_V10_ALIASES.get(_key,_canonical) != _canonical:
            continue
        _AV19_EXACT_BILINGUAL[_key] = _canonical
        _AV_V10_ALIASES.setdefault(_key,_canonical)

def _av19_exact_bilingual(brand, raw):
    name = _AV_NAME_BREAK.split(str(raw or ''),maxsplit=1)[0]
    name = _av19_strip(name,brand)
    return _AV19_EXACT_BILINGUAL.get((brand,_av_v10_token(name)))

_AV19_BEFORE_BILINGUAL_ID = _av_name_identity
@functools.lru_cache(maxsize=16384)
def _av_name_identity(brand,raw,ko,year):
    root,body = _AV19_BEFORE_BILINGUAL_ID(brand,raw,ko,year)
    exact = _av19_exact_bilingual(brand,raw)
    return (exact,body) if exact else (root,body)

_AV19_BEFORE_BILINGUAL_LABEL = normalize_catalog_model
def normalize_catalog_model(brand,root,label,raw='',maker=''):
    result = _AV19_BEFORE_BILINGUAL_LABEL(brand,root,label,raw,maker)
    exact = _av19_exact_bilingual(brand,raw)
    if not raw:
        exact = _AV19_EXACT_BILINGUAL.get((brand,_av_v10_token(result)))
    # Do not overwrite distinct derivatives, and retain explicit variant
    # names already supplied by the catalogue if the exact root differs.
    if exact and (not root or root==exact or _AV19_EXACT_BILINGUAL.get((brand,_av_v10_token(root)))==exact):
        return _AV19_EXACT_BILINGUAL_LABELS.get((brand,exact),result)
    return result

for (_brand,_alias),_root in _AV19_EXACT_BILINGUAL.items():
    for _term in _maker_display_search_terms(_brand):
        _AV19_COMBINED_QUERY.setdefault(normalize(_term+_alias),set()).add((_brand,_root))
_AV_V9_IDENTITY_VERSION += '-observed-bilingual-r9b'


# V19.10: exact configuration spellings from the completed audit TSV.
# This removes configuration text from model identity, not from source specs.
# Unverified generations remain unverified; do not assign model years from
# registration dates. Explicit body descriptions continue to be retained.
_AV19_AUDIT_CONFIGS = (
    ('kia','niro','니로',(
        'NIRO 1 S-A','NIRO 2 S-A','NIRO 3 HEV S-A','NIRO 4 HEV S-A',
        'NIRO ECO plug-in','NIRO FIRST EDITION S-A','NIRO PHE','NIRO PHEB',
        'NIRO, 1,6 PHEV PREMUM DCT 5D','NIRO/GOLD/1.6 GDI GPF/DCT6/141',
        'NIRO/GOLD/1.6 GDI/DCT6/141','NIRO/SILBER/1.6 GDI GPF/DCT6/1',
        'NIRO/SILBER/1.6 GDI/DCT6/141','NIRO/SILBER/1.6 GDI/DCT6/141/A',
        'NIRO/TITAN/1.6 GDI/DCT6/141','NIRO/PLATIN/1.6 GDI GPF/DCT6/1',
        'NIRO/PLATIN/1.6 GDI/DCT6/141','NIRO/PLATIN/1.6 GDI/DCT6/141/S',
    )),
    ('hyundai','getz','겟츠',(
        'GETZ 1,4 AUT.','GETZ 5D 1.4 M5','GETZ CDX','GETZ GSI','GETZ GSI CRTD','GETZ GLS',
    )),
    ('daewoo','nexia','넥시아',(
        'NEXIA','NEXIA 1.5I GL','NEXIA 1.5I GL 3D','NEXIA 1.5I GL 3D AUT.',
        'NEXIA 1.5I GL 4D','NEXIA 1.5I GL 5D','NEXIA 1.5I GLX 4D',
        'NEXIA 1.5I GLX 4D AUT.','NEXIA 1.5I GTX','NEXIA 1.5I GTX 3D',
        'NEXIA 1.5I GTX 5D','NEXIA 1.5I GTX 5D AUT.','NEXIA 1.5 KAT',
    )),
    ('ssangyong','rexton','렉스턴',(
        'REXTON 2.7 XVT','REXTON 270 S','REXTON 270 S 5S','REXTON 270 S 5S AUTO',
        'REXTON 270 S 7S','REXTON 270 S AUTO','REXTON 270 SX 5S AUTO',
        'REXTON 270 SPR','REXTON 270 SPR AUTO','REXTON 270 XVT','REXTON 270 EX AUTO',
        'REXTON 60TH ANNIVERSARY','REXTON 60TH ANNIVERSARY AUTO','REXTON RX200eXDI',
        'REXTON RX230','REXTON RX 270','REXTON RX 270Xdi','REXTON RX270 XDI AUT.',
        'REXTON RX 270XVT','REXTON RX 290','REXTON RX 320','REXTON ULTIMATE AUTO',
        'REXTON E3.2 AUT.','REXTON EX AUTO','REXTON ELX','REXTON ELX AUTO',
        'REXTON / 2.0 / D AUT.','REXTON / 2.2 / TD 4WD TOD',
        'REXTON / 2.2 / TD AUT. 4WD TOD','REXTON 2.2CRDi',
    )),
)
_AV19_CONFIG_LOOKUP={}
for _brand,_root,_label,_forms in _AV19_AUDIT_CONFIGS:
    _canonical=_AV_V10_ALIASES.get((_brand,_root),_root)
    _AV_V10_LABELS.setdefault((_brand,_canonical),_label)
    for _form in _forms:
        _key=(_brand,_av_v10_token(_form))
        if _AV_V10_ALIASES.get(_key,_canonical)!=_canonical:
            continue
        # Preserve body explicitly indicated by Nexia's door count.
        _body=''
        if _brand=='daewoo':
            if re.search(r'\b(?:3D|5D)\b',_form):_body='hatchback'
            elif re.search(r'\b4D\b',_form):_body='sedan'
        _AV19_CONFIG_LOOKUP[_key]=(_canonical,_label,_body)
        _AV_V10_ALIASES.setdefault(_key,_canonical)

def _av19_audit_config(brand,raw):
    head=_AV_NAME_BREAK.split(str(raw or ''),maxsplit=1)[0]
    return _AV19_CONFIG_LOOKUP.get((brand,_av_v10_token(_av19_strip(head,brand))))

_AV19_PRE_CONFIG_ID=_av_name_identity
@functools.lru_cache(maxsize=16384)
def _av_name_identity(brand,raw,ko,year):
    root,body=_AV19_PRE_CONFIG_ID(brand,raw,ko,year)
    hit=_av19_audit_config(brand,raw)
    if not hit:return root,body
    target,_,explicit_body=hit
    return target,body or explicit_body

_AV19_PRE_CONFIG_LABEL=normalize_catalog_model
def normalize_catalog_model(brand,root,label,raw='',maker=''):
    hit=_av19_audit_config(brand,raw)
    if hit and (not root or root==hit[0]):
        return _AV_V10_LABELS.get((brand,hit[0]),hit[1])
    return _AV19_PRE_CONFIG_LABEL(brand,root,label,raw,maker)

for (_brand,_alias),(_root,_label,_body) in _AV19_CONFIG_LOOKUP.items():
    for _term in _maker_display_search_terms(_brand):
        _AV19_COMBINED_QUERY.setdefault(normalize(_term+_alias),set()).add((_brand,_root))
_AV_V9_IDENTITY_VERSION += '-audited-configuration-r10'


# V19.11: exact raw-name punctuation splits found in findings.tsv.
# This list deliberately excludes generic engine-only names and cases in
# which an unknown body or generation cannot safely be resolved.
# The raw model field and all source evidence remain unchanged.
_AV19_PUNCTUATION_FIXES = {
    ('alpina','bmwalpib10v8s'): ('b10v8s','B10 V8 S',''),
    ('astonmartin','v12vanquishs'): ('v12vanquishs','V12 뱅퀴시 S',''),
    ('audi','rs6avantperf'): ('rs6perf','RS 6 Avant performance','wagon'),
    ('bmw','745lexdrive'): ('745le','745Le',''),
    ('cadillac','deville'): ('deville','드빌',''),
    ('chevrolet','chevyvan10'): ('chevyvan10','Chevy Van 10','van'),
    ('chevrolet','chevyvan10kampeerauto'): ('chevyvan10kampeerauto','Chevy Van 10 캠핑카','van'),
    ('chevrolet','chevyvan20starcraft'): ('chevyvan20starcraft','Chevy Van 20 Starcraft','van'),
    ('chevrolet','chevyvan30kampeerauto'): ('chevyvan30kampeerauto','Chevy Van 30 캠핑카','van'),
    ('chevrolet','chevyvankampeerauto'): ('chevyvankampeerauto','Chevy Van 캠핑카','van'),
    ('chevrolet','sportvankampeerauto'): ('sportvankampeerauto','Sportvan 캠핑카','van'),
    ('chevrolet','sportvanu9'): ('sportvanu9','Sportvan U9','van'),
    ('chevrolet','van1500'): ('van1500','Van 1500','van'),
    ('citroen','2cv4'): ('2cv4','2CV 4',''),
    ('citroen','2cv6club'): ('2cv6club','2CV 6 Club',''),
    ('citroen','2cv6ct'): ('2cv6ct','2CV 6-CT',''),
    ('citroen','2cv6special'): ('2cv6special','2CV 6 Special',''),
    ('citroen','2cvcharleston'): ('2cvcharleston','2CV Charleston',''),
    ('citroen','az4bl2cv4'): ('az4bl2cv4','2CV 4 (AZ 4 BL)',''),
    ('citroen','az6bl2cv6'): ('az6bl2cv6','2CV 6 (AZ 6 BL)',''),
    ('datsun','3dstationwagon100awle102330'): ('100awle102330','100A WLE 10/2330','wagon'),
    ('fiat','ducato28idtd'): ('ducato','두카토',''),
    ('ford','sierra20is'): ('sierra','시에라',''),
    ('gmc','vandura2500kampeerauto'): ('vandura2500kampeerauto','Vandura 2500 캠핑카','van'),
    ('hymer','van374sl'): ('van374sl','Van 374 SL','van'),
    ('jaguar','xj6vandenplas'): ('xj6vandenplas','XJ6 Vanden Plas','sedan'),
    ('knaus','ducato1428idtd230blmaatravellerc510285'): ('travellerc510285','Traveller C510/285',''),
    ('lada','4dsedan1200l'): ('1200l','1200 L','sedan'),
    ('mercedesbenz','e250bluetec4matic'): ('eclass','E클래스',''),
    ('mercedesbenz','gl5004matic'): ('gl','GL',''),
    ('mercedesbenz','gl5504matic'): ('gl','GL',''),
    ('mercedesbenz','glk220cdi4matic'): ('glk','GLK',''),
    ('mercedesbenz','maybach62s'): ('maybach62s','Maybach 62 S',''),
    ('mercedesbenz','r3504matic'): ('rclass','R클래스',''),
    ('mercedesbenz','s350bluetec4matic'): ('sclass','S클래스',''),
    ('mercedesbenz','slrroadster722s'): ('slr722s','SLR 722 S','convertible'),
    ('mitsubishi','l300cabchassis'): ('l300','L300','chassis'),
    ('nissan','skyline2000gtel'): ('skylinegtel','스카이라인 2000GT-EL',''),
    ('opel','kadett1200s'): ('kadett','카데트',''),
    ('porsche','911c4s'): ('911c4s','911 Carrera 4S',''),
    ('rover','3500vandenplas'): ('3500vandenplas','3500 Vanden Plas',''),
    ('toyota','4dcorolla16dxliftbackae82lelmdsw2430'): ('corolla','코롤라','fastback'),
    ('volkswagen','kubelwagen'): ('kubelwagen','퀴벨바겐',''),
    ('volkswagen','tiguan20tsi4motion'): ('tiguan','티구안',''),
    ('volkswagen','touran12bmt'): ('touran','투란',''),
}

def _av19_punctuation_fix(brand,raw):
    name=str(raw or '')
    # Some official model codes use a middle dot. Match the entire name
    # first and only then try a structured name/specification head.
    for value in (name,_AV_NAME_BREAK.split(name,maxsplit=1)[0]):
        key=_av_v10_token(_av19_strip(value,brand))
        hit=_AV19_PUNCTUATION_FIXES.get((brand,key))
        if hit:return hit
    return None

_AV19_PRE_PUNCT_ID=_av_name_identity
@functools.lru_cache(maxsize=16384)
def _av_name_identity(brand,raw,ko,year):
    root,body=_AV19_PRE_PUNCT_ID(brand,raw,ko,year)
    hit=_av19_punctuation_fix(brand,raw)
    if not hit:return root,body
    target,_,explicit_body=hit
    return target,explicit_body or body

_AV19_PRE_PUNCT_LABEL=normalize_catalog_model
def normalize_catalog_model(brand,root,label,raw='',maker=''):
    hit=_av19_punctuation_fix(brand,raw)
    if hit and (not root or root==hit[0]):
        return hit[1]
    return _AV19_PRE_PUNCT_LABEL(brand,root,label,raw,maker)

for (_brand,_alias),(_root,_label,_body) in _AV19_PUNCTUATION_FIXES.items():
    # Do not change pre-existing general search aliases: they may also
    # represent a wider family. This rule targets an exact source spelling.
    _AV_V10_LABELS.setdefault((_brand,_root),_label)
    for _term in _maker_display_search_terms(_brand):
        _AV19_COMBINED_QUERY.setdefault(normalize(_term+_alias),set()).add((_brand,_root))
_AV_V9_IDENTITY_VERSION += '-punctuation-audit-r11'


# V19.12: readable Korean display names from the full Latin-label inventory.
# Display-only: never replace an unknown or conflicting model identity,
# remove an explicit body/variant label, or change any source evidence.
_AV19_KO_DISPLAY_ROWS = {
    'toyota': (
        ('allex','Allex','알렉스'),('allion','Allion','알리온'),
        ('altezza','Altezza','알테자'),('altezzagita','Altezza Gita','알테자 지타'),
        ('aristo','Aristo','아리스토'),('auris','Auris','오리스'),
        ('avalon','Avalon','아발론'),('avanza','Avanza','아반자'),
        ('belta','Belta','벨타'),('blade','Blade','블레이드'),
        ('brevis','Brevis','브레비스'),('caldina','Caldina','칼디나'),
        ('cami','Cami','캐미'),('celsior','Celsior','셀시오'),
        ('chaser','Chaser','체이서'),('coaster','Coaster','코스터'),
        ('corollaaxio','Corolla Axio','코롤라 악시오'),
        ('corollafielder','Corolla Fielder','코롤라 필더'),
        ('corollalevin','Corolla Levin','코롤라 레빈'),
        ('corollamatrix','Corolla Matrix','코롤라 매트릭스'),
        ('corollarumion','Corolla Rumion','코롤라 루미온'),
        ('corollasprinter','Corolla Sprinter','코롤라 스프린터'),
        ('cressida','Cressida','크레시다'),('cresta','Cresta','크레스타'),
        ('crownmajesta','Crown Majesta','크라운 마제스타'),
        ('crownestate','Crown Estate','크라운 에스테이트'),
        ('crownsport','Crown Sport','크라운 스포츠'),
        ('crownsignia','Crown Signia','크라운 시그니아'),
        ('dyna','Dyna','다이나'),('duet','Duet','듀엣'),
    ),
    'ford': (
        ('aerostar','Aerostar','에어로스타'),('cortina','Cortina','코티나'),
        ('consul','Consul','콘술'),('corcel','Corcel','코르셀'),
        ('courier','Courier','쿠리어'),('econoline','Econoline','이코노라인'),
        ('excursion','Excursion','익스커션'),('fivehundred','Five Hundred','파이브 헌드레드'),
        ('freestar','Freestar','프리스타'),('galaxie','Galaxie','갤럭시(Galaxie)'),
        ('granada','Granada','그라나다'),('grantorino','Gran Torino','그란 토리노'),
        ('figo','Figo','피고'),('ikon','Ikon','아이콘'),
    ),
    'nissan': (
        ('armada','Armada','아르마다'),('atlas','Atlas','아틀라스'),
        ('caravan','Caravan','카라반'),('clipper','Clipper','클리퍼'),
        ('evalia','Evalia','에발리아'),('frontier','Frontier','프론티어'),
        ('frontierpro','Frontier Pro','프론티어 프로'),('fuga','Fuga','푸가'),
        ('magnite','Magnite','매그나이트'),('pintara','Pintara','핀타라'),
        ('primastar','Primastar','프리마스타'),('quest','Quest','퀘스트'),
        ('roox','Roox','룩스'),
    ),
    'honda': (
        ('clarity','Clarity','클래리티'),('element','Element','엘리먼트'),
        ('crosstour','Crosstour','크로스투어'),
        ('accordcrosstour','Accord Crosstour','어코드 크로스투어'),
        ('freedspike','Freed Spike','프리드 스파이크'),
        ('actytruck','Acty Truck','액티 트럭'),
    ),
    'hyundai': (
        ('custin','Custin','쿠스틴'),('mistra','Mistra','미스트라'),
        ('santamo','Santamo','싼타모'),('santro','Santro','상트로'),
        ('scoupe','Scoupe','스쿠프'),('xcent','Xcent','엑센트'),
        ('ponypickup','Pony Pickup','포니 픽업'),('ponywagon','Pony Wagon','포니 왜건'),
    ),
    'kia': (
        ('amanti','Amanti','아만티'),('bongo','Bongo','봉고'),
        ('brisa','Brisa','브리사'),('cerato','Cerato','쎄라토'),
        ('magentis','Magentis','마젠티스'),('optima','Optima','옵티마'),
        ('pegas','Pegas','페가스'),('pregia','Pregia','프레지오'),
        ('ray','Ray','레이'),('sonet','Sonet','쏘넷'),
    ),
    'daewoo': (
        ('arcadia','Arcadia','아카디아'),('nexia','Nexia','넥시아'),
        ('대우damas','Damas','다마스'),
    ),
    'renault': (
        ('dauphine','Dauphine','도핀'),('duster','Duster','더스터'),
        ('floride','Floride','플로리드'),('fuego','Fuego','푸에고'),
        ('grandkangoo','Grand Kangoo','그랜드 캉구'),
        ('kardian','Kardian','카디안'),('kwid','Kwid','퀴드'),
        ('logan','Logan','로간'),('oroch','Oroch','오로치'),
        ('safrane','Safrane','사프란'),('sandero','Sandero','산데로'),
    ),
    'volkswagen': (
        ('citigolf','Citi Golf','시티 골프'),('crossfox','Crossfox','크로스폭스'),
        ('derby','Derby','더비'),('eurovan','Eurovan','유로밴'),
        ('gol','Gol','골'),('golfalltrack','Golf Alltrack','골프 올트랙'),
        ('karmannghia','Karmann Ghia','카르만 기아'),
        ('lamando','Lamando','라만도'),('magotan','Magotan','마고탄'),
        ('nivus','Nivus','니부스'),('parati','Parati','파라티'),
        ('phideon','Phideon','피데온'),('routan','Routan','루탄'),
        ('saveiro','Saveiro','사베이루'),('sharan','Sharan','샤란'),
        ('suran','Suran','수란'),('talagon','Talagon','탈라곤'),
        ('taos','Taos','타오스'),('tharu','Tharu','타루'),
        ('vanagon','Vanagon','배너건'),('viloran','Viloran','빌로란'),
    ),
}
# Avoid a possible global model-name collision: Xcent and Accent are distinct
# names. Kia's overseas labels are left to its existing market-name resolver.
_AV19_KO_DISPLAY_ROWS['hyundai']=tuple(
    (r,e,'엑스센트' if r=='xcent' else k) for r,e,k in _AV19_KO_DISPLAY_ROWS['hyundai'])
_AV19_KO_DISPLAY_LOOKUP={
    (b,r,_av_v10_token(e)):k
    for b,rows in _AV19_KO_DISPLAY_ROWS.items() for r,e,k in rows
}
_AV19_PRE_KO_DISPLAY=normalize_catalog_model
def normalize_catalog_model(brand,root,label,raw='',maker=''):
    result=_AV19_PRE_KO_DISPLAY(brand,root,label,raw,maker)
    return _AV19_KO_DISPLAY_LOOKUP.get((brand,root,_av_v10_token(result)),result)

# Add search spellings only when they point to the existing root, and do
# not install broad raw identity aliases for this display-only correction.
for _brand,_rows in _AV19_KO_DISPLAY_ROWS.items():
    for _root,_english,_korean in _rows:
        _key=(_brand,_av_v10_token(_korean))
        if _AV_V10_ALIASES.get(_key,_root)!=_root:continue
        for _term in _maker_display_search_terms(_brand):
            _AV19_COMBINED_QUERY.setdefault(normalize(_term+_korean),set()).add((_brand,_root))
_AV_V9_IDENTITY_VERSION += '-display-ko-r12-maker-r13'


# V19.13a: a Korean display-only alias must be searchable without typing
# the manufacturer. Keep the existing query's matches, body filters and
# maker/country/year constraints; add only exact name-to-root alternatives.
_AV19_DISPLAY_SEARCH_ONLY={}
for _brand,_rows in _AV19_KO_DISPLAY_ROWS.items():
    for _root,_english,_korean in _rows:
        _alias=normalize(_korean)
        if not _alias:
            continue
        _key=(_brand,_alias)
        if _AV_V10_ALIASES.get(_key,_root)!=_root:
            continue
        if _AV19_DISPLAY_SEARCH_ONLY.get(_key,_root)!=_root:
            continue
        _AV19_DISPLAY_SEARCH_ONLY[_key]=_root

_AV_V9_IDENTITY_VERSION += '-verified-make-fields-r14'

_AV_V9_IDENTITY_VERSION += '-brand-specific-chassis-r15'

_AV_V9_IDENTITY_VERSION += '-audited-maker-fields-r16'


# Correct an entire demonstrably misclassified source maker, not a shared
# model word. Landini's Alpine tractor line caused the inferred French
# sports-car manufacturer to be assigned to this Italian tractor key.
# https://www.landini.it/storia/index.html
_AV_KNOWN_BRANDS['landini']='IT'
_AV_MAKER_NAMES['landini']='란디니'
_AV_DISPLAY_BRANDS['landini']='란디니'
_AV_GLOBAL_MODEL_PREFIXES.setdefault('landini',[]).extend(['Landini','란디니'])
for _alias in ('Landini','란디니'):
    _AV19_BRAND_KEYS.setdefault(_av_v10_token(_alias),'landini')
    _AV_PRESENTATION_BRAND_QUERY.setdefault(normalize(_alias),set()).add('landini')
_AV19_PRE_LANDINI_CHOOSE=_av14_choose_brand
def _av14_choose_brand(source_maker,display_name,raw_model,model_ko):
    prior=_AV19_PRE_LANDINI_CHOOSE(source_maker,display_name,raw_model,model_ko)
    if str(source_maker).casefold()=='raw-7992bbe986e98067' and _av14_key(display_name)=='란디니' and prior in ('alpine',None):
        return 'landini'
    return prior
_av19_prefixes.cache_clear()
_av19_prefix_patterns.cache_clear()
_av19_compact_patterns.cache_clear()
_AV_V9_IDENTITY_VERSION += '-audited-maker-fields-r17'

_AV_V9_IDENTITY_VERSION += '-audited-maker-fields-r18'

_AV_V9_IDENTITY_VERSION += '-audited-maker-fields-r19'

_AV_V9_IDENTITY_VERSION += '-audited-maker-fields-r20'

# V19.21: exact coachbuilder source fields, from completed audit 47690226289.
# Original source keys, maker labels and model samples were compared; an
# explicit base-chassis make does not contradict the finished motorhome make.
# Preserve any already identified independent brand and competing coachbuilder.
# https://www.erwinhymergroup.com/en/company/milestones
# https://about.adria-mobil.com/history
# https://www.mclouis.com/mclouis/
# https://trigano.com/en/the-group/history/
# https://www.carthago.com/en/about-us/
# https://www.corporate-rapido.com/en/recreational-vehicle_about-us_our-story.phtml
# https://www.promobil.de/fahrzeuge/40-jahre-caravaning-industrie-reisemobil-markengeschichte/
_AV19_COACH_SOURCE_FIELDS = (
    ("raw-a113df6b7c3c2b6f","포르드 - 캐프런","capron","DE","카프론","Capron","ford"), # 9 unresolved source records, audit 16007686480
    ("raw-96c784fdb358dc8d","시트론 - 버베리어","bavaria","FR","바바리아","Bavaria","citroen"), # 8 unresolved source records, audit 16007686480
    ("raw-f6db5aec4acd9fbc","브이더블유 - 더블유이에스티에프에이엘아이에이","westfalia","DE","베스트팔리아","Westfalia","volkswagen"), # 8 unresolved source records, audit 16007686480
    ("raw-c1f7be6909e43378","포르드 - 이유아르에이 - 모벌","euramobil","DE","유라 모빌","Eura Mobil","ford"), # 7 unresolved source records, audit 16007686480
    ("raw-c27e4715ab0c5299","파이애트/ 채런저","challenger","FR","챌린저","Challenger","fiat"), # 7 unresolved source records, audit 16007686480
    ("raw-cd97f12dc872f287","파이애트/ 씨에이치에이유에스에스오엔","chausson","FR","쇼송","Chausson","fiat"), # 7 unresolved source records, audit 16007686480
    ("raw-071e4ecf02c52ba0","파이애트 - 이유아르에이 - 모벌","euramobil","DE","유라 모빌","Eura Mobil","fiat"), # 37 unresolved source records, audit 16007541499
    ("raw-d022bb6421372cf0","파이애트 - 캐프런","capron","DE","카프론","Capron","fiat"), # 30 unresolved source records, audit 16007541499
    ("raw-af6281387062b3fb","러노 - 노즈","knaus","DE","크나우스","Knaus","renault"), # 29 unresolved source records, audit 16007541499
    ("raw-cfba3dbab2753b92","파이애트 - 피오에스에스엘","poessl","DE","포슬","Pössl","fiat"), # 29 unresolved source records, audit 16007541499
    ("raw-fc979d1ac52aa912","파이애트 - 프러에트","fleurette","FR","플뢰레트","Fleurette","fiat"), # 29 unresolved source records, audit 16007541499
    ("raw-4d169e99e51a0faf","시트론 - 피오에스에스엘","poessl","DE","포슬","Pössl","citroen"), # 28 unresolved source records, audit 16007541499
    ("raw-fd26fcca8afdecc4","파이애트/ 버베리어","bavaria","FR","바바리아","Bavaria","fiat"), # 25 unresolved source records, audit 16007541499
    ("raw-e4eaee1393124468","파이애트 - 씨에이아르에이디오","carado","DE","카라도","Carado","fiat"), # 17 unresolved source records, audit 16007541499
    ("raw-2a1e71e18f318eed","포르드 - 씨에이아르에이디오","carado","DE","카라도","Carado","ford"), # 16 unresolved source records, audit 16007541499
    ("raw-9c7f31017b731fc2","포르드 - 채런저","challenger","FR","챌린저","Challenger","ford"), # 15 unresolved source records, audit 16007541499
    ("raw-c1910b786c4593b1","프우조 - 하이머","hymer","DE","하이머","Hymer","peugeot"), # 14 unresolved source records, audit 16007541499
    ("raw-e3369e3ef040e451","포르드 - 씨아이","ci","IT","씨아이","Caravans International","ford"), # 14 unresolved source records, audit 16007541499
    ("raw-ffab92b5b44e216c","시트론 프러에트","fleurette","FR","플뢰레트","Fleurette","citroen"), # 13 unresolved source records, audit 16007541499
    # https://www.adria-mobil.com/inspirations/brand/a-lifetime-of-discovery
    ("raw-27024547138f8d01","러노 - 아드리어","adria","SI","아드리아","Adria","renault"), # 37 unresolved source rows in audit artifact 16007541499
    # https://www.scan-caravaning.de/en-gb/solifer (original Finnish brand; later production locations differ)
    ("raw-94461c62833ad579","파이애트 - 에스오엘아이에프이아르","solifer","FI","솔리페르","Solifer","fiat"), # 135 previously unresolved observations
    # https://trigano.com/en/brand/our-activities/motorhome/caravans-international/
    # https://www.caravansinternational.it/tipologia/motorhome/
    ("raw-85a2c7f533176da8","파이애트 - 씨아이","ci","IT","씨아이","Caravans International","fiat"), # 52 previously unresolved observations
    # https://www.kabe.se/en/news/more-than-40-years-of-experience-in-motorhome-manufacturing/
    ("raw-07730ae89ae3a177","파이애트 - 케이에이비이","kabe","SE","카베","KABE","fiat"), # 47 previously unresolved observations
    ("raw-6443f06fdc12ac16","파이애트 - 디이티에이치엘이에프에프에스","dethleffs","DE","데틀레프스","Dethleffs","fiat"), # 640 unresolved observations
    ("raw-c41f5e28d6d7c31a","파이애트 - 비유아르에스티엔이아르","buerstner","DE","뷔르스트너","Bürstner","fiat"), # 278 unresolved observations
    ("raw-539137dad6ae750a","파이애트 - 하이머","hymer","DE","하이머","Hymer","fiat"), # 249 unresolved observations
    ("raw-0db3e3580f9c1dc6","파이애트 - 아드리어","adria","SI","아드리아","Adria","fiat"), # 201 unresolved observations
    ("raw-d0748471b0b84b2b","파이애트 - 엘엠씨","lmc","DE","LMC","LMC","fiat"), # 183 unresolved observations
    ("raw-198825d0af79024f","파이애트 - 노즈","knaus","DE","크나우스","Knaus","fiat"), # 147 unresolved observations
    ("raw-155c3461eaa96f86","파이애트 - 에이디아르아이에이티아이케이","adria","SI","아드리아","Adriatik","fiat"), # 109 unresolved observations
    ("raw-3fb8208356dc858b","포르드 - 하비","hobby","DE","호비","Hobby","ford"), # 71 unresolved observations
    ("raw-0aaa1c3ad541e9e9","파이애트 - 엠씨엘오유아이에스","mclouis","IT","맥루이스","McLouis","fiat"), # 56 unresolved observations
    ("raw-e45af9eb24217cc1","파이애트 - 하비","hobby","DE","호비","Hobby","fiat"), # 53 unresolved observations
    ("raw-2657f8d4851a09b0","파이애트 - 엠오비아이엘브이이티티에이","mobilvetta","IT","모빌베타","Mobilvetta","fiat"), # 47 unresolved observations
    ("raw-91f2934af5afe9d3","포르드 - 아르아이엠오아르","rimor","IT","리모르","Rimor","ford"), # 45 unresolved observations
    ("raw-0357012785d26cd4","포르드 - 디이티에이치엘이에프에프에스","dethleffs","DE","데틀레프스","Dethleffs","ford"), # 36 unresolved observations
    ("raw-218ef3b87795054a","파이애트 - 씨에이아르티에이치에이지오","carthago","DE","카르타고","Carthago","fiat"), # 34 unresolved observations
    ("raw-cebe346f546493d0","포르드 - 하이머","hymer","DE","하이머","Hymer","ford"), # 34 unresolved observations
    ("raw-9531fa283681ac32","파이애트 - 아드리어 모벌","adria","SI","아드리아","Adria Mobil","fiat"), # 30 unresolved observations
    ("raw-27dd84bceb2ad166","파이애트 - 아르에이피아이디오","rapido","FR","라피도","Rapido","fiat"), # 22 unresolved observations
    ("raw-aaf75c5d89a0f1fb","파이애트 - 씨에이치에이유에스에스오엔","chausson","FR","쇼송","Chausson","fiat"), # 20 unresolved observations
    ("raw-cc6783fd5f266a39","파이애트 - 채런저","challenger","FR","챌린저","Challenger","fiat"), # 19 unresolved observations
    ("raw-40c51d0903ea7586","파이애트 - 에프아르에이엔케이아이에이","frankia","DE","프랑키아","Frankia","fiat"), # 18 unresolved observations
    ("raw-38ecfa84a6da4600","파이애트 - 에이디아르아이에이엠오비아이엘","adria","SI","아드리아","Adria Mobil","fiat"), # 14 unresolved observations
    ("raw-53685c51d0ce19b0","포르드 디이티에이치엘이에프에프에스","dethleffs","DE","데틀레프스","Dethleffs","ford"), # 12 unresolved observations
    ("raw-33275b1bad159888","머세이디즈 - 하이머","hymer","DE","하이머","Hymer","mercedesbenz"), # 11 unresolved observations
    ("raw-f77a50d54a2dcd37","파이애트 - 아르아이엠오아르","rimor","IT","리모르","Rimor","fiat"), # 9 unresolved observations
    ("raw-0745ed8706fe6b55","시트론 - 하이머","hymer","DE","하이머","Hymer","citroen"), # 9 unresolved observations
    ("raw-27ab02176c79c42a","포르드 - 엘엠씨","lmc","DE","LMC","LMC","ford"), # 9 unresolved observations
)
_AV19_COACH_LOOKUP={(key,_av14_key(label)):(brand,chassis)
    for key,label,brand,origin,ko,en,chassis in _AV19_COACH_SOURCE_FIELDS}
_AV19_COACH_BRANDS={x[2] for x in _AV19_COACH_SOURCE_FIELDS}
for _key,_label,_brand,_origin,_ko,_en,_chassis in _AV19_COACH_SOURCE_FIELDS:
    _AV_KNOWN_BRANDS.setdefault(_brand,_origin)
    _AV_MAKER_NAMES.setdefault(_brand,_ko)
    _AV_DISPLAY_BRANDS.setdefault(_brand,_ko)
    _AV_GLOBAL_MODEL_PREFIXES.setdefault(_brand,[]).extend([_en])
    _AV_PRESENTATION_BRAND_QUERY.setdefault(normalize(_en),set()).add(_brand)
# Keep competitors distinct even when their base vehicle is identical.
_AV19_COACH_OTHER_NAMES={
    'poessl':('PÖSSL','POESSL','P O S S L','GLOBECAR'),
    'sunlight':('SUNLIGHT',),'sunliving':('SUN LIVING',),
    'eriba':('ERIBA',),'weinsberg':('WEINSBERG',),
    'elnagh':('ELNAGH',),'rollerteam':('ROLLER TEAM',),
    'capron':('CAPRON',),'carado':('CARADO',),
}
for _key,_label,_brand,_origin,_ko,_en,_chassis in _AV19_COACH_SOURCE_FIELDS:
    _AV19_COACH_OTHER_NAMES.setdefault(_brand,tuple())
    if _en not in _AV19_COACH_OTHER_NAMES[_brand]:
        _AV19_COACH_OTHER_NAMES[_brand] += (_en,)
_AV19_COACH_PATTERNS={
    brand:tuple(re.compile(r'(?<!\w)'+re.escape(name)+r'(?!\w)',re.I) for name in names)
    for brand,names in _AV19_COACH_OTHER_NAMES.items()
}
_AV19_PRE_COACH_CHOOSE=_av14_choose_brand
def _av14_choose_brand(source_maker,display_name,raw_model,model_ko):
    prior=_AV19_PRE_COACH_CHOOSE(source_maker,display_name,raw_model,model_ko)
    if prior:return prior
    hit=_AV19_COACH_LOOKUP.get((str(source_maker).casefold(),_av14_key(display_name)))
    if not hit:return None
    brand,chassis=hit
    explicit={_av13_find_explicit_prefix(name) for name in (raw_model,model_ko)}-{None}
    if explicit-{brand,chassis}:return None
    names=str(raw_model or '')+' '+str(model_ko or '')
    if any(pattern.search(names) for other,patterns in _AV19_COACH_PATTERNS.items()
           if other!=brand for pattern in patterns):return None
    return brand
_av19_prefixes.cache_clear()
_av19_prefix_patterns.cache_clear()
_av19_compact_patterns.cache_clear()
_AV_V9_IDENTITY_VERSION += '-coachbuilder-source-fields-r24'

_AV_V9_IDENTITY_VERSION += '-verified-maker-fields-r22'

_AV_V9_IDENTITY_VERSION += '-audited-maker-fields-r29'


# R30: model-level discrimination for homonymous or multi-brand source fields.
# These four source keys are intentionally NOT registered as whole-maker aliases.
# https://pgo.com.tw/en/history/
# https://www.pgo.fr/decouvrir-pgo/
# https://jacen.jac.com.cn/brand/company/
# https://www.gm.com.cn/en/home/company/operations.html
# https://www.press.bmwgroup.com/canada/article/detail/T0373033EN
# Never map a shared PGO spelling to either brand globally.
_AV30_DISTINCT_BRANDS = {
    'pgotaiwan': ('TW','PGO (대만)','PGO Scooters'),
    'pgofrance': ('FR','PGO (프랑스)','PGO Automobiles'),
    'jac': ('CN','JAC','JAC Motors'),
    'wuling': ('CN','우링','Wuling'),
    'baojun': ('CN','바오준','Baojun'),
    'alpina': ('DE','알피나','ALPINA'),
}
for _b,(_origin,_ko,_en) in _AV30_DISTINCT_BRANDS.items():
    _AV_KNOWN_BRANDS.setdefault(_b,_origin)
    _AV_MAKER_NAMES.setdefault(_b,_ko)
    _AV_DISPLAY_BRANDS.setdefault(_b,_ko)
    _AV_GLOBAL_MODEL_PREFIXES.setdefault(_b,[]).append(_en)
    _AV_PRESENTATION_BRAND_QUERY.setdefault(normalize(_en),set()).add(_b)
    if _b not in ('pgotaiwan','pgofrance'):
        _AV19_BRAND_KEYS.setdefault(_av_v10_token(_en),_b)
        _AV19_BRAND_KEYS.setdefault(_av_v10_token(_ko),_b)
# PGO models listed in the original completed per-record audit, matched
# to either the Taiwanese scooter/ATV maker or French roadster maker.
_AV30_PGO_FR = frozenset(_av_v10_token(x) for x in (
    'CEVENNES','HEMERA','PGO CEVENNES','P.G.O Speedster II',
))
_AV30_PGO_TW = frozenset(_av_v10_token(x) for x in (
    'BIG MAX 90','Big Max','BR 500 (QUAD BIKE)','BR150 Bugxter',
    'Bug Racer 600','Buggy BR500','Comet','G-MAX 250','G-Max 125',
    'G-Max 125 EFI','G-Max 50','Galaxy','Hot','Libra 50','Libra i 125',
    'MEGA 50','PGO QUADZILLA','PMX 50','RodoShow 50','T-REX 125',
    'T-REX 150','T-REX 50','T-Rex','Tigra 125','eWave',
))
def _av30_split_maker(source_maker,display_name,raw_model,model_ko):
    pair=(str(source_maker).casefold(),_av14_key(display_name))
    raw=str(raw_model or '').strip()
    token=_av_v10_token(raw)
    if pair==('raw-f69e1b00908837bf',_av14_key('피지오')):
        if token in _AV30_PGO_FR:return 'pgofrance'
        if token in _AV30_PGO_TW:return 'pgotaiwan'
    elif pair==('raw-f709dff367cf082a',_av14_key('재크 자동차')):
        if re.match(r'(?i)^(?:JAC|Refine)\s+',raw):return 'jac'
    elif pair==('raw-9808bacee06d06de',_av14_key('에스에이아이씨 - 지엠 - 우링')):
        if re.match(r'(?i)^(?:Wuling|우링)\s+',raw):return 'wuling'
        if re.match(r'(?i)^(?:Baojun|바오준)\s+',raw):return 'baojun'
    elif pair==('raw-dea051b50c78b70b',_av14_key('비엠더벌우/ 에이엘피아이엔에이')):
        if re.match(r'(?i)^(?:(?:4D|BMW)\s+)?ALPINA\s+[BCD]\s*\d',raw) or re.match(r'(?i)^[BC]\s*\d',raw):
            return 'alpina'
    return None
_AV30_PRE_SPLIT_CHOOSE = _av14_choose_brand
def _av14_choose_brand(source_maker,display_name,raw_model,model_ko):
    prior=_AV30_PRE_SPLIT_CHOOSE(source_maker,display_name,raw_model,model_ko)
    if prior:return prior
    return _av30_split_maker(source_maker,display_name,raw_model,model_ko)
_av19_prefixes.cache_clear()
_av19_prefix_patterns.cache_clear()
_av19_compact_patterns.cache_clear()
_AV_V9_IDENTITY_VERSION += '-model-specific-maker-recovery-r30'

# R31: distinguish snow grooming machines from Setra buses and Chinese
# Segway Powersports vehicles from the older Segway personal transporters.
_AV31_MAKERS={
    'kaessbohrer':('DE','케스보러','Kässbohrer'),
    'segwaypowersports':('CN','세그웨이 파워스포츠','Segway Powersports'),
}
for _b,(_origin,_ko,_en) in _AV31_MAKERS.items():
    _AV_KNOWN_BRANDS.setdefault(_b,_origin)
    _AV_MAKER_NAMES.setdefault(_b,_ko)
    _AV_DISPLAY_BRANDS.setdefault(_b,_ko)
    _AV_GLOBAL_MODEL_PREFIXES.setdefault(_b,[]).append(_en)
    _AV_PRESENTATION_BRAND_QUERY.setdefault(normalize(_en),set()).add(_b)
    _AV19_BRAND_KEYS.setdefault(_av_v10_token(_en),_b)
    _AV19_BRAND_KEYS.setdefault(_av_v10_token(_ko),_b)
_AV31_PRE_CHOOSE=_av14_choose_brand
def _av14_choose_brand(source_maker,display_name,raw_model,model_ko):
    prior=_AV31_PRE_CHOOSE(source_maker,display_name,raw_model,model_ko)
    if prior:return prior
    pair=(str(source_maker).casefold(),_av14_key(display_name))
    raw=str(raw_model or '').strip()
    # https://www.kaessbohrerag.com/ueber-kaessbohrer/unternehmen/historie
    if pair==('raw-b63c7f78a762ad76',_av14_key('케이에이이에스에스비오에이치아르이아르')):
        if re.match(r'(?i)^(?:PB|PIBU)\s+(?:\d|Canyon|Paana)',raw):return 'kaessbohrer'
    # https://cn.segwaypowersports.com/product/AT5.htm
    # https://www.segwaypowersports.com/service/contact-us.htm
    if pair==('raw-91e7c3971fb63af9',_av14_key('세그에이')):
        if re.match(r'(?i)^(?:SEGWAY\s+)?(?:AT[0-9]|UT[0-9]|SNARLER\b|FUG[EL]{2}MAN\b|(?:SUPER\s+)?VILLAIN\b)',raw):return 'segwaypowersports'
    return None
_av19_prefixes.cache_clear()
_av19_prefix_patterns.cache_clear()
_av19_compact_patterns.cache_clear()
_AV_V9_IDENTITY_VERSION += '-audited-maker-recovery-r31'

# R32: corporate names are not vehicle marques. Do not assign every
# DaimlerChrysler, JLR or AMC-Jeep observation to a single brand.
# Sources: https://group.mercedes-benz.com/company/tradition/company-history/1995-2007.html
# https://www.jlr.com/news/2023/06/jaguar-land-rover-unveils-new-jlr-corporate-identity-it-accelerates-modern-luxury
# https://www.jeep.com/history/1970s.html
# https://www.jeep.com/history/1980s.html
_AV32_DC_KEYS=frozenset(('raw-56d88922d62e9d1e','raw-bb4aee997ded14c6'))
_AV32_DC_MB=re.compile(r'^(?:(?:A|B|C|CL|CLK|CLS|E|G|ML|S|SL|SLK)\s*\d{2,3}(?:\s*(?:AMG|KOMPRESS?SOR|KOMPRESSSOR|LIMO|\(J\)))*|(?:190|200|220)\s*E|300\s*D|VIANO)$',re.I)
_AV32_DC_CHRYSLER=re.compile(r'^(?:CH?RYSLER\s+)?(?:300\s*C|SEBRING|(?:GRAND\s+)?VOYAGER)$',re.I)
_AV32_DC_JEEP=re.compile(r'^(?:JEEP\s+)?(?:CHEROKEE|TJ|XJ)$',re.I)
_AV32_JLR_JAG=re.compile(r'^(?:JAGUAR\s+)?(?:F[- ]TYPE|F[- ]PACE|XE|XF(?:\s+SPORTBRAKE(?:\s+2\.2 I4 DIESEL)?)?|XJ)$',re.I)
_AV32_JLR_LR=re.compile(r'^(?:LAND\s+ROVER\s+)?(?:DEFENDER|FREELANDER|EVOQUE|RANGE\s+ROVER(?:\s+(?:EVOQUE|SPORT?))?)$',re.I)
_AV32_AMC_JEEP=re.compile(r'^(?:JEEP\s+)?(?:CJ[- ]?[57]|C7J|CHIEF\s+CHEROKEE|GRAND\s+CHEROKEE|(?:LAREDO\s+)?CJ7|WAGONEER|YJ\s+WRANGLER)$',re.I)
_AV32_AMC_CAR=re.compile(r'^(?:EAGLE|PACER|SPIRIT)$',re.I)
def _av32_group_marque(source_maker,display_name,raw_model):
    key=str(source_maker).casefold()
    label=_av14_key(display_name)
    raw=' '.join(str(raw_model or '').strip().upper().split())
    if key in _AV32_DC_KEYS and label==_av14_key('디에이아이엠엘이아르씨에이치아르와이에스엘이아르'):
        raw=re.sub(r'^DAIMLERCHRYSLER\s+','',raw)
        if _AV32_DC_MB.fullmatch(raw):return 'mercedesbenz'
        if _AV32_DC_CHRYSLER.fullmatch(raw):return 'chrysler'
        if _AV32_DC_JEEP.fullmatch(raw):return 'jeep'
        if raw in ('DODGE CHARGER SRT 8','DODGE DURANGO'):return 'dodge'
    if key=='raw-48d12c6d4f8af069' and label==_av14_key('재그아 랜드 로버 리미티드'):
        if _AV32_JLR_JAG.fullmatch(raw):return 'jaguar'
        if _AV32_JLR_LR.fullmatch(raw):return 'landrover'
    if key=='raw-9e70ced7c4640c3b' and label==_av14_key('에이엠시 지프'):
        if _AV32_AMC_JEEP.fullmatch(raw):return 'jeep'
        if _AV32_AMC_CAR.fullmatch(raw):return 'amc'
    return None
_AV32_PRE_CHOOSE=_av14_choose_brand
def _av14_choose_brand(source_maker,display_name,raw_model,model_ko):
    prior=_AV32_PRE_CHOOSE(source_maker,display_name,raw_model,model_ko)
    if prior:return prior
    return _av32_group_marque(source_maker,display_name,raw_model)
_AV_V9_IDENTITY_VERSION += '-corporate-marque-recovery-r32'

# R33: source-scoped civilian model matches based on completed audit 16022166048.
# Do not infer country from registration country, or convert all Daimler
# observations (including ambiguous model codes) into the British marque.
_AV33_BRANDS={
    'daimler':('GB','다임러','Daimler'),
    'austin':('GB','오스틴','Austin'),
    'austinhealey':('GB','오스틴 힐리','Austin-Healey'),
    'morris':('GB','모리스','Morris'),
    'riley':('GB','라일리','Riley'),
    'wolseley':('GB','울즐리','Wolseley'),
    'vandenplas':('GB','밴덴 플라스','Vanden Plas'),
    'saleen':('US','살린','Saleen'),
    'spartan':('GB','스파르탄','Spartan Cars'),
    'bond':('GB','본드','Bond Cars'),
    'quantum':('GB','퀀텀','Quantum Sports Cars'),
    'accessmotor':('TW','액세스 모터','Access Motor'),
}
for _brand,(_country,_ko,_en) in _AV33_BRANDS.items():
    _AV_KNOWN_BRANDS.setdefault(_brand,_country)
    _AV_MAKER_NAMES.setdefault(_brand,_ko)
    _AV_DISPLAY_BRANDS.setdefault(_brand,_ko)
    _AV_PRESENTATION_BRAND_QUERY.setdefault(normalize(_en),set()).add(_brand)
    _AV_PRESENTATION_BRAND_QUERY.setdefault(normalize(_ko),set()).add(_brand)
# No global ambiguous aliases for Daimler, Spartan, Quantum or Bond.
_AV33_DAIMLER=re.compile(r'\b(?:DOUBLE[ -]SIX|SOVEREIGN|DS\s*420|MAJESTIC\s+MAJOR|SP\s*250|CONQUEST|CONSORT|ONE[ -]O[ -]FOUR|DK\s*400|DB\s*18|CENTURY|SUPER\s+(?:V\s*)?8)\b',re.I)
_AV33_BMC=(
    (re.compile(r'^AUSTIN[- ]HEALEY\s+',re.I),'austinhealey'),
    (re.compile(r'^(?:AUSTIN|오스틴)\s+',re.I),'austin'),
    (re.compile(r'^(?:MORRIS|모리스)\s+',re.I),'morris'),
    (re.compile(r'^RILEY\s+',re.I),'riley'),
    (re.compile(r'^WOLSELEY\s+',re.I),'wolseley'),
    (re.compile(r'^VANDEN\s+PLAS\s+',re.I),'vandenplas'),
)
_AV33_MODEL_RULES={
    ('raw-c94d0493a9044cd3',_av14_key('에스에이엘이이엔')):('saleen',re.compile(r'^SALEEN\s+S7(?:TT)?\b',re.I)),
    ('raw-7bdab85f3a7e250b',_av14_key('스파르턴')):('spartan',re.compile(r'^(?:SPARTAN\s+(?:MK|2\.0)|MK\s*2\b|MK\s*2000\b|TREKA$|CORTINA 1600 BASE$)',re.I)),
    ('raw-1d2bba5d0b809383',_av14_key('반드')):('bond',re.compile(r'^(?:250G|875|EQUIPE.*|EQUIPPE.*|BOND EQUIPR|BUG(?: 700(?: E)?)?|MINICAR)$',re.I)),
    ('raw-56c3e9bf26c90251',_av14_key('크안텀')):('quantum',re.compile(r'^(?:QUANTUM\b|2\+2(?: CONVERTIBLE)?$|CONVERTIBLE 2(?:\+| PLUS )2$|EXTREME$|SALOON$)',re.I)),
    ('raw-0f12541afcce175f',_av14_key('애크세스')):('accessmotor',re.compile(r'^(?:AMX\s*\d|AX\s*\d|BR\s*\d|SP\s*\d|SHADE\s+200)',re.I)),
}
# https://www.jaguarheritage.com/vehicle-collection/
# https://www.jaguarheritage.com/vehicle-collection/1992-daimler-ds420-limousine/
# https://britishcarcouncil.ca/b-m-c/
# https://www.saleen.com/models/s7
# https://www.spartan-oc.co.uk/about/the-cars
# https://www.bondownersclub.co.uk/bond-vehicles
# https://www.quantumowners.club/index.php/qoc-cars1
# https://www.taiwantrade.com/products/detail.html?productid=327053
def _av33_recover(source_maker,display_name,raw_model):
    pair=(str(source_maker).casefold(),_av14_key(display_name))
    raw=' '.join(str(raw_model or '').strip().split())
    if pair==('raw-cf893fc7f66611f4',_av14_key('데임러')):
        if re.search(r'\b(?:JAGUAR|MERCEDES|BENZ)\b',raw,re.I):return None
        if _AV33_DAIMLER.search(raw):return 'daimler'
    elif pair==('raw-bb714db371600102',_av14_key('브리티시 모터 코퍼레이션')):
        if raw.casefold()=='austin champ':return None
        for pattern,brand in _AV33_BMC:
            if pattern.match(raw):return brand
    else:
        hit=_AV33_MODEL_RULES.get(pair)
        if hit and hit[1].match(raw):return hit[0]
    return None
_AV33_PRE_GROUP=_av32_group_marque
def _av32_group_marque(source_maker,display_name,raw_model):
    return (_AV33_PRE_GROUP(source_maker,display_name,raw_model)
            or _av33_recover(source_maker,display_name,raw_model))
_AV_V9_IDENTITY_VERSION += '-source-scoped-marque-recovery-r33'

# Wagoneer S is a separate Jeep nameplate, not the S trim of Wagoneer.
# Match the full name at the start so Grand Wagoneer and unrelated suffixes
# cannot be merged with it. Rebuild the persistent identity index on deploy.
_AV_WAGONEER_S = re.compile(
    r'^\s*(?:(?:jeep|지프)\s+)?(?:wagoneer\s*[- ]?s(?=$|[\s(,./·_-])|'
    r'(?:왜고니어|웨고니어|애거니)\s*(?:s|에스)(?=$|[\s(,./·_-]))', re.I)
_AV_WAGONEER_S_PRE_ROOT = _av_global_root
@functools.lru_cache(maxsize=2048)
def _av_global_root(maker, raw, ko, year=None):
    brand = _av_canonical_brand_year(maker, raw, ko, year)
    if brand == 'jeep' and any(_AV_WAGONEER_S.match(str(s or '')) for s in (raw, ko)):
        return 'wagoneers'
    return _AV_WAGONEER_S_PRE_ROOT(maker, raw, ko, year)

_AV_PROTECTED_ROOTS.add(('jeep', 'wagoneers'))
_AV_V10_LABELS[('jeep', 'wagoneers')] = '왜고니어 S'
_AV19_LABELS[('jeep', 'wagoneers')] = '왜고니어 S'
for _alias in ('Wagoneer S', '왜고니어 S', '웨고니어 S', '애거니 에스'):
    _AV_V10_ALIASES[('jeep', _av_v10_token(_alias))] = 'wagoneers'
    _AV19_DISPLAY_SEARCH_ONLY[('jeep', normalize(_alias))] = 'wagoneers'
    for _maker_term in _maker_display_search_terms('jeep'):
        _AV19_COMBINED_QUERY.setdefault(normalize(_maker_term + _alias), set()).add(('jeep', 'wagoneers'))
_AV_V9_IDENTITY_VERSION += '-separate-wagoneer-s-r34'

_AV_QID_MAKER_FIXES = (
    ('Q124129272','lada','RU','AV-5FE79BE7F5F75092D406'),
    ('Q101001390','genesis','KR','AV-76D78749DEEA32E50847'),
    ('Q42293770','mercedesbenz','DE','AV-419E6FDF1FAB6D4727F6'),
    ('Q18370336','chevrolet','US','AV-2274C162701E5C655C9E'),
    ('Q138000308','mg','GB','AV-860162EAD0C39085946F'),
    ('Q139798613','cadillac','US','AV-F0AB3E5EFA71A295BFDC'),
    ('Q465966','citroen','FR','AV-BD41BD41EB38B9DF51A9'),
    ('Q369305','mercury','US','AV-49545B6E1D5E4F2D4C2F'),
    ('Q137324807','mercedesbenz','DE','AV-F768B6CCCA66AB07452F'),
    ('Q19261198','baic','CN','AV-742D72E72BD42AFC0BC4'),
    ('Q25383881','mercedesbenz','DE','AV-D57BA5A44253580AA443'),
    ('Q50397004','lancia','IT','AV-6A57A12A0F8EFF85342D'),
    ('Q50396744','renault','FR','AV-EF8350249BA79FD03CFE'),
)

# Deployed installations may use a prebuilt index rather than rebuilding it.
# Derive a disk-backed index from it and split only explicitly named S records.
_AV_WAGONEER_S_PRE_INDEX = _av_index_path_v4
@_build_once
def _av_index_path_v4():
    source_index = _AV_WAGONEER_S_PRE_INDEX()
    source_catalog = database_path()
    stat = source_index.stat()
    catalog_stat = source_catalog.stat()
    fingerprint = hashlib.sha256(
        (f'{source_index.resolve()}:{stat.st_size}:{stat.st_mtime_ns}:'
         f'{source_catalog.resolve()}:{catalog_stat.st_size}:{catalog_stat.st_mtime_ns}:wagoneer-s-qid-dr-r39').encode()
    ).hexdigest()[:24]
    target = _database_cache_dir() / f'autoverse_wagoneer_s_{fingerprint}.sqlite'
    if target.is_file():
        return target
    with tempfile.TemporaryDirectory(prefix='autoverse_wagoneer_', dir=_database_cache_dir()) as temporary:
        output = Path(temporary) / 'index.sqlite'
        shutil.copyfile(source_index, output)
        with sqlite3.connect(output, uri=True) as db:
            _configure_sqlite(db, 'main')
            db.execute('ATTACH DATABASE ? AS source', (source_catalog.as_uri() + '?mode=ro&immutable=1',))
            affected = set()
            rows = db.execute(
                "SELECT k.vehicle_id,k.group_id,n.raw_name,n.name_ko "
                "FROM vehicle_keys k JOIN source.vehicles v ON v.vehicle_id=k.vehicle_id "
                "JOIN source.models n ON n.model_id=v.model_id "
                "WHERE k.brand='jeep' AND k.root != 'wagoneers'"
            ).fetchall()
            for vid, old_group, raw, ko in rows:
                if not any(_AV_WAGONEER_S.match(str(s or '')) for s in (raw, ko)):
                    continue
                parts = json.loads(old_group)
                if not isinstance(parts, list) or len(parts) != 5 or parts[0] != 'jeep':
                    raise ValueError('Cannot safely split Wagoneer S group: ' + str(old_group))
                parts[1] = 'wagoneers'
                new_group = json.dumps(parts, ensure_ascii=False, separators=(',', ':'))
                db.execute("UPDATE vehicle_keys SET root='wagoneers',group_id=? WHERE vehicle_id=?", (new_group, vid))
                affected.update((old_group, new_group))
            # Wikidata Q140798012 explicitly identifies the newly unveiled
            # Mercedes-Benz GLA H248. Do not merge it into the older H247.
            row = db.execute('SELECT group_id,body,gen,face FROM vehicle_keys WHERE vehicle_id=?',
                             ('AV-A81975DF6A662CB60604',)).fetchone()
            if row:
                old_group, body, gen, face = row
                new_group = json.dumps(['mercedesbenz','glah248',body,gen,face],
                                       ensure_ascii=False,separators=(',', ':'))
                db.execute("UPDATE vehicle_keys SET brand='mercedesbenz',origin='DE',root='glah248',group_id=? "
                           'WHERE vehicle_id=?', (new_group,'AV-A81975DF6A662CB60604'))
                affected.update((old_group,new_group))
            # The source maker is DR Automobiles Groupe. In the previous index,
            # inference based on the word EVO incorrectly assigned all of its
            # records to Mitsubishi, including DR and ICH-X models.
            dr_rows = db.execute(
                "SELECT k.vehicle_id,k.group_id,k.root,k.body,k.gen,k.face "
                "FROM vehicle_keys k JOIN source.vehicles v ON v.vehicle_id=k.vehicle_id "
                "JOIN source.models n ON n.model_id=v.model_id "
                "JOIN source.makers m ON m.maker_id=n.maker_id "
                "WHERE (m.name_original='DR Automobiles Groupe' OR "
                "(m.name_original='DR' AND UPPER(n.raw_name) LIKE 'DR%')) AND k.brand='mitsubishi'"
            ).fetchall()
            for vid, old_group, root, body, gen, face in dr_rows:
                group = json.dumps(['drautomobiles',root,body,gen,face],ensure_ascii=False,separators=(',', ':'))
                db.execute("UPDATE vehicle_keys SET brand='drautomobiles',origin='IT',group_id=? WHERE vehicle_id=?",
                           (group,vid))
                affected.update((old_group,group))
            # Source-linked manufacturer or equivalence evidence for records
            # whose Wikidata item did not have a label in any language.
            maker_fixes = list(_AV_QID_MAKER_FIXES)
            maker_fixes.extend((qid,item['brand'],item['origin'],item['vehicle_id'])
                               for qid,item in _av_qid_source_labels().items()
                               if item.get('evidence') == 'wikidata-manufacturer-exact-match')
            for qid, brand, origin, vid in maker_fixes:
                root=qid.lower()
                existing = db.execute('SELECT k.group_id,k.body,k.gen,k.face FROM vehicle_keys k '
                                      'JOIN source.vehicles v ON v.vehicle_id=k.vehicle_id '
                                      'JOIN source.models n ON n.model_id=v.model_id '
                                      'WHERE k.vehicle_id=? AND n.raw_name=?',(vid,qid)).fetchone()
                if existing:
                    old_group, body, gen, face = existing
                    group=json.dumps([brand,root,body,gen,face],ensure_ascii=False,separators=(',',':'))
                    db.execute('UPDATE vehicle_keys SET brand=?,origin=?,root=?,group_id=? WHERE vehicle_id=?',
                               (brand,origin,root,group,vid))
                    affected.update((old_group,group))
            # The source's 2005 claim conflicts with the 2003 debut of the
            # Fulvia concept named in its earlier source revision.
            db.execute('UPDATE vehicle_keys SET year=? WHERE vehicle_id=?',
                       (2003,'AV-6A57A12A0F8EFF85342D'))
            for group in affected:
                db.execute('DELETE FROM cards WHERE group_id=?', (group,))
                db.execute('INSERT INTO cards SELECT group_id,MIN(year),MAX(year),COUNT(DISTINCT year),COUNT(*) '
                           'FROM vehicle_keys WHERE group_id=? GROUP BY group_id', (group,))
            db.commit()
        os.replace(output, target)
    return target

# Correct the exact source identifier in a derived database; the original
# database and the stable vehicle ID remain untouched.
_AV_Q140798012_PRE_DATABASE = database_path

def _av_qid_source_path():
    candidate = ROOT / 'qid_source_labels.json'
    return candidate if candidate.is_file() else Path(__file__).resolve().parent / 'qid_source_labels.json'

@functools.lru_cache(maxsize=1)
def _av_qid_source_labels():
    path = _av_qid_source_path()
    if not path.is_file():
        return {}
    with path.open(encoding='utf-8') as data:
        return json.load(data)

@_build_once
def database_path():
    source = _AV_Q140798012_PRE_DATABASE()
    stat = source.stat()
    label_path = _av_qid_source_path()
    label_hash = hashlib.sha256(label_path.read_bytes()).hexdigest() if label_path.is_file() else 'none'
    fingerprint = hashlib.sha256(
        f'{source.resolve()}:{stat.st_size}:{stat.st_mtime_ns}:{label_hash}:qid-gla-dr-bulk-r4'.encode()
    ).hexdigest()[:24]
    target = _database_cache_dir() / f'autoverse_qid_{fingerprint}.sqlite'
    if target.is_file():
        return target
    with tempfile.TemporaryDirectory(prefix='autoverse_qid_',dir=_database_cache_dir()) as temporary:
        output = Path(temporary)/'catalog.sqlite'
        shutil.copyfile(source,output)
        with sqlite3.connect(output) as db:
            _configure_sqlite(db,'main')
            # One scan and batched updates; never scan the 280k-model table once
            # per label in the memory-constrained hosted process.
            labels = _av_qid_source_labels()
            records = db.execute("SELECT model_id,raw_name,search_text FROM models WHERE raw_name GLOB 'Q[0-9]*'").fetchall()
            counts = {}
            for _, raw, _ in records:
                counts[raw] = counts.get(raw,0) + 1
            updates = [(labels[raw]['label'], str(search or '')+'|'+normalize(labels[raw]['label']), model_id)
                       for model_id, raw, search in records if raw in labels and counts[raw] == 1]
            db.executemany('UPDATE models SET name_ko=?,search_text=? WHERE model_id=?',updates)
            maker = db.execute("SELECT maker_id FROM makers WHERE maker_key='mercedesbenz'").fetchone()
            model = db.execute("SELECT model_id FROM models WHERE raw_name='Q140798012'").fetchall()
            if maker and len(model)==1:
                db.execute('UPDATE models SET maker_id=?,name_ko=?,search_text=?,initials=? WHERE model_id=?',
                           (maker[0],'GLA (H248)',normalize('GLA H248 Mercedes Benz 메르세데스 벤츠 Q140798012'),'',model[0][0]))
                cols={r[1] for r in db.execute('PRAGMA table_info(vehicles)')}
                if 'origin_override' in cols:
                    db.execute('UPDATE vehicles SET origin_override=? WHERE vehicle_id=?',
                               ('DE','AV-A81975DF6A662CB60604'))
            dr_labels = {'Q107357059':'EVO 3', 'Q115668517':'DR 7.0',
                         'Q122780476':'ICH-X K2', 'Q133828814':'EVO 6 (2024)',
                         'Q133829013':'EVO Cross 4', 'Q56316148':'DR 2',
                         'Q96337308':'DR F35'}
            for qid, label in dr_labels.items():
                rows = db.execute('SELECT n.model_id,n.search_text FROM models n '
                                  'JOIN makers m ON m.maker_id=n.maker_id '
                                  'WHERE n.raw_name=? AND m.name_original=?',
                                  (qid,'DR Automobiles Groupe')).fetchall()
                if len(rows)==1:
                    db.execute('UPDATE models SET name_ko=?,search_text=? WHERE model_id=?',
                               (label,str(rows[0][1] or '')+'|'+normalize(label),rows[0][0]))
            maker_fixes = list(_AV_QID_MAKER_FIXES)
            maker_fixes.extend((qid,item['brand'],item['origin'],item['vehicle_id'])
                               for qid,item in _av_qid_source_labels().items()
                               if item.get('evidence') == 'wikidata-manufacturer-exact-match')
            for qid, brand, origin, vid in maker_fixes:
                maker = db.execute('SELECT maker_id FROM makers WHERE maker_key=?',(brand,)).fetchone()
                if maker:
                    db.execute('UPDATE models SET maker_id=? WHERE raw_name=? AND model_id IN '
                               '(SELECT model_id FROM vehicles WHERE vehicle_id=?)',(maker[0],qid,vid))
                    db.execute('UPDATE vehicles SET origin_override=? WHERE vehicle_id=?',(origin,vid))
            db.execute("UPDATE vehicles SET year=2003,year_kind='introduction',year_label_ko='2003년 콘셉트카 공개' "
                       "WHERE vehicle_id='AV-6A57A12A0F8EFF85342D'")
            db.commit()
        os.replace(output,target)
    return target

_AV_V10_LABELS[('mercedesbenz','glah248')] = 'GLA (H248)'
_AV19_LABELS[('mercedesbenz','glah248')] = 'GLA (H248)'

# Show the sourced manufacturer group and retain its country and search alias.
_AV_KNOWN_BRANDS['drautomobiles'] = 'IT'
_AV_MAKER_NAMES['drautomobiles'] = 'DR Automobiles Groupe'
_AV_DISPLAY_BRANDS['drautomobiles'] = 'DR Automobiles Groupe'
for _alias in ('drautomobiles','drautomobilesgroupe','디알오토모빌','디아르오터모빌즈그루프'):
    _AV19_BRAND_KEYS[_alias] = 'drautomobiles'
    _AV_PRESENTATION_BRAND_QUERY.setdefault(normalize(_alias),set()).add('drautomobiles')

_AV_DR_QID_LABELS = {'Q107357059':'EVO 3', 'Q115668517':'DR 7.0',
                     'Q122780476':'ICH-X K2', 'Q133828814':'EVO 6 (2024)',
                     'Q133829013':'EVO Cross 4', 'Q56316148':'DR 2',
                     'Q96337308':'DR F35'}
_AV_PRE_DR_MODEL_LABEL = normalize_catalog_model
def normalize_catalog_model(brand,root,label,raw='',maker=''):
    qid = str(raw or root or '').upper()
    if brand == 'drautomobiles' and qid in _AV_DR_QID_LABELS:
        return _AV_DR_QID_LABELS[qid]
    item = _av_qid_source_labels().get(qid)
    if item and brand == item.get('brand'):
        return item['label']
    return _AV_PRE_DR_MODEL_LABEL(brand,root,label,raw,maker)

