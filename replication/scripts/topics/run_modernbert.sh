#!/bin/bash
# Train the full-text Table 6 model (ModernBERT) on one GPU (TIDE JupyterHub terminal). From the folder holding
# replication/ and topics_data/:
#   bash replication/scripts/topics/run_modernbert.sh check     # tiny run on this GPU, a few minutes
#   bash replication/scripts/topics/run_modernbert.sh time      # reads all texts once, then estimates the full run
#   nohup bash replication/scripts/topics/run_modernbert.sh all > modernbert.log 2>&1 &
#   tail modernbert.log                                         # progress
# If it is interrupted, start "all" again: it carries on from the last save (at most ~1,000 steps are repeated).
set -eu
FT=replication/scripts/topics/finetune_topics_long.py
OUT=topic_runs_out/modernbert_full_s1
for f in "$FT" replication/scripts/topics/finetune_topics.py replication/scripts/topics/build_topic_data.py \
         topics_data/federal_topic_fulltext.csv.xz topics_data/state_topic_fulltext.csv.xz; do
  [ -f "$f" ] || { echo "Missing $f"; exit 1; }
done
(cd topics_data && md5sum -c --quiet fulltext.md5) || { echo "A data file is incomplete: upload it again"; exit 1; }
[ "$(df -Pk . | awk 'NR==2{print int($4/1048576)}')" -ge 8 ] || { echo "Less than 8 GB of free disk space here"; exit 1; }
nvidia-smi -L || { echo "No NVIDIA GPU here: restart the server with 1 GPU selected"; exit 1; }
export PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True TOKENIZERS_PARALLELISM=true
python3 - <<'P' || { echo "Run first:  pip install -U 'transformers>=4.48,<5'"; exit 1; }
import transformers as t
assert (4, 48) <= tuple(int(x) for x in t.__version__.split(".")[:2]) < (5, 0), t.__version__
P
case "${1:-}" in
  check) python3 -u "$FT" --smoke --out topic_smoke_out ;;
  time)  python3 -u "$FT" --time-only ;;
  all)
    [ -f "$OUT/metrics.json" ] || python3 -u "$FT"
    tar czf modernbert_results.tgz --exclude=work "$OUT"
    md5sum modernbert_results.tgz
    echo "FINISHED: download modernbert_results.tgz" ;;
  *) echo "Say what to run: check, time or all"; exit 1 ;;
esac
