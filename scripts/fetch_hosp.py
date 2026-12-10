"""건강보험심사평가원 병원정보서비스(getHospBasisList)에서 전국 병·의원 목록을 받아
위치 칸(위도·경도 0.1도 = 약 10km)별로 data/hosp/<칸>.json 에 저장합니다.
환경변수 DATA_GO_KR_KEY 에 공공데이터포털 '일반 인증키(Decoding)'를 넣어야 합니다.
공공데이터포털에서 '건강보험심사평가원_병원정보서비스' 활용신청이 되어 있어야 합니다."""
import json, math, os, shutil, sys, time, urllib.parse, urllib.request
import xml.etree.ElementTree as ET

URL = "https://apis.data.go.kr/B551182/hospInfoServicev2/getHospBasisList"
# 진료시간: 국립중앙의료원 전국 병·의원 찾기 서비스(활용신청 따로 필요, 없으면 시간 없이 저장)
NMC = "https://apis.data.go.kr/B552657/HsptlAsembySearchService/"
KEY = os.environ.get("DATA_GO_KR_KEY", "").strip()
# 앱에서 쓰는 진료과(심평원 진료과목코드). 00=일반의(과 표시 없이 진료하는 의원)
DEPTS = ["00", "01", "02", "03", "04", "05", "06", "08", "09", "10", "11", "12", "13",
         "14", "15", "21", "23", "49"]
OUT = "data/hosp"


def call(params, url=URL):
    q = dict(params, ServiceKey=KEY)
    url = url + "?" + urllib.parse.urlencode(q)
    err = None
    for attempt in range(8):
        try:
            with urllib.request.urlopen(url, timeout=90) as r:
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
            print(f"  다시 시도 {attempt + 1}: {str(e)[:120]}", flush=True)
            time.sleep(min(10 * (attempt + 1), 60))
    raise err


def fetch_dept(code):
    size = 300  # 한 번에 너무 많이 달라면 심평원 서버가 오류(99)를 냄
    total, items = call({"dgsbjtCd": code, "pageNo": 1, "numOfRows": size})
    if total and len(items) < min(size, total):  # 서버가 한 번에 주는 수를 줄였으면 맞춰서 받기
        size = max(len(items), 1)
    allit = list(items)
    page = 1
    while len(allit) < total:
        page += 1
        _, items = call({"dgsbjtCd": code, "pageNo": page, "numOfRows": size})
        if not items:
            break
        allit.extend(items)
        if page % 10 == 0:
            print(f"  진료과 {code}: {len(allit)} / {total}", flush=True)
        time.sleep(0.3)
    print(f"진료과 {code}: {len(allit)} / {total}", flush=True)
    return allit


def hhmm(v):
    v = (v or "").strip()
    return v if len(v) == 4 and v.isdigit() else ""


def fetch_hours():
    """기관이름 -> [(위도, 경도, 전화숫자, "월,화,...,일,공휴일" 시간)]"""
    out = {}
    for op in ("getHsptlMdcncFullDown", "getHsptlMdcncListInfoInqire"):
        try:
            size, page, n = 500, 0, 0
            while True:
                page += 1
                total, items = call({"pageNo": page, "numOfRows": size}, NMC + op)
                if page == 1 and total and len(items) < min(size, total):
                    size = max(len(items), 1)
                    total, items = call({"pageNo": 1, "numOfRows": size}, NMC + op)
                if not items:
                    break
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
                    out.setdefault(name, []).append((lat, lon, tel, ",".join(days)))
                    n += 1
                if page * size >= total:
                    break
                time.sleep(0.2)
            print(f"진료시간 {op}: {n}곳")
            if n > 1000:
                return out
        except Exception as e:
            print("진료시간 받기 실패(시간 없이 계속):", op, e)
    return out


def match_hours(hours, h):
    best = None
    for lat, lon, tel, days in hours.get(h["n"].replace(" ", ""), []):
        dist = abs(lat - h["y"]) * 111 + abs(lon - h["x"]) * 89  # 대략 km
        tel2 = "".join(c for c in h["t"] if c.isdigit())
        if dist < 0.5 or (tel and tel == tel2 and dist < 3):
            if best is None or dist < best[0]:
                best = (dist, days)
    return best[1] if best else ""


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


def main():
    if not KEY:
        sys.exit("DATA_GO_KR_KEY 가 없습니다. 저장소 Settings > Secrets 에 넣어 주세요.")
    hosp = {}
    for code in DEPTS:
        try:
            got = fetch_dept(code)
        except Exception as e:
            print(f"진료과 {code} 받기 실패(건너뜀): {e}", flush=True)
            continue
        for it in got:
            key = it.get("ykiho") or (it.get("yadmNm", "") + it.get("addr", ""))
            h = hosp.get(key)
            if not h:
                c = coord(it)
                if not c:
                    continue
                h = hosp[key] = {"n": it.get("yadmNm", ""), "k": it.get("clCdNm", ""),
                                 "a": it.get("addr", ""), "t": it.get("telno", ""),
                                 "y": c[0], "x": c[1], "d": []}
            if code not in h["d"]:
                h["d"].append(code)
    hours = fetch_hours()
    nh = 0
    for h in hosp.values():
        h["h"] = match_hours(hours, h) if hours else ""
        nh += bool(h["h"])
    print("진료시간 붙은 곳:", nh)
    if len(hosp) < 20000:
        sys.exit(f"받은 병원이 {len(hosp)}곳뿐이라 저장하지 않습니다(키 승인·호출 한도 확인).")
    tiles = {}
    for h in hosp.values():
        tid = f"{math.floor(h['y'] * 10)}_{math.floor(h['x'] * 10)}"
        tiles.setdefault(tid, []).append([h["n"], h["k"], h["a"], h["t"], h["y"], h["x"], ".".join(sorted(h["d"])), h["h"]])
    tmp = OUT + ".new"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    for tid, rows in tiles.items():
        rows.sort()
        with open(f"{tmp}/{tid}.json", "w", encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False, separators=(",", ":"))
    with open(f"{tmp}/info.json", "w", encoding="utf-8") as f:
        json.dump({"updated": time.strftime("%Y-%m-%d", time.gmtime(time.time() + 9 * 3600)),
                   "count": len(hosp), "hours": nh,
                   "source": "건강보험심사평가원 병원정보서비스(공공데이터포털)",
                   "fields": ["이름", "종류", "주소", "전화", "위도", "경도", "진료과코드",
                              "진료시간(월,화,수,목,금,토,일,공휴일 각 HHMMHHMM)"]},
                  f, ensure_ascii=False)
    shutil.rmtree(OUT, ignore_errors=True)
    os.rename(tmp, OUT)
    print("저장:", len(hosp), "곳,", len(tiles), "칸")


if __name__ == "__main__":
    main()
