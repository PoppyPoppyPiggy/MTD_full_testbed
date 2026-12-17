#!/bin/bash
source "$(dirname "$0")/../env.sh"
sleep 20
bash $E/health.sh $R/health.json || { echo "retry in 60 s"; sleep 60; bash $E/health.sh $R/health.json; }
rc=$?; cat $R/health.json; exit $rc
