#!/bin/sh
# real recorded pair: offline transcript, then the live streaming engine; usage: sh tests/run_real_all.sh
PY=.venv/Scripts/python.exe
export PYTHONIOENCODING=utf-8
echo "## ref, me=Жора"; $PY tests/test_real.py --mode ref --me Жора 2>&1 | tail -48
echo "## stream, me=Жора"; $PY tests/test_real.py --mode stream --me Жора 2>&1 | tail -48
echo "ALLDONE"
