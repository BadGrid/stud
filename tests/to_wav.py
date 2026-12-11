"""Decode any audio file (m4a/mp3/...) to 16 kHz mono 16-bit wav: python tests/to_wav.py in.m4a out.wav"""
import sys
import wave

import av
import numpy as np

src, dst = sys.argv[1], sys.argv[2]
c = av.open(src)
rs = av.AudioResampler(format="s16", layout="mono", rate=16000)
out = wave.open(dst, "wb")
out.setnchannels(1); out.setsampwidth(2); out.setframerate(16000)
for fr in c.decode(audio=0):
    for r in rs.resample(fr):
        out.writeframes(r.to_ndarray().tobytes())
for r in rs.resample(None):
    out.writeframes(r.to_ndarray().tobytes())
out.close()
