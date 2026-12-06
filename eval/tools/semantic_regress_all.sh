#!/bin/bash
# usage: regress.sh CODE OUTDIR [COMPAREDIR]
W=/home/user/ontology/.claude/worktrees/agent-a108025cf61f22cc0
S=${SCRATCH:-/tmp/semantic_scratch}
CODE=$1; OUT=$2; CMP=$3; mkdir -p $OUT
export SEMANTIC_ALLOW_DEV_URL=1 SEMANTIC_ALLOW_SUPERUSER=1
export INS_POLICY_URL=sqlite:///$S/ins/data/policy.db INS_CLAIMS_URL=postgresql://dev:dev@localhost/insure_claims_t053
run(){ name=$1; shift; c=""; [ -n "$CMP" ] && c="--compare $CMP/$name.json"; cd $W && $W/.venv/bin/python examples/insurance/tools/semantic_regress.py --code $CODE "$@" --today 2026-12-01 --years 2025,2026 --months 202609,202610,202611 --out $OUT/$name.json $c > $OUT/$name.log 2>&1; echo "$name exit $?"; }
run core --root $ROOTPFX/semantics --package core &
run clinic --root $ROOTPFX/examples/clinic/semantics --package clinic --eval examples/clinic/eval/expert.yaml &
run factory --root $ROOTPFX/examples/factory/semantics --package factory --eval examples/factory/eval/expert.yaml &
run saas --root $ROOTPFX/examples/saas/semantics --package saas --eval examples/saas/eval/expert.yaml &
run insurance --root $ROOTPFX/examples/insurance/semantics --package insurance --eval examples/insurance/eval/expert.yaml --eval examples/insurance/eval/builder.yaml &
wait
