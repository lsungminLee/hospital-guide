"""건강보험심사평가원 병원정보서비스(getHospBasisList)에서 전국 병·의원 목록을 받아
위치 칸(위도·경도 0.1도 = 약 10km)별로 data/hosp/<칸>.json 에 저장합니다.
진료시간은 국립중앙의료원 전국 병·의원 찾기 서비스에서 붙입니다(없으면 시간 없이).

심평원 서버가 자주 '오류 99'(바쁨)를 내서 한 번에 다 받기 어렵습니다. 그래서
받은 만큼 .cache/hosp/ 에 저장해 두고(Actions 캐시), 다음 실행 때 이어서 받습니다.
모든 진료과를 한 번씩 다 받은 뒤부터 data/hosp/ 를 만들고, 그 뒤엔 7일마다 새로 받습니다.

환경변수 DATA_GO_KR_KEY: 공공데이터포털 '일반 인증키(Decoding)'
환경변수 HOSP_BUDGET_MIN: 이번 실행에서 받기에 쓸 최대 시간(분, 기본 140)"""
import json, math, os, shutil, sys, time, urllib.parse, urllib.request
import re
import xml.etree.ElementTree as ET

URL = "https://apis.data.go.kr/B551182/hospInfoServicev2/getHospBasisList"
NMC = "https://apis.data.go.kr/B552657/HsptlAsembySearchService/"
PHARM = "https://apis.data.go.kr/B552657/ErmctInsttInfoInqireService/"  # 국립중앙의료원 전국 약국 정보 조회 서비스
PHARM_OUT = "data/pharm"
KEY = os.environ.get("DATA_GO_KR_KEY", "").strip()
# 앱에서 쓰는 진료과(심평원 진료과목코드)
# 치과는 진료과목 49로 거르면 치과의원이 거의 안 나와서 종별코드(clCd)로 받음: 51 치과의원, 41 치과병원
QUERY = {"c51": {"clCd": "51"}, "c41": {"clCd": "41"}}
AS_DEPT = {"c51": "49", "c41": "49"}
DEPTS = ["01", "02", "03", "04", "05", "06", "08", "09", "10", "11", "12", "13",
         "14", "15", "21", "23", "49", "c51", "c41"]
OUT = "data/hosp"
CACHE = ".cache/hosp"
REFRESH_DAYS = 7
DEADLINE = time.time() + float(os.environ.get("HOSP_BUDGET_MIN", "140")) * 60


def today():
    return time.strftime("%Y-%m-%d", time.gmtime(time.time() + 9 * 3600))


def stale(day):
    if not day:
        return True
    return time.time() - time.mktime(time.strptime(day, "%Y-%m-%d")) > REFRESH_DAYS * 86400


def left():
    return DEADLINE - time.time()


def load(name, default):
    try:
        with open(f"{CACHE}/{name}", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save(name, obj):
    os.makedirs(CACHE, exist_ok=True)
    tmp = f"{CACHE}/{name}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, f"{CACHE}/{name}")


class OutOfTime(Exception):
    pass


def call(params, url=URL):
    full = url + "?" + urllib.parse.urlencode(dict(params, ServiceKey=KEY))
    err = None
    for attempt in range(8):
        if left() < 60:
            raise OutOfTime()
        try:
            with urllib.request.urlopen(full, timeout=90) as r:
                body = r.read()
            root = ET.fromstring(body)
            code = root.findtext(".//resultCode") or root.findtext(".//returnReasonCode")
            if code not in (None, "00", "0000"):
                raise RuntimeError(f"오류 {code}: {root.findtext('.//resultMsg') or root.findtext('.//returnAuthMsg')}")
            total = int(root.findtext(".//totalCount") or 0)
            items = [{c.tag: (c.text or "").strip() for c in it} for it in root.iter("item")]
            return total, items
        except Exception as e:
            err = e
            print(f"  다시 시도 {attempt + 1}: {str(e)[:100]}", flush=True)
            time.sleep(min(10 * (attempt + 1), 60))
    raise err


def coord(it):
    try:
        x, y = float(it.get("XPos") or 0), float(it.get("YPos") or 0)
    except ValueError:
        return None
    if not x or not y:
        return None
    lon, lat = (x, y) if x > y else (y, x)
    if not (32 < lat < 39.5 and 124 < lon < 132):
        return None
    return round(lat, 5), round(lon, 5)


def fetch_depts(master, depts):
    """진료과별로 이어 받기. 다 받은 과는 depts[code]['ids'], 받는 중이면 'part'."""
    for code in DEPTS:
        st = depts.setdefault(code, {})
        if not st.get("part") and not stale(st.get("done")):
            continue
        part = st.setdefault("part", {"page": 1, "size": 300, "ids": []})
        try:
            while True:
                q = QUERY.get(code, {"dgsbjtCd": code})
                total, items = call(dict(q, pageNo=part["page"], numOfRows=part["size"]))
                if part["page"] == 1 and total and len(items) < min(part["size"], total):
                    part["size"] = max(len(items), 1)
                for it in items:
                    c = coord(it)
                    if not c:
                        continue
                    yk = it.get("ykiho") or (it.get("yadmNm", "") + "|" + it.get("addr", ""))
                    master[yk] = [it.get("yadmNm", ""), it.get("clCdNm", ""), it.get("addr", ""),
                                  it.get("telno", ""), c[0], c[1]]
                    part["ids"].append(yk)
                if not items or part["page"] * part["size"] >= total:
                    break
                part["page"] += 1
                if part["page"] % 10 == 0:
                    print(f"  진료과 {code}: {part['page'] * part['size']} / {total}", flush=True)
                    save("master.json", master)
                    save("depts.json", depts)
                time.sleep(0.3)
        except OutOfTime:
            print(f"진료과 {code}: 시간 다 써서 다음에 이어 받음 ({part['page']}쪽부터)", flush=True)
            return
        except Exception as e:
            print(f"진료과 {code}: 실패, 다음에 이어 받음 ({part['page']}쪽부터): {e}", flush=True)
            continue
        st["ids"] = sorted(set(part["ids"]))
        st["done"] = today()
        del st["part"]
        print(f"진료과 {code}: 완료 {len(st['ids'])}곳", flush=True)
        save("master.json", master)
        save("depts.json", depts)


def hhmm(v):
    v = (v or "").strip()
    return v if len(v) == 4 and v.isdigit() else ""


def fetch_hours(hours):
    """진료시간 이어 받기. hours = {"done", "rows": {이름: [[위도, 경도, 전화, 시간]]}, "part": {...}}"""
    if left() < 120 or (not hours.get("part") and not stale(hours.get("done"))):
        return
    part = hours.setdefault("part", {"op": "getHsptlMdcncFullDown", "page": 1, "size": 500, "rows": {}, "fails": 0})
    try:
        while True:
            total, items = call({"pageNo": part["page"], "numOfRows": part["size"]}, NMC + part["op"])
            if part["page"] == 1 and total and len(items) < min(part["size"], total):
                part["size"] = max(len(items), 1)
                total, items = call({"pageNo": 1, "numOfRows": part["size"]}, NMC + part["op"])
            for it in items:
                try:
                    lat, lon = float(it.get("wgs84Lat") or 0), float(it.get("wgs84Lon") or 0)
                except ValueError:
                    continue
                days = []
                for d in range(1, 9):
                    a, b = hhmm(it.get(f"dutyTime{d}s")), hhmm(it.get(f"dutyTime{d}c"))
                    days.append(a + b if a and b else "")
                if not any(days):
                    continue
                name = (it.get("dutyName") or "").replace(" ", "")
                tel = "".join(c for c in (it.get("dutyTel1") or "") if c.isdigit())
                part["rows"].setdefault(name, []).append([lat, lon, tel, ",".join(days)])
            if not items or part["page"] * part["size"] >= total:
                break
            part["page"] += 1
            if part["page"] % 20 == 0:
                print(f"  진료시간: {part['page'] * part['size']} / {total}", flush=True)
                save("hours.json", hours)
            time.sleep(0.2)
    except OutOfTime:
        print("진료시간: 시간 다 써서 다음에 이어 받음", flush=True)
        return
    except Exception as e:
        part["fails"] = part.get("fails", 0) + 1
        print(f"진료시간 {part['op']} 실패({part['fails']}번째): {e}", flush=True)
        busy = "오류 99" in str(e) or "504" in str(e) or "timed out" in str(e)
        if not busy and part["fails"] >= 2 and part["op"] == "getHsptlMdcncFullDown":
            part.update(op="getHsptlMdcncListInfoInqire", page=1, size=500, rows={}, fails=0)
        return
    hours["rows"] = part["rows"]
    hours["done"] = today()
    del hours["part"]
    print(f"진료시간: 완료 {sum(len(v) for v in hours['rows'].values())}곳", flush=True)


def days_of(it):
    days = []
    for d in range(1, 9):
        a, b = hhmm(it.get(f"dutyTime{d}s")), hhmm(it.get(f"dutyTime{d}c"))
        days.append(a + b if a and b else "")
    return ",".join(days)


def fetch_pharm(ph):
    """약국 이어 받기. ph = {"done", "rows": [[이름, 주소, 전화, 위도, 경도, 시간]], "part": {...}}"""
    if left() < 120 or (not ph.get("part") and not stale(ph.get("done"))):
        return False
    part = ph.setdefault("part", {"op": "getParmacyFullDown", "page": 1, "size": 500, "rows": [], "fails": 0})
    try:
        while True:
            total, items = call({"pageNo": part["page"], "numOfRows": part["size"]}, PHARM + part["op"])
            if part["page"] == 1 and total and len(items) < min(part["size"], total):
                part["size"] = max(len(items), 1)
                total, items = call({"pageNo": 1, "numOfRows": part["size"]}, PHARM + part["op"])
            for it in items:
                try:
                    lat, lon = round(float(it.get("wgs84Lat") or 0), 5), round(float(it.get("wgs84Lon") or 0), 5)
                except ValueError:
                    continue
                if not (32 < lat < 39.5 and 124 < lon < 132):
                    continue
                part["rows"].append([it.get("dutyName", ""), it.get("dutyAddr", ""), it.get("dutyTel1", ""),
                                     lat, lon, days_of(it)])
            if not items or part["page"] * part["size"] >= total:
                break
            part["page"] += 1
            if part["page"] % 20 == 0:
                print(f"  약국: {part['page'] * part['size']} / {total}", flush=True)
            time.sleep(0.2)
    except OutOfTime:
        print("약국: 시간 다 써서 다음에 이어 받음", flush=True)
        return False
    except Exception as e:
        part["fails"] = part.get("fails", 0) + 1
        print(f"약국 {part['op']} 실패({part['fails']}번째): {e}", flush=True)
        busy = "오류 99" in str(e) or "504" in str(e) or "timed out" in str(e)
        if not busy and part["op"] == "getParmacyFullDown":
            part.update(op="getParmacyListInfoInqire", page=1, size=500, rows=[], fails=0)
        return False
    if len(part["rows"]) < 5000:
        print(f"약국이 {len(part['rows'])}곳뿐이라 다음에 다시 받음", flush=True)
        del ph["part"]
        return False
    seen, rows = set(), []
    for r in part["rows"]:
        k = (r[0], r[3], r[4])
        if k not in seen:
            seen.add(k)
            rows.append(r)
    ph["rows"] = rows
    ph["done"] = today()
    del ph["part"]
    print(f"약국: 완료 {len(rows)}곳", flush=True)
    return True


def build_pharm(ph):
    rows = ph.get("rows") or []
    if not rows:
        return
    tiles = {}
    for r in rows:
        tiles.setdefault(f"{math.floor(r[3] * 10)}_{math.floor(r[4] * 10)}", []).append(r)
    tmp = PHARM_OUT + ".new"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    for tid, rs in tiles.items():
        rs.sort()
        with open(f"{tmp}/{tid}.json", "w", encoding="utf-8") as f:
            json.dump(rs, f, ensure_ascii=False, separators=(",", ":"))
    with open(f"{tmp}/info.json", "w", encoding="utf-8") as f:
        json.dump({"updated": ph["done"], "count": len(rows),
                   "source": "국립중앙의료원 전국 약국 정보 조회 서비스(공공데이터포털)",
                   "fields": ["이름", "주소", "전화", "위도", "경도", "운영시간(월,화,수,목,금,토,일,공휴일 각 HHMMHHMM)"]},
                  f, ensure_ascii=False)
    shutil.rmtree(PHARM_OUT, ignore_errors=True)
    os.rename(tmp, PHARM_OUT)
    print("약국 저장:", len(rows), "곳,", len(tiles), "칸")


def match_hours(rows, n, t, y, x):
    best = None
    tel2 = "".join(c for c in t if c.isdigit())
    for lat, lon, tel, days in rows.get(n.replace(" ", ""), []):
        dist = abs(lat - y) * 111 + abs(lon - x) * 89  # 대략 km
        if dist < 0.5 or (tel and tel == tel2 and dist < 3):
            if best is None or dist < best[0]:
                best = (dist, days)
    return best[1] if best else ""


def area_key(addr):
    """주소 -> '경기도 수원시 영통구 영통동' 같은 동네 이름(못 찾으면 None)"""
    head = addr.split(",")[0].split()
    if len(head) < 2:
        return None
    region = [head[0]]
    for t in head[1:4]:
        if re.search(r"(시|군|구)$", t):
            region.append(t)
        else:
            break
    dong = None
    m = re.findall(r"\(([^()]*)\)", addr)
    if m:
        d = m[-1].split(",")[0].strip()
        if re.search(r"(동|읍|면|가|리)$", d) and " " not in d:
            dong = d
    if not dong:
        for t in head[len(region):len(region) + 2]:
            if re.search(r"(동|읍|면|가)$", t) and not re.search(r"(로|길)$", t):
                dong = t
                break
    return " ".join(region + ([dong] if dong else []))


def areas(rows):
    """동네 이름 -> 그 동네 병원 위치 평균. 앱의 '동네 이름으로 찾기'에 씀."""
    acc = {}
    for n, k, a, t, y, x in rows:
        key = area_key(a)
        if not key:
            continue
        parts = key.split()
        for i in range(2, len(parts) + 1):  # '경기도 수원시', '경기도 수원시 영통구', ... 모두
            s = acc.setdefault(" ".join(parts[:i]), [0.0, 0.0, 0])
            s[0] += y; s[1] += x; s[2] += 1
    return sorted([[k, round(v[0] / v[2], 5), round(v[1] / v[2], 5), v[2]] for k, v in acc.items()])


def build(master, depts, hours):
    hosp = {}
    for code in DEPTS:
        for yk in depts[code]["ids"]:
            if yk in master:
                hosp.setdefault(yk, set()).add(AS_DEPT.get(code, code))
    if len(hosp) < 20000:
        print(f"병원이 {len(hosp)}곳뿐이라 저장하지 않습니다.")
        return
    rows = hours.get("rows") or {}
    tiles, nh = {}, 0
    for yk, codes in hosp.items():
        n, k, a, t, y, x = master[yk]
        h = match_hours(rows, n, t, y, x) if rows else ""
        nh += bool(h)
        tiles.setdefault(f"{math.floor(y * 10)}_{math.floor(x * 10)}", []).append(
            [n, k, a, t, y, x, ".".join(sorted(codes)), h])
    tmp = OUT + ".new"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    for tid, rs in tiles.items():
        rs.sort()
        with open(f"{tmp}/{tid}.json", "w", encoding="utf-8") as f:
            json.dump(rs, f, ensure_ascii=False, separators=(",", ":"))
    with open(f"{tmp}/info.json", "w", encoding="utf-8") as f:
        json.dump({"updated": min(depts[c]["done"] for c in DEPTS), "count": len(hosp), "hours": nh,
                   "source": "건강보험심사평가원 병원정보서비스(공공데이터포털)",
                   "fields": ["이름", "종류", "주소", "전화", "위도", "경도", "진료과코드",
                              "진료시간(월,화,수,목,금,토,일,공휴일 각 HHMMHHMM)"]},
                  f, ensure_ascii=False)
    with open(f"{tmp}/areas.json", "w", encoding="utf-8") as f:
        json.dump(areas([master[yk] for yk in hosp]), f, ensure_ascii=False, separators=(",", ":"))
    shutil.rmtree(OUT, ignore_errors=True)
    os.rename(tmp, OUT)
    # 어느 과에도 없는 기관은 캐시에서 정리
    keep = set(hosp)
    for c in DEPTS:
        keep.update(depts[c].get("part", {}).get("ids", []))
    for yk in [k for k in master if k not in keep]:
        del master[yk]
    print("저장:", len(hosp), "곳,", len(tiles), "칸, 진료시간", nh, "곳")


def main():
    if not KEY:
        sys.exit("DATA_GO_KR_KEY 가 없습니다. 저장소 Settings > Secrets 에 넣어 주세요.")
    master = load("master.json", {})
    depts = load("depts.json", {})
    hours = load("hours.json", {})
    ph = load("pharm.json", {})
    try:
        # 국립중앙의료원 자료(약국·진료시간)는 빨리 받히므로 먼저, 느린 심평원 자료는 남은 시간에
        if fetch_pharm(ph) or (ph.get("rows") and not os.path.exists(PHARM_OUT)):
            build_pharm(ph)
        fetch_hours(hours)
        fetch_depts(master, depts)
    finally:
        save("depts.json", depts)
        save("hours.json", hours)
        save("pharm.json", ph)
        save("master.json", master)
    todo = [c for c in DEPTS if not depts.get(c, {}).get("done")]
    print("처음 받기가 아직 안 끝난 과:", " ".join(todo) or "없음", flush=True)
    if not todo:
        build(master, depts, hours)
        save("master.json", master)


if __name__ == "__main__":
    main()
