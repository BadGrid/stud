#!/bin/bash
# internal: rerun all streaming variants sequentially (GPU timing must not overlap)
cd "$(dirname "$0")/.."
P=".venv/Scripts/python.exe tests/bench.py run"
T="Майнкрафт, Незер, пиглин, элитры, шалкер, зачарование, эффективность, починка, полублоки, визер-скелеты"
$P turbo_stream_b5 --beam 5
$P turbo_stream_b1 --beam 1
$P turbo_stream_b5_terms --beam 5 --terms "$T"
$P turbo_stream_b5_step06 --beam 5 --step 0.6
$P v3_stream_b5 --model large-v3 --beam 5
$P v3_stream_b1 --model large-v3 --beam 1
echo ALLDONE
