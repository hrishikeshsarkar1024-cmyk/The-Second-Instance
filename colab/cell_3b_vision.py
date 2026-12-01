# CELL 3B - Screen vision. Run AFTER Cell 3 and BEFORE Cell 4.
# Adds POST /chat_and_speak_vision:  screenshot -> Qwen2.5-VL describes it -> your persona LLM answers in character -> CosyVoice speaks.
# (MN-Violet-Lotus is text-only, so a small vision model "looks" and the persona model "talks".)
#
# VRAM: 12B (4-bit) + CosyVoice + this 3B vision model is TIGHT on a free 15 GB T4. If Cell 3b reports < 3.5 GB free it skips loading
# and the desktop app falls back to window title + OCR text. Set ENABLE_VISION = False to skip on purpose.
import io, gc, time, base64, traceback
from typing import Any, Dict, List

import torch
from PIL import Image
from fastapi import Depends, HTTPException
from pydantic import BaseModel

ENABLE_VISION = True
VISION_ID = "Qwen/Qwen2.5-VL-3B-Instruct"     # smaller alternative: "Qwen/Qwen2-VL-2B-Instruct" (also change the class below)
VISION_MAX_PIXELS = 900 * 28 * 28             # caps visual tokens (~900) so one screenshot cannot blow up VRAM
VISION_MAX_NEW_TOKENS = 220
MAX_IMAGE_B64_CHARS = 12_000_000

SCREEN_PROMPT = (
    "This is a screenshot of a computer screen. Describe it for someone who cannot see it: name the application or website, "
    "what the user seems to be doing, and read out any important text exactly (error messages, titles, code, chat messages, buttons). "
    "Be factual; if text is too small to read, say so instead of guessing. At most 150 words."
)

# >>> VISION HELPERS (pure, tested offline)
def build_screen_context(description, window_title="", process="", ocr_text=""):
    parts = ["[SCREEN CONTEXT - what you can currently see on the user's screen]"]
    if window_title or process:
        parts.append(f'Active window: "{window_title}"' + (f" ({process})" if process else ""))
    if description:
        parts.append(f"What is visible: {description.strip()}")
    if ocr_text:
        parts.append("Text read from the screen:\n" + ocr_text.strip()[:2500])
    parts.append("[END SCREEN CONTEXT] Answer as Shorekeeper, in character, using only what is shown. "
                 "If something is unreadable or not shown, say so rather than guessing.")
    return "\n".join(parts)


def attach_context(history, context):
    """Copy of history with the screen context prepended to the LAST user message (the stored history stays small)."""
    hist = [dict(m) for m in history]
    for i in range(len(hist) - 1, -1, -1):
        if str(hist[i].get("role", "user")).lower() in ("user", "human"):
            hist[i]["content"] = context + "\n\n" + _content_to_str(hist[i].get("content", ""))
            return hist
    hist.append({"role": "user", "content": context})
    return hist
# <<< VISION HELPERS

vl_model = None
vl_processor = None

if ENABLE_VISION:
    free_gb = (torch.cuda.get_device_properties(0).total_memory - torch.cuda.memory_reserved(0)) / 1e9
    print(f"Free VRAM before vision model: {free_gb:.1f} GB")
    if free_gb < 3.5:
        print("!! Not enough free VRAM for the vision model; skipping it. The app will use window title + OCR instead.")
    else:
        try:
            from transformers import AutoProcessor, BitsAndBytesConfig
            try:
                from transformers import Qwen2_5_VLForConditionalGeneration as VLModel
            except ImportError:
                raise RuntimeError("This transformers version has no Qwen2.5-VL. Use VISION_ID='Qwen/Qwen2-VL-2B-Instruct' with Qwen2VLForConditionalGeneration.")
            print(f"Loading {VISION_ID} in 4-bit...")
            vl_bnb = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True,
                                        bnb_4bit_compute_dtype=COMPUTE_DTYPE, llm_int8_skip_modules=["visual", "lm_head"])
            vl_model = VLModel.from_pretrained(VISION_ID, quantization_config=vl_bnb, torch_dtype=COMPUTE_DTYPE,
                                               device_map={"": 0}, low_cpu_mem_usage=True).eval()
            vl_processor = AutoProcessor.from_pretrained(VISION_ID, min_pixels=128 * 28 * 28, max_pixels=VISION_MAX_PIXELS)
            gc.collect(); torch.cuda.empty_cache()
            print(f"Vision model online. VRAM in use: {torch.cuda.memory_allocated() / 1e9:.1f} GB")
        except Exception:
            traceback.print_exc()
            vl_model = vl_processor = None
            gc.collect(); torch.cuda.empty_cache()
            print("!! Vision model failed to load (see above). The server still works; the app falls back to OCR.")


def describe_screen(img, focus=""):
    prompt = SCREEN_PROMPT + (f' The user is asking: "{focus[:300]}"' if focus else "")
    messages = [{"role": "user", "content": [{"type": "image"}, {"type": "text", "text": prompt}]}]
    text = vl_processor.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
    inputs = vl_processor(text=[text], images=[img], return_tensors="pt").to(vl_model.device)
    with gpu_lock:
        try:
            with torch.inference_mode():
                out = vl_model.generate(**inputs, max_new_tokens=VISION_MAX_NEW_TOKENS, do_sample=False)
        except torch.cuda.OutOfMemoryError:
            gc.collect(); torch.cuda.empty_cache()
            raise HTTPException(status_code=503, detail="GPU out of memory while looking at the screen")
    new_ids = out[0][inputs["input_ids"].shape[1]:]
    return vl_processor.decode(new_ids, skip_special_tokens=True).strip()


class VisionChatRequest(BaseModel):
    history: List[Dict[str, Any]]
    image_b64: str
    question: str = ""
    window_title: str = ""
    process: str = ""
    ocr_text: str = ""
    proactive: bool = False


@app.post("/chat_and_speak_vision", dependencies=[Depends(require_key)])
def chat_and_speak_vision(req: VisionChatRequest):
    if vl_model is None:
        raise HTTPException(status_code=503, detail="vision model not loaded")
    if len(req.image_b64) > MAX_IMAGE_B64_CHARS:
        raise HTTPException(status_code=413, detail="image too large")
    try:
        img = Image.open(io.BytesIO(base64.b64decode(req.image_b64))).convert("RGB")
    except Exception:
        raise HTTPException(status_code=400, detail="could not decode image")
    t0 = time.time()
    description = describe_screen(img, "" if req.proactive else req.question)
    t1 = time.time()
    context = build_screen_context(description, req.window_title, req.process, req.ocr_text)
    try:
        system_text, turns = normalize_history(attach_context(req.history, context))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    reply_text = generate_text(system_text, turns, CHAT_MAX_NEW_TOKENS, temperature=0.7)
    t2 = time.time()
    audio_b64 = synthesize_b64(reply_text)
    print(f"[vision] look {t1 - t0:.1f}s, LLM {t2 - t1:.1f}s, TTS {time.time() - t2:.1f}s | {description[:100]!r}")
    return {"text": reply_text, "audio_base64": audio_b64, "sample_rate": TTS_SAMPLE_RATE, "screen_description": description}


# warm-up with a synthetic screenshot, so a broken vision model shows up now and not on your first "look at my screen"
if vl_model is not None:
    try:
        from PIL import ImageDraw
        _img = Image.new("RGB", (640, 360), "white"); ImageDraw.Draw(_img).text((40, 150), "Hello Shorekeeper - TEST 123", fill="black")
        _t = time.time(); _d = describe_screen(_img)
        print(f"  Vision warm-up ok ({time.time() - _t:.1f}s): {_d[:160]!r}")
        if not _d or "�" in _d:
            print("  !! Output looks empty/garbled. On a T4 (fp16) set VISION_ID to Qwen/Qwen2-VL-2B-Instruct or use an L4/A100 runtime.")
    except Exception:
        traceback.print_exc()
print("Vision route registered. Now run Cell 4.")
