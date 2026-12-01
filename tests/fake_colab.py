"""A stand-in for the Colab server (same routes/shapes as the notebook) so the client and brain can be tested offline."""
import base64, io, struct, wave
from flask import Flask, jsonify, request

def silent_wav_b64(seconds=0.2, rate=16000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(struct.pack("<h", 0) * int(rate * seconds))
    return base64.b64encode(buf.getvalue()).decode()

def make_app(api_key="", vision=True, old_notebook=False):
    app = Flask(__name__)
    app.old_notebook = old_notebook
    app.calls = []
    app.transcript = "hey open notepad"
    app.reply_text = "Hello there, my Love... [happy]"      # what the LLM "says" to /chat_and_speak
    def guard():
        if api_key and request.headers.get("x-api-key") != api_key:
            return jsonify(detail="bad key"), 401
    @app.get("/health")
    def health(): return jsonify(status="ok", gpu_gb_in_use=9.9, api_key_required=bool(api_key))
    @app.post("/chat_and_speak")
    def chat():
        g = guard()
        if g: return g
        body = request.get_json(); app.calls.append(("chat", body))
        return jsonify(text=app.reply_text, audio_base64=silent_wav_b64() if body.get("speak", True) else "", sample_rate=16000)
    @app.post("/speak")
    def speak():
        g = guard()
        if g: return g
        app.calls.append(("speak", request.get_json()))
        return jsonify(audio_base64=silent_wav_b64())
    @app.post("/draft_email")
    def draft():
        app.calls.append(("draft", request.get_json())); return jsonify(draft="Dear X, thanks.")
    if vision:
        @app.post("/chat_and_speak_vision")
        def cv():
            g = guard()
            if g: return g
            body = request.get_json(); app.calls.append(("vision", body))
            txt = "[silent]" if body.get("proactive") and "SILENT" in body.get("window_title", "") else "I see a terminal full of tides... [surprised] [wave]"
            return jsonify(text=txt, audio_base64=silent_wav_b64() if body.get("speak", True) else "",
                           screen_description="a dark terminal window with Python errors")
        if not getattr(app, "old_notebook", False):
            @app.post("/describe_screen")
            def describe():
                g = guard()
                if g: return g
                body = request.get_json(); app.calls.append(("describe", body))
                return jsonify(description="a dark terminal window with a Python ImportError")
    return app
