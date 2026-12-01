"""Stand-ins for the cloud services (same request/response shapes as their public APIs) so routing can be tested offline.

Keys: "good" works; "bad" -> 401 (the message echoes the key, like some APIs do); "broke" -> 402 / out of credit.
LLM models: "ok", "picky" (rejects temperature), "oseries" (wants max_completion_tokens), "long" (cut off at the limit),
"busy" (503), "missing" (404).
"""
import base64, io, struct, wave
from flask import Flask, jsonify, request

GOOD = "good"


def wav_bytes(seconds=0.25, rate=24000, streaming_header=False):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(struct.pack("<h", 0) * int(rate * seconds))
    data = buf.getvalue()
    if streaming_header:                       # what a streamed WAV looks like: sizes unknown when the header was sent
        data = data[:4] + b"\xff\xff\xff\xff" + data[8:40] + b"\xff\xff\xff\xff" + data[44:]
    return data


def make_cloud():
    app = Flask(__name__)
    app.calls = []

    def bearer():
        return request.headers.get("Authorization", "").removeprefix("Bearer ").strip()

    def key_error(key, kind="openai"):
        if key == "broke":
            return (jsonify(error={"message": "You exceeded your current quota, please check your plan and billing details."}), 429) \
                if kind == "openai" else (jsonify(status=402, message="No payment"), 402)
        if key != GOOD:
            return jsonify(error={"message": f"Incorrect API key provided: {key}"}), 401
        return None

    # ---------------------------------------------------------------- OpenAI-compatible
    @app.post("/v1/chat/completions")
    def chat():
        body = request.get_json(); app.calls.append(("openai", body, dict(request.headers)))
        err = key_error(bearer())
        if err: return err
        model = body["model"]
        if model == "missing":
            return jsonify(error={"message": f"The model `{model}` does not exist"}), 404
        if model == "busy":
            return jsonify(error={"message": "overloaded"}), 503
        if model == "picky" and "temperature" in body:
            return jsonify(error={"message": "Unsupported value: 'temperature' does not support 0.8 with this model."}), 400
        if model == "oseries" and "max_tokens" in body:
            return jsonify(error={"message": "Unsupported parameter: 'max_tokens' is not supported with this model. "
                                             "Use 'max_completion_tokens' instead."}), 400
        if model == "long":
            return jsonify(choices=[{"message": {"role": "assistant", "content": "I waited for you across every tide. The stars turned twice while I"},
                                     "finish_reason": "length"}])
        last = body["messages"][-1]["content"]
        reply = "I can see the error, my Love. [surprised]" if "SCREEN CONTEXT" in last else "Welcome back, Darling... [happy] [wink]"
        return jsonify(choices=[{"message": {"role": "assistant", "content": reply}, "finish_reason": "stop"}])

    # ---------------------------------------------------------------- Anthropic
    @app.post("/v1/messages")
    def messages():
        body = request.get_json(); app.calls.append(("anthropic", body, dict(request.headers)))
        if request.headers.get("anthropic-version") != "2023-06-01":
            return jsonify(error={"message": "anthropic-version header is required"}), 400
        err = key_error(request.headers.get("x-api-key", ""))
        if err: return err
        roles = [m["role"] for m in body["messages"]]
        if roles[0] != "user" or any(a == b for a, b in zip(roles, roles[1:])) or any(m["role"] == "system" for m in body["messages"]):
            return jsonify(error={"message": "messages: roles must alternate, starting with user"}), 400
        return jsonify(content=[{"type": "text", "text": "Your voice is the tide I wait for... [blushing]"}], stop_reason="end_turn")

    # ---------------------------------------------------------------- ElevenLabs
    @app.post("/el/text-to-speech/<voice>")
    def eleven(voice):
        body = request.get_json(); app.calls.append(("elevenlabs", {**body, "voice": voice, "format": request.args.get("output_format")}, {}))
        key = request.headers.get("xi-api-key", "")
        if key != GOOD:
            return jsonify(detail={"status": "invalid_api_key", "message": "Invalid API key"}), 401
        if voice == "nobody":
            return jsonify(detail={"status": "voice_not_found", "message": "A voice with that ID was not found."}), 404
        return app.response_class(wav_bytes(streaming_header=True), mimetype="audio/wav")

    # ---------------------------------------------------------------- Fish Audio
    @app.post("/fish/tts")
    def fish():
        body = request.get_json(); app.calls.append(("fishaudio", body, {"model": request.headers.get("model")}))
        err = key_error(bearer(), kind="fish")
        if err: return err
        return app.response_class(wav_bytes(), mimetype="audio/wav")

    # ---------------------------------------------------------------- Inworld
    @app.post("/inworld/voice")
    def inworld():
        body = request.get_json(); auth = request.headers.get("Authorization", "")
        app.calls.append(("inworld", body, {"auth": auth}))
        if auth != "Basic " + base64.b64encode(b"id:secret").decode():
            return jsonify(code=16, message="Unauthenticated"), 401
        return jsonify(audioContent=base64.b64encode(wav_bytes()).decode(), usage={"processedCharactersCount": len(body["text"])})

    return app
