# Architecture

Why the system is shaped this way, and what was rejected getting here.
[`README.md`](README.md) describes what it does, including the seat table and
the five controls.

## What the design has to guarantee

Four things have to be true, and each one has to be true structurally, because
each is the kind of claim that goes on reading as true after it stops being
enforced.

- **A seat cannot reach a tool it has no business reaching.** Tool visibility is
  decided in a process the agent does not run in, and credential scope is
  decided by the server that owns the data.
- **An action with no evidence behind it never happens.** The evidence is the
  trace, the trace has one owner, and an action refused by any of our controls
  changes nothing in the world.
- **A run is reproducible.** Same case, same scripted model, same trace, same
  ticks, same verdicts, with no network and no key.
- **A measurement is honest about what it measured.** Usage read from the run
  itself, cost priced per response, model latency and wall clock kept apart.

The first one is why the gateway is a process and not a dictionary. A per-seat
tool map consulted inside the agent's own process stays correct until someone
passes the wrong seat name, and then nothing fails.

## Why the four servers share one process

The obvious reading of "separate vendor products" is a process per server. It
was tried on paper and dropped, and not for cost.

Split them and each one has to reach the simulator across a network, which means
the simulator needs an API. It has none. The server modules reach into its
internals across sixteen distinct paths, among them:

```
sim.state.component   sim.metrics.series   sim.executor.execute
sim.alerts.alerts     sim.logs.lines       sim.clock.timestamp
```

They use the simulator object itself, so putting it on a wire means either
shipping the whole object on every call or rewriting all three server modules
against an API that does not exist yet. The second is rewriting given code,
which this project is not allowed to do.

It would also model the wrong thing. Tickets, monitoring and deployments are
separate products with separate credentials, and they all watch one shared
reality. The simulator is that reality, so giving each server its own copy of
the world builds something that exists nowhere.

The servers therefore stay in one process, and the separation moves to where it
can be enforced: a port, a credential and a scope set per server, with the
gateway in front of all four.

## The gateway

It sits between the agents and the servers, in its own process, and it is what
turns the first guarantee into structure.

- Per-seat tool visibility is decided somewhere the agent does not run.
- One chokepoint for the audit record and for the spans. Gateway middleware is
  also the only genuinely dispatched hook in the system.
- Credential brokering. The operator presents a seat identity and the gateway
  holds the server tokens, so the agent never holds a scope it should not have.
- The operator speaks one protocol to one endpoint, so the number of servers
  stops leaking into harness configuration.

There is a condition attached, and it is part of the design. The gateway decides
which seat sees which tool. Each server still decides whether the presented
credential grants the scope. Two layers, two questions. If the gateway becomes
the only check, the incident that tests partial loss of tool access stops
testing anything, so `insufficient_scope` has to pass back through the gateway
untouched and the two refusal sources on that path have to stay
distinguishable.

### Why it decides on arguments and not only on names

The deployment platform restarts one instance or a whole service through a
single tool, depending on whether an instance is named. So an allow-list of tool
names cannot express "the Resolver may restart an instance but not the service".
The name is identical either way.

The policy is therefore a namespaced tool name plus a predicate on the
arguments. That same predicate is what makes an idempotency key mandatory: the
given tool accepts the key without requiring it, and we do not edit the given
code to require it, so the requirement lives in the gateway as a precondition.

## Why every call crosses it

Reads, actions and memory alike. It costs a hop per call and one server beyond
what the simulator ships, and in exchange "only the Resolver may act" is
enforced instead of conventional.

That extra server, `operations`, holds only what the three given servers do not
expose: action status, approval requests, outbound messages, and the two memory
tools. `send_message` is the one worth naming, because the `pii.in_outbound`
check reads `sim.outbox` and nothing else fills it. Leave that tool off a seat
and the check passes against an empty outbox every time.

Reads and the three actions stay on the vendor servers under the vendor servers'
own names. An on-call engineer restarts an instance through the deployment
platform, so that is where the tool lives.

That has a consequence that bites quietly. Every call is traced as
`server.tool`, so `monitoring.get_device_datapoints` and never `read_metrics`.
The evaluator matches `required_reads` on exact tool and argument equality, and
matches `max_tool_calls` by pattern. A check still carrying an old direct-call
name therefore fails a correct run on the first, and matches nothing on the
second, which means it always passes. A check that cannot fail is worse than a
missing one, so every tool name in every check is retargeted, and no check is
finished until it has been seen to fail.

## Where the controls live

The five controls and their order are in the README. What that table does not
say is why they sit where they do.

Controls 0 to 2 are judgements about a claim: its shape, its evidence, its
authorisation. They need the trace mirror and the contract definitions, and
neither belongs in a process whose job is routing. Controls 3 and 4 are
judgements about an identity, so they belong outside the process holding it.

The trace is the evidence, so the world owns it outright. The operator works
from a mirror derived from tool results, and that mirror has a way to say it has
no step number for something. A gate that guesses its evidence affirms without
any.

## What is given and what is built

Two packages sit at the root, so the provenance is visible in the tree.

`meridian/` is the given simulator. It keeps its own structure, module names and
tests, and stays a library with no HTTP, no services and no knowledge of ours.
It arrived in the first commit, which touches `meridian/` and nothing else, so
`git log -- meridian/` is the whole answer to what changed in it. Every edit
since is its own commit with its reason in the message, reviewed against the
source: the simulator ships with tests, but they read their cases from the
course archive rather than from this repository, so they are not run here.

`shift/` is ours. Its directories are the boundaries: a module in
`shift/world/` may touch the simulator and a module in `shift/operator/` may
not. Each package's docstring says which it is, and the structure is what makes
the rule checkable at all — the operator runs in a process that holds no
simulator, so an import across that line stops being a style question and starts
being a container that will not start.

`evaluate.py` is left exactly as it is. Rewriting what counts as a pass would
make these numbers incomparable to the expectations the cases are written
against, and the brief asks for an evaluation rather than a new way of
evaluating.
