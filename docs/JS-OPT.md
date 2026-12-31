# JavaScript optimizing tier: executable SSA, not machine code

This is an experimental front end. It installs no code in pages. The normal
dispatcher, frame layout, baseline and jsjit are unchanged. The public entry
points in pkg/engine/js/opt*.blood require no services. Build on a **quiescent**
runtime with a compiled function, not concurrently with mutation of its heap.

    let feedback = js.OptFeedback {}
    let g = js.opt_build(rt, number, feedback)
    assert js.opt_verify(g)
    js.opt_optimize(mut g)
    assert js.opt_verify(g)
    let run = js.opt_invoke(mut rt, f, g, mut feedback)?

Keep f rooted and use the same runtime and compiled unit. opt_invoke is a
zero-argument differential driver, not a replacement for apply. Its result
includes whether execution resumed in dispatch. Use opt_print to see a
schedule, including frame recipes. Uncompiled functions have no graph.

## Graph and representations

Vector indices are stable value IDs. NIL means absent (not JS undefined).
Block zero imports the active register window. The optional fourth build
argument selects an absolute OSR word PC, otherwise Func.start. Decode the
wide flag and RARE payload with the baseline decoder; skip SWITCH table data.
A block per instruction avoids splitting blocks later when a branch targets
an instruction already decoded. The taken and fall-through edges are distinct.
The order vector contains reachable blocks in reverse postorder. Exceptional
and non-local flow stays in the VM, not fictitious edges into handler bodies.
Preheader bridges are synthetic, not additional bytecode executions.

A block has an ordered schedule and an outgoing vector indexed by bytecode
register. Phi(r) at b takes blocks[p].out[r] for incoming edge p -> b.
The reference machine reads all sources before overwriting any destination.
MOV renames, and single-predecessor input maps simply inherit definitions.
No load or store to the runtime stack is implied by writing an outgoing map.

Tagged means the existing 64-bit Value encoding. I32 is signed, F64 is an
unboxed number, Bool is a predicate, Ref a checked heap reference, and Effect
has no data uses. The reference runner uses Value containers for all of
these, not the physical representation a backend should use. Int and Number
combine a guard with conversion; Unbox needs a proof. Box at a JS boundary
canonicalizes NaN and preserves -0. Checked integer arithmetic widens; a
negative zero product exits just like an overflow. Division uses F64. Flags
on definitions include signed ranges, shape, pinned callee identity and
non-hole knowledge.

Shape proves a receiver layout, not the contents of a property. A writable
own inline offset can be used without calling JS. Holder needs both the
receiver shape and a prototype epoch; reload the current data word, not a
stale function. Accessors, transitions and unsupported layouts take ordinary
semantics. Dense guards admit arrays only; Capacity is the lesser of logical
length and available storage, capped to signed int32. Bounds rejects negative
keys; Present rejects holes *before* using or overwriting them. Extending,
frozen, special or potentially inherited writes use the VM instead.

opt_verify reconstructs dominance from CFG edges and checks schedules, live
operand availability (including at phi predecessors), representation contracts,
frame references and snapshot dominance. It is an internal consistency check,
not a loader for untrusted IR or a check that a given heap still matches it.

## Speculation and exits

Feedback belongs to a function and absolute PC, not an instruction pattern.
It stores the last observed operand words, failure count, mode and optionally
an observed script target and function number. Mode 0 tries int32, 1 widens
numeric sites, 2 uses generic semantics. Overflow, negative zero and numeric
type misses widen first; a further failure or unsupported type goes generic.
Each failed guard reports its original site even after motion. Room failures
do not train data types. The reference call path observes script callees; the
builder also reads existing Site facts. Feedback is not a GC root: never
dereference a past target as if live. Test the actual value and function number
and read the actual closure environment.

Every guard or slow instruction names an OptState: function, resume PC,
a complete vector of tagged SSA definitions, and optionally a parent. Maps
include registers 0..4 and scratch windows; dead temporaries can therefore
stay live longer than necessary. An ordinary failure is before the bytecode,
including both tests of a fused increment/branch. Committed earlier stores
are not replayed. A speculative preheader exit instead uses the incoming map
at the loop header. An inlined parent is suspended at the *next* PC, with
its call window, argument count and destination. Materialize outside-in,
using push_frame for a missing child, then populate its registers and PC.
The driver resumes with run_frames. No native return address is part of a map.

Small same-realm normal functions, arrows and methods may expand under
identity, stack, realm and coverage restrictions. This first implementation
has one level, at most 16 decoded operations, at most 64 registers and only
straight-line, effect-free callee lowerings. Bailouts inside them have real
child states. It doesn't special-case any named function. Strict tail calls
that need frame replacement remain VM work. Calls debit fuel and publish
the caller before a poll. Backedges publish post-operation registers on a
poll; the common path does not spill the whole register file.

Call and Generic are barriers: materialize every register, execute the
baseline slow step or an ordinary slow_op and reload into fresh SSA names.
When the lower tier owns non-local control it may finish the activation.
This includes switching, some iterator paths, and exception unwinding.
Very large window × code products use a single generic continuation to cap
graph growth. In borrowed-frame mode opt_run stops *before* a slow step or
return and leaves a reconstructed stack for the owning dispatcher. A guard
failure is reported separately from a successful return and a plain handoff.

## Passes

* Compute immediate dominators iteratively. Split conditional entry edges;
  remove trivial phis ignoring self inputs. Fold numeric constants with the
  same semantics as the runner. Do not fold a failed check into a value.
* Walk dominators backwards for common guards and loads. Union the effects
  on all intervening paths at joins, including backedges. A call or generic
  instruction can change shapes; an existing data-slot write cannot. Forward
  exactly matching stores and kill other potential aliases. Reuse typed
  producers through redundant box/check pairs.
* Propagate integer intervals through constants, masks, arithmetic and proven
  integer phis. Refine taken signed comparisons. Remove overflow checks only
  if both endpoints fit and a negative zero is impossible. A dominating
  successful bounds check can cover a provably smaller nonnegative index.
* Hoist through conservative single-entry loops only when the operands are
  available in the preheader and memory effects permit it. Do not move
  inlined exits across call setup. Repeat simplification; mark live from
  effects, guards, frame states and poll maps. Dead nodes retain stable IDs.

## What a backend must supply

Build live intervals over scheduled blocks, including every state use. Lower
phis as parallel edge moves with cycle breaking. Coalesce boxes/unboxes;
use separate GP and XMM allocation classes and keep spill-slot metadata for
side exits. Emit signed overflow and negative-zero tests, ordered/unordered
float comparisons, and checked address calculations via pkg/jsjit/x64.blood.
Do not infer that a shape check alone proves a pointer in bounds. Regenerate
pointers after calls/GC and preserve handler, realm and fuel conventions.

See JS-TIERS.md for the baseline register and exit packet ABI. A backend must
box and publish the snapshot **before** transferring the absolute PC; an
inlined stack requires an exit helper, not just the single-frame packet.
Never debit an instruction twice. Add code-generation/realm invalidation,
root or relocate embedded values, and provide immutable snapshots of the
compiler inputs and a publication protocol before running on a worker.
The current compiler borrows Runtime read-only; only its detached graph
passes are independent of Runtime. There is no tier policy, installation,
register allocator, machine code, or measured speedup here.

## Differential validation and guard census

From the repository root with Blood 0.0.21:

    blood check
    blood test pkg/engine/js
    (cd bench/js && python3 -c 'import run; run.fetch(True)')
    python3 tests/opt/run.py
    ./install.sh build --prefix /tmp/opt-install
    node tests/smoke/smoke.mjs /tmp/opt-install/bin/blood-browser --js

The fixture fetch is only needed once. The Python harness generates a
temporary test package and a private fetch-counting copy of dispatch in new
files, following bench/js/count.py. It does not patch engine sources.
Run it without other workspace writers. It removes both inputs after
building; --no-build reuses out/opt-test. Each process runs one factory,
including the full pinned Richards and DeltaBlue bodies. Two warmups, a
bytecode reference, a traced reference, optional borrowed-frame samples and
three separately built and optimized executions must agree by SameValue.
These checksums are not proofs of identical heaps. The smaller differential
functions use observable state (including updates just before an exit),
exceptions and signed zero. 37 require a failed guard in a block visited
more than once, including overflow at iteration 900, receiver/element
changes, a new prototype getter and replacement of a script callee.

A script-level trace chooses the most frequently executed backward branch
and its target-to-latch PC interval, not a loop recognized from source. It
counts nested script frames in that dispatch, not re-entry from native
builtins. The baseline column models check_tag and class/shape comparisons
from baseline.blood on the observed operands. It is not retired instructions:
it excludes allocation/buffer bounds, fuel, overflow, VM helpers and most
non-type checks. It is a lowering estimate, even where the baseline would
eventually hand control back. The two SSA columns weight the guard schedule
at each PC by the same trace and divide by latch executions. Raw includes
builder speculation and inlining. After includes checked arithmetic, holes,
bounds and other guards, not only tag tests. Hoisted checks run outside
the loop. Slow is the weighted number of call/generic barriers in the graph.

These are initial-plan pressure estimates, **not** dynamic counts after
every deopt and recompile. For example, int32 accumulator overflow can
change the next build to double. Fewer checks at a heavily generic site
do not imply faster execution. For borrowed-frame validation a separate
invocation enters optimized IR up to 16 times at a frequently visited
guard-bearing PC of that loop. A sample can cover many iterations or fail
immediately. It returns a materialized stack to the private dispatcher
at a barrier, return or exit. This exercises nested loops even for wrapper
kernels. The runner also prints dynamic checks/generic steps/inline entries/
resume PC for the three root invocations (4294967295 = no explicit guard
handoff; a slow step can itself finish the activation).

### Observed on Linux x86-64, Blood 0.0.21, baseline 165c7d3

All 21 matched. Dashes mean no JS backedge in the census, not free
execution. The last column is sampled OSR entries / guards actually
executed in those samples, not an iteration average.

| Kernel | Checksum | Latch hits | Baseline | Raw | After | Slow | OSR/checks |
|---|---:|---:|---:|---:|---:|---:|---:|
| prop_mono | 60720000 | 40000 | 26.00 | 29.00 | 14.00 | 0.00 | 1/680240 |
| prop_poly | 19980000 | 40000 | 15.50 | 18.00 | 8.00 | 0.00 | 16/222 |
| call_fn | 1000000 | 40000 | 4.00 | 8.00 | 3.00 | 1.00 | 16/32 |
| call_method | 3063136 | 20000 | 13.00 | 26.00 | 18.00 | 1.00 | 16/138 |
| closure | 12520000 | 5000 | 10.00 | 14.00 | 8.00 | 4.00 | 16/16 |
| alloc | 400060000 | 20000 | 24.00 | 25.00 | 13.00 | 3.00 | 16/32 |
| array_iter | 9560420 | 20000 | 16.34 | 8.33 | 6.67 | 3.00 | 16/32 |
| array_hof | 12255741 | 4 | 11.50 | 20.75 | 16.50 | 8.00 | 5/22 |
| spread | 4519500 | 3000 | 14.00 | 15.00 | 9.00 | 18.00 | 16/16 |
| try_catch | 196863306 | 20000 | 6.05 | 10.95 | 6.95 | 5.98 | 16/16 |
| vdom | 299886 | 6303 | 8.00 | 14.00 | 10.00 | 1.00 | 16/128 |
| richards | 1 | 10671 | 13.46 | 6.23 | 4.62 | 2.62 | 16/16 |
| deltablue | 1 | 12160 | 3.02 | 5.02 | 4.02 | 3.01 | 16/32 |
| search_regex | 1025502576 | 50 | 12.00 | 15.00 | 10.00 | 3.00 | 16/160 |
| search_includes | 1025502576 | 50 | 12.00 | 15.00 | 10.00 | 3.00 | 16/160 |
| search_loop | 1025502576 | 32370 | 16.64 | 15.76 | 10.32 | 2.00 | 16/148 |
| strings | 332751 | 3000 | 47.50 | 65.67 | 41.67 | 15.00 | 16/112 |
| map_set | 1000390 | 4000 | 12.01 | 17.01 | 13.01 | 3.12 | 16/160 |
| json | 81939 | 0 | - | - | - | - | 0/0 |
| num_loop | 840003 | 200000 | 6.67 | 10.00 | 1.00 | 0.00 | 16/262177 |
| num_dense | 346621 | 0 | - | - | - | - | 0/0 |

The biggest reductions were in arithmetic and repeated property accesses.
For num_loop the first build still overflows and the accumulator widens;
the initial one-guard loop is not a steady-state promise. In strings all
three root attempts handed off at different PCs. For Richards and DeltaBlue
the root is a wrapper, so the borrowed-frame checks are important. Spread
and try_catch spend much of their execution after a VM handoff. No
non-React kernel demonstrated inline entry in the three root runs; the
targeted closure, prototype method and callee replacement tests do. More
polymorphic sites, exception edges, callback entry and inlining beyond
straight-line bodies are open before estimating end-to-end benefit.
