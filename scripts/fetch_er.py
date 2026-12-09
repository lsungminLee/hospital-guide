"""국립중앙의료원 응급의료기관 API에서 응급실 실시간 가용병상을 받아 data/er.json으로 저장합니다.
환경변수 DATA_GO_KR_KEY 에 공공데이터포털 '일반 인증키(Decoding)'를 넣어야 합니다."""
import json, os, sys, time, urllib.parse, urllib.request
import xml.etree.ElementTree as ET

BASE = "https://apis.data.go.kr/B552657/ErmctInfoInqireService/"
KEY = os.environ.get("DATA_GO_KR_KEY", "").strip()
SIDO = ["서울특별시","부산광역시","대구광역시","인천광역시","광주광역시","대전광역시","울산광역시","세종특별자치시",
        "경기도","강원특별자치도","충청북도","충청남도","전북특별자치도","전라남도","경상북도","경상남도","제주특별자치도"]

def call(op, **params):
    params.update(serviceKey=KEY, pageNo=1, numOfRows=params.get("numOfRows", 1000))
    url = BASE + op + "?" + urllib.parse.urlencode(params)
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=40) as r:
                body = r.read()
            root = ET.fromstring(body)
            code = root.findtext(".//resultCode") or root.findtext(".//returnReasonCode")
            if code not in (None, "00", "0000"):
                raise RuntimeError(f"{op} 오류 {code}: {root.findtext('.//resultMsg') or root.findtext('.//returnAuthMsg')}")
            return [{c.tag: (c.text or "").strip() for c in it} for it in root.iter("item")]
        except Exception as e:
            err = e; time.sleep(3)
    raise err

def num(v):
    try: return int(v)
    except (TypeError, ValueError): return None

def main():
    if not KEY:
        sys.exit("DATA_GO_KR_KEY 가 없습니다. 저장소 Settings > Secrets 에 넣어 주세요.")
    # 1) 기관 목록(좌표·주소)
    info = {}
    for it in call("getEgytListInfoInqire", numOfRows=2000):
        info[it.get("hpid")] = it
    # 2) 실시간 가용병상: 시도별로 받기
    beds = {}
    for s in SIDO:
        try:
            for it in call("getEmrrmRltmUsefulSckbdInfoInqire", STAGE1=s, numOfRows=500):
                beds[it.get("hpid")] = it
        except Exception as e:
            print("경고:", s, e)
    out = []
    for hpid, b in beds.items():
        i = info.get(hpid, {})
        lat, lon = i.get("wgs84Lat"), i.get("wgs84Lon")
        if not lat or not lon:
            continue
        out.append({
            "id": hpid,
            "name": b.get("dutyName") or i.get("dutyName"),
            "tel": b.get("dutyTel3") or i.get("dutyTel3") or i.get("dutyTel1"),
            "addr": i.get("dutyAddr"),
            "lat": round(float(lat), 6), "lon": round(float(lon), 6),
            "er": num(b.get("hvec")),      # 응급실 빈 병상
            "ward": num(b.get("hvgc")),    # 일반 입원실 빈 병상
            "icu": num(b.get("hvicc")),    # 일반 중환자실 빈 병상
            "t": b.get("hvidate"),         # 병원이 입력한 시각 YYYYMMDDHHMMSS
        })
    if not out:
        sys.exit("받은 데이터가 없습니다. 인증키 승인 여부를 확인하세요.")
    os.makedirs("data", exist_ok=True)
    with open("data/er.json", "w", encoding="utf-8") as f:
        json.dump({"updated": time.strftime("%Y-%m-%d %H:%M", time.gmtime(time.time() + 9 * 3600)),
                   "source": "국립중앙의료원 전국 응급의료기관 정보 조회 서비스(공공데이터포털)",
                   "items": out}, f, ensure_ascii=False, separators=(",", ":"))
    print("저장:", len(out), "곳")

if __name__ == "__main__":
    main()
