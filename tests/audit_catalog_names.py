"""Exhaustive mechanical naming audit; candidates are not automatic deletions."""
import csv
import json
import re
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path
import classic_research as cr
import research_catalog as rc

UNKNOWN = {"", None, "unverified", "unknown"}
CODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .+\-/()]*$")
NUMBERED = re.compile(r"(?i)^(?:[a-z]{0,5}[-. ]?\d{1,5}[a-z]{0,5}|\d{1,5}|[a-z]{1,3})$")

def run(c, ic, output=Path("catalog-name-audit")):
    output.mkdir(exist_ok=True)
    # Exact source labels and display-only corrections must preserve vehicle
    # family boundaries and avoid interpreting engine descriptions as names.
    for brand,raw,expected in (
        ('infiniti','Infiniti G35 · 3.5L V6 5AT AWD (309 HP)','G35'),
        ('infiniti','Infiniti EX · 3.7L V6 7AT RWD (325 HP)','EX'),
        ('lincoln','Lincoln MKX · 3.7L Cyclone V6 6AT AWD (303 HP)','MKX'),
        ('tata','Tata MOTORS Nano · 0.6L 4MT RWD (38 HP)','나노'),
        ('citroen','시트로엥 CITROEN 2CV · 0.4L 4MT FWD (10 HP)','2CV'),
    ):
        assert c.normalize_catalog_model(brand,'','V6 5AT',raw)==expected,(brand,raw)
    assert c._av_name_identity('infiniti','Infiniti G35 · 3.5L V6 5AT AWD (309 HP)','',2006)[0]=='g35'
    assert c._av_name_identity('infiniti','Infiniti EX · 3.7L V6 7AT RWD (325 HP)','',2013)[0]=='ex'
    assert c.normalize_catalog_model('dethleffs','trend','TREND','TREND T 7057 DBM')=='TREND T 7057 DBM'
    assert c.normalize_catalog_model('chausson','718','CHAUSSON','CHAUSSON 718 XLB')=='718 XLB'
    assert c._av19_strip('Gordon Murray Automotive T.33','gordonmurrayautomotive')=='T.33'
    assert c._av19_strip('Bufori La Joya','bufori')=='La Joya'
    assert c._av19_strip('Fordson','ford')=='Fordson'
    print("Verified spec-head, camper and manufacturer display regressions passed",flush=True)
    # Every exact bilingual mapping must resolve to a single identity without
    # replacing another existing alias. Chassis/body/facelift remain separate.
    for (brand,alias),root in c._AV19_EXACT_BILINGUAL.items():
        assert c._AV_V10_ALIASES[(brand,alias)]==root,(brand,alias,root)
    for brand,raw,ko,root in (
        ('hyundai','Hyundai NEXO','현대 넥쏘','nexo'),
        ('kia','Stinger AWD','기아 스팅어 AWD','stinger'),
        ('daewoo','Daewoo Winstorm','대우 윈스톰','winstorm'),
        ('daewoo','Daewoo Gentra','대우 젠트라','gentra'),
        ('daewoo','Daewoo Tosca','대우 토스카','tosca'),
        ('daewoo','Daewoo Statesman','대우 스테이츠맨','statesman'),
    ):
        assert c._av_name_identity(brand,raw,'',2006)[0]==c._av_name_identity(brand,ko,'',2006)[0]==root,(brand,raw,ko)
    assert c._av_name_identity('honda','Civic del Sol','',1995)[0]!=c._av_name_identity('honda','Civic','',1995)[0]
    assert c._av_name_identity('hyundai','IONIQ','',2022)[0]!=c._av_name_identity('hyundai','IONIQ 5','',2022)[0]
    print("Audited exact bilingual family regressions passed",flush=True)
    # Mercedes AMG model codes must not be misread as BMW chassis identifiers.
    assert c._av_version('mercedesbenz','eclass','E63 AMG','')[0] != 'e63'
    assert c._av_version('mercedesbenz','gclass','G50','')[0] != 'g50'
    assert c._av_version('mercedesbenz','gclass','W463 G 63 AMG','')[0] == 'w463'
    assert c._av_version('bmw','3series','3 Series (E46)','')[0] == 'e46'
    print("Brand-specific chassis regressions passed",flush=True)
    # The Alpine model line of Landini tractors is not the French car marque.
    assert c._av14_choose_brand('raw-7992bbe986e98067','란디니','Alpine 65','') == 'landini'
    assert c._AV_KNOWN_BRANDS['landini']=='IT'
    print("Landini source-key regression passed",flush=True)
    # Source-scoped model discrimination must not collapse unrelated makes.
    for key,label,raw,expected in (
        ('raw-f69e1b00908837bf','피지오','HEMERA','pgofrance'),
        ('raw-f69e1b00908837bf','피지오','Bug Racer 600','pgotaiwan'),
        ('raw-f69e1b00908837bf','피지오','Q2044079',None),
        ('raw-f709dff367cf082a','재크 자동차','JAC Jiayue A5','jac'),
        ('raw-f709dff367cf082a','재크 자동차','Maextro S800',None),
        ('raw-9808bacee06d06de','에스에이아이씨 - 지엠 - 우링','Baojun 360','baojun'),
        ('raw-9808bacee06d06de','에스에이아이씨 - 지엠 - 우링','우링 에어 EV','wuling'),
        ('raw-dea051b50c78b70b','비엠더벌우/ 에이엘피아이엔에이','BMW ALPINA B5','alpina'),
        ('raw-dea051b50c78b70b','비엠더벌우/ 에이엘피아이엔에이','-',None),
        ('raw-unrelated','피지오','HEMERA',None),
    ):
        assert c._av30_split_maker(key,label,raw,'')==expected,(key,label,raw,expected)
    assert c._AV_KNOWN_BRANDS['pgotaiwan']=='TW'
    assert c._AV_KNOWN_BRANDS['pgofrance']=='FR'
    print("Model-specific manufacturer split regression passed",flush=True)
    # Corporate groups can contain competing brands; do not treat group names
    # as blanket aliases and preserve unresolved model codes.
    for key,label,raw,expected in (
        ('raw-56d88922d62e9d1e','디에이아이엠엘이아르씨에이치아르와이에스엘이아르','G 55 AMG','mercedesbenz'),
        ('raw-bb4aee997ded14c6','디에이아이엠엘이아르씨에이치아르와이에스엘이아르','DAIMLERCHRYSLER 300C','chrysler'),
        ('raw-bb4aee997ded14c6','디에이아이엠엘이아르씨에이치아르와이에스엘이아르','DAIMLERCHRYSLER CHEROKEE','jeep'),
        ('raw-56d88922d62e9d1e','디에이아이엠엘이아르씨에이치아르와이에스엘이아르','DODGE DURANGO','dodge'),
        ('raw-56d88922d62e9d1e','디에이아이엠엘이아르씨에이치아르와이에스엘이아르','HYMER S820',None),
        ('raw-48d12c6d4f8af069','재그아 랜드 로버 리미티드','JAGUAR XF SPORTBRAKE','jaguar'),
        ('raw-48d12c6d4f8af069','재그아 랜드 로버 리미티드','RANGE ROVER EVOQUE','landrover'),
        ('raw-48d12c6d4f8af069','재그아 랜드 로버 리미티드','90',None),
        ('raw-9e70ced7c4640c3b','에이엠시 지프','CJ-7','jeep'),
        ('raw-9e70ced7c4640c3b','에이엠시 지프','PACER','amc'),
        ('raw-unrelated','재그아 랜드 로버 리미티드','XE',None),
    ):
        assert c._av32_group_marque(key,label,raw)==expected,(key,label,raw,expected)
    print("Corporate-group marque separation regressions passed",flush=True)
    for key,label,raw,expected in (
        ('raw-cf893fc7f66611f4','데임러','DOUBLE SIX VANDEN PLAS','daimler'),
        ('raw-cf893fc7f66611f4','데임러','G 500',None),
        ('raw-cf893fc7f66611f4','데임러','JAGUAR SOVEREIGN',None),
        ('raw-bb714db371600102','브리티시 모터 코퍼레이션','Austin-Healey 3000','austinhealey'),
        ('raw-bb714db371600102','브리티시 모터 코퍼레이션','Morris Oxford','morris'),
        ('raw-bb714db371600102','브리티시 모터 코퍼레이션','BMC ADO16',None),
        ('raw-c94d0493a9044cd3','에스에이엘이이엔','SALEEN S7','saleen'),
        ('raw-1d2bba5d0b809383','반드','EQUIPE','bond'),
        ('raw-0f12541afcce175f','애크세스','AX 600 4WD','accessmotor'),
        ('raw-unrelated','데임러','SOVEREIGN',None),
    ):
        assert c._av33_recover(key,label,raw)==expected,(key,label,raw,expected)
    print("Source-scoped marque recovery regressions passed",flush=True)
    counts = Counter()
    samples = defaultdict(list)
    maker_inventory = Counter()
    latin_families = set()
    # Exact previously unresolved counts from audit 47687644152.
    target_1096 = {
        "raw-2349869694bd2948": ("deutzfahr",325),
        "raw-ff3390557335ba88": ("same",217),
        "raw-ea9f632950e37525": ("ktm",173),
        "raw-804f6561c659ceb3": ("aprilia",111),
        "raw-7eceb604abc58ac8": ("komatsu",95),
        "raw-adb4654a8477635e": ("motoguzzi",92),
        "raw-d3dc20aa0f3d4996": ("indian",83),
    }
    target_results = defaultdict(Counter)
    target_rows = []
    unresolved_rows = []
    rule_outcomes = Counter()
    assert sum(n for _,n in target_1096.values()) == 1096
    with (output / "findings.tsv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t")
        writer.writerow(("check", "scope", "country", "maker_key", "maker_label", "model_label", "raw_model",
                         "vehicle_id", "group_id", "year", "root", "body", "generation", "facelift", "notes"))
        def emit(kind, scope, row, note=""):
            counts[kind] += 1
            fields = [kind, scope, row.get("origin_code"), row.get("maker_key"), row.get("maker_ko"),
                      row.get("model_ko"), row.get("raw_model"), row.get("vehicle_id"), row.get("av_group"),
                      row.get("year"), row.get("av_root"), row.get("av_body"), row.get("kept_gen"), row.get("kept_face"), note]
            writer.writerow(fields)
            if len(samples[kind]) < 12:
                samples[kind].append(fields[1:])

        @lru_cache(maxsize=8192)
        def cleaned(brand, name, maker):
            return c._av19_strip(name, brand, maker)

        def token(value):
            return c._av_v10_token(value)

        def identity(row):
            return (row.get("origin_code"), row.get("maker_key"), row.get("av_root"),
                    row.get("av_body"), row.get("kept_gen"), row.get("kept_face"))

        def label_key(row):
            return (row.get("origin_code"), row.get("maker_key"), token(row.get("model_ko")))

        def compatible(a,b):
            return all(x == y or x in UNKNOWN or y in UNKNOWN for x,y in zip(a,b))

        def scan_cards(rows, scope, year=None, check_english=True):
            seen_ids = set()
            by_label = defaultdict(list)
            by_maker = defaultdict(set)
            by_identity = defaultdict(list)
            for row in rows:
                counts[scope+"_cards_scanned"] += 1
                brand = row.get("maker_key") or ""
                maker = row.get("maker_ko") or ""
                name = row.get("model_ko") or ""
                vid = row.get("vehicle_id")
                if not vid or not name.strip() or not maker.strip():
                    emit("missing_display_field",scope,row)
                if vid in seen_ids:
                    emit("repeated_vehicle_id",scope,row)
                seen_ids.add(vid)
                if brand != "unidentified" and cleaned(brand,name,maker) != name.strip():
                    emit("remaining_maker_prefix",scope,row)
                if brand != "unidentified" and token(maker):
                    by_maker[(row.get("origin_code"),token(maker))].add(brand)
                canonical = c._AV19_BRAND_KEYS.get(token(brand),brand)
                if canonical != brand:
                    emit("noncanonical_maker_key",scope,row,canonical)
                if check_english and re.search("[A-Za-z]",name) and not re.search("[가-힣]",name):
                    latin_families.add((brand,row.get('av_root'),name))
                    counts["latin_display_cards"] += 1
                    if NUMBERED.fullmatch(name.strip()):
                        counts["latin_code_like_cards"] += 1
                    else:
                        # A Latin model name can be intentional; never auto-transliterate.
                        emit("latin_name_review",scope,row,"Korean usage requires independent evidence")
                if brand != "unidentified" and token(name):
                    by_label[(row.get('year'),*label_key(row)) if scope=='sales_all' else label_key(row)].append(row)
                if brand != "unidentified" and row.get("av_root"):
                    by_identity[(row.get('year'),*identity(row)) if scope=='sales_all' else identity(row)].append(row)
            for key, brands in by_maker.items():
                if len(brands)>1:
                    emit("maker_label_collision",scope,{"origin_code":key[0],"maker_ko":key[1],"year":year},
                         json.dumps(sorted(brands),ensure_ascii=False))
            for key, group in by_identity.items():
                if len({r.get("vehicle_id") for r in group})>1:
                    for row in group:
                        emit("same_structural_identity_review",scope,row,"Compare evidence and periods; not an automatic merge")
            for key, group in by_label.items():
                if len(group)<2:continue
                identities = {identity(row) for row in group}
                if len(identities)<2:continue
                versions = defaultdict(list)
                for row in group:
                    versions[identity(row)].append(row)
                # Compare only the unique structural variants; known different
                # bodies/generations/facelifts must not be merged.
                keys = list(versions)
                ambiguous = set()
                for i,a in enumerate(keys):
                    for b in keys[i+1:]:
                        if compatible(a[3:],b[3:]):
                            ambiguous.add(a)
                            ambiguous.add(b)
                for key2 in ambiguous:
                    for row in versions[key2]:
                        emit("same_label_compatible_version_review",scope,row,"Different identity keys, overlapping or unspecified version")
                        # Keep the original metric for comparison. Separately
                        # count placeholders and incomplete-version cards so
                        # they are not misrepresented as proven duplicates.
                        if str(row.get("av_root") or "").startswith("unidentified:") or row.get("model_ko")=="모델명 미확인":
                            counts["compatible_review_missing_model_name"] += 1
                        elif sum(r.get("av_root")==row.get("av_root") for r in group)>1:
                            counts["compatible_review_same_root"] += 1
                        else:
                            counts["compatible_review_other_root"] += 1
                counts["same_label_distinct_version_groups"] += len(keys)-len(ambiguous)

        # Every installed source observation is scanned, including records that
        # are intentionally excluded from the visible catalog.
        with c.connection() as db:
            counts["source_rows_expected"] = db.execute("SELECT COUNT(*) FROM vehicles").fetchone()[0]
            counts["index_rows_expected"] = db.execute("SELECT COUNT(*) FROM av_idx.vehicle_keys").fetchone()[0]
            year_bounds = db.execute("SELECT MIN(year),MAX(year) FROM av_idx.vehicle_keys").fetchone()
            cursor = db.execute("""
                SELECT v.vehicle_id,v.year,n.raw_name,n.name_ko,m.maker_key,m.name_ko,
                       k.brand,k.origin,k.root,k.body,k.gen,k.face,k.group_id
                FROM vehicles v JOIN models n ON n.model_id=v.model_id
                JOIN makers m ON m.maker_id=n.maker_id
                LEFT JOIN av_idx.vehicle_keys k ON k.vehicle_id=v.vehicle_id
            """)
            for vid,year,raw,ko,source_maker,source_label,brand,country,root,body,gen,face,gid in cursor:
                counts["source_rows_scanned"] += 1
                row = dict(vehicle_id=vid,year=year,raw_model=raw,model_ko=ko,maker_key=brand,maker_ko=source_label,
                           origin_code=country,av_root=root,av_body=body,kept_gen=gen,kept_face=face,av_group=gid)
                maker_inventory[(source_maker,source_label,brand,country)] += 1
                coach=getattr(c,"_AV19_COACH_LOOKUP",{}).get((str(source_maker).casefold(),c._av14_key(source_label)))
                if coach:
                    expected,chassis=coach
                    rule_outcomes[(source_maker,source_label,'coachbuilder',expected,brand,country)] += 1
                    counts["coachbuilder_source_rows"] += 1
                    if brand==expected:
                        counts["coachbuilder_resolved_rows"] += 1
                    elif brand=="unidentified":
                        emit("coachbuilder_unresolved","source",row,expected)
                    elif brand==chassis:
                        counts["coachbuilder_existing_chassis_assignment"] += 1
                    else:
                        counts["coachbuilder_other_identified_brand"] += 1
                if source_maker=='raw-7992bbe986e98067' and c._av14_key(source_label)=='란디니':
                    counts["landini_source_rows"] += 1
                    if brand=='landini' and country=='IT':
                        counts["landini_corrected_rows"] += 1
                    else:
                        emit("landini_wrong_brand_or_origin","source",row,"Expected Landini / IT")
                if source_maker in target_1096:
                    target, baseline = target_1096[source_maker]
                    outcome = ("resolved" if brand == target else
                               "unresolved" if brand == "unidentified" else
                               "different_identified_brand_review")
                    target_results[source_maker][outcome] += 1
                    target_rows.append((vid,year,source_maker,source_label,raw,ko,target,brand,country,outcome))
                pair=(str(source_maker).casefold(),c._av14_key(source_label))
                intended=c._AV19_AUDITED_MAKER_PAIRS.get(pair)
                if intended:
                    rule_outcomes[(source_maker,source_label,'maker_alias',intended,brand,country)] += 1
                    counts["audited_maker_source_rows"] += 1
                    if brand==intended:
                        counts["audited_maker_resolved_rows"] += 1
                    else:
                        emit("audited_maker_unresolved_or_conflicting","source",row,intended)
                if not gid or not root:
                    emit("missing_source_identity","source",row)
                if not raw and not ko:
                    emit("missing_source_model","source",row)
                split_expected=(c._av30_split_maker(source_maker,source_label,raw,ko) or c._av32_group_marque(source_maker,source_label,raw))
                if split_expected:
                    counts['model_split_source_rows'] += 1
                    if brand==split_expected:
                        counts['model_split_resolved_rows'] += 1
                    elif brand=='unidentified':
                        counts['model_split_unresolved_rows'] += 1
                        emit('model_split_unresolved','source',row,split_expected)
                    else:
                        counts['model_split_existing_other_brand'] += 1
                        emit('model_split_existing_other_brand','source',row,split_expected)
                if brand == "unidentified":
                    counts["unresolved_maker_source_rows"] += 1
                    unresolved_rows.append((vid,year,source_maker,source_label,raw,ko,root,body,gen,face,gid,country))
                if raw and cleaned(brand,raw,source_label) != raw.strip():
                    counts["source_raw_maker_prefix_rows"] += 1
                if ko and cleaned(brand,ko,source_label) != ko.strip():
                    counts["source_ko_maker_prefix_rows"] += 1
            # Exact same source name and exact same indexed version but
            # different groups in a single year. Preserve all candidate IDs.
            sql = """
                SELECT k.origin,k.brand,v.year,n.raw_name,k.body,k.gen,k.face,
                       COUNT(DISTINCT k.group_id),GROUP_CONCAT(DISTINCT k.group_id)
                FROM av_idx.vehicle_keys k JOIN vehicles v ON v.vehicle_id=k.vehicle_id
                JOIN models n ON n.model_id=v.model_id
                WHERE k.brand!='unidentified'
                GROUP BY k.origin,k.brand,v.year,LOWER(TRIM(n.raw_name)),k.body,k.gen,k.face
                HAVING COUNT(DISTINCT k.group_id)>1
            """
            for country,brand,year,raw,body,gen,face,n,gids in db.execute(sql):
                emit("exact_source_name_split_review","source",dict(origin_code=country,maker_key=brand,year=year,
                     raw_model=raw,av_body=body,kept_gen=gen,kept_face=face,av_group=gids),str(n))
        assert counts["source_rows_scanned"] == counts["source_rows_expected"] == counts["index_rows_expected"]
        assert counts["missing_source_identity"] == 0
        # Report every source observation of the seven keys, not just cards.
        # Baseline keys also contained independently identified other-brand
        # records: retain them for review instead of forcing 100% assignment.
        with (output/"target_1096_records.tsv").open("w",encoding="utf-8",newline="") as file:
            out=csv.writer(file,delimiter="\t")
            out.writerow(("vehicle_id","year","source_maker_key","source_maker_label","raw_model","model_ko","expected_brand","resolved_brand","origin","status"))
            out.writerows(target_rows)
        summary_1096 = {}
        for key,(target,baseline) in target_1096.items():
            actual=target_results[key]
            summary_1096[target]={"previously_unresolved":baseline,**dict(actual),"total_key_rows":sum(actual.values())}
            assert sum(actual.values()) >= baseline, (key,baseline,actual)
        (output/"target_1096_summary.json").write_text(json.dumps(summary_1096,ensure_ascii=False,indent=2),encoding="utf-8")
        print("TARGET_1096_RECOVERY",json.dumps(summary_1096,ensure_ascii=False),flush=True)
        assert len(unresolved_rows) == counts['unresolved_maker_source_rows']
        with (output/'unresolved_maker_rows.tsv').open('w',encoding='utf-8',newline='') as file:
            out=csv.writer(file,delimiter='\t')
            out.writerow(('vehicle_id','source_year','source_maker_key','source_maker_label','raw_model','model_ko','root','body','generation','facelift','group_id','resolved_origin'))
            out.writerows(sorted(unresolved_rows,key=lambda row:(str(row[2]),str(row[4]),str(row[0]))))
        with (output/'maker_rule_outcomes.tsv').open('w',encoding='utf-8',newline='') as file:
            out=csv.writer(file,delimiter='\t')
            out.writerow(('source_maker_key','source_maker_label','rule_type','expected_brand','actual_brand','origin','source_rows'))
            for fields,n in sorted(rule_outcomes.items(),key=lambda item:str(item[0])):
                out.writerow((*fields,n))
        assert sum(rule_outcomes.values()) == counts['audited_maker_source_rows'] + counts['coachbuilder_source_rows']
        print("EXHAUSTIVE SOURCE SCAN", json.dumps(dict(counts),ensure_ascii=False),flush=True)

        full = c.search("",None,None,None,False,False,1,None)["rows"]
        scan_cards(full,"catalog_all")
        assert len({r["av_group"] for r in full}) == len(full)
        del full
        sales = list(c._sale_cards().values())
        scan_cards(sales,"sales_all")
        counts["sale_evidence_rows"] = len(c._SALE_DATA["records"])
        ic._build()
        counts["historical_source_rows"] = len(ic.rows)
        history_keys = defaultdict(set)
        for row in ic.rows:
            counts["historical_source_rows_scanned"] += 1
            if not rc.is_vehicle(row):
                counts['historical_support_rows'] += 1
                continue
            raw = rc.value(row,cr.NAME)
            ko = rc.value(row,cr.NAME_KO)
            maker = rc.value(row,cr.MAKER)
            year = cr.year_num(row.get(cr.YEAR))
            brand = c._av_canonical_brand_year(maker,raw,ko,year) if maker else 'unidentified'
            country = rc.COUNTRIES.get(rc.value(row,cr.COUNTRY),'UNKNOWN')
            audit_row = dict(vehicle_id=row.get(cr.ID),maker_key=brand,maker_ko=maker,origin_code=country,year=year,raw_model=raw,model_ko=ko)
            if not maker or brand=='unidentified':
                emit('historical_unresolved_maker','history_source',audit_row)
            if not raw and not ko:
                emit('missing_source_model','history_source',audit_row)
            key = token(cleaned(brand,raw or ko,maker))
            if key and brand!='unidentified':
                history_keys[(country,brand,year,key)].add(row.get(cr.ID))
        for (country,brand,year,key), ids in history_keys.items():
            if len(ids)>1:
                emit('historical_same_name_source_review','history_source',dict(origin_code=country,maker_key=brand,year=year,av_root=key),json.dumps(sorted(ids),ensure_ascii=False))
        scan_cards([card for card, years in ic._cards.values()],"history_all")
        annual_country = defaultdict(Counter)
        # Every annual view, including history-only years and records in the
        # future that the checked-in source explicitly contains.
        years=set(range(1769,2027))
        if year_bounds[0] is not None:
            years.update(range(max(1600,year_bounds[0]),min(2100,year_bounds[1])+1))
        for _, documented in ic._cards.values():
            years.update(y for y in documented if 1600<=y<=2100)
        years.update(row["year"] for row in sales if row.get("year") is not None)
        for year in sorted(years):
            rows=ic.annual_records("",year,False)
            annual_country[year].update(r.get("origin_code") or "UNKNOWN" for r in rows)
            scan_cards(rows,"annual",year,check_english=False)
            counts["annual_years_scanned"] += 1
            if year%25==0 or year==max(years):
                print("ANNUAL AUDIT",year,"cards",counts["annual_cards_scanned"],flush=True)
        # Compare the source-year matrix against the strict calendar view.
        # Raw year/registration records do not become confirmed production.
        with c.connection() as db:
            source_country_year={(str(country),int(year)):int(n) for country,year,n in db.execute(
                "SELECT origin,year,COUNT(DISTINCT group_id) FROM av_idx.vehicle_keys "
                "WHERE year IS NOT NULL AND origin IS NOT NULL GROUP BY origin,year")}
        # Include even map countries with no source rows at all. The map
        # list contains territories and historical codes, not only modern states.
        mapped_countries=set(c.country_names())
        historical_countries=set(rc.COUNTRIES.values())
        countries=sorted((mapped_countries | historical_countries |
                          {country for counter in annual_country.values() for country in counter} |
                          {country for country,_ in source_country_year}) - {"UNKNOWN",""})
        counts['country_codes_audited']=len(countries)
        counts['map_country_codes']=len(mapped_countries)

        country_gaps=defaultdict(list)
        country_source_only=defaultdict(list)
        with (output/'country_year_coverage.tsv').open('w',encoding='utf-8',newline='') as file:
            out=csv.writer(file,delimiter='\t')
            out.writerow(('country','year','visible_cards','source_year_groups','status'))
            for country in countries:
                active=[y for y in sorted(years) if annual_country[y][country]]
                raw_years={y for y in years if source_country_year.get((country,y),0)}
                if not active:counts['country_codes_without_verified_records']+=1
                if not active and not raw_years:counts['country_codes_without_any_records']+=1
                for y in sorted(years):
                    n=annual_country[y][country]
                    status='recorded' if n else ('no_country_source_records' if not active and not raw_years else 'no_verified_record')
                    # Former-state codes after dissolution are a classification review,
                    # not a missing-car candidate. Preserve all original records.
                    obsolete=(country=='DD' and y>1990) or (country=='SU' and y>1991)
                    if obsolete:
                        status='former_state_code_review' if n else 'former_state_not_applicable'
                        if n:counts['former_state_code_review_cells']+=1
                    elif not n and active and active[0]<y<active[-1]:
                        status='interior_gap_review'
                        counts['country_year_interior_gap_candidates']+=1
                        country_gaps[country].append(y)
                    raw=source_country_year.get((country,y),0)
                    if raw and not n:
                        counts['source_year_only_cells']+=1
                        country_source_only[country].append(y)
                        if status=='no_verified_record':status='source_year_only_review'
                    out.writerow((country,y,n,raw,status))
                    counts['country_year_cells_scanned']+=1
        for country in sorted(set(country_gaps)|set(country_source_only)):
            print('COUNTRY GAP DETAIL',country,'interior',','.join(map(str,country_gaps[country])),'source_only',','.join(map(str,country_source_only[country])),flush=True)
        print('COUNTRY YEAR COVERAGE',counts['country_year_cells_scanned'],counts['country_year_interior_gap_candidates'],flush=True)
        counts['latin_distinct_families_or_labels'] = len(latin_families)
        counts['source_maker_label_key_combinations'] = len(maker_inventory)
        with (output/'makers.tsv').open('w',encoding='utf-8',newline='') as file:
            out=csv.writer(file,delimiter='\t');out.writerow(('source_maker_key','source_maker_label','resolved_brand_key','origin','source_rows'))
            for fields,n in sorted(maker_inventory.items(),key=lambda item:(str(item[0]),item[1])):out.writerow((*fields,n))
        with (output/'latin_families.tsv').open('w',encoding='utf-8',newline='') as file:
            out=csv.writer(file,delimiter='\t');out.writerow(('brand','root','display_name'));out.writerows(sorted(latin_families,key=str))
        assert counts["repeated_vehicle_id"] == 0
        print("EXHAUSTIVE AUDIT SUMMARY",json.dumps(dict(counts),ensure_ascii=False),flush=True)
        for kind, rows in samples.items():
            if kind != "latin_name_review":
                print("FINDING",kind,json.dumps(rows,ensure_ascii=False),flush=True)
    (output/"summary.json").write_text(json.dumps({"counts":dict(counts),"examples":samples},ensure_ascii=False,indent=2),encoding="utf-8")
