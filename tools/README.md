# THE TPC SOFTWARE IS AVAILABLE WITHOUT CHARGE FROM TPC.

`DSGen-software-code-4.0.0/` is the TPC-DS kit, version 4.0.0, from the Transaction Processing
Performance Council (https://www.tpc.org). It is redistributed here unmodified, under clause 9 of the
TPC End User License Agreement, whose complete text is in
[`DSGen-software-code-4.0.0/EULA.txt`](DSGen-software-code-4.0.0/EULA.txt). The specification document
(`specification/specification_4.0.0.pdf`) is left out; it is available on the TPC website.

The kit is included so that the benchmark can be rerun right after cloning the repository. Our scripts
build `dsdgen` and `dsqgen` from this folder in a Docker image (`docker/tpcds-kit/Dockerfile`). Our
changes to the query templates are in `part1-tpcds/queries/templates/`, not in this folder.

Results produced with this kit in this repository are derived from TPC-DS and are not comparable to
published TPC Benchmark Results.

## TPC-DI tools (not included)

The TPC-DI Tools v1.1.0 (DIGen and PDGF) are not in this repository: the PDGF licence does not allow
redistribution. Download them from https://www.tpc.org and put the zip, unchanged, in this folder. Its name
ends with `-TPC-DI-Tool.zip`, and Git ignores it. `part2-tpcdi/scripts/gen_data.py` builds a Docker image
from it (`docker/tpcdi-digen/Dockerfile`); see the README, Part II, step 1.

Results produced with these tools in this repository are derived from TPC-DI and are not comparable to
published TPC Benchmark Results.
