#!/bin/bash
# Input bundle for colab/cti_train.ipynb: the two window-feature files of a run + their sha256 sums.
#   bash pipeline/e2e/colab_bundle.sh <RUN_ID>   ->  /home/user/tifs/e2e/<RUN_ID>/colab/cti_inputs.zip
set -euo pipefail
RUN=/home/user/tifs/e2e/${1:?RUN_ID}
D=$RUN/data; O=$RUN/colab
mkdir -p $O; rm -f $O/cti_inputs.zip
T=$(mktemp -d)
cp -p $D/cti_windows_flows40.csv $D/cti_windows_flows40_pooled.csv $T/
( cd $T && sha256sum cti_windows_flows40.csv cti_windows_flows40_pooled.csv > SHA256SUMS && \
  python3 -c "import zipfile,sys; z=zipfile.ZipFile('$O/cti_inputs.zip','w',zipfile.ZIP_DEFLATED); [z.write(f) for f in sys.argv[1:]]" \
  cti_windows_flows40.csv cti_windows_flows40_pooled.csv SHA256SUMS )
rm -rf $T
ls -la $O/cti_inputs.zip
