#!/bin/sh
# all question-understanding checks; usage: sh tests/run_understand_all.sh  (needs the LLM model in models/)
PY=.venv/Scripts/python.exe
export PYTHONIOENCODING=utf-8
for set in transcripts transcripts_heldout; do
  for pl in "" "--plain"; do
    echo "## $set $pl"; $PY tests/test_understand.py --set $set --tag final $pl 2>&1 | grep -E "ОШИБКА|Верно|Traceback"
  done
done
echo "## real pair, offline transcript, me=Жора"; $PY tests/test_real.py --mode ref --me Жора 2>&1 | tail -45
