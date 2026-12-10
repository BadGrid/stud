"""Internal test tool: record system audio output (WASAPI loopback) to tests/sample.wav.
Waits for first sound, then records N seconds in the device's native format (silence gaps filled with zeros)."""
import sys, time, queue, wave, os
import numpy as np
import pyaudiowpatch as pyaudio

dur = float(sys.argv[1]) if len(sys.argv) > 1 else 180
out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sample.wav")
p = pyaudio.PyAudio()
dev = p.get_default_wasapi_loopback()
rate, ch = int(dev["defaultSampleRate"]), int(dev["maxInputChannels"])
q = queue.Queue()
st = p.open(format=pyaudio.paInt16, channels=ch, rate=rate, input=True, input_device_index=dev["index"],
            frames_per_buffer=int(rate * 0.05), stream_callback=lambda d, *_: (q.put(d) or (None, pyaudio.paContinue)))
print(f"{dev['name']} {rate}Hz {ch}ch; waiting for sound...", flush=True)
w = wave.open(out, "wb"); w.setnchannels(ch); w.setsampwidth(2); w.setframerate(rate)
started = None; written = 0
while True:
    try:
        d = q.get(timeout=0.1)
        if started is None:
            if np.abs(np.frombuffer(d, np.int16)).max() < 300: continue
            started = time.time(); print("sound detected, recording", flush=True)
        # fill gap (no callbacks during digital silence)
        gap = int((time.time() - started) * rate) - written - len(d) // (2 * ch)
        if gap > rate * 0.2:
            w.writeframes(np.zeros(gap * ch, np.int16).tobytes()); written += gap
        w.writeframes(d); written += len(d) // (2 * ch)
    except queue.Empty:
        pass
    if started and time.time() - started >= dur: break
st.stop_stream(); st.close(); p.terminate(); w.close()
print(f"done: {written / rate:.1f}s -> {out}", flush=True)
