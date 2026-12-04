# AXL-CI-Release-Speed-Design — cutting release wall time and Actions spend

Status: ACCEPTED 2026-08-13. Revised 2026-08-18 after measuring the mechanism
— see §10, which narrows the scope and DROPS §4.2.
Companion: `docs/AGT-CI-Cost-Handoff.md` in `aximcode/agt` — see §8.

Every number here was measured on the v3.2.0 cut (2026-08-13) or read from the
org's billing API. Nothing is estimated except where it says so.

## 1. What a release costs today

GitHub bills each JOB, rounded up to the minute. For v3.2.0:

| Workflow | Jobs | Billable |
|---|---|---|
| **CI** | clang-tidy 7, **QEMU integration 46**, gcc x64 2, gcc aa64 2 | **57 min** |
| Release | 5 jobs, longest 3m03s | 12 min |
| Docs | one failure (1) + one re-run (5) | 6 min |
| | | **75 min** |

Wall clock from `cut-release.sh` to a published release: **~60 minutes**, of
which 46 is one job.

## 2. The budget is org-wide, and both repos have breached it

Net charges in the billing API pin the included allowance at **~2,000
minutes/month** (GitHub Free, org-wide across private repos):

| Month | Minutes | Repo | Overage |
|---|---|---|---|
| 2026-04 | 2,069 | axl-sdk | **$0.57** |
| 2026-05 | 1,230 | axl-sdk | — |
| 2026-06 | 2,075 | agt | **$0.45** |
| 2026-07 | 704 | axl-sdk | — |

At 2-3 minor + 1 major release a month, axl-sdk's releases alone are ~260
min/month, and they compete with `agt` for the same pool. This is why §8
exists: fixing one repo hands its headroom to the other.

## 3. Root cause: the job is serial, and the fix is already written

The integration step ran **42m25s** (00:51:15 → 01:33:40). The sum of its 131
test durations is **2,541 s = 42.4 min**. Wall equals the serial sum:
parallelism 1.0x. The runner said so itself —
`Under -j1 a test commonly exceeds its est`.

`run-integration.sh` picks `nproc - 2` workers. A standard GitHub runner has 2
vCPUs, `2 >= 3` is false, so `JOBS=1`. The rule that gives a dev box 6 workers
gives CI one. KVM is **not** the problem: `ci.yml` already chmods `/dev/kvm`
and the guests are accelerated.

Meanwhile `run-integration.sh --shard i/K` already exists, balanced by each
test's `est=` with longest-processing-time-first packing, and
`make check-test-meta` already forces every test to declare one. The
parallelism is built, gated, and unused by CI.

Two bounds worth stating before the design:

- **Per-shard fixed cost ~2.5 min**: checkout, apt (19s), the `AXL_TLS=1` build
  + staged SDK (73s), runner start.
- **Floor ~6 min**: `test-cpu-spike-qemu.sh` alone is 179 s, so no shard is
  faster than that plus setup. Sharding past K=8 buys nothing.

## 4. Design

### 4.1 Runner selection — a `plan` job, not a hardcoded `runs-on`

> **STATUS: landed in a simpler form than this section describes.** There is no
> separate `plan` job. `ci.yml` selects with one `runs-on` expression that
> defaults to the self-hosted runner and falls back to `ubuntu-latest` when a
> `workflow_dispatch` passes `runner: hosted` -- which delivers this section's
> actual requirement (never a hardcoded runner; a fallback when the box is
> down) without a job whose only output is a label. The design below is kept
> for its reasoning, not as a description of the code.
>
> **The hosted fallback runs the cheap jobs but cannot certify.** The suite
> needs a DEBUG OVMF (`test-stderr-stale-qemu.sh`), which the self-hosted box
> provides as a runner prerequisite and a hosted runner does not; building
> EDK2 there is too costly for a fallback. So `release-suite.sh --ci` refuses
> up front (exit 2) on a runner with none, naming the way out -- the
> self-hosted runner, or `AXL_OVMF_DEBUG_DIR` -- instead of skipping those
> tests and certifying a run that never ran them. RELEASING.md, "Registering
> a self-hosted runner".

The QEMU job targets `[self-hosted, linux, X64, axl-qemu]`. A `plan` job
(~1 billable min) decides where the work goes and how it is split, and emits
`runs-on` + the shard matrix as outputs:

```
workflow_dispatch input: runner = auto | hosted     (default auto)

auto    -> query the org runner API; if a runner labelled `axl-qemu` is ONLINE,
           plan { runs-on: self-hosted, shards: 1, jobs: 6 }
           otherwise fall through to hosted
hosted  -> plan { runs-on: ubuntu-latest, shards: 4, jobs: 1 }
```

The fallback is the point: a release must not queue forever because a
workstation is asleep. `cut-release.sh` reads the same signal and says which
path it is taking before it starts waiting.

Two constraints on the self-hosted path:

- **CI does not `apt-get` on a workstation.** The dependency step gets
  `if: runner.environment == 'github-hosted'`. The box already has every
  dependency — it runs this suite daily.
- `concurrency: group: axl-qemu-${{ github.ref }}` so two dispatches cannot
  fight over one machine.

Self-hosted on a PRIVATE repo carries none of the fork-PR risk that makes
self-hosted runners dangerous on public ones; there are no untrusted
contributors to run code as us.

### 4.2 Sharding, sized to where it lands

One job definition, matrix from `fromJSON(needs.plan.outputs.matrix)`:

| Path | Shards | `-j` | Integration wall | Billable |
|---|---|---|---|---|
| self-hosted (8-core, KVM) | 1 | 6 | ~9 min | 0 |
| hosted fallback | 4 | 1 | ~14 min | ~56 min |

The hosted path also buys the recovery behaviour that prompted this work:
`gh run rerun --failed` re-runs only the red shard, ~14 min instead of 46.
That is GitHub's native job-level re-run — no custom "which tests passed"
state, which is the version of this idea worth avoiding: a resume manifest
makes the green you tag on a union across runs, and it silently describes the
wrong code the moment someone pushes a fix and re-runs one shard.

Same-SHA re-run is sound. Anything else demands a full run, and
`cut-release.sh` will enforce that by gating on a run whose head SHA equals the
commit being tagged.

### 4.3 Gate policy — enforced, not documented

`RELEASING.md` already says the local suite is the authoritative gate and
`--ci-gate` is opt-in. The design makes that a rule the tooling applies:

- **`X.0.0`** → full CI gate (the cross-OS backstop, on the release commit).
- **minor / patch** → local gate.

The failure mode of "the local suite is the gate" is that it decays into "I ran
it recently". So `run-integration.sh` writes a stamp on a clean finish —
`test/integration/.last-run-stamp`, holding the HEAD SHA, the arch, the
pass/fail counts and a timestamp — and a minor cut REFUSES unless the stamp is
green and its SHA matches HEAD. The stamp is gitignored: it describes one
machine's run, not a property of the tree.

### 4.4 Reuse a CI run that is already green (free)

The `release: vX.Y.Z` commit touches exactly three files: `VERSION`,
`include/axl/axl-version.h`, `CHANGELOG.md`. If a successful CI run already
exists for its PARENT, and `git diff --name-only parent..release` is a subset
of those three, the gate is satisfied without dispatching anything.

That is the common case for a major: CI gets dispatched on `main` while the
changelog is being written, and by cut time the answer is already known. It
turns a 46-minute wait into zero without weakening what was tested — the only
delta is a version string.

## 5. Expected outcome

| | Wall | Billable |
|---|---|---|
| Minor (local gate) | **~5 min** | ~18 min |
| Major, self-hosted | **~12 min** | ~23 min |
| Major, hosted fallback | ~20 min | ~69 min |
| Major, reusing a green run (§4.4) | ~5 min | ~18 min |
| **Monthly, 3 minors + 1 major** | | **~90 min** vs ~260 today |

## 6. What this deliberately trades

- **A release depends on a workstation being up.** Mitigated by the auto
  fallback in §4.1, which costs minutes but never blocks.
- **Minor releases lose the fresh-machine dimension.** The same 145 tests run,
  on the same code, before the cut — but not on a clean Ubuntu image. §4.4
  partly buys this back: any CI dispatch on `main` during the month satisfies
  the gate for free.
- **Sharding costs minutes to save wall time** (+12 per hosted major). Accepted
  because the hosted path is the fallback, not the norm.

Explicitly NOT on the table: trimming or sampling the test set. The suite is
the gate; making it cheaper by running less of it is not a cost saving, it is a
coverage cut wearing one.

## 7. Rollout order

Each step is independently useful and independently revertible:

1. **§4.3 gate policy + stamp** — no infrastructure, immediately cuts 3 of 4
   releases a month down to ~5 minutes.
2. **§4.4 green-run reuse** — pure `cut-release.sh` logic, no workflow change.
3. **§4.1/4.2 plan job + sharding, hosted only** — verifiable without a runner
   (dispatch with `runner=hosted`), and it is the fallback path everything else
   leans on, so it should be proven first.
4. **Register the self-hosted runner** and flip the default to `auto`. Last,
   because it is the only step that cannot be validated from the repo alone.

## 8. The same problem in `agt`

`agt` is the other half of the allowance and the more urgent case: it bills on
**every push to `main` and every pull request**, across three workflows —
Tests (3 min), Docs (2 min), Visual (7 min) — so **~12 billable minutes per
push**. June's 2,075 minutes is roughly 170 pushes. axl-sdk fixed exactly this
by making `ci.yml` dispatch-only with the local suite as the gate; `agt` never
got that treatment.

The self-hosted runner in §4.1 serves both repos — the org already has a
`Default` runner group with `visibility=all`, so one registration covers them.

Details, measurements and a step-by-step for that repo:
**`docs/AGT-CI-Cost-Handoff.md` in `aximcode/agt`** (commit `0d43f34`).

## 10. REVISION 2026-08-18 — measured, and the scope narrows

Re-read against the goal as stated: **turnaround AND cost**, both. Three
findings change what is worth building.

### 10.1 The serialisation is not a repo defect — it is `nproc`

`run-integration.sh` already picks its own worker count:

```sh
_ncpu=$(nproc); if [[ "$_ncpu" -ge 3 ]]; then JOBS=$(( _ncpu - 2 )); else JOBS=1; fi
```

`ci.yml` passes no `-j`, so it takes that path. `JOBS=1` is what a 2-vCPU
hosted runner *evaluates to*, not something CI does wrong. On an 8-core box
the same unchanged line gives **`JOBS=6`**. §3's "the parallelism is built,
gated, and unused" resolves itself the moment the job runs somewhere with
cores — no workflow change, no shard matrix, no `plan` job.

### 10.2 §4.2 (hosted sharding) is DROPPED, because it trades cost for wall

§4.2's own table: the hosted 4-way shard is ~14 min wall at **~56 billable**,
against ~42 billable today. That is a wall-time win bought with MORE spend —
correct if wall time is the only goal, a regression once cost is a goal too.
Each shard re-pays checkout, toolchain install and the staged build.

Keep it only as an explicit opt-in for "this release is urgent and the box is
down". Do not make it the default fallback.

### 10.3 §4.3 and §4.4 are COMPLEMENTARY, and neither works alone

This is the pair that serves both goals at once, because the cheapest and
fastest run is the one never dispatched. They are easy to mistake for
alternatives; they are not:

- **§4.3's stamp** records that a SHA went green locally.
- **The release commit is a DIFFERENT SHA.** `cut-release.sh` bumps `VERSION`,
  `include/axl/axl-version.h` and `CHANGELOG.md`, so a naive stamp check fails
  at precisely the moment it is needed.
- **§4.4 is the bridge**: if `git diff --name-only parent..release` is a subset
  of those three files, the parent's green carries to the release commit.

Build them together or neither.

### 10.4 Revised priority

| step | turnaround | cost | verdict |
|---|---|---|---|
| §4.3 stamp + §4.4 parent reuse | skips the run entirely | 0 | **first** — no infrastructure |
| self-hosted runner | 42 min -> ~9 | 42 billable -> 0 | **second** |
| §4.1 plan job / fallback | prevents an indefinite block | ~1 billable/run | optional insurance |
| §4.2 hosted sharding | -28 min wall | **+14 billable** | **dropped** (see 10.2) |

§7's rollout order was right for this goal and this revision restores it. An
earlier reading of this document reordered registration to first; that
optimises wall time alone and is wrong once cost is a goal.

### 10.5 What a self-hosted switch still requires

Not obsolete, and small — but the first item is load-bearing:

1. The QEMU job's `Install dependencies (apt)` and `Enable /dev/kvm access`
   steps must become `if: runner.environment == 'github-hosted'`. Without the
   guard, CI runs `apt-get` against a workstation.
2. `concurrency: group: axl-qemu-${{ github.ref }}` so two dispatches cannot
   contend for one machine.
3. Availability: without §4.1's fallback, a release waits on the box being
   awake. That is the real trade, and it is a choice rather than a defect.

**Not written down anywhere: how to register the runner.** §7 step 4 names the
action; no procedure exists in this repo for installing the Actions runner,
labelling it `axl-qemu`, or running it as a service. That gap is the reason
this step "cannot be validated from the repo alone".

## 11. REVISION 2026-08-18 (second) — the constraint that shaped this is GONE

§1-§7 optimise around Actions minutes being scarce. With a self-hosted runner
they are not scarce, and the conclusions invert rather than merely improve.

### 11.1 What was measured

| | hosted | self-hosted |
|---|--:|--:|
| QEMU integration | ~50 min, 1 worker | **9m20s**, 6 workers |
| billable | ~42 min | **0** |

No repo change produced that. `run-integration.sh` picks `nproc - 2`, which is
1 on a 2-core hosted runner and 6 on an 8-core box.

### 11.2 The policy inverts: CI returns to running on push to `main`

CI was made dispatch-only to save minutes, with the local suite as the
authoritative gate. The cost of that policy came due on 2026-08-18: CI had last
been green on **2026-08-13**, ~40 commits earlier, and was red in three places
that nobody had seen. Two of the three are things a dev box **structurally
cannot** catch:

- a **clean checkout could not link** — `$(PORTING_OBJS)` were on no target's
  prerequisite list, invisible to any tree that already had them built;
- **docs broke under CI's older Doxygen** while the local gate reported clean;
- packaging dependencies had drifted.

Five days of undetected red is a worse trade than the minutes ever were. At
zero cost and nine minutes, CI runs on push to `main` again, with
`cancel-in-progress: true` so a burst collapses to one run.

### 11.3 Jobs run in a CONTAINER, which is what makes the runner portable

Running jobs directly on the host would make every runner a bespoke machine
and re-create the drift above. Each job takes `container: ubuntu:24.04` —
CI's own image — so:

- the environment is identical everywhere, and the Doxygen skew of §10.5
  disappears rather than needing a separate gate;
- a fresh container per run means warm-tree bugs cannot hide;
- `apt-get` inside the container is correct, so the
  `runner.environment == 'github-hosted'` guards are DELETED rather than kept
  as a permanent asterisk;
- a new host needs only Docker and the runner, not the full dev toolchain.

`--device /dev/kvm` passes acceleration through; verified working.

### 11.4 Docker, not podman — measured, not preferred

The runner shells out to the Docker CLI and API. Podman's compat socket got
container jobs running, but three divergences surfaced in the first ten
minutes, and the third is disqualifying:

| symptom | cause |
|---|---|
| `statfs /var/run/docker.sock: permission denied` | the runner bind-mounts the socket and stats it as its own user; podman's rootful socket is `root:root` |
| still denied after `SocketGroup=docker` | `/run/podman` is itself `0700`, so group access on the socket buys nothing without directory traversal |
| `statfs .../_work/_actions: no such file` | **Docker auto-creates a missing bind-mount source; podman does not** — and the runner only populates `_actions` for a job that uses an action, so any job without a `uses:` step cannot start a container |

The first two are fixable with a drop-in and a `tmpfiles.d` entry. The third is
a behavioural difference in the runner's own contract, and working around it
would mean constraining every workflow. **docker-ce is installed instead**
(29.7.2, `cgroup=systemd`, `runc`), which publishes for el10. Proven both
ways: a container job with a `uses:` step, and one WITHOUT — the case podman
refused.

Host requirements are therefore: Docker, the `docker` group, `/dev/kvm`, and
the runner. Nothing about the AXL toolchain.

### 11.5 The jobs are SEQUENCED, and the apt lists say what they mean

Two follow-ups to §11.3, both cheap and both measured.

**`needs: build` on `integration` and on `lint`.** The workflow had no `needs:`
at all, so all four jobs were eligible at once. The runner is one machine with
one job slot, so they were already serial — what was missing was any control
over the ORDER, and it went badly twice in a row:

| run | order | `gcc x64` finished |
|---|---|---|
| 32188096048 | clang-tidy, gcc aa64, **QEMU 9m16s**, gcc x64 | last, at 14m15s |
| 32190974374 | gcc aa64, clang-tidy, **QEMU 9m12s**, gcc x64 | last, at ~14m |

A broken x64 build therefore paid for the whole run and reported the compile
error *after* the QEMU suite had already failed on it. Gating both consumers on
`build` puts the ~2-minute compile of both arches first; a failure there now
ends the run there.

`needs: build` waits for BOTH matrix legs, which is what `fail-fast: false`
(§11.3) is for — x64 and aa64 each report, and only then are the dependents
skipped. `lint` is included on the weaker but sufficient ground that it
compiles the tree too (`bear -- make tests tools AXL_CPP=1`) and four of its
gates link images, so a rejected build fails it for the same cause three
minutes later. The cost is losing clang-tidy findings on a red-build run, which
the re-push returns.

**SUPERSEDED 2026-11-09 (owner decision): `integration: needs: [build, lint]`.**
The owner expects every build and the clang-tidy pass to finish before any QEMU
work, and `needs: build` alone left their order arbitrary: run 42633699186 ran
the 10-minute suite first and clang-tidy after it. On the single-slot runner the
chain costs no wall time, and a lint finding now stops the run before the
suite. The argument it overrides, kept for the record: it "permanently forbids
the two running concurrently — which is exactly what a second `axl-qemu`
registration (§9) or the `-f runner=hosted` fallback would otherwise buy."
Revisit that if a second runner is registered.

**The apt lists are HOST tooling only.** Target code is 100% bare-metal
toolchain on both arches, so the question for each package is what runs on the
BUILD machine. Measured by dry-running the build job's own targets rather than
by reading the lists: across **463 recipe lines** per arch, exactly one
invokes an unprefixed host tool —

```
gcc -Wall -O2 -o <builddir>/pe-set-debug scripts/pe-set-debug.c
```

— and `aarch64-linux-gnu-` appears **zero** times for either arch.

- **`gcc` stays, in all three jobs.** It is `$(HOSTCC)`, and `pe-set-debug` is
  on every `.efi` link (`LINK_CRT0_CMD`). It is a native binary for the build
  machine, so no cross can produce it. This is the entry most likely to be
  deleted by someone tidying up after the hermetic migration, which is why each
  list now says so at the point of use.
- **`gcc-aarch64-linux-gnu` + `binutils-aarch64-linux-gnu` are gone** — 22
  packages, 43 MB, on every aa64 build. `CC` is ARM's bare-metal gcc and
  `CROSS` is `AXL_AA64_BINUTILS_PREFIX`; nothing has invoked the Linux cross
  since 119c8d76. `release.yml`'s package `Depends` had already made this trim;
  the workflow's own installs had not. Removing it emptied the `cross:` matrix
  key, which went with it.
- **`g++` is gone** from `lint` and `integration`. No host C++ compiler is
  invoked anywhere: `$(CXX)` is a bare-metal path and clang-tidy's C++ pass
  replays that compile database with clang. The one plausible need was
  `check-fuzz-link` — libFuzzer's runtime is C++ — and `clang` pulls
  `libstdc++-15-dev`, verified by linking and running a fuzz target in
  `ubuntu:26.04` with no `g++` installed.
- **`sudo` is gone** from `build`; the container is root and
  `install-toolchain.sh` checks `id -u` first.
- **`binutils` stays in `lint` and `integration`, and only there**, because
  only those invoke it unprefixed: `check-cxx-entry` runs `nm`, `check-no-avx`
  and `check-bss-clear` pick plain `objdump` for x86-64 objects, and four
  integration tests shell out to `nm` / `objdump` / `strings`. Dropping it from
  `build` is truth-in-labelling rather than a size win — `gcc` Depends on it,
  so it arrives regardless — but the comment it replaces claimed the build got
  `ld`, `ar` and `objcopy` from apt, and that stopped being true when x64
  binutils moved to our own toolchain.

### 11.6 Prose does not trigger CI, and the exclusion is deliberately narrow

`push: [main]` landed with no path filter, so a commit touching only design
docs and handoffs paid the full ~14-minute run — three of them in one evening,
every one triggered by a document *about* the CI. Free in dollars, not free in
noise: it keeps the runner busy while nothing real is under test, and it lets a
genuinely red run hide among doc-triggered ones.

The filter is **`paths-ignore: ['docs/**.md']`, and nothing else.** The obvious
spelling — `'**/*.md'` plus `'docs/**'`, which is what the task was originally
written as — silently disables three gates:

| pattern | what it would take with it |
|---|---|
| `'docs/**'` | **docs/sphinx/**: 104 `.rst` files that `check-doc-coverage.py` reads to decide whether every public header is wired into the docs. An `.rst` edit must still be verified. |
| `'**/*.md'` | **the root `README.md`**, whose CONTENT is asserted on by `test-toolchain-variant.sh` — "README documents no `make CROSS=` build command". That is an integration test, not a doc build, and it would go unrun on exactly the commits that can break it. |
| `'**/*.md'` | **the 33 `src/*/README.md`** files that Sphinx `.. include::`s into the module pages. |

The second is the one worth remembering: the trap generalises past the doc
build. "Prose" is not a synonym for "nothing depends on it" — a test can assert
on documentation, and this repo has one that does.

What the filter still costs, stated rather than hidden: `check-nul` scans every
tracked text file, `.md` included — its own docstring names `.md` as a target —
so a NUL byte landing in `docs/*.md` goes unseen until the next non-prose push.
It is a whole-tree scan rather than a diff, so nothing escapes permanently; the
detection is delayed, not lost. `workflow_dispatch` is not path-filtered, so
the manual backstop always runs everything, and `docs.yml` is untouched (tags
and dispatch only), so a docs change still publishes exactly as before.

## 12. REVISION 2026-08-19 — the LOCAL loop is the long pole

Everything above optimises CI. CI is now ~9m20s on our own box at zero cost
(§11.1), and it runs in parallel with whatever the developer does next. The
cost that is actually felt is the LOCAL pre-commit gate, which is paid serially
by a human, once per iteration, and which this document had never measured.

### 12.1 What the local gate costs, measured

Warm tree, each run **alone and serially** (concurrent runs distort both: a
`verify.sh` run during a build hit its own 95 s wall-clock ratchet at 102 s and
the aa64 unit suite went red on a timing test, neither of which reproduced
alone). All three green. 8-core box, `run-integration.sh` picks `nproc - 2` = 6
workers.

| | wall |
|---|--:|
| `scripts/verify.sh` (5 concurrent jobs) | **61 s** |
| `run-integration.sh --arch X64` (164 tests) | **569 s** |
| `run-integration.sh --arch AARCH64` (66 tests) | **274 s** |
| **total** | **904 s ≈ 15m04s** |

**The pool is saturated, so wall time is proportional to work.** Summed
test-time and the perfect-packing floor it implies, from the SAME runs as the
wall times above (an earlier run summed 3,396 s for X64; quoting one run's work
against another run's wall is how these two figures drifted apart in the first
draft of this section):

| | work | / 6 workers = floor | measured | efficiency |
|---|--:|--:|--:|--:|
| X64 | 3,385 s | 564 s | 569 s | **99%** |
| AARCH64 | 1,488 s | 248 s | 274 s | 90% |

Two consequences, and both matter below:

- **No scheduling win exists.** At 99% there is nothing for more workers,
  better packing or reordering to recover. Only running less work helps —
  which is why §12.6 is about skipping and not about scheduling.
- **Skipping converts ~1:1 into wall time.** Drop N% of the work and the wall
  drops about N%, as long as the run stays work-bound. It does not always
  (§12.10).

The X64 critical path is the total, not any one test: the longest single test
is 379 s, comfortably under the 564 s floor.

| slowest X64 tests | s | `local-only` |
|---|--:|:-:|
| `test-console-device-qemu.sh` | 379 | yes |
| `test-cpu-spike-qemu.sh` | 177 | no |
| `test-old-shell-qemu.sh` | 117 | yes |
| `test-9p-server-qemu.sh` | 106 | no |
| `test-kbtune-bounce-qemu.sh` | 87 | yes |
| `test-netload-qemu.sh` | 69 | no |

Checked and NOT true, so it is recorded rather than left to be re-suspected:
the integration suite does **not** re-run the unit suite. `discover_tests`
excludes `test-axl.sh` by name, and the timed X64 log contains no entry for it.

### 12.2 The measurement inverts the obvious fix

The intuitive target is `clang-tidy`: it was named in §9 as a ~7-minute CI job
(re-measured 2026-08-20 at **2 m 38 s**, and third of four — see §9; the old
figure was a hosted-runner number), and it is the long pole *inside*
`verify.sh`. Scoping it to changed files is easy, safe, and file-level.

It is also worth **at most 61 seconds locally**, because that is the whole of
`verify.sh` — 6.7% of the gate. **93% of the local cost is the integration
suite**, which has no change-scoping mechanism of any kind. Any work that does
not touch `run-integration.sh` is optimising the wrong 7%.

(clang-tidy scoping is still worth doing for CI, where the ratio is reversed.
It just is not the answer to "the local gate takes too long".)

### 12.3 What selection already exists

- **`verify.sh --only=JOB`** — job-level, and it already implements the rule
  this document adopts below: a filtered run never prints a bare `ALL GREEN`,
  it names what did not run.
- **`run-integration.sh --shard i/K`, `--arch`, `--ci`, `--list`** — splits
  work across machines; does not reduce it.
- **CI `paths-ignore: docs/**.md`** — narrow on purpose (§11.6).
- **Nothing maps source files to tests.** `# test-meta: needs=` looks like a
  dependency declaration and is not: it names external *tools* (socat, swtpm,
  gpu), so it gates availability, not relevance.

### 12.4 Prior art, judged against this tree rather than in the abstract

| approach | mechanism | verdict here |
|---|---|---|
| **Go's test cache** | hash the test's *observed* inputs; identical hash replays the cached PASS | **The fit.** `common-test.sh` already funnels every staged image through `test_add_efi`, so the harness sees the inputs without anyone declaring them. Safe by construction: it can only skip when the bytes under test are identical. |
| **pytest-testmon / Jest `--onlyChanged`** | per-test coverage map; re-run tests whose covered lines changed | **No.** Coverage does not cross the QEMU boundary, and the couplings that break this tree are link-time, not execution-time (§12.5). |
| **Bazel / Buck2** | declared file->target graph plus a remote cache | Correct for a monorepo, wrong cost for one Makefile. Borrow only the idea of a per-test declared edge — which `# test-meta:` is the natural home for if we ever want one. |
| **Meta predictive test selection** | model trained on historical failures | Needs a failure corpus this repo does not have. |

### 12.5 Why "changed files -> related tests" is specifically unsafe here

The worked example is the commit that prompted this section. `8af4e530` touched
`src/log/` and `Makefile`. A relevance map — by include graph, by directory, by
coverage — would have selected the logging tests.

The actual risk surface was **every image in the tree**, and the failure mode
was at **link** time: an image silently losing its log engine and discarding
every record. Nothing in an include graph or a coverage profile can see that
edge. It took a new artifact-reading gate plus the existing leak gate to cover
it, and a sabotage of one link macro took the *entire unit suite* red.

That is the general shape of this codebase's coupling. A relevance heuristic
would be wrong exactly where being wrong is silent.

### 12.6 The design: cache on what a test actually staged

Not relevance — **inputs**. On a green finish, record for each test the digest
set of everything it staged (`test_add_efi`), plus the test script itself, the
harness (`common-test.sh`, `run-qemu.sh`), the firmware image, and the
toolchain id. Next run, skip a test whose set is byte-identical.

This cannot produce a wrong green from a bad guess: the only thing it asserts
is that the bytes under test have not moved.

### 12.7 What it buys — **superseded by §12.15, which measured it**

> **This section's central claim is WRONG and the measurement is in §12.15.**
> It is kept because the reasoning error is worth seeing: "a `libaxl.a` change
> relinks nearly every image" conflates RELINKING with CHANGING. Every image is
> relinked; `--gc-sections` plus selective archive-member linking means most of
> them come out BYTE-IDENTICAL, because they never linked the code that
> changed. Measured, a core-library edit changes 44 of 118 artifacts and leaves
> **46% of the suite's work skippable**, not 0%.

**Nothing, on the most common commit.** A `libaxl.a` change relinks nearly
every image, so nearly every digest set changes and everything re-runs — which
is correct, and is also the answer for most of the work done here.

Where it pays:

- a `tools/*.c`-only commit, which leaves the library and every non-tool image
  byte-identical;
- a commit touching only one test script;
- a re-run after a flake, where nothing changed at all — today that costs the
  full 569 s to learn what one test does.

**The payoff distribution is the open question, and it is cheap to answer
before building anything**: log the digest sets for one full run, then replay
them against a few real historical commits (`git show --stat`) and count how
many of the 164 would have been skipped. If the answer for a tools-only commit
is not most of them, the feature is not worth its invalidation surface.

### 12.8 Reporting rule — decided

**A scoped or cached run never reports a bare green; it names what it did not
run.** `verify.sh --only` already does this and the reasoning generalises: the
failure this tree keeps meeting is a gate that cannot see a change reporting
the same green as one that can. A cached pass and a real pass must not look
alike in a terminal or in a CI log.

### 12.9 CI stays unrestricted on push

> **Superseded 2026-10-21 by §14:** the suite left the push trigger; the
> cheap jobs stayed.

§11.2 records what the opposite policy cost: five days and ~40 commits of
undetected red, in three places, two of which a dev box structurally cannot
catch. A cache is only as good as its input capture — it will not see a
rebuilt OVMF, a harness edit outside the recorded set, or a toolchain bump.
The local gate gets faster; the push gate stays whole.

### 12.10 SHIPPED: `--only-local`, and what it actually measured

Before building the cache, the cheapest lever turned out to be an asymmetry
already encoded in the tree. `# test-meta: local-only=1` marks tests a CI
runner structurally cannot run, and `--ci` already excludes them. **X64: those
are 14 tests and 733 s of the suite's 3,385 s.** The other 2,652 s -- 78% of
what a developer waits for -- is work CI repeats on every push to `main`, on
our own box, for free, minutes later.

`run-integration.sh --only-local` is the inverse of `--ci`: run only what a
push will not tell you.

| | before | after |
|---|--:|--:|
| `verify.sh` | 61 s | 61 s |
| integration X64 | 569 s | **382 s** |
| integration AARCH64 | 274 s | **52 s** |
| **total** | **904 s** | **495 s** |

**-409 s, -45%.**

**The estimate was 122 s and the measurement was 382 s, and the gap is the
useful part.** 733 s over 6 workers predicts 122 s -- but that arithmetic
assumes the run stays WORK-bound, and dropping to 14 tests makes it TAIL-bound:
`test-console-device-qemu.sh` alone is 379 s, so `max(733/6, 379) = 379`.
Measured 382.

So the full suite and the scoped suite have different critical paths and want
different fixes. The full suite is work-bound at 99% packing efficiency (§12.1)
and only responds to doing less. The scoped suite is one test:
**`test-console-device-qemu.sh` is 11% of the whole suite's work and 100% of
the scoped run's critical path.** Splitting or shortening it takes the inner
loop to roughly 230 s; nothing else moves it at all.

**It is not a pre-push gate, and it says so.** Per §12.8 the run prints
`integration: PARTIAL -- only-local: ran the N test(s) CI cannot, SKIPPED
everything CI does run.` It is also excluded from the release-gate stamp
(§10.3) -- and so is `--ci`, which could previously write a "complete run"
stamp having skipped every local-only test. That was the same defect this flag
would have introduced, one flag earlier.

### 12.11 Instrumented: the suite is guest boots, and nothing else

`AXL_TEST_PROFILE=<file>` turns on per-boot instrumentation
(`test/integration/lib/profile.sh`, inert otherwise -- **568.15 s profiled vs
569 s not**, and no file is written when it is off).
`lib/profile-report.py` reads it.

X64, one full run:

| | |
|---|--:|
| guest boots | **226** |
| suite test-time | 3,385 s |
| mean per boot | **15.0 s** |
| directly-timed boots | median **12.1 s**, min **6.8 s**, max 60 s |

**Essentially 100% of the suite's cost is guest boots.** `hello-minimal` boots
once, does almost nothing, and takes **7.05 s** -- so ~7 s is the floor per
boot (QEMU start, OVMF init, shell, `startup.nsh`, reset). **226 x 7 ~= 1,582 s,
47% of the suite, is boot overhead that tests nothing.**

The count read 233 until 2026-08-19: the record was emitted where the QEMU
command is ASSEMBLED, which is one point every launch passes through and is
still not the same as a launch. `QEMU_DRYRUN=1` assembles and exits, and so do
the late validation failures -- so `test-run-qemu-flags.sh`, host-only argument
parsing that boots nothing at all, was credited with SEVEN boots in ONE second.
That impossibility is what exposed it. The record now sits after the dry-run
exit, below which every real launch happens. The correction was confined to
that one test (7 -> 0) and moved no conclusion.

Where the boots are:

| | tests | boots | seconds |
|---|--:|--:|--:|
| boot exactly once | 117 | 117 | 1,786 |
| boot more than once | **29** | **116** | **1,446** |

Collapsing every multi-boot test to a single boot would take 233 -> 146 boots
and reclaim ~600 s of pure overhead. Ten tests hold >=4 serial boots, and one
dominates: **`test-console-device-qemu.sh` holds 15 boots at 25.3 s each** --
2x the median, because it runs DEBUG OVMF deliberately (it asserts on firmware
ASSERTs). It is also `local-only=1`, so **CI never pays for it and the whole
379 s is a local-only cost, on every run.**

The caveat that stops this being a global fix: those 116 boots are mostly not
redundant. They load different drivers or need clean firmware state, which is
*why* they are separate boots. Merging is per-test work, not a sweep.

#### 12.11.1 The first instrumentation was wrong and looked complete

It hooked `test_run_background`/`test_wait_for` and reported "41 boots across
41 tests, 521 s of guest time" -- a confident, well-formatted report covering
**25% of tests and 15% of the work**, with `test-console-device-qemu.sh`, the
single most expensive test, absent entirely.

There are **three** general paths from a test to a guest, and they are
disjoint:

| path | tests | seam |
|---|--:|---|
| `test_run_background` + `test_wait_for` | ~41 | timed exactly |
| `test_run_foreground` | many | timed exactly (starts and ends in one call) |
| `scripts/run-qemu.sh` | 71 | **counted only** |

`run-qemu.sh` is counted rather than timed because it installs and REPLACES an
EXIT trap in four places; a fifth for the stop stamp would clobber a cleanup
that removes the guest's TMPDIR. Seconds-per-boot for that path is derived from
the runner's own per-test time, and the report marks those figures `~` rather
than presenting them as measured.

A fourth path is private to `test-crashhandler.sh`, which assembles its own
QEMU command (it strips KVM, because the crash handler needs a real `#GP`).
Left uninstrumented and recorded in `profile.sh` instead -- hooking a private
command assembly is a worse trade than saying so.

**The report now prints a `recorded NO boot` section**, so the next gap
announces itself instead of reading as a fast test. Host-only tests (a link
probe, an `axl-cc` flag check) legitimately appear there; a `*-qemu.sh` test
appearing there is a bug in the instrumentation. That section is what found the
`test_run_foreground` gap.

#### 12.11.2 `--affected` — association by artifact, working today

    python3 test/integration/lib/profile-report.py prof.txt \
        --affected out/native-x64/hello.efi

Maps changed build artifacts to the tests that stage them, using the `efi|`
records (destination + sha256 captured at `test_add_efi`). This is §12.6's
association question answered from data rather than from a directory map, for
the reason in §12.5 -- and it prints artifacts that **no** profiled test stages,
because "cannot be mapped" must be visibly different from "affects nothing".

### 12.15 Phase 3 answered: the cache is worth building

§12.7 asserted the digest cache buys nothing on a library change, which is most
commits, and that assertion is what kept it below the line in every ranking
here. It is wrong. Measured by perturbing one source, rebuilding, and diffing
the digests of the 118 artifacts the suite actually stages:

| change | artifacts changed | tests that must run | skippable |
|---|--:|--:|--:|
| tool only (`tools/grep.c` help string) | 2 of 118 | 3 | **146 (86%)** |
| library (`src/mem/axl-mem.c` string) | 44 of 118 | 76 | **73 (43%)** |

Weighted by WORK rather than test count, which is what wall clock follows:

    library change:  3,361 s total
                     1,725 s must run
                       101 s cannot be proven unaffected (20 tests stage nothing)
                     1,535 s SKIPPABLE  = 46% of the work
                     => full X64 560 s -> 304 s

**The error was conflating RELINKING with CHANGING.** Every image is relinked
when `libaxl.a` changes. Most come out byte-identical, because
`--gc-sections` plus selective archive-member linking means an image that never
linked the code that changed contains the same bytes it did before. Only 44 of
118 artifacts moved.

That makes the cache the largest remaining win by a distance -- bigger than
everything shipped in §12.10, §12.13 and the rollout combined, and it is the
only one that touches the FULL run, which §12.1 showed is work-bound and
therefore only responds to running less.

#### 12.15.1 What had to be fixed to measure it at all

The artifact capture was recording **82 of 169 tests**. `test_add_efi` is
common-test.sh's staging path, and the 71 tests that reach a guest through
`run-qemu.sh` pass their `.efi` positionally, so `run-qemu.sh` staged it and
nothing recorded it -- the same disjoint-path gap that made the first boot
instrumentation cover a quarter of the suite (§12.11.1). Recording `$EFI_FILE`
alongside the boot record takes it to **149 of 169**. The remaining 20 are
genuinely host-only (link probes, `axl-cc` flag checks, the CMake package) and
stage nothing; they can never be proven unaffected and must always run. That
is 101 s of the 3,361 s, and it is the cache's floor.

#### 12.15.2 Two no-op perturbations, and what they cost

The first two attempts measured nothing and said so convincingly: **0 changed
artifacts** for a `tools/grep.c` edit, then **0** for a `src/data/axl-str.c`
edit. Both inserted a COMMENT, which emits byte-identical code. Read quickly,
the first reading confirmed §12.7's claim -- a library change that appears to
invalidate nothing -- for entirely the wrong reason.

`sabotage.sh --expect-fail` exists to refuse exactly this, and it was not in
play because this is a MEASUREMENT rather than an assertion, so there was no
"the suite must notice" to invert. The lesson generalises past sabotage: **a
perturbation used as a measuring instrument needs its own proof that it
perturbs something.** Changing a string literal does; changing a comment does
not.

#### 12.15.3 What the number is NOT

One library file, one commit shape. `axl-mem.c` is linked by 64 of the members
in a do-nothing image, so it is a WIDELY linked file, but it is still one
sample -- a public-header change that alters a struct layout would invalidate
more, and a leaf module fewer. The distribution across real commits is not
measured, and §12.12 keeps that as the next step rather than assuming this
number generalises.

### 12.16 SHIPPED: the skip cache — full X64 564 s -> 78 s

`run-integration.sh` skips a test whose inputs are byte-identical to its last
GREEN run (`test/integration/lib/test-cache.sh`). **On by default since the
same day it shipped**, and the reason is behavioural rather than technical: it
was built opt-in, and then not used once in the session that built it -- the
full uncached gate was run after every change instead. A flag that the author
does not type is not going to be typed by anyone.

`--no-cache` turns it off, and that is the run a pre-push or release gate must
use: **only an uncached run writes the release-gate stamp**, and `--ci` implies
`--no-cache` because CI is the backstop (§11.2 records five days of undetected
red when it was not run) and a backstop that skips is not one. `cut-release.sh`
names `--no-cache` when it finds no usable stamp, so the fix does not read as
"run it again" -- which would be cached too.

| | no cache | `--cache`, warm |
|---|--:|--:|
| full X64 | 564 s | **71-78 s** (136 cached, 34 ran) |
| `--only-local` X64 | 133 s | **24 s** |

Three independent warm runs: 77.6 s, 72.7 s, 70.9 s. The spread is ambient load
on a shared box, not variance in the cache. The no-cache baseline reproduces to
**564.06 / 564.10 s** across runs half an hour apart, which is what makes the
pair trustworthy -- a contaminated measurement does not land 0.04 s from an
independent one.

**The order of operations is the design**, because what a test stages is only
knowable by running it -- there is nothing to hash before the first run. Run 1
records each input as the test stages it and commits a key on green; run N
re-hashes the RECORDED list. The list stays valid only while the test would
stage the same things, which is why the test script and the harness are in the
key: change either, the key misses, the test runs, and the list is rewritten.
Go's test cache in miniature -- observed inputs, never declared ones.

#### 12.16.1 The soundness demonstration

Not "it got faster", which any broken cache achieves. Perturb `tools/grep.c`,
rebuild, re-run the full suite against a warm cache, and see WHICH tests wake
up:

    test-axl-busybox.sh   (embeds grep.efi)
    test-shell-pipe.sh    (pipes through it)
    test-tools.sh         (tests it)

Three, and exactly the three that stage `grep.efi`. Everything else stayed
cached, and the run was 170/0.

`test-test-cache.sh` holds the property tests -- 13 assertions, and every one
except the two controls asserts a MISS, because the dangerous direction is a
false hit: a changed artifact, test script, `common-test.sh`, `run-qemu.sh`,
any `lib/*.sh`, a different arch, a different `AXL_TLS`, a vanished input, no
record at all, and a key dropped after a red run. The two controls exist
because a cache that never hits is trivially sound and useless, and would pass
a file made only of miss assertions.

#### 12.16.2 What it does NOT cover, and the 37 that always run

The key covers every staged artifact by SOURCE path and digest, the firmware
(`FW_CODE`/`FW_VARS` are recorded like any other input), the test script, the
harness and the arch. A toolchain change is covered transitively -- it changes
the artifacts. "The harness" is a glob since 2026-11-09
(`_tc_harness_files` in `test/integration/lib/test-cache.sh`): all of
`scripts/` and `test/pool/`, and every `test/integration` file that is not a
test script -- plus, per test, its own script and every other test script it
names (`test-net-latency-starved-qemu.sh` runs `test-net-latency-qemu.sh`).
It was common-test.sh, run-qemu.sh and `lib/*.sh` only, so an edit to
`scripts/axl-common.sh` (which both source), a sourced `.conf`, an executed
prefix script, a helper such as `ssh-peer.py`, or the pool's code (its own
tests run under a booted key) left cached tests reading green without having
run it. Any edit there now misses every key once, the safe direction; a find
or read error leaves no key at all, so the test runs. `AXL_TLS` left the key
when mbedTLS became unconditional.

Since 2026-11-09 (later that day) the key also reads, without being told:

- **Every tree file the test spells as a literal path** -- `$PROJECT_DIR/...`
  in the test or a test it names, directly or through a variable set from one
  (`_tc_literal_inputs`). Only a path naming an existing FILE counts: a
  directory is never hashed (`deps/json-corpora` is thousands of files), a
  literal that continues with an expansion names a prefix, and nothing under
  `build/`, `out/` or `stage/` is a source.
- **The products of the test's `builds=` targets**, from the tree's own build
  graph (`lib/build-products.sh`): from each target, the walk goes through
  phony nodes only (their order-only `||` inputs too: CMake hangs a utility
  target's dependencies there, a service's inner image among them) and stops
  at the first file a real rule makes. `*.o *.obj *.a *.so` are dropped --
  intermediates that
  reach a guest only inside an image that is itself a product; keying
  `libaxl.a` would miss every builds= key on every library edit, which is what
  this cache exists not to do. A utility target's symbolic
  `<dir>/CMakeFiles/<target>` is skipped. The walk is memoised per tree and
  target in `$AXL_TEST_CACHE/.products/`, keyed by `build.ninja`'s identity;
  the files are hashed fresh each time. The tree is the one the runner's
  pre-build used: builds='s own `ARCH=`/`BUILD=`/`RTK_USB_UNDI=`, else the
  environment's (a reader that forced DEBUG keyed the debug tree while a
  `BUILD=RELEASE` run staged the release one -- caught in review). Only the
  test's OWN builds=, not those of the tests it names (unlike its literals):
  a name is mostly a mention in a comment -- test-sshd-conf-qemu.sh names
  eleven, one with BUILD=RELEASE `all` -- and keying their products missed
  on every release image and left no key whenever the run's prep had not
  built them (tried, measured, reverted). A test that RUNS another declares
  the child's builds= in its own. An unconfigured tree, an unknown target or variable, a target that
  produces no file the graph shows (a utility command: `sshd-rtk`), a
  product that does not exist, or a ninja that cannot run or says nothing
  leaves NO key. Per key: ~25-38 ms before, ~35-57 ms after (2026-11-09,
  five typical tests, idle host) -- the extra is mostly hashing the products
  and one `axl-build.sh --print-prefix`.
- **The pool service's code**, for a POOLED run. The guests come from the
  long-lived pool service (axlvmpool since the P7 cutover; the Python
  `axlpool` before it), which may run other code than the tree's (an older
  start; another checkout's copy while the key hashes a worktree's). The
  service reports a CODE IDENTITY in `hello` (a digest of the pool code it
  loaded at start); the CTest registration asks it ONCE per
  run and hands it to every pooled guest= test as `AXL_POOL_CODE_ID`, which
  the key holds. No answer (no service, or one older than the identity) is no
  pooled key: the test runs. A service restarted with other code mid-run
  cannot let a key name code a test did not run on: every lease passes
  `axlvmpool lease --expect-code`, and a service whose identity differs is a pool
  MISS, so the test boots and commits a BOOTED key. (A test SKIPPED before the
  restart was decided by the identity the run started with; the next run asks
  again.) `docs/AXL-Test-Guest-Pool-Design.md` §6.10.

What neither the key nor a record can see, `gate.check-test-inputs`
(`scripts/check-test-inputs.py`) holds: a copy, redirect or tee into
`$TEST_STAGING` (or into a `--mount`ed directory) of a tree file that is not
literal, not a builds= product and not recorded, and any `--mount` of an
in-repo path, fails unless the line says `# test-input: not-keyed -- <why>`.
It judges "keyed" by the key's own readers (`test-cache.sh --literals`,
`build-products.sh --tree`), never a copy of them. With both in place the ten
hand-written `test_record_input` calls 09147d6b added for literal tree files
and builds= products went (DRY: the key reads them itself, and the gate fails
if one stops being read); the ones kept are what the key cannot see -- a
pre-built `tools` image (test-axl.sh's mkrd.efi), gitignored real-hardware
fixtures that may be absent, and a lib's copies, which have no builds= of
their own.

It does NOT cover the host environment: `nproc`, `/dev/shm`, network
reachability, the version of python/tar/socat a test shells out to. A test
whose result is not a pure function of the tree cannot be seen to change. That
is why the cache is opt-in, why a cached run prints
`integration: PARTIAL -- --cache: N test(s) SKIPPED`, and why it is excluded
from the release-gate stamp alongside `--shard`, `--ci` and `--only-local`.

The 37 that ran on a warm no-change suite are the honest floor, and each is a
"cannot prove", never a "probably fine":

- **20 host-only tests** stage nothing (link probes, `axl-cc` flag checks, the
  CMake package). Nothing to hash, so nothing to compare.
- **3 stage a temp file that is gone by key time**, so `cache_key` refuses to
  answer -- a missing input reads as a miss, never a hit.
- **`test-json-corpus-qemu.sh`** SKIPs when the external corpora are not cloned,
  so it boots nothing and records nothing.
- the rest are tests whose artifacts genuinely moved.

#### 12.16.3 A measurement-hygiene note that cost real time

Two of these numbers were re-taken because an orphaned `sphinx-build` was found
running at 48% CPU. It came from a command of mine being interrupted mid-flight:
the shell died and `sphinx-build -j auto` reparented to init, where it competes
for all 8 cores. `scripts/build-docs.sh` runs TWO of them concurrently (html and
man), so a stray one is a heavy contaminator, and `verify.sh` does not leak one
when it completes normally -- verified.

The sweep then made it worse: `pkill -f 'sphinx-build'` matches its OWN command
line and killed the shell running it. Kill by PID, from a `ps | grep '[s]phinx'`
bracket pattern.

**Before quoting a wall-clock number here, check `ps` for strays and quote more
than one run.** The reproducibility above is the evidence, not the environment.

#### 12.16.4 Both numbers are real, and they answer different questions

78 s is a **no-change re-run** -- the flake retry, the "did I break anything
with that doc edit" loop. After a real library change the figure is the §12.15
one, ~304 s, because 46% of the work is skippable and the rest is not. Quoting
78 s as the cost of a library change would be the same category error §12.13.1
already paid for twice.

#### 12.16.5 The order-of-operations defect, and the `builds=` declaration

**Found 2026-09-26.** §12.16's design says the key is computed over the
artifacts a test STAGED, and that is right. What was wrong is WHEN: the
runner decided the cache before the test that builds those artifacts had run.

`run-integration.sh` pre-built `all tests tools axl-busybox` and nothing
else. 81 make targets, across 79 of the 203 tests, are fixtures that only the
test itself builds, inside
its own run -- `ssh-server-selftest`, `compositor-selftest`, `kbtune-drv`,
`shell-launcher`, the nine `console-device-*` drivers, and so on. So on the
first cached invocation after a library change, `make all` rebuilt
`libaxl.a`, the fixture `.efi` did NOT get rebuilt, every recorded input
hashed identically, and the test reported CACHED. **`libaxl.a` is in no key
at all** -- the fixture is the only thing carrying it -- so the exposure was
never limited to fixture-only edits.

And it did not self-heal. A test that is skipped never rebuilds the artifact
that would miss the key next time, so all five ssh tests could cache
indefinitely. Measured: a sabotage of `src/net/axl-ssh-server.c` (one audit
string two assertions read) ran GREEN through
`--only=test-ssh-auth-qemu.sh` with the cache on. CI never saw it because
`--ci` and `--no-cache` set `CACHE_DIR=""`; the exposed gate was the
pre-push one, which is cached by default.

**A build race sat on top of it, and the first diagnosis of that race was
WRONG.** Four of five AArch64 ssh tests failed attempt 1 with
`ssh-server-selftest.so is empty` / `file format not recognized`, and the
runner's retry-once hid it. That was read as five workers colliding on one
`ld -o`/`objcopy` -- plausible, wrong, and committed as "closed" in three
places before an independent review reproduced the race WITH the fix in
place and isolated the real cause.

The real cause is in the Makefile, untouched by the cache work.
`Makefile:1554-1555` wrote `$(BUILDDIR)/.axl-flags` with `$(file >…)` and
hashed it with `sha256sum` on the next line, **both at parse time of every
make**. Two makes in one tree: one truncates the file, the other's
`sha256sum` reads zero bytes and gets `e3b0c44298fc` -- the SHA-256 of the
empty string, which the Makefile's own comment already named as the tell --
the signature mismatches, and `Makefile:1589` deletes every `.o`, both
archives and every `.efi`/`.so` under `$(PREFIX)` while five other workers
are linking into it. Reproduced directly: eight simultaneous NO-OP
`make ARCH=aa64 all ssh-server-selftest`, one wipe and seven of eight jobs
failed, on the sixth round of eight.

Fixed at the source: the flags are written to a per-invocation temp file,
hashed there, and `mv`d into place, so no make hashes a path another make
can be writing and no make reads one half-written. The state file gets the
same treatment (its truncation window suppresses a wipe rather than causing
one -- quieter, and still a check that did not run). It stays a FILE, not a
pipe, for the reason the surrounding comment gives: the flags carry
`-DMBEDTLS_CONFIG_FILE='"axl-mbedtls-config.h"'`, whose quotes once broke a
shell pipeline and made the signature hash the empty string permanently.

`test/integration/test-build-state-race.sh` holds it, DETERMINISTICALLY: it
points `.axl-flags` at `/dev/null` -- the reproducible form of "another make
truncated it a microsecond ago" -- and requires the signature not to move,
with a control that a genuine compiler change still does wipe. Reproducing
by concurrency alone took six rounds of eight jobs, and a gate that fires
one time in six is worse than none. After the fix: **160 concurrent makes,
0 wipes, 0 failures.**

What the `builds=` pre-build does for that race is real but partial, and it
is not why the race is closed: it removes the case where five workers
rebuild `libaxl.a` and the fixture at once, which is why the end-to-end
symptom became hard to reproduce and why the first "0 retries" measurement
read as a fix. A parse alone is enough to wipe, and every test parses a
makefile several times (its fixture, plus `shell-launcher` on every boot via
`scripts/axl-common.sh`). `lib/console-device-lib.sh`'s `flock` is a local
mitigation of this same Makefile bug.

**The fix.** Each test declares its own targets in a `builds=` field of the
`# test-meta:` header it already carries, and the runner builds the union of
the SELECTED tests' targets before the cache decision, grouped by make
variable (`AXL_CPP=1`, an `ARCH=` override) so one invocation covers each
group. `make check-test-meta` compares the declaration with the script's own
`make` line in both directions -- an undeclared target, a stale entry, and a
make argument the parser cannot read all fail it -- so the two copies of that
fact cannot drift. It follows a `lib/*.sh` the test sources, because three
ssh tests and four console-device tests reach their fixtures only that way.

Cost: the full local X64 union is 81 targets (68 under `--ci`, 45 on aa64)
and ~2 s warm, ~4 s when some are stale, against a 3,385 s suite -- and it is work the tests were doing
anyway, once instead of once per worker. It runs under `--no-build` too:
that flag means the shared build happened in a prior job, and CI's prior job
builds exactly the pre-built set, so the fixtures -- precisely the ones that
race -- would otherwise still be left to the pool.

**The gate had to be fixed twice, and the second round is the instructive
one.** The first parser matched only `make -C "$PROJECT_DIR"`. Six scripts
`cd "$PROJECT_DIR"` and call plain `make`, so it reported all six clean --
and two of them (`test-exit-status-qemu.sh`, `test-flushfail-tools-qemu.sh`)
built fixtures nothing declared. Its silence over those six meant "not
looked at", not "nothing there", which is the defect it exists to catch
wearing the gate's own clothes. Both of those also build only when the
artifact is MISSING (`[[ -f "$DRV" ]] || make ...`), which is strictly worse
than the cache hazard: they did not refresh after a library change even on
an uncached run. Found by listing what tests actually record as cache inputs
and asking which the union produces -- not by reading the parser again.

Extraction is now the union of the explicit form ANYWHERE on a line
(`lib/console-device-lib.sh` then ran its make behind an `flock` command
prefix, which is not a command position, and nine fixtures hung off that one
line)
and a bare `make` AT a command position with full-line comments stripped
first -- matching `make` anywhere reads the word out of English. Both halves
are pinned by a case and fail the self-test when sabotaged; two of the four
sabotages were UNDETECTED on the first attempt because the fixtures did not
reach those branches, and the fixtures were fixed rather than the verdict.

**The census, taken independently of the parser.** For every artifact any
test has recorded as a cache input on this box (81 x64, 62 aa64), touch a
library source, run the pre-build plus the union, and check the file was
relinked. x64: 81 of 81. aa64: 60 of 62, and the two exceptions --
`hello-minimal-{c,cxx}.efi` -- ARE in the union; make correctly had nothing
to do, because hello-minimal links no libaxl at all, which is the property
that test exists to protect.

What it does NOT close: a test that stages something built by neither the
pre-built set nor a `builds=` target. Nothing in the tree is in that state,
and a new one fails the gate rather than appearing as a silent cache hit --
provided the gate can SEE the invocation, which is what the second round was
about. Three shapes are skipped whole, each with a case and a control: a
`-n` dry run, a `print-<var>` query target, and a `PREFIX=` / `BUILD=RELEASE`
build of a DIFFERENT output tree. The last is sound only while no recorded
cache input lives outside `out/native-{x64,aa64}/`, which is checked, not
assumed; a test that started keying on a release tree would need a rule of
its own.

### 12.17 NOT SCHEDULED — caching `verify.sh`'s jobs, if the clock is felt again

Recorded as a level to reach for later, deliberately not built. **Trigger: pick
this up only if the local gate starts feeling slow again.** Measured
2026-08-19, each job alone against all five concurrently:

| job | alone |
|---|--:|
| x64 unit suite | 49.1 s |
| aa64 unit suite | 47.7 s |
| docs | 43.5 s |
| lint | 30.3 s |
| make gates | 26.6 s |
| sum | 197.2 s |
| **all five concurrently** | **61.2 s** |

**`verify.sh` is CONCURRENCY-bound, and that is the whole analysis.** Wall is
61 s against a 197 s sum, and only 12 s above the longest single job. So
skipping a job buys nothing unless it is the one on the critical path -- the
opposite of the integration suite, which is WORK-bound at 99% packing (§12.1)
and where skipping converts ~1:1. Same distinction, opposite conclusion; it is
worth re-deriving rather than assuming, because the two look alike.

What a path-based `--changed` would buy, by commit shape:

| shape | jobs that can see it | wall |
|---|---|--:|
| docs-only | docs | ~43 s (-18) |
| test-only | make | ~27 s (-34) |
| `src/*.c` | x64, aa64, lint, make | ~55 s (**-6**) |

6-34 s, and the COMMON case is the worst one: the two unit suites are the
longest jobs and every source change touches them.

**A correction this section exists to record.** §12.2 ranked this work last
because it was "worth at most 61 s, 6.7% of the gate". True then. The inner
loop is now ~85 s and `verify.sh` is ~85% of it, so the reason for the ranking
has expired even though the 61 s has not moved. That is the third time in this
arc that removing the largest cost reshuffled what mattered -- the pattern is
worth more than any of the individual numbers.

**If picked up, extend the §12.16 cache rather than building a `--changed`.**
The two unit suites are 49 s and 48 s of the critical path and are structurally
identical to an integration test: one QEMU boot whose inputs are the test
`.efi`s, the firmware and the harness. If `libaxl` is unchanged those binaries
are byte-identical and the run is skippable on the same proof -- measured
artifacts, never guessed relevance (§12.5). Expected: both arch jobs cached
takes wall to `max(docs 43, lint 30, make 27)` ~= 43 s; docs is cacheable too
(its inputs are the public headers plus `src/*/README.md`, both hashable), which
would give ~30 s, and an inner loop of ~40 s.

**Why it is not built now.** The risk is materially larger than for
integration: skipping a unit job means not executing **10,497 assertions**, so
a key that is subtly wrong hides a real regression instead of merely costing
time. Integration tests fail loudly and individually; a skipped unit suite is
silent. It would need the §12.8 treatment (PARTIAL, never a bare green,
excluded from the release-gate stamp) plus no-cache-by-default in CI, and the
payoff -- 20-45 s on a gate that is already ~85 s -- does not currently justify
that care.

### 12.18 The x64-only census, audited — and two silent-coverage fixes

§12.14 said the X64/AARCH64 asymmetry is COVERAGE and declined to say how much
of it is legitimate, because the obvious grep was caught missing a reason
spelled `DEBUG-OVMF` with a hyphen. Audited properly:

| | |
|---|--:|
| tests declaring `arch=x64` | 102 |
| header states an architecture reason | 74 |
| no stated reason, but HOST-ONLY (0 boots) -- `arch=x64` just means "run once" | 7 |
| **guest tests, x64-only, no stated reason** | **21** |

21, not the 65 the first grep claimed. The 7 host-only ones are not an
asymmetry at all: a link probe or an `axl-cc` flag check has no architecture,
and `arch=x64` is how the runner is told to run it once.

**Three of the 21 were tested on aa64 and all three passed unchanged** --
`test-time-qemu.sh` (21/0), `test-yield-ctrlc.sh`, and
`test-console-readline-qemu.sh`, which already printed `PASS (AARCH64)`. So the
arch support was there and only the `test-meta` line said otherwise. All three
are now `arch=both`; aa64 selects 71 tests where it selected 68.
*(Correction, 2026-11-14: `test-yield-ctrlc.sh` ignored `--arch`, so its
"aa64" pass built and booted X64 -- it never ran aa64 until it learned the
argument that day, when it did pass there, booted and pooled. A pass
printed by a test is evidence of the arch it RAN, which nothing here
checked.)*

That is a sample of 3, and it is evidence about the sample and not a claim
about the remaining 18. It does establish the category though: **some of this
residual is "never ported", not "unportable"**, and a per-test check is cheap
(run it with `--arch AARCH64` and read the exit code). The remaining 18:

    ata  axbench-ctrlc  cpu-topology  https-driver  input-modifiers  net-config
    nic  nvme  scsi  sendkey-render  shell-coexist  shell-fv  shell-launcher
    smart  tcp-close-pendtx-driver  tcp-multi-transmit  ws-broadcast-tls
    ws-teardown-driver

Several plainly depend on emulated devices (`nvme`, `ata`, `scsi`, `nic`) whose
aa64 availability is a real question rather than an oversight. Nobody should
flip one without running it.

#### 12.18.1 A skipped test was being counted as a pass

`exit 0` was the convention for "this test declined to run", so the suite
counted it among its passes. **39 of 176 tests can take that path.** On this
machine exactly one does: `test-json-corpus-qemu.sh`, whose corpora are not
vendored -- so a run that tested no JSON corpus at all reported the same green
as one that tested every document in it.

`run-integration.sh` now scores **exit 77** (the automake convention) as SKIP:
its own verdict, neither PASS nor FAIL, named in the totals
(`N passed, M failed, K SKIPPED`) and listed underneath. It is handled BEFORE
the retry (a test that cannot run will not run better the second time) and
before the cache (the reason it skipped is not in the key, so committing one
would skip it forever afterwards).

Converted: `test-json-corpus-qemu.sh`. The other 38 are latent -- they only
matter on a machine missing the dependency -- and adopt 77 as they are touched
rather than in a sweep. `test-runner-selftest.sh` asserts the mechanism with a
stub that exits 77, including that it is scored neither PASS nor FAIL.

### 12.19 SHIPPED: three scoping knobs, and where the clock actually was

Asked for directly: gate runs cost too much when a change is confined to one
module. Three flags, all opt-in, all local, none reachable from CI's own
invocations (`ci.yml` calls `test-axl.sh` bare, `lint.sh` bare, and
`run-integration.sh --arch X64 --no-build --ci [--only=<from ci-plan.sh>]` —
unchanged by all of this).

**`verify.sh --apps=<csv>`** narrows the two arch jobs to named unit binaries.
Measured on an idle box: x64 71s -> 15s, aa64 62s -> 19s. The names are
validated against `test-axl.sh --list-apps`, the suite's own list, published
rather than copied.

**`scripts/lint.sh [FILE...]`** narrows the clang-tidy passes.

**`run-integration.sh --for=<paths>`** derives the covering tests by asking
`which-gates.sh --porcelain`, and feeds the answer to the existing `--only`
path.

#### The measurement moved the target — twice

**The lint job's cost was never clang-tidy.** Warm, idle, before any of this:
`bear -- make` 31s, clang `-Wall -Wextra` 2s, all three clang-tidy passes 2s.
The tidy passes are nearly free because `lint-cache.py` already skips every TU
whose own text and whose headers' text are unchanged — which is a *better* key
than a file list, since a header's bytes are in every dependent TU's key while
naming a header's consumer misses every other TU that includes it. The long
pole was a full **serial** build into a throwaway prefix, with no `-j` at all.
At `-j$(nproc)` it is 6s and the whole job is 10-11s. So `--lint-files` saves
~0s on a warm cache and ~34s on a cold one (49.7s -> 15.8s), and the 3.4x came
from a flag nobody had asked for.

**After `--apps`, the arch jobs are no longer the long pole.** A scoped
`--only=x64,aa64,lint,make,makeimg --apps=AxlTestSsh` is 85s, of which `make`
is 45s and the serial-by-necessity `makeimg` is 38s. Whoever optimises this
next should start there and not with the QEMU boots.

| run | wall |
|---|---|
| `verify.sh` (full, idle) | 111s |
| `verify.sh --only=x64,aa64,lint,make,makeimg --apps=AxlTestSsh` | 85s |
| `verify.sh --only=x64,aa64 --apps=AxlTestSsh` | 19s |
| `verify.sh --only=lint --lint-files=<one file>` | 10s |
| `run-integration.sh` (full, cache on, 86 cached) | 244s |
| `run-integration.sh --for=src/net/axl-ssh-server.c` | 155s |

#### `--for` against §12.5, which said this was unsafe

§12.5 says a changed-files -> related-tests map is *specifically unsafe here*:
`8af4e530` touched `src/log/` and the `Makefile`, every relevance map picks
"the logging tests", and the real risk surface was every image in the tree,
failing at link. That decision stands, and `--for` does not violate it:

- **It is not a relevance map.** `which-gates.sh` answers a syntactic
  question — which file under `test/` *names this path* — not an include-graph
  or coverage question, and it refuses to attribute a name too common to grep
  for (`Makefile` matches 23 tests, so it is reported `vague=` and attributed
  to none).
- **Run against the §12.5 example itself**, `--for=src/log/axl-log.c,Makefile`
  resolves to NOTHING and exits non-zero. It does not select the logging
  tests. The hazard §12.5 describes is structurally unreachable, not merely
  argued against.
- **...and it says WHY, which is a separate requirement.** The first version
  of this refusal printed "No file under test/ names any of those paths" for
  `Makefile`, which 23 test files name — it read only `cover=` and never
  `vague=`. Review caught it. A name too common to attribute is now its own
  message, and in a MIXED selection (one attributable path, one vague) the
  unattributable path is named again with "this run is narrower than the
  paths you named" — otherwise `2 path(s) -> 1 covering test(s)` reads as
  both accounted for. The affected files are the tree's highest-coverage
  ones (`scripts/run-qemu.sh` 79, `scripts/axl` 36, `Makefile` 23), so being
  wrong there was being wrong where it costs most.
- **It never certifies.** A `--for` run is PARTIAL and cannot write the
  release stamp (§12.8, §10.3), and CI stays unrestricted (§12.9).
- **Empty means refusal, never the suite.** Five empty answers get five
  messages — the lookup could not run; nothing covers these paths; the name
  is too common to attribute; something covers them but discovery selects
  none of it; and a path not in the worktree at all, which would otherwise
  read as "no test covers this".
- **An empty VALUE is refused too.** `--for=` and `--only=` — which is how
  `--only="$VAR"` with `VAR` unset arrives — used to read as "flag absent"
  and select all 204 tests: a run that believed it had scoped, running the
  whole suite. The same shape was live in `verify.sh --only=`/`--apps=`/
  `--lint-files=`, in `lint.sh --files` (which then printed the tree-wide
  summary line the release gate reads), and in `which-gates.sh --files`
  (which silently answered about the git diff instead). All refuse now.

The honest limit: most *library* files have no integration test naming them
(`include/axl/axl-json.h` resolves to nothing), because the integration suite
covers tools and scenarios while the library is covered by the unit binaries.
`--for` and `--apps` are complements, not alternatives.

#### What the guard found

Scoping made "is this file in the compile database?" a question a caller could
ask, so `lint.sh` had to answer it. Handed a file it has no compile command
for, clang-tidy prints "Compile command not found", analyses it with default
flags and exits **zero** — the silent skip `lint.sh`'s header had warned about
since it was written, with nothing checking for it. The new `db_check` failed
on its first run, naming `tools/axl.c`: the busybox dispatcher, compiled by no
target the lint build ran, linted with no `-I` and no `-D` for as long as it
had existed. Fixed by building `axl-busybox` in the lint build, not by
excluding the file.

### 12.12 Rollout — revised by what §12.10 and §12.11 measured

**Tracked as phases in [ROADMAP.md](ROADMAP.md) → "Local gate wall time".**
That file owns what is done and pending; this section owns the design and the
measurements. Each phase updates this section with what it MEASURED rather than
what it intended — the two have already diverged twice here (§12.10's 122 s
estimate against a 382 s measurement, and §12.11's first instrumentation
covering a quarter of the suite while looking complete), and both times the
divergence was the useful part.


**Done:** `--only-local` (§12.10), 904 s -> 495 s with no new machinery; the
boot instrumentation (§12.11), which turned "where does the time go" from a
guess into a table; and Phase 1 below. §12.11 also subsumed rollout step 3 of
the previous revision -- digest recording already exists, as the `efi|` records.

Ranked by what the measurements say, not by what looked obvious first:

1. [DONE] **`test-console-device-qemu.sh` split four ways.** It held 15 serial
   DEBUG-OVMF boots at 25.3 s each. The scenarios cannot be MERGED -- each loads
   a different driver at the shell prompt and screenshots it -- so they are
   split, and the split is sized rather than guessed: the local-only set is
   ~733 s of work over 6 workers, a 122 s floor, so the longest piece only has
   to get under that. **Four is the first split that reaches it** (largest
   piece ~107 s); a fifth would buy nothing. (Superseded 2026-12-01: the
   scenarios moved to the pool, `py/util/test_console_device.py` -- one lease,
   a console hand-over and a restore per scenario, ~105 s for fifteen of
   them; only fbcon's exit-to-boot-manager row still boots.)

   | | before | after |
   |---|--:|--:|
   | `--only-local` X64 | 382 s | **194 s** |
   | `--only-local` aa64 | 52 s | 51 s |
   | full X64 | 569 s | 573 s |
   | full aa64 | 274 s | 257 s |
   | **inner loop** (`verify.sh` + both `--only-local`) | **495 s** | **306 s** |

   All 42 assertions preserved exactly (12+12+9+9, against 11 `run_scenario` x3
   plus 2 serial scenarios x2 and two inline at 3+2). The full run is unchanged
   because it is work-bound (§12.1) and splitting moves work rather than
   removing it -- predicted, and confirmed at 573 s against 569 s.

   **The exit criterion was <= 300 s and it landed at 306 s.** Recorded as a
   miss rather than rounded: 1.9% short. The cause is that the binding
   constraint moved again. With 17 local-only tests over 6 workers the pool
   packs lumpily -- six tests are now >= 87 s (`old-shell` 117, `fbcon-life`
   107, `takeover` 101, `fbcon` 97, `input` 92, `kbtune-bounce` 87) and fill
   every worker at once, so the run measures 194 s against a 125 s work floor:
   65% packing, where the full run gets 99%. It is no longer one test, and
   Phase 2 clears the remainder as a side effect.
2. [DONE, and not what was planned] **Longest-first scheduling.** Phase 2 was
   going to be "split `test-old-shell-qemu.sh` next". Reading the code first
   found something cheaper: the pool consumed tests in DISCOVERY order, i.e.
   the glob's alphabetical one, which is arbitrary with respect to cost. Feeding
   a fixed job set to N workers is makespan scheduling, where
   longest-processing-time-first is the classic greedy and is within 4/3 of
   optimal; arbitrary order has no bound at all, because a long test that starts
   last runs alone while five workers idle. A `sort` on the `est=` every test
   already declares:

   | | before | after |
   |---|--:|--:|
   | `--only-local` X64 | 194 s | **134 s** |
   | `--only-local` aa64 | 51 s | 51 s |
   | full X64 | 573 s | 571 s |
   | full aa64 | 257 s | **244 s** |
   | **inner loop** | 306 s | **246 s** |

   **The scoped run went from 65% to 93% packing** (134 s against its 125 s
   floor) with no test changed, which is the best ratio in this whole exercise.
   The full run does not move, and that was predicted rather than discovered:
   §12.1 already measured it at 99%, because with 164 tests there is always
   small work left to fill a gap. Order only decides the makespan when the job
   set is small and lumpy -- which is exactly what `--only-local` is.

   It also clears Phase 1's 6 s miss: the inner loop is now **246 s** against
   that phase's <= 300 s exit.

   Checked and NOT done: refreshing `est=` from the profiler's measurements.
   Only 2 of 169 are off by >= 25 s and both are OVER-estimates, which LPT
   handles safely (it just starts them early). The churn would have bought
   nothing.
3. **The other multi-boot tests** -- `test-old-shell-qemu.sh` (117 s, 6 boots)
   is the longest that remains. 29 tests hold 116 of the 233 boots.
   **The exit number for this one needs restating**, because Phase 1 proved
   splitting cannot deliver it: the full run is work-bound at 99%, so splitting
   MOVES work between workers and removes none. Only MERGING boots reduces the
   full run, and those boots mostly exist for state isolation -- each loads a
   different driver or needs clean firmware -- so merging trades wall clock for
   cross-contamination and worse diagnosis. Splitting still helps the SCOPED
   run, but after LPT that is already at 93% packing, so the remaining headroom
   there is ~9 s. **Recommendation: stop here unless a specific test can shed
   boots without losing isolation.**
3. [DONE -- §12.15] **The digest cache's payoff, measured.** The answer
   reverses the ranking: a library change leaves **46% of the work skippable**
   (full X64 560 s -> 304 s), and a tool-only change 86% of tests. §12.7's
   "buys nothing on a libaxl change" conflated relinking with changing.
4. **BUILD THE SKIPPING HALF**, with §12.8's reporting. Now the largest
   remaining win by a distance, and the only one that touches the FULL run.
   Needs, beyond what §12.15 already records: the test script, the harness
   (`common-test.sh`, `run-qemu.sh`), the firmware image and the toolchain id in
   the key -- an artifact digest alone does not see those. The 20 tests that
   stage nothing must always run; that is the floor and it is 101 s.
   Before building, sample more commit shapes (§12.15.3): one widely-linked
   library file is one data point, not a distribution.
5. **clang-tidy scoping** for CI, separately. Deliberately last: it is the
   intuitive target and §12.2 shows it is worth at most 61 s locally.

**Not on this list: making boots cheaper.** At a ~7 s floor and a 12.1 s
median, halving per-boot cost would beat everything above -- but `run-qemu.sh`
already skips the Boot Manager countdown, and ~7 s is close to what an OVMF
boot costs. Recorded so it is not re-proposed as an obvious win without a
measurement behind it.

### 12.13 Phase 3 — merging boots, and why the payoff kept shrinking

Splitting helps the scoped run; only MERGING boots helps the full one (§12.1 is
work-bound). `test-tar-qemu.sh` was the pilot: **7 boots -> 1, 50 s -> 7.3 s**,
all 11 assertions preserved plus a new one asserting the guest reached the last
step.

It merged cleanly because nothing there needed isolation. Every boot mounted the
SAME host directory and differed only in `tar.efi`'s arguments, and the
scenarios were already coupled THROUGH that mount -- step 2 lists what step 1
wrote, step 7 extracts what step 5 wrote. The dependency was never the boot; it
was the filesystem. One shell session running them in order preserves it
exactly.

#### 12.13.1 The estimate fell twice, and the reason is the useful part

| estimate | basis | full-X64 saving |
|---|---|--:|
| first | all 32 multi-boot tests merge; 84 boots at the 15 s mean | ~200 s (**-35%**) |
| second | keyword split + hand audit; ~50 boots at the 15 s mean | ~125 s (**-22%**) |
| **measured** | tar's 6 boots removed = **7 s of wall**; extrapolated | ~50 s (**-9%**) |

**The boots you can remove are the cheap ones.** That is the whole correction.
Tar's boots were ~7 s each -- a trivial payload paying full firmware boot --
while the 15 s suite mean is dragged up by boots that are NOT candidates:
`console-device` at 25.3 s (DEBUG OVMF, one driver each), `cpu-spike` at 44 s
(the boot is doing real work). Expensive boots are expensive *because* they do
something, and the something is usually what forbids merging. Applying a suite
mean to a self-selected cheap subset is what produced both earlier figures.

Measured end to end: full X64 **571 s -> 564 s**, boots **226 -> 220**.

#### 12.13.2 What it costs, and the recommendation

A merged test loses per-scenario isolation: a guest-side failure in an early
step leaves later steps running against missing inputs, so one fault can print
several failures. Tar mitigates it with per-step markers, a per-step transcript
slice, and an explicit "reached the last step" assertion that fires FIRST -- so
a dead boot reads as one dead boot rather than six tar bugs. That mitigation is
per-test work; it is not a sweep.

**Recommendation: stop here, or cherry-pick.** The remaining ~19 candidates buy
about **43 s** of wall, on a run performed once before a push, at the cost of
19 test rewrites each carrying that cascade risk. The pilot was worth doing --
`test-tar-qemu.sh` is now 7.3 s instead of 50 s and reads better -- but the
marginal ones are not, and the inner loop (§12.10, §12.12) is where a developer
actually feels the clock.

A trap worth recording from the pilot: the shell echoes a command BEFORE its
output, so the transcript carries `FS0:\> echo TARSTEP:2` and then `TARSTEP:2`.
A `sed` range ending at the next `/TARSTEP:/` closes on the echoed marker
itself and returns one line -- which read as "tar -t listed nothing", a guest
bug that did not exist. Slice from the bare marker line to the next command
echo.

### 12.14 Why X64 takes 2.3x AARCH64, which is not a speed difference

The natural reading of `X64 564 s / AARCH64 244 s` is that x64 is slower, and
the natural objection is that it should be the other way round -- aa64 runs
under TCG with no KVM. Both readings are wrong, in opposite directions.

| | X64 | AARCH64 |
|---|--:|--:|
| tests selected | 169 | **68** |
| guest boots | 220 | **80** |
| test-time (work) | 3,385 s | 1,488 s |
| wall | 564 s | 244 s |
| per boot, mean | 12.6 s | **14.4 s** |
| per boot, median | 12.2 s | 12.1 s |
| per boot, min | **6.8 s** | **11.4 s** |

**Per boot, aa64 IS slower** -- 14% on the mean and **68% at the floor**, which
is the TCG penalty showing up exactly where it should. x64 simply runs 2.75x
the boots. Work is 2.3x and wall is 2.3x, matching to the digit because both
arches are work-bound at 6 workers (§12.1).

The medians are identical (12.1 vs 12.2), and that is the informative part.
Emulation costs CPU, so it is visible in the FLOOR -- firmware init, shell
startup, the parts that are pure computation. A median boot is dominated by
waiting on its payload, where the two arches converge. **Emulation is expensive
for cheap boots and nearly free for expensive ones.**

So the asymmetry is COVERAGE: 101 tests declare `arch=x64`, 60 declare `both`,
and **none declares aa64**. aa64 exercises 40% of the suite.

How many of those 101 are legitimately x86-bound (KVM, virtiofs, DEBUG OVMF,
Shell106, the MS x64 ABI) is NOT recorded here, because the obvious way to
count it does not work: a keyword grep over the headers reported "65 state no
reason" and was then caught missing the stated reason in the four
console-device files, which spell it `DEBUG-OVMF` with a hyphen. A number that
wrong in its first spot-check is not worth quoting; establishing it needs a
per-test read.

One consequence worth knowing before anyone "balances" the arches: parity would
make aa64 the SLOWER run, not a matching one -- 220 boots at a 11.4 s floor
against x64's 6.8 s.

## 9. Open questions

- ~~**Does the hosted shard count want to be 4 or 6?**~~ **MOOT.** §10.2 dropped
  hosted sharding outright (it trades billable minutes for wall time, and the
  self-hosted runner removed the problem it solved). The question outlived the
  approach it belonged to; kept struck through rather than deleted so nobody
  re-derives it.
- ~~**OPEN — should `clang-tidy` (7 min, container `apt` every run) cache its
  image?** Now the largest CI job.~~ **ANSWERED 2026-08-20: NO.** Both halves of
  the premise were stale, which is why measuring came first.

  Runs `32440922073` and `32437410282` (self-hosted, both green), whole run
  **813 s**, jobs strictly sequential — the box has one job slot, so a job's
  seconds are real wall clock, not hidden behind a peer:

  | job | duration | share |
  |---|---|---|
  | `gcc x64` | 60 s | 7% |
  | `gcc aa64` | 53 s | 7% |
  | `clang-tidy` | **158 s** | 19% |
  | QEMU integration (full suite) | **536 s** | **66%** |

  It is **2 m 38 s, not 7 min**, and it is **not the largest job** — QEMU
  integration is **3.4x** larger. The doc was written when CI ran on
  GitHub-hosted runners; moving to our own hardware and caching the toolchain
  shrank it, and the question outlived its own numbers.

  Inside the job: `apt` **25 s / 28 s** across the two runs, the twelve gates
  ~48 s, `scripts/lint.sh` **77 s** (identical both runs). So caching the image
  attacks **25 s = 3.1% of the run**, and *at best* — an image still has to be
  pulled.

  **What it would cost is the reason to decline.** A prebuilt image puts the
  apt package list in a SECOND place. That is exactly the class that failed the
  v4.3.0 tag run: `check-cxx-entry` moved to the cross `objdump` and `ci.yml`'s
  apt list did not move with it, so the cross tool could not load and the gate
  blamed codegen. Institutionalising a second copy of that list to save 25 s is
  the wrong trade — and the runner is ours, so there are no billable minutes
  being saved either, only wall clock that §12 has already established is not
  the long pole.

  The scoping half (§12.12 step 5) is unaffected by this answer: it attacks the
  77 s, not the 25 s, and remains open on its own terms.
- ~~**OPEN, low priority — does the runner want a second registration** so the
  hosted-style 4-way shard can also run on the box?~~ **ANSWERED 2026-08-20 by
  the same measurement: not yet, and the ceiling is now known.** With one job
  slot everything is serial, so a second slot could overlap `clang-tidy` (158 s)
  with QEMU integration (536 s) — worth **at most 19%** of the run, which is
  more than image caching buys and still leaves QEMU integration as the floor.
  The condition stated here has not changed: §12 established the LOCAL gate as
  the long pole, and a 13-minute CI run on free hardware is not what anyone is
  waiting for.

---

## 13. REVISION 2026-09-05 — §4.4 shipped, and it was pointed at the wrong source

The backlog asked to **stop running CI on every push to `main`** and go
nightly, to "cut a release without spending 15 minutes of a human's attention."
Two things were wrong with that, and both are visible in the entry's own table.

**It removes none of the 15 minutes.** The measured stages were: the local
uncached suite (477 s / 509 s, blocking), watching `Release` to completion
(7m05s / 4m11s), and CI on the release push — which is already **28 s
(skipped)**, fixed by the `[release-cut]` marker. Push-CI costs machine time on
a dev box, not attention, and the standing advice after a push is not to wait
for it.

**And it re-opens what §11.2 measured.** Dispatch-only CI cost five days and
~40 commits of undetected red, in three places, two of which a dev box
structurally cannot catch. Nightly bounds that at a day instead of five; it
does not change the class. §12.9 is titled "CI stays unrestricted on push" for
this reason.

### 13.1 The duplication was one level over

§4.4 said it in 2026-08: *"If a successful CI run already exists for its
PARENT, and `git diff --name-only parent..release` is a subset of those three
[files], the gate is satisfied without dispatching anything."* That shipped —
but only for a **local stamp**. `release_gate_covers` read
`test/integration/.last-run-stamp`, which only an uncached LOCAL run writes.

So the actual shape was: CI runs the uncached suite on push, on this box, and
goes green on the release commit's parent — and the gate could not see it.
A human then ran the same suite on the same hardware for the same tree
(~8.5 min, blocking), and `--ci-gate` would dispatch a **third** run.

`release_gate_ci_covers` closes it. Same two-step, same rule: the commit
itself, then its parent through the now-shared `release_gate_release_only`.

### 13.2 What counts as a green CI run, and why the run conclusion is not it

**Every job in the run must have succeeded.** A run-level `conclusion` is not
enough, and the counterexample is not hypothetical — it is the most ordinary
path there is. The `release: vX.Y.Z` commit carries `[release-cut]`, every
`ci.yml` job is conditioned on not seeing it, so a CI run *does* exist at that
commit and it tested nothing. Verified against the live v4.7.0 cut: the run at
`492dd3b2` reports `conclusion: skipped`, the gate refuses it, and then accepts
the parent `636f596a` where the suite genuinely ran. A gate that read the run
conclusion alone would have tagged on the strength of a run that skipped
everything.

A run reporting **no jobs** is refused for the same reason a missing `gh` is:
"the query could not run" and "the run had none" are the same empty answer and
opposite facts.

### 13.3 Watching `Release` became opt-in

`cut-release.sh` pushes the tag, prints the Actions URL and
`check-published-release.sh`, and returns. The watch is `--watch`.

Nothing about this weakens verification — it strengthens it. Watching returned
a *workflow exit status*; `check-published-release.sh` (§16.2 job 2) verifies
the published **bytes** against `SHA256SUMS` and the release's own asset list,
which is what catches a truncated upload or a missed rename. A tag cannot be
un-published either way, so the only thing the wait bought was latency between
a failed publish and someone noticing, and that is exactly what the handed-back
command closes.

### 13.4 Still open: what runs on a push

Measured on `b1c6fde6`: `gcc x64` 74 s, `gcc aa64` 67 s, `clang-tidy` 174 s,
**`QEMU integration` 481 s**. Splitting by cost — cheap jobs on every push, the
integration job nightly — would return ~10 minutes of a dev box per push while
keeping the clean-checkout link failure §11.2 named, which the `build` job is
what catches.

It is not free, and the entry above is why it is separate: a push would stop
running the 1450+ unit assertions, `install.sh --arch all --cpp`, and ~180
integration tests, up to a day late. Decided against the numbers from a release
cut through the new gate, not against the v4.5.0/v4.6.0 table.

### 13.5 The marker guard could not survive being documented

Found the same day, by the commit that shipped §13.1-§13.4: **CI skipped it.**
Its message explained the `[release-cut]` mechanism, the guard was
`!contains(github.event.head_commit.message, '[release-cut]')` — a substring
test over the WHOLE message, body included — so any commit that *mentions* the
marker disables the thing it is describing. Silently: the run exists and
reports `skipped`, which reads like a deliberate skip rather than a lost gate.

`test-release-gate.sh` already carried this exact shape one layer over, and
said so: its `[skip ci]` check strips comments first, because "the comment in
cut-release.sh explaining why we do NOT use `[skip ci]` contains the string —
a check that cannot survive its own subject being discussed." The guard had
the same defect and nothing was looking.

The guard now requires **both** halves:

```yaml
if: "${{ !(startsWith(github.event.head_commit.message, 'release: v')
       && contains(github.event.head_commit.message, '[release-cut]')) }}"
```

A body is never the start of a message, so prose cannot trigger it; the marker
stays so a commit hand-titled `release: v...` does not skip on its title
alone. It must be **double-quoted at the YAML level** — the expression holds
`release: v`, and a colon-space cannot appear in a plain scalar; unquoted, the
workflow stops parsing.

Held together by `test-release-gate.sh`: every job carries both halves, no job
carries the bare form, and `cut-release.sh` writes a subject the guard
matches — the two live in files that cannot import each other, which is the
drift that produced this.

**One consequence worth stating.** `d9dc7117` has no CI coverage of its own.
It is covered by the next push's run over the same tree, which is the ordinary
recovery and needs no re-tag, because nothing was published.

### 13.6 SHIPPED: a push is classified before it is run

`paths-ignore: ['docs/**.md']` is gone, replaced by a `plan` job that calls
**`scripts/ci-plan.sh`**. Two reasons it is a script and not a glob:

- **A glob is logic no gate can read.** `which-gates.sh` says it for every
  workflow edit — a change here runs only on push or tag. This particular
  decision is *whether the suite runs at all*, and being wrong is silent in the
  direction that matters. `test-ci-plan.sh` drives every class through a
  fixture repo, and the allowlist is sabotage-verified: putting the root
  `README.md` in the safe set fails the run.
- **The old filter was wrong in both directions.** `docs/**.md` skipped design
  docs entirely — no gate at all — while a `src/*/README.md` change paid the
  full ~13 minutes for build, QEMU and lint, *none of which builds the docs*.
  There is no Sphinx anywhere in `ci.yml`. A module README ran everything
  except the one thing that could see it.

The allowlist is §11.6's trap list inverted, and it was re-grepped rather than
inherited. `src/*/README.md` is safe — its only consumer is Sphinx's
`.. include::`. The root `README.md` is **not**: three things read it, and two
are tests (`check-tool-docs.py` asserts every shipped tool has a row in its
table; `test-toolchain-variant.sh` asserts it documents no `make CROSS=`
build). `docs/sphinx/**` is not, because `check-doc-coverage.py` reads all 104
`.rst` files in the lint job. And **a deletion is never safe**:
`test-source-snapshot.sh` asserts the snapshot *contains* `docs/AXL-Design.md`
— editing cannot break that, removing can, and `--name-only` shows both the
same way.

### 13.7 The gate had to learn job NAMES, or the split would have broken it

This is the interaction, and it was not visible from either change alone.
`release_gate_ci_covers` (§13.2) accepted a run in which **every job
succeeded**. Once a push can produce a *partial* run — a docs-only push runs
the `plan` job and nothing else — every job in it succeeds, and the gate would
have read that as "CI is green" and tagged code the suite never touched.
Reachable by cutting a release straight after a README fix.

So the gate now also requires a job named `AXL_CI_SUITE_JOB` (`QEMU
integration (full suite)`) to be present and green. That is a second spelling
of `ci.yml`'s job name, so `test-release-gate.sh` holds the two equal — the
same treatment the `[release-cut]` marker gets, for the same reason: they live
in files that cannot import each other.

### 13.8 NOT done: moving the integration job to nightly

> **Answered 2026-10-21 by §14:** not nightly — dispatch-only, with the
> release gate composed from a dispatched run, or a local uncached run plus
> the cheap push CI.

§13.4 proposed it. Building §13.6 showed why it does not compose with §13.1:
**the release gate depends on the integration job having run on the commit
being released.** Move it to a schedule and a push run can never satisfy the
gate, so every cut falls back to either a local uncached suite or a dispatch —
which is the ~8.5 minutes §13.1 just removed, reintroduced.

The measurement stands (`gcc x64` 74 s, `gcc aa64` 67 s, `clang-tidy` 174 s,
`QEMU integration` 481 s) and so does the appeal of ~10 minutes of a dev box
per push. What is missing is a way for a release to know the suite covered its
tree without the suite having run on its push. That is a real design question,
not a flag flip, and it is left open rather than half-answered.

### 13.9 NOT done: a docs job on push

The plan job classifies a docs-only push, and today nothing then runs — the
same net effect the old `paths-ignore` had, now auditable and one line from
being routed somewhere. Routing it at a real Sphinx build was deliberately not
bundled in: `docs.yml`'s dependency step pins four pip packages and a
`doxygen`/`nodejs` apt set, and copying that into `ci.yml` is a second copy of
a pinned toolchain — the drift shape this file keeps paying for. It wants a
shared step, which is its own change.

So a module README still has no push-time doc gate. It has no *worse* one than
before, and it no longer costs 13 minutes to get nothing.

### 13.10 OPEN: a class below "docs-only", and what the log actually says

`ci-plan.sh` has two classes: docs-only, or everything. The obvious next one is
"no C/C++ and no build driver changed" — but it was worth reading a real run
before designing it, because the guess and the measurement disagree.

Run `33985299331`, a push of shell + tests + workflow YAML and one design doc,
every step accounted for:

| job | wall | what this push could actually affect |
|---|---:|---|
| `plan` | 8 s | the classifier itself |
| `gcc x64` / `gcc aa64` | 79 s / 77 s | **nothing** — no C changed |
| `clang-tidy` (20 gates) | 178 s | **2 steps**: the `test-meta` header on the added test, and `check-nul` |
| `QEMU integration` | 483 s | **the point of the push** — the suite runs the two tests it changed |

**The intuition that the suite is the waste is exactly backwards here.** The
483-second job is the one with real work; the ~260 s of container build and
static analysis is what ran for nothing. And because `integration` declares
`needs: build`, removing the build from the critical path saves roughly **80 s
of wall clock**, not 260 — the rest is machine load, which matters on a dev box
but is not a human waiting.

So the class is worth having and is smaller than it looks. Three things it must
get right, and the third is why this is not written yet:

1. **Shell is the WORST case for relevance-guessing, not the best.**
   `scripts/axl-cc` is the compiler driver, the `Makefile` drives every gate,
   `scripts/lint.sh` defines the clang-tidy invocation, and `install.sh` stages
   the SDK the suite tests. A change to any of those can alter every produced
   image. §12.5's worked example is precisely this shape: `src/log/` plus the
   `Makefile` looked like "the logging tests" and the blast radius was every
   image in the tree, failing at link.
2. **The unit of skipping is a STEP, not a job.** The lint job earned two of
   its twenty steps on this push. Skipping the job loses those two; keeping it
   pays for eighteen. That argues for splitting the image-producing gates away
   from the file-reading ones, which is a bigger change than a path filter.
3. **The saving is ~80 s of wall clock.** Against §12's finding that the local
   loop is the long pole, that is small, and the cost of being wrong is silent.
   It should be built when someone is feeling the 80 s, not on principle.

### 13.11 The two halves fought, and the newer one had shipped first

§13.6's plan job and §13.1's gate reuse landed an hour apart, and the
interaction was only visible once both existed: a docs-only push skips every
job, so **there is no green run at the tip**, and the gate refused the release
— sending the cut back to the ~8.5-minute local suite §13.1 had just removed.
Reproduced on the real tree, not reasoned about: after `cd57acf1` the gate
answered *"tree changed since 3b920e9c"* and listed eight `.md` files.

`release_gate_ci_covers` now walks back through ancestors, bounded
(`AXL_CI_WALK_MAX=25`), and accepts the first green one whose entire diff to
the release commit is prose, the version bump, or both. Accepting that range is
consistent rather than lenient: *"this diff cannot affect the suite"* is
precisely what `ci-plan.sh` asserts, and `test-ci-plan.sh` sabotage-verifies
the claim.

**Two lists, composed, neither copied.** `ci-plan.sh --list-unsafe` prints the
changed paths that are *not* prose (and every removed path, safe or not);
`release-gate.sh` checks the remainder is a subset of
`AXL_RELEASE_ONLY_FILES`. Re-stating either list in the other file would put a
second copy of it in the code that decides whether a tag is verified.

**Three bugs while building it, every one caught by a test rather than by
review**, and all three are the same shape — a guard that failed for a reason
unrelated to the question:

- the helper located `ci-plan.sh` with `git rev-parse --show-toplevel`, which
  during a test is a fixture repo under `/tmp` with no `scripts/` in it. It
  returned "cannot answer" and the walk silently accepted nothing;
- the parent step **returned** when the parent's diff was not release-only —
  so a docs-only push, the entire case the walk exists for, never reached it.
  The walk starts at the commit itself, so the parent is just its second
  iteration and the special case is gone rather than patched;
- unbounded, "walk back until something is green" is a way to tag anything.
  The bound is a backstop, not the guard: every step still has to pass the
  inertness check, and sabotaging *that* makes a C file anywhere in the range
  accepted.

### 13.12 SHIPPED: the ci-only class, and why it is allowed where "shell" is not

> **Removed 2026-10-21 (§14.2)** — and it never took effect: the plan job
> never exported `ci_only`.

Mike said it twice, which is the signal to stop explaining and count. Nine
pushes on 2026-09-05: **none touched a C file, and eight ran the full QEMU
suite.** Only one — pure docs, no deletions — took the 4-second path. The
two-gear classifier almost never engaged.

**`.github/`-only is a different kind of claim from "shell changed", not a
weaker version of the same one.** §12.5's warning is about *guessing* which
tests a change can reach; this is not a guess. **Nothing builds from
`.github`** — grepped, not assumed: no `Makefile`, `build.sh` or `install.sh`
rule reads it. There is no path from a `.yml` file to a produced artifact, so
the only things such a change can reach are CI itself and the tests that READ
those files. Contrast the shell case in §13.10, where `axl-cc` is the compiler
driver and the `Makefile` drives every gate — there the blast radius genuinely
is every image.

That reader set is **derived by grep, never written down**: a hand-kept list
would go stale the first time a test starts reading a workflow, which is the
defect this script exists to prevent one level up. Over-inclusion is the safe
direction. Today it derives three, all host-only:

| | |
|---|---|
| full run | ~480 s, hundreds of QEMU boots |
| `--only=test-ci-plan.sh,test-release-gate.sh,test-tools-sidecars-gate.sh` | **11 s, zero QEMU processes** |

An empty derivation falls back to the full run, because "the grep found
nothing" and "no test reads a workflow" are the same blank line.

**What is NOT skipped, and why.** `lint` still runs: five of its gates read
workflow files (`check-tool-version`, `check-awk-portability`,
`check-tool-docs`, `check-tools-sidecars`, `check-toolchain-conf`). `build`
still runs too, and that one is a DAG constraint rather than a judgement — a
skipped `needs:` job skips its dependents in GitHub Actions, so skipping
`build` would take `integration` with it. 74 seconds is not worth the
`if: always()` contortion that would avoid it.

### 13.13 The self-test wrapper that made the suite go 121/59

Recorded because the failure is more interesting than the feature. Four
`*-selftest.sh` files check the harness itself and **run nowhere** —
`lib/discover.sh` excludes them by name, twice, and nothing else invokes them.
~100 s of correct, dead assertions.

The obvious fix — a discovered wrapper that execs them — took CI to **121
passed / 59 failed**. Not contention: `test-runner-selftest.sh`'s SIGTERM case
deliberately drives a hang and reaps it, and inside the suite's own six workers
the reap did not complete. It left **two `qemu-system` processes running** and
leaked 108 MB of `/dev/shm`, and those orphans then competed with every
remaining test.

`lib/discover.sh`'s exclusion comment already said a self-test of the runner
must not be scheduled BY the runner as a peer of the tests it checks. A wrapper
is that, with an extra file. **Reverted.**

The finding stands and is now better understood: those four need a **serial**
home — a dedicated CI step or a Makefile target — and whoever builds it has to
reckon with a SIGTERM case that has just demonstrated it can fail under load.
Until then `run-integration.sh --only` is exercised by a self-test that nothing
runs, which is the honest state rather than a fixed one.


## 14. REVISION 2026-10-21 — integration off push, owner decision

**Decided by Mike, both parts:**

1. **Split CI.** Every push to `main` runs only the cheap jobs — `plan`,
   `gcc x64` + `gcc aa64` (a clean checkout in `ubuntu:24.04`), `clang-tidy`.
   The `QEMU integration (full suite)` job — unit tests in QEMU,
   `install.sh --arch all --cpp`, `run-integration.sh --ci` and the harness
   self-tests — runs **only on `workflow_dispatch`**: by hand
   (`gh workflow run ci.yml --ref main`) or from `cut-release.sh --ci-gate`.
   Nothing nightly.
2. **A release is certified by EITHER** (a) a CI run whose suite job succeeded
   on the release commit or its release-only parent, **OR** (b) a complete
   **local release-suite run** — `scripts/release-suite.sh`, the same steps as
   CI's integration job (§14.4) — accepted **only if** the cheap push CI
   (`gcc x64`, `gcc aa64`, `clang-tidy`, by job name, every one `success`) is
   green on that same tree.

### 14.1 What it reverses, and why that is not a contradiction

§11.2 brought CI back to push after dispatch-only CI let ~40 commits of red
sit for five days. §12.9 ("CI stays unrestricted on push") and §13 (opening,
§13.4, §13.8) declined the same split this section adopts. Each of those
reasons is accounted for:

- **§11.2's two structural misses stay caught.** A clean checkout that does not
  link is the `build` job's to catch, and it still runs on every push. Docs
  under CI's doxygen were never `ci.yml`'s (there is no Sphinx in it — §13.9);
  `build-docs.sh --ci-doxygen` before a tag is still that gate.
- **§13.8's composition problem is answered, not waived.** It said the split
  "does not compose with §13.1: the release gate depends on the integration
  job having run on the commit being released," and left open "a way for a
  release to know the suite covered its tree without the suite having run on
  its push." That way is rule 2 above. The suite's coverage comes from either a
  dispatched run or the local uncached run; the clean-checkout coverage a dev
  box structurally lacks comes from the cheap push run, which is now a
  **required half** of the local path rather than an assumption about it.
- **§13.4's cost estimate is now the trade.** ~481 s of QEMU per push
  (measured on `b1c6fde6`) against the suite running up to "the next dispatch
  or release" late. The owner weighed it and took it.

### 14.2 What changed in the tree

| file | change |
|---|---|
| `.github/workflows/ci.yml` | `integration` gets `github.event_name == 'workflow_dispatch'` in its `if:` and `needs: build` (it no longer reads `plan`); the run-level concurrency group is per event, `ci-<ref>-<event>`, so a push no longer CANCELS a running dispatched suite — the one a cut may be waiting on |
| `test/integration/lib/release-gate.sh` | the gate names jobs: `AXL_CI_CHEAP_JOBS` (`gcc x64`, `gcc aa64`, `clang-tidy`) and `AXL_CI_SUITE_JOB`. `release_gate_ci_covers` needs a run with the suite and the cheap jobs green; `release_gate_covers` (the stamp) additionally needs a green cheap push run, through the same bounded inert-diff walk. **Every** green run at a commit is examined (it stopped at the first, and the push run is often the newest). Exit 2 means "could not check" — no `gh`, a failing `gh run list` or `gh run view` — distinct from 1, "not covered"; both refuse. Every refusal says why |
| `scripts/cut-release.sh` | when nothing covers the commit it prints both refusals and both remedies (dispatch, or the local release suite plus the cheap push CI) and refuses (§14.4 R-B); `wait_for_ci` reads dispatched runs only (`--event workflow_dispatch`), so the release commit's all-skipped push run can no longer answer for it; `--resume` dispatches on `main` too, and waits on a dispatched run still in progress rather than replacing it |
| `scripts/check-main-ci.sh` | "green" is the cheap jobs passing, walked back from an inert tip (§14.4 R-E); a push run without the suite is normal. Exit 2 for "could not check" |
| `scripts/release-suite.sh` (new, §14.4 R-A) | CI's integration job as one script; the only writer of the release stamp |
| `scripts/ci-plan.sh` | the `ci_only`/`only_tests` outputs (§13.12) are **removed**. They shrank a push run of the integration job, which no longer runs on push. They had also **never worked**: the plan job never listed them in its `outputs:`, and a job reading an undeclared output gets the empty string, so `!= 'true'` was always true and every `.github`-only push since 2026-09-05 ran the whole suite. `test-ci-plan.sh` now asserts every `needs.plan.outputs.X` that `ci.yml` reads is exported, and that the plan job exports exactly what the script emits |

### 14.3 What is guaranteed, and the residual risk

**The guarantee, after the review rulings in §14.4:** no tag is created
unless, on the released tree, EITHER CI's integration job went green in a
dispatched run, OR `scripts/release-suite.sh` — the very same steps — passed
completely on a clean checkout of that commit on a dev box AND the cheap push
jobs (`gcc x64`, `gcc aa64`, `clang-tidy`) passed on that commit in CI. The
only way past is `cut-release.sh --tag-untested`, which says so in the
release notes and the tag. The second path is not equal to the first in one
respect, said plainly: it runs the suite on the dev box's toolchain and
firmware images rather than CI's; the clean-checkout build in CI is what
covers the 2026-08-18 class, not a fresh-OS run of the suite. A change where
"it passed on my box" is the question (a toolchain bump, a workflow change)
wants `--force-ci`.

**Residual risk: an integration-only regression can sit on `main` until the
next dispatch or release.** Nothing on a push boots a QEMU guest. The release
gate cannot be satisfied without the suite having passed on the released
tree, so the risk is latency to discovery, not an untested tag (barring
`--tag-untested`). The mitigations are habits, not mechanisms: dispatch after
a risky landing, and run the covering tests (or `run-integration.sh`,
cached) before pushing a change the build table in `CLAUDE.md` routes there.

### 14.4 Review rulings, same day — what the first cut got wrong

An independent review of the first implementation found the split itself
sound and the gate weaker than this section claimed. The rulings, all
implemented:

- **R-A — the local path certified less than CI.** The stamp came from
  `run-integration.sh` alone, while CI's integration job also ran
  `test-axl.sh` (unit tests in QEMU), `install.sh --arch all --cpp` and
  `run-selftests.sh`. Now ONE script, `scripts/release-suite.sh`, holds the
  steps; CI's job is `release-suite.sh --ci` and a local release run is
  `release-suite.sh`. Only its complete success, on a tree with no tracked
  changes that is still the same commit at the end, writes the stamp, which
  carries `suite=release-suite`; the gate refuses any other stamp by name.
  `run-integration.sh` stopped writing it and says so where it used to.
  `make check-test-est` now accepts `release-suite.sh --ci` as the workflow's
  suite invocation (and still refuses it without `--ci`). A second review
  pass found the end-of-run check failing on every commit that added unit
  assertions, because `test-axl.sh` raises the tracked `.last-pass-count`: the
  unit step now hands the ratchet a temp copy of the COMMITTED baseline and
  prints a NOTE (old -> new, "commit the new baseline") instead. A git that
  cannot answer is "could not check", never "clean"; a run retires HEAD's old
  stamp as it starts.
- **R-B — the gate warned instead of enforcing.** `cut-release.sh` with
  nothing certifying the commit printed a WARNING and tagged. It now refuses
  by default, through one function (`release_gate_decide`) for the normal flow
  and `--resume` alike, and decides BEFORE the version bump so a refusal
  strands no release commit. `--ci-gate` dispatches and waits;
  `--tag-untested` is the explicit, loud override and is written into the
  release's CHANGELOG section (the published notes) and the tag message; the
  cut dies if the line did not land, and the extraction `release.yml`
  publishes with is now `scripts/changelog-section.sh` (since 5.0.0 called
  through `scripts/release-notes.sh`, which caps the body), which a fixture test
  runs over the inserted note. `--resume --tag-untested` is refused: the
  release commit is already pushed, so the note could not reach the notes.
- **R-C — the `[release-cut]` push could cancel its parent's cheap run.**
  The run-level `cancel-in-progress` is now false for a `[release-cut]` push
  (the job guard's expression, both halves), and `cut-release.sh` waits for
  the push run of the commit it releases to finish before pushing the release
  commit, refusing if that run did not succeed. A docs-only push can still
  cancel a code push's cheap run; when the walk reaches such a run the gate
  says "cancelled — re-dispatch or re-push" rather than a generic refusal.
- **R-D — this section and RELEASING.md/CLAUDE.md claimed more than was
  true.** §14.3 above is the reworded guarantee.
- **R-E — `check-main-ci.sh` misread inert tips.** It now walks back from a
  docs-only or `[release-cut]` tip with the gate's own walk, and reports
  "pending" only when the run that decides the answer is still going.

## 15. REVISION 2026-11-07 — the suite is scheduled by CPU, not by load

**What changed.** The integration suite's `ctest` call (`release-suite.sh`
and `run-integration.sh`; verify since 2026-12-02, §15.5) dropped `--test-load` and
treats `-j` as a CPU budget: each test holds the slots its test-meta `cpu=`
names (CTest's `PROCESSORS`, default 1), and the default budget is
`suite_cpu_slots`, `nproc + 4` (`test/integration/lib/discover.sh`; `nproc*2`
since 2026-11-13, §15.3's end).
Ordering uses ctest's own measured averages, kept across CI's fresh
checkouts.

### 15.1 Why the load gate went

Read off CI runs 42446170083, 42434153831 and 42415133113 (`-j16 --test-load
10`, 12 CPUs). ctest's `--test-load` reads the ONE-minute load average, which
lags a burst by about a minute: after each burst the gate stayed shut while
workers idled -- 3,165-4,016 idle worker-seconds per run, concurrency
swinging 16 -> 3-9 -> 16, and seconds with nothing running and tests
queued. Average concurrency was 9.7-10.7 of 16; wall 597-645 s after the
prep for 6,229-6,401 s of work. And the gate counts every process on the
box, so an agent's build made CI slower: a local `-j16 --test-load 10` run
beside one verify and two single-test runs (2026-11-07) took **1,461 s**
for 6,553 s of work -- 4.5 average concurrency, 0-1 tests running for
minutes at a time with the one-minute load at 8-10.

### 15.2 cpu=, from measurement

Each test's CPU-seconds over its wall time, from a full local run (a
`/proc` sampler summing utime+stime+cutime+cstime over each `run-one.sh`
subtree) and solo re-runs; podman tests add their container scopes' cgroup
`usage_usec`, because a container's processes live under conmon, outside
the test's tree. `cpu = ceil(ratio - 0.25)`: a quarter of a CPU is noise.

| test | CPU/wall | cpu= |
|---|---|---|
| test-cmake-ccache | 7.6 solo by `/usr/bin/time` (2026-12-02, its configure-only checks now side by side: 28 s from 50; before that 4.77-4.90 in a suite run, and solo 3.37 on 2026-11-13, 4.2 on 2026-12-02) | 8 |
| test-standard-guest | 3.28 | 4 |
| test-host-deps-minimal | 1.88 (containers) | 2 |
| test-http-rebind-storm-qemu | 1.86 | 2 |
| test-install-lifecycle | 1.61 (containers) | 2 |
| test-task-pool-mp-qemu | 1.35-1.44 | 2 |
| test-consumer-install | 1.33 (containers; 0.23 without) | 2 |
| test-sshd-rtk-qemu | 1.33 | 2 |
| test-toolchain-variant | 1.09-1.30 | 2 |

**The premise that the build tests are the heavy ones was wrong.** Inside
the suite, `integration.prep` has already built every test's `builds=`
fixtures and ccache is warm, so `test-efi-pack-*` (0.52-1.03),
`test-make-test-release` (1.00), `test-install-idempotent` /
`-concurrent` (0.85-1.05), `test-sdk-tarball` (0.63-1.06) and
`test-host-toolchain*` (0.96-1.03) are one-CPU tests. Across the suite the
mean was **0.48 CPU per second of wall**: a booted guest is half idle, which
is why the budget is larger than `nproc`.

### 15.3 The budget, measured

Full x64-ci runs on this 12-CPU host with the tree's cost data present, the
host shared with other sessions' work (load 8-25 from outside the suite at
times), so read the differences, not the absolute times:

| `-j` | wall after prep | work | avg concurrency | retries |
|---|---|---|---|---|
| 12 | 626 s | 6,870 s | 11.0 | 2 |
| 16 | 475 s | 6,773 s | 14.3 | 3 |
| 20 | 429 s | 7,687 s | 17.9 | 1 |

`-j20` was 10% faster than `-j16` but each test ran 13% slower (work
7,687 s against 6,773 s): the box was saturated, and with no load gate a
timing-sensitive test has only its own margin. `nproc + 4` kept the worker
count the suite's timings were validated at (`-j16`) while removing the
gate's idle time (until 2026-11-13: `nproc*2`, below). The retries were the suite's known flakes, at every
`-j`: concurrent ninja runs on one tree (`test-9p-server-qemu`,
`test-sshd-lifecycle-qemu` "sshd.efi was not built"), and the
Ctrl-C-within-3 s check in `test-sshd-qemu`.

**Old against new, back to back under the same conditions** (00:14-00:37,
two other sessions building and testing on the host, outside load 6-19):

| flags | wall after prep | work | avg concurrency | idle worker-s (of 16) | retries | failed |
|---|---|---|---|---|---|---|
| `-j16 --test-load 10`, est= order | 760 s | 6,347 s | 8.4 | 5,124 | 2 | 1 |
| `-j16`, cpu= budget, measured order | 512 s | 7,426 s | 14.5 | 592 | 1 | 1 |

-33% wall. The one failure in each was `test-net-latency-qemu` (p90 round
trip over its 5 ms bound, with the host's own load at 15-19) -- a latency
bound that a contended host fails under either scheduler; on the quieter
host it passed at `-j12`, `-j16` and `-j20`. The 17% more work under the
new flags is the same contention made visible: the old gate kept the suite
off a busy box by running it at half width, which is exactly the
behaviour that made CI's time depend on its neighbours.

**nproc*2 since 2026-11-13** (Mike's decision on this measurement). The
same sweep re-run uncached on the full suite once most guests were pooled
(12 CPUs, the pool serving, a quiet host):

| `-j` | wall | work | failed |
|---|---|---|---|
| 16 | 563 s, 634 s | 7,393 s, 8,444 s | 0 (one UNJUDGED net-latency attempt, passed on retry) |
| 20 | 566 s | 9,728 s | 2: `test-tar-qemu` and `test-tar-fat-qemu`, each killed by its per-test timeout at load 34 |
| 24 | 439 s, 447 s | 8,816 s, 8,898 s | 0 |

-22% and -30% wall at `-j24` (paired runs; -26% on the means). Pooled guests cost the host far less than the
booted guests of the 11-07 sweep, which is what moved the knee. The `-j20`
run's timeouts are NOT that margin hazard, and are open: the two tar tests
take ~8 s, so a per-test timeout means a stall under load, not proportional
slowdown -- being looked at before it is read as evidence either way. A
timing test that starts failing at `-j24` is the signal to look at the budget
first. On a box with fewer than 4 CPUs nproc*2 is SMALLER than nproc+4 (2
CPUs: 4 slots, not 6), and a cpu=4 test then holds the whole budget.

### 15.4 Ordering: the measured times outlive the checkout

ctest orders a parallel run costliest-first by the averages it keeps in
`<tree>/Testing/Temporary/CTestCostData.txt`. Two things kept CI from ever
using them:
- **CI's workspace is recreated per run**, so the file never existed and
  every test's `COST` was its `est=` -- which sums to 1.9x the real work, and
  started `test-ctest-integration` (est 60, ran 78 s) and
  `test-install-idempotent` (est 45, ran 63 s) late. Both est= are now
  measured (80 and 65).
- **A `COST` property overrides the measurement** (confirmed against ctest
  3.31: with both present, the order is `COST`'s), and ctest folds the
  `COST` into the average it writes back. The registration therefore emits
  `COST est=` only for a test NOT in `AXL_IT_COSTED` -- the tests the tree's
  cost data names, read at ctest time by `AxlIntegrationTests.cmake.in`
  exactly as ctest reads it (it abandons the file at the first line with
  fewer than three fields, and so does the registration).

`release-suite.sh` seeds the tree from
`~/.cache/axl-ci/ctest-cost-<preset>.txt` (`AXL_CI_COST_DIR` moves it) before
the suite, and writes the tree's file back after it whatever its verdict,
through a temporary name and a rename. The store wins over a tree's own file:
ctest rewrites that file after EVERY run, `-j1` included (where it does not
load the averages and writes back `elapsed/(runs+1)`), and a cache hit is a
~0 s pass, so a developer tree's record drifts low; the store holds only
this script's cache-off suite runs. A tree's own file is used only when
there is no store yet. The store is the whole file, `unit.*` and `gate.*`
lines from verify's runs in the same tree included -- ctest ignores lines
for tests a run does not have. A hosted runner has a fresh `$HOME`, so it
orders by est= as before, and says so. Local `run-integration.sh` runs
(cache on) still order by the tree's drifting file; ordering only, never a
verdict.

### 15.5 verify dropped its gate too (2026-12-02; it kept it until then)

**Decision (Mike, on the measurements below).** `verify.sh` kept
`-j (nproc+4)/2 --test-load nproc-2` per tree because it ran only the unit
guests and the gates, about two minutes of it, and its two ctest processes
cannot share one `PROCESSORS` budget. Both premises went when `--affected`
began running the whole integration set (S12): a full run is 590 tests, and
the gate held the x64 tree at 8 running tests, falling to 1-3 for minutes at
a time while the box was 10-40% busy. Each tree's `-j` is now `nproc` -- together
the suite's own `nproc*2` -- with no load gate.

Full verifies on this 12-CPU host, the pool serving, the same tests (the
gated run had no docs or qloop job; every other did):

| per tree | x64 wall | aa64 wall | test work | first-attempt failures / UNJUDGED |
|---|---|---|---|---|
| 8, load gate 10 | 1386 s | 713 s | 12,053 s | 0 / 1 (`test-server-reject-stall`) |
| 12, no gate | 991 s, 1016 s | 567 s, 585 s | 15,574 s, 15,987 s | first run 2 (`test-ssh-admission`, aa64; `test-ctest-pool-resource`, a shared-spec race since fixed) / 2; second run 1 (`test-net-latency`) / 0 unresolved, green |
| 15 x64 + 9 aa64, no gate | 930 s | 716 s | 17,148 s | 3 / 2, and no verdict on one |

12 was kept: -28% and -27% on x64, -20% and -18% on aa64, and the second
run green with docs and qloop in it. 15/9 (x64 has 5/8 of the work) gained 6-8% on x64, lost 22-26% on
aa64, held the host at 100% busy, and cost verdicts: three timing-judged
tests failed an attempt and `test-server-reject-stall` was never judged.
The cost at 12: of three full runs one ended with `test-server-reject-stall`
UNJUDGED on x64 (exit 3; judged PASS re-run alone, as its message says) -- the
load gate had kept that from happening. So verify now does as
release-suite.sh: once the trees and qloop have ended, each tree's UNJUDGED
tests run again alone (`ctest -j 1`, `<tree>-quiet`), and the report reads that
verdict in their place, naming them; still UNJUDGED alone is still exit 3.
ctest hands a freed slot to a one-slot test, so the tests with `cpu=2` or more
wait for the tail, ~120 s of the 987. **Tried and dropped (2026-12-02):** nine
of them measure about one CPU alone (container-lib 0.3, consumer-install,
packages, sshd-rtk and standard-guest 0.5-0.6, host-deps-minimal,
install-lifecycle, toolchain-variant and net-latency-starved 1.0-1.1), so they
were declared 1 and started by cost (§15.2's table is the 2026-11-07 measurement,
higher for most of them). One cold full verify each way (it also had
test-cmake-ccache's parallel configures): x64 987 -> 970 s, aa64 552 -> 589 s,
test work 15,375 -> 16,144 s. The tail went (the last one-slot test ended at
926 s, the run at 969 s), but the work it held moved into minutes already at 12 running
tests, some far slower (toolchain-variant 59 -> 127 s). Four tests took a second
attempt in each run; the second also left `test-server-reject-stall` UNJUDGED
(PASS alone). x64's 17 s is inside the spread of the runs without it (987, 991, 1016),
aa64's 37 s is not a gain. Their `cpu=` stays.

### 15.6 Risks

- **No back-off for outside load.** The suite no longer slows down when
  something else loads the box; that was the point (CI time stopped
  depending on unrelated work), and the cost is that a timing-sensitive test
  beside a heavy neighbour has only its own margin. CI's runner runs one job
  at a time; locally, do not stack the suite on other heavy work.
- **A `cpu=` goes stale.** It is a measurement, and nothing re-measures it.
  A test that starts compiling in parallel and keeps `cpu=1` oversubscribes
  the box by the difference.

## 16. REVISION 2026-11-09 — UNJUDGED in the integration suite

§15.6's first risk arrived: `test-net-latency-qemu.sh` (p90 round trip under
5 ms, the first exchange under 15) failed four or five times in one day, every
time at load 18 or more, once in a dispatched CI run (5.136 ms against 5), and
passed every time alone -- once straight after a miss. A busy box turned the
release certificate red with nothing wrong in the code.

### 16.1 The witness is qloop's

`verify.sh`'s quiet slot (docs/AXL-Build-System-Design.md §10.14) already
had the answer for one timing test (`scripts/qloop-verdict.sh`): measure how long the guest's QEMU threads
waited for a CPU (schedstat run delay, `thread_run_delays` in
`scripts/axl-common.sh`), and read a FAIL made only of timing misses while
that exceeded the limit as UNJUDGED. Net-latency reuses the reading and the
limit, `AXL_STARVE_MAX_MS` (50 ms), now one variable in `axl-common.sh` that
`qloop-verdict.sh` sources. What differs is the window: qloop reads its whole
~28 s run; net-latency reads each guest's round trips only (~0.1-0.5 s), just
before and just after `tcp-rtt.py` -- the window its timing checks judge, not
the boot before it. Measured on 12 CPUs: under 1 ms quiet; 72-280 ms beside 24
busy loops, where p90 missed in 4 of 8 windows, each miss at 105 ms or more.
Five full runs on the box at its usual load (~5) read 0-34 ms per window and
all passed; five beside 18 busy loops (load 17-20) read 15-179 ms, four went
UNJUDGED with 13 p90 misses between them (5.11-8.89 ms, each in a window of
78 ms or more), one passed. One limit separates both.

The window is read PER THREAD (`thread_run_delays`, `run_delay_window_ms`),
not as one sum: QEMU's I/O worker threads retire after ~10 s idle, about
when a guest's round trips start, and a summed reading loses an exiting
thread's whole history -- a starved window can read idle, or negative.
qloop's sampler summed too, on the reasoning that over a 28 s run the loss is
small against the figure. That held only for a guest booted for the run: a
LEASED guest's QEMU has lived for hours, so a retiring worker takes hours of
history out of the last reading, and qloop's row read about -59 ms. The
sampler now accumulates `run_delay_window_ns` from each reading to the next
(`vcpu_starve_sampler`), so an exiting thread keeps what it accrued up to its
last reading and subtracts nothing (one per-thread first-against-last pair
would still drop that share). The pid is pinned by its start time: once it
names another process, sampling stops and the figure so far stands. Fewer
than two readings read "not measured", never a number. Steal time stays in
the line beside it: box-wide, no thread can take it away, and the verdict
never judges it. `test-vcpu-starve-witness.sh` holds all of it, with a real
thread exiting mid-window.

The reading must be of the REAL QEMU: `run-qemu.sh --background` prints the
pid of its `timeout` wrapper, whose single thread never waits for anything --
read through it, the witness reports 0 ms under any load
(`qemu_real_pid`). The starvation test's control is what shows that: sabotaged
to read the wrapper, it fails.

### 16.2 Which failures can be UNJUDGED

TIMING: the p90 and first-exchange bounds. FUNCTIONAL: everything else -- a
guest launched, the round trips measured at all (a reply, echoed right), the
tick at ready and at done, the exit check. "Measured at all" is new for the
three `firmware/*` measurements, which bound nothing: a `tcp-rtt.py` error
there used to pass silently, and is now a FAIL. A run is UNJUDGED only when every
failure is a timing miss AND each miss's own window waited over the limit; a
functional failure, a miss in a window that did not wait, or one whose wait was
not measured, keeps it FAIL. It prints `UNJUDGED: <why>` and exits 77.

`test-net-latency-starved-qemu.sh` drives each case through the real test,
restricted by test-only knobs (refused outside a restricted run): the
guest's QEMU pinned (just before its round trips) onto a CPU running six busy
loops, with the p90 bound tightened so the miss is certain -- UNJUDGED, and
the wait over the limit (the control that the witness MOVES); the same miss
unpinned with the limit raised out of reach -- FAIL; a functional failure
beside a starved miss -- FAIL; no round trip timed at all, starved -- FAIL;
and two pinned misses, one window read with no wait -- FAIL, because each
miss is judged by its own window. The other half of the control -- the
witness invents no wait -- is a process asleep through a window, which reads
0 ms: an unpinned guest's own figure cannot show it on a shared box (it read
176 ms at load 21). The verdict rule (functional failures counted, the
limit, the per-window wait, the unmeasured window, the missing-figures
check) and the witness's pid were each sabotaged and caught. The
first-exchange bound shares `timing()` with p90 but no case drives it: under
pinning its miss is not certain, and a third bound knob was not worth it.

### 16.3 How the suite carries it

- `lib/run-one.sh`: a 77 with an `UNJUDGED:` line is RETRIED like a failure
  (an unjudged run is no verdict, so the retry's stands) and reads `UNJUDGED`
  only when no attempt judged. Never cached.
- `scripts/ctest-report.py runner`: counted apart (`N UNJUDGED`, never among
  the passes), named, and the exit is 3 when nothing failed -- as verify's.
  `run-integration.sh` exits 3 for it.
- CTest sees the 77 as a skip, so nothing that reads ctest's status goes red.
- `scripts/release-suite.sh`: a skip passes a ctest run, so after a green
  suite it lists the UNJUDGED tests (`ctest-report.py unjudged`) and re-runs
  each ALONE under the same preset -- the quiet slot. A judged PASS
  certifies; still UNJUDGED alone is exit 3 and no stamp.

### 16.4 Decision: a release run does not certify an unjudged bound

The same in `--ci`. The dispatched suite is the only place CI runs these tests
(§14), and a green one IS a release certificate (`release-gate.sh` accepts it),
so green over an unjudged bound would tag code on a check nobody made. The
quiet re-run is what keeps that from turning CI red for load: every observed
miss passed when run alone. A run goes red for load only when even a lone run
is starved, and it then says UNJUDGED, not FAIL. Considered and not built: CI
green, with the gate reading the run's JUnit artifact to refuse it -- a second
channel into the gate for a case the quiet re-run makes rare.

### 16.5 What the witness cannot see

The host-side client (`tcp-rtt.py`) starved while QEMU is not, and a slowdown
that does not preempt (a slower core, a frequency drop): neither shows as run
delay, so a miss from either still reads FAIL -- the safe direction.

Two limits of the measure itself. The wait is an ABSOLUTE total over a window
whose length the code under test sets: a regression that makes the round
trips slower lengthens the window, so on a loaded box it gathers more wait
and is likelier to read UNJUDGED than FAIL. The quiet re-run in
`release-suite.sh` judges it alone; a rate (ms waited per second) would be
the refinement if it bites. And the 50 ms limit was measured on X64 (KVM);
AARCH64 runs under TCG, where a vCPU is busier and the quiet figure is the
one to re-measure before trusting the limit there.
