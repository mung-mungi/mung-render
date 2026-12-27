import json, os, sys, base64, wave, urllib.request, urllib.parse, time
KEY = os.environ["GEMINI_API_KEY"]
MODEL = os.environ.get("TTS_MODEL", "gemini-3.8-flash-lite-tts")
cfg = json.load(open("voices.json", encoding="utf-8"))
BASE = "https://generativelanguage.googleapis.com/v1beta"
H = {"Content-Type": "application/json", "x-goog-api-key": KEY}

def call(url, body=None):
    req = urllib.request.Request(url, json.dumps(body).encode() if body else None, H)
    return json.load(urllib.request.urlopen(req, timeout=180))

def tts(text, voice, style, model=None):
    content = {"type": "text", "text": text}
    if style:
        content["annotations"] = [{"type": "speech_metadata", "style": style}]
    body = {"model": model or MODEL, "input": [{"type": "user_input", "content": [content]}],
            "response_format": {"type": "audio"},
            "generation_config": {"speech_config": [{"voice": voice}]}}
    msg = ""
    for i in range(int(os.environ.get("TRIES", "5"))):
        try:
            d = call(f"{BASE}/interactions", body)
            auds = [c for s in d.get("steps", []) if s.get("type") == "model_output"
                    for c in s.get("content", []) if c.get("type") == "audio"]
            return base64.b64decode(auds[-1]["data"]), auds[-1].get("mime_type", "")
        except Exception as e:
            msg = e.read().decode()[:800] if hasattr(e, "read") else repr(e)[:800]
            print("retry", i, msg); time.sleep(40 if "429" in msg or "too_many" in msg or "Rate limit" in msg else 5)
    os.makedirs("audio", exist_ok=True)
    open("audio/error.txt", "w", encoding="utf-8").write(f"voice={voice}\n{msg}\n")
    if os.environ.get("KEEP_GOING"): return None, "fail"
    raise SystemExit("TTS failed: " + text[:30])


def tts_multi(lines, model=None):
    # 섹션 통째로: 두 화자를 한 번에 (줄 앞에 "화자: ")
    text = "\n".join(f"{L['spk']}: {L['text']}" for L in lines)
    styles = " / ".join(f"{k}: {v.get('style','')}" for k, v in cfg.items())
    content = {"type": "text", "text": text, "annotations": [{"type": "speech_metadata", "style": styles}]}
    body = {"model": model or MODEL, "input": [{"type": "user_input", "content": [content]}],
            "response_format": {"type": "audio"},
            "generation_config": {"speech_config": [{"speaker": k, "voice": v["voice"]} for k, v in cfg.items()]}}
    msg = ""
    for i in range(int(os.environ.get("TRIES", "5"))):
        try:
            d = call(f"{BASE}/interactions", body)
            auds = [c for s in d.get("steps", []) if s.get("type") == "model_output"
                    for c in s.get("content", []) if c.get("type") == "audio"]
            return base64.b64decode(auds[-1]["data"])
        except Exception as e:
            msg = e.read().decode()[:800] if hasattr(e, "read") else repr(e)[:800]
            print("retry", i, msg); time.sleep(5)
    os.makedirs("audio", exist_ok=True)
    open("audio/error.txt", "w", encoding="utf-8").write(f"multi\n{msg}\n")
    return None

def chirp(text, voice, rate=1.0, gem=None, style=""):
    # 구글 Cloud TTS: Chirp 3 HD 또는 클라우드 쪽 Gemini TTS(gem=모델명, 말투 지시 가능) 2026-10-31
    if gem:
        body = {"input": {"text": text, "prompt": style or "자연스럽게 읽어 주세요."}, "voice": {"languageCode": "ko-KR", "name": voice, "modelName": gem},
                "audioConfig": {"audioEncoding": "LINEAR16", "sampleRateHertz": 24000, "speakingRate": rate}}
    else:
        body = {"input": {"text": text}, "voice": {"languageCode": "ko-KR", "name": f"ko-KR-Chirp3-HD-{voice}"},
            "audioConfig": {"audioEncoding": "LINEAR16", "sampleRateHertz": 24000, "speakingRate": rate}}
    hd = {"Content-Type": "application/json"}
    sa = os.environ.get("GCP_SA_KEY")
    if sa:  # 서비스 계정(출입증)으로 토큰 받기
        global _TOK
        if not globals().get("_TOK"):
            from google.oauth2 import service_account
            import google.auth.transport.requests as gr
            cred = service_account.Credentials.from_service_account_info(json.loads(sa), scopes=["https://www.googleapis.com/auth/cloud-platform"])
            cred.refresh(gr.Request()); _TOK = cred.token
        hd["Authorization"] = "Bearer " + _TOK
    else:
        hd["x-goog-api-key"] = KEY
    req = urllib.request.Request("https://texttospeech.googleapis.com/v1/text:synthesize", data=json.dumps(body).encode(), headers=hd)
    try:
        d = json.load(urllib.request.urlopen(req, timeout=120))
        return base64.b64decode(d["audioContent"]), "audio/wav"
    except Exception as e:
        os.makedirs("audio", exist_ok=True)
        open("audio/error.txt", "w").write("chirp " + voice + "\n" + (e.read().decode() if hasattr(e, "read") else repr(e))[:800])
        return None, "fail"

def save(path, data):
    if data[:4] == b"RIFF":
        open(path, "wb").write(data); return
    w = wave.open(path, "wb"); w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(data); w.close()

# 저장된 목소리 목록(직접 만든 목소리가 이 키의 프로젝트에 있는지 확인용)
try:
    v = call(f"{BASE}/voices?" + urllib.parse.urlencode({"type": "prompted", "pageSize": 100}))
    os.makedirs("audio", exist_ok=True)
    json.dump(v, open("audio/voices_list.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
except Exception as e:
    open("audio/voices_list.json", "w").write(json.dumps({"error": (e.read().decode() if hasattr(e, "read") else repr(e))[:800]}))

import subprocess as _sp
def push_progress(msg):
    """받은 줄을 바로 GitHub에 올림(2026-11-15: 중간에 멈춰도 받은 줄이 남게, 진행률이 보이게)"""
    if not os.environ.get("PUSH_EACH"): return
    try:
        _sp.run("git add audio && git -c user.name=tts-bot -c user.email=tts-bot@users.noreply.github.com commit -q -m '%s [skip ci]'" % msg, shell=True)
        for _ in range(3):
            if _sp.run("git pull --rebase -q -X theirs && git push -q", shell=True).returncode == 0: break
            _sp.run("git rebase --abort", shell=True)
    except Exception as e: print("push_progress", e)

for path in sys.argv[1:]:
    name = os.path.splitext(os.path.basename(path))[0]
    lines = json.load(open(path, encoding="utf-8"))
    out = f"audio/{name}"; os.makedirs(out, exist_ok=True)
    if name.endswith("_batch"):
        data = tts_multi(lines, lines[0].get("model"))
        if data is not None: save(f"{out}/all.wav", data)
        json.dump({"lines": len(lines), "mode": "batch"}, open(f"{out}/done.json", "w"))
        continue
    for i, L in enumerate(lines):
        v = cfg[L["spk"]]
        if L.get("model") == "chirp":
            data, mime = chirp(L["text"], L["voice"], L.get("rate", 1.0), L.get("gem"), L.get("style", v.get("style", "")))
            if data is None: continue
            save(f"{out}/L{i:03d}.wav", data)
        else:
            data, mime = tts(L["text"], L.get("voice", v["voice"]), L.get("style", v.get("style", "")), L.get("model"))
            if data is None: continue
            save(f"{out}/L{i:03d}.wav", data)
            time.sleep(float(os.environ.get("TTS_SLEEP", "6.5")))  # Tier 1은 6.5, Tier 2는 2
        print(i, L["spk"], mime, len(data), flush=True)
        if (i + 1) % int(os.environ.get("PUSH_EVERY", "5")) == 0: push_progress(f"음성 진행 {name} {i + 1}/{len(lines)}")
    json.dump({"lines": len(lines), "model": MODEL}, open(f"{out}/done.json", "w"))
    push_progress(f"음성 완료 {name}")
