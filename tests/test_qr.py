"""Generate QR codes with renderer/qr.js (Node) and decode them with OpenCV: proves a phone camera can read the link."""
import json, subprocess, sys, pathlib
import numpy as np, cv2
ROOT = pathlib.Path(__file__).resolve().parent.parent
samples = ["http://192.168.1.23:47317/#k=Xy3_aB9-qwErTy12AsDfGh",           # typical phone link
           "http://10.0.0.5:47317/#k=" + "A" * 22, "hi", "x" * 100,
           "http://255.255.255.255:47317/#k=" + "Zz9_-Zz9_-Zz9_-Zz9_-Zz"]                   # longest possible phone link (54 bytes)
js = f"""
const {{ qrMatrix }} = await import({json.dumps(str(ROOT / 'renderer' / 'qr.js'))});
console.log(JSON.stringify({json.dumps(samples)}.map(s => qrMatrix(s).map(r => r.map(Number)))));
"""
out = subprocess.run(["node", "--input-type=module", "-e", js], capture_output=True, text=True, check=True).stdout
bad = 0
for text, m in zip(samples, json.loads(out)):
    a = np.array(m, np.uint8)
    base = np.pad((1 - a) * 255, 4, constant_values=255).astype(np.uint8)
    got = ""
    for sc in (4, 8, 10):                       # any successful exact decode proves the encoding is right
        img = cv2.resize(base, None, fx=sc, fy=sc, interpolation=cv2.INTER_NEAREST)
        for det in (cv2.QRCodeDetector(), cv2.QRCodeDetectorAruco()):
            got = det.detectAndDecode(img)[0] or got
    ok = got == text; bad += not ok
    if "47317" in text and a.shape[0] != 33: print("FAIL phone link should fit version 4"); bad += 1
    print(("ok   " if ok else "FAIL ") + f"v{(a.shape[0]-17)//4} {a.shape[0]}x{a.shape[0]}  {text[:50]!r}" + ("" if ok else f" -> {got!r}"))
sys.exit(1 if bad else 0)
