# Evidence preview · constrained Linux run

The [v0.1.2 reader](v0.1.2.json) at `6167c1833d23c636f60830c041d5b4aaf3161d85` and [this reader](evidence.json) used the same verified YiAn v0.2.1 executable. The JSON files include SHA-256 identifiers, environment data and all 110 trials. The old sample uses the old reader with the **current** fixture and harness.

| Build | Case | First ms | p50 ms | p95 ms | Tree MiB | Worker MiB | Chars |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| v0.1.2 | static | 91.331 | 84.111 | 94.647 | 40.32 | 11.44 | 256 |
| v0.1.2 | dynamic | 92.794 | 81.42 | 91.379 | 43.55 | 14.44 | 278 |
| v0.1.2 | batch20 | 247.207 | 257.795 | 311.148 | 40.73 | 11.44 | 5131 |
| v0.1.2 | timeout | 1078.944 | 1090.48 | 1105.746 | 40.69 | 11.44 | 422 |
| v0.1.2 | worker_crash | 77.204 | 74.085 | 92.562 | 40.50 | 11.44 | 406 |
| Preview | static | 73.797 | 68.606 | 79.732 | 40.59 | 11.44 | 256 |
| Preview | dynamic | 82.814 | 79.769 | 86.315 | 43.63 | 14.44 | 278 |
| Preview | batch20 | 270.148 | 279.913 | 290.016 | 40.72 | 11.44 | 5131 |
| Preview | timeout | 1073.363 | 1078.196 | 1107.385 | 40.77 | 11.44 | 422 |
| Preview | worker_crash | 99.016 | 82.196 | 102.563 | 40.58 | 11.44 | 406 |

In WSL2 Ubuntu 24.04 x86_64, the entire fixture ran in one user cgroup with two logical CPUs (affinity 0–1), a 200% quota, a 1,800 MiB limit and zero group swap. Parent limits can be lower. This is a simulation. It measures neither a cloud VM nor public network latency.

Each case starts a fresh process 11 times. The first launch is separate, with OS caches left intact. Warm p50 and p95 use nearest rank on the next 10 launches. Here p95 is the slowest of those 10. Times include startup and sampling. Maxima cover all 11 trials. Chars count Unicode code points in the entire serialized stdout, including whitespace. No model tokenizer was used. Runs were sequential and short. Differences include scheduling and cache effects. Do not infer a speedup or a latency guarantee.

Tree sums sampled Linux VmRSS for Python, the scheduler and workers. The proxy and harness are excluded. There is a 2 ms sleep between scans. Per-run gaps are recorded. Shared pages may count twice and fast peaks may escape sampling. Worker is the engine-reported maximum RSS for a single worker.

Every request used a synthetic loopback Basic proxy. Static and batch cases check the body, status and order. Dynamic requires a static miss followed by one JS success. Timeout and worker_crash deliberately fail the first URL and check the next hostname succeeds, with batch exit code 1. Each recovery case passed 11/11 on both readers. Batch median rose about 22 ms in this sample.

The timing fixture uses short pages. Separately, [the evidence tests](../../tests/test_skill.py) cover a selected passage at offset 3550 after a 3000-code-point preview, a partial match boundary, repeated text, long matches, failures and source redaction. An out-of-view match can add up to 256 code points of page text plus field overhead. No second request is needed to form the excerpt.

## Replay

Use a Linux host with Python 3.10+, pidfd support, user systemd, cgroup v2 and CPU IDs 0 and 1. Run from a local copy on a Linux filesystem. Follow the [offline verification instructions](../verification.md) to export `YIAN_BIN`. Use a new temporary tree for the older reader.

```sh
run_reader() {
  systemd-run --user --scope -q -p MemoryMax=1800M -p MemorySwapMax=0 -p CPUQuota=200% taskset -c 0,1 \
    python3 -I -B tests/measure.py --profile muse --repeat 11 --out "$1"
}
run_reader preview.json
tmp=$(mktemp -d)
cp -R tests skills install.py "$tmp/"
git show 6167c1833d23c636f60830c041d5b4aaf3161d85:skills/yian-browser/scripts/read.py > "$tmp/skills/yian-browser/scripts/read.py"
(cd "$tmp" && run_reader baseline.json)
```

Inspect the visible limits in both reports. If the host lacks delegated controllers, describe the run as unrestricted. Do not apply timing thresholds to CI.

## Package check

Local ZIP rebuilds in bytes, without an engine inside the ZIPs.

| Bundle | v0.1.2 | Preview |
| --- | ---: | ---: |
| Standard | 10,581 | 11,397 |
| Muse | 10,229 | 11,000 |
| Setup | 40,059 | 43,456 |

The offline installer was also exercised against unmodified standard and Muse files from v0.1.0, v0.1.1 and v0.1.2 in temporary homes. This checks installation and engine verification. Client discovery needs separate testing.
