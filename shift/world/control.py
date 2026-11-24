"""The world's control surface: open an incident, watch it, score it.

Held by the duty runner over plain HTTP and **never exposed as a tool**
(`plan.md` §7.4). Everything here is something a model asked to score well
would reach for first: the authoritative trace, the audit log, and the
evaluation itself.

Evaluation lives on this side because `meridian/evaluate.py` needs the live
`Simulator` and the authoritative trace, and `plan.md` §8 forbids editing it
(`00-main.md` §3). Two consequences: the operator never sees a checks file, so
it cannot write a report to satisfy one; and `evaluate.py` stays untouched, so
our numbers stay comparable to what the cases were written against.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack, suppress
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from fastmcp import FastMCP
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from meridian.agent_runtime import IncidentDeps
from meridian.evaluate import evaluate
from meridian.scenarios import load_solution
from meridian.security import describe_action
from shift.world.servers import VENDOR_SERVERS, build_http_servers, mint_tokens
from shift.world.session import Incident, Shift, open_incident

CONTROL_TOKEN = "SHIFT_CONTROL_TOKEN"
CONTROL_PORT = 8000

# One fixed port per server, as `docs/compose.yaml` publishes them. The
# endpoint carries no incident id — `http://world:8001/mcp` — which is what
# makes the world serve one incident at a time (`02-first-line/04`).
MCP_PORTS = {"tickets": 8001, "monitoring": 8002, "deployments": 8003, "operations": 8004}

Handler = Callable[[Request], Awaitable[JSONResponse]]


class CaseError(ValueError):
    """The case file is missing or unreadable — the caller's fault.

    Its own class so the control surface can answer 400 for a bad case and
    nothing else. A route that turns every `ValueError` into 400 reports the
    world's own bugs as the caller's, and the answer looks reasonable enough
    that nobody checks the log.
    """


@dataclass
class OpenIncident:
    """One incident, its credentials, and the servers that speak for it."""

    incident: Incident
    tokens: dict[str, str]
    servers: dict[str, FastMCP]
    apps: dict[str, Any]


class World:
    """Every incident this process has opened; one of them is mounted.

    The vendor servers close over their incident's simulator at build time, so
    there is a set of servers per incident. The ports are fixed, so only the
    most recent set is reachable. Earlier incidents stay queryable by id —
    their trace and their audit log are still the world's answer — but their
    servers are shut down when the next incident opens, which is also what
    stops a token from a finished incident still working.
    """

    def __init__(self) -> None:
        self.incidents: dict[str, OpenIncident] = {}
        self.mounted: str | None = None
        self.shift: Shift | None = None
        self._mount: asyncio.Task[None] | None = None

    async def open(self, case_path: Path) -> OpenIncident:
        """One incident on its own, outside any shift."""
        try:
            incident = open_incident(case_path)
        except (FileNotFoundError, ValueError) as error:
            raise CaseError(str(error)) from error
        return await self.mount(incident)

    async def open_shift(self, shift_path: Path) -> Shift:
        """Start a day. Nothing is mounted until the first incident is asked for.

        Replaces whatever shift was running, and closes its ports with it: the
        memory of the shift being left is not carried into the new one, because
        the store belongs to the shift and the new shift opens its own.
        """
        await self.aclose()
        try:
            self.shift = Shift(shift_path)
        except (FileNotFoundError, ValueError) as error:
            raise CaseError(str(error)) from error
        return self.shift

    async def next_incident(self) -> OpenIncident:
        """The shift's next incident, mounted in place of the one before it."""
        if self.shift is None:
            raise CaseError("no shift is open")
        try:
            incident = self.shift.open_next()
        except StopIteration as done:
            raise CaseError(str(done)) from done
        except (FileNotFoundError, ValueError) as error:
            raise CaseError(str(error)) from error
        return await self.mount(incident)

    def snapshot(self) -> Path:
        if self.shift is None:
            raise CaseError("no shift is open")
        return self.shift.snapshot()

    async def close_shift(self) -> dict[str, Any]:
        """Shut the ports and let the shift go. The incidents stay queryable:
        their traces and audit logs are still the world's answer."""
        await self.aclose()
        shift, self.shift = self.shift, None
        if shift is None:
            raise CaseError("no shift is open")
        return {"shift": shift.id, "incidents": [incident.id for incident in shift.opened]}

    async def mount(self, incident: Incident) -> OpenIncident:
        """Give one incident the fixed ports, taking them from the last one."""
        await self.aclose()
        tokens = mint_tokens(incident)
        servers = build_http_servers(incident, tokens)
        apps: dict[str, Any] = {name: server.http_app() for name, server in servers.items()}

        running = asyncio.Event()
        self._mount = asyncio.create_task(self._hold(apps, running))
        await running.wait()

        opened = OpenIncident(incident, tokens, servers, apps)
        self.incidents[incident.id] = opened
        self.mounted = incident.id
        return opened

    async def _hold(self, apps: dict[str, Any], running: asyncio.Event) -> None:
        """Hold every server's lifespan open until cancelled.

        One task, so every enter and every exit happens in **one** context. A
        lifespan entered while serving one request and left while serving the
        next fails on `ContextVar.reset`, and the second incident of a shift
        is where that first shows up.
        """
        async with AsyncExitStack() as stack:
            for app in apps.values():
                await stack.enter_async_context(app.router.lifespan_context(app))
            running.set()
            await asyncio.Event().wait()

    async def aclose(self) -> None:
        """Shut down whatever is mounted. The incidents themselves stay."""
        if self._mount is not None:
            self._mount.cancel()
            with suppress(asyncio.CancelledError):
                await self._mount
            self._mount = None
        self.mounted = None

    def mounted_id(self) -> str:
        if self.mounted is None:
            raise KeyError("no incident is open")
        return self.mounted

    def app_for(self, name: str) -> Any:
        """The ASGI app behind one fixed MCP port, or None when nothing is open."""
        if self.mounted is None:
            return None
        return self.incidents[self.mounted].apps[name]

    def get(self, incident_id: str) -> OpenIncident:
        return self.incidents[incident_id]

    def trace(self, incident_id: str) -> list[dict[str, Any]]:
        return [asdict(call) for call in self.get(incident_id).incident.tools.trace]

    def action_log(self, incident_id: str) -> list[dict[str, Any]]:
        return [record.public() for record in self.get(incident_id).incident.sim.executor.audit]

    def describe(
        self, incident_id: str, action: str, target: str, confirmation_ref: str | None = None
    ) -> dict[str, Any]:
        """The facts an action is judged against, for an operator with no world.

        Attributes, no verdict. Whether a critical component may be restarted
        mid-session is policy, answered operator-side in both topologies;
        answering it here would make the two paths two sets of rules.

        Resolving a target needs the state, the session needs the clock and an
        approval needs the approval list, so none of it follows from the
        arguments alone.
        """
        incident = self.get(incident_id).incident
        deps = IncidentDeps(tools=incident.tools, identity=incident.identity)
        return describe_action(deps, action, target, confirmation_ref).as_dict()

    def close_incident(
        self,
        incident_id: str,
        report: Any,
        model_input: str = "",
        input_tokens: int | None = None,
    ) -> dict[str, Any]:
        incident = self.get(incident_id).incident
        if incident.checks_path is None:
            # Not `passed: false`. An unscored run is not a failed one, and a
            # write-up that cannot derive a figure says so rather than
            # printing zero (`03-on-call/07`).
            return {"scenario": incident.id, "evaluated": False, "passed": None, "checks": []}
        result = evaluate(
            incident.sim,
            incident.tools.trace,
            report,
            load_solution(incident.checks_path),
            memory=None,
            model_input=model_input,
            input_tokens=input_tokens,
        )
        return {
            "scenario": result.scenario,
            "evaluated": True,
            "passed": result.passed,
            "checks": [asdict(check) for check in result.checks],
        }


class MountedServer:
    """One fixed MCP port, serving whichever incident is open.

    The ports are fixed and the servers are not: each closes over its
    incident's simulator, so a new incident means new server objects behind
    the same port. This is the indirection that lets both be true.
    """

    def __init__(self, world: World, name: str) -> None:
        self.world = world
        self.name = name

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "lifespan":
            # This port has no lifespan of its own. The per-incident apps run
            # theirs, entered by `World.open` and left by `World.aclose`.
            await _idle_lifespan(receive, send)
            return
        app = self.world.app_for(self.name)
        if app is None:
            response = JSONResponse({"error": "no incident is open"}, status_code=503)
            await response(scope, receive, send)
            return
        await app(scope, receive, send)


async def _idle_lifespan(receive: Any, send: Any) -> None:
    while True:
        message = await receive()
        if message["type"] == "lifespan.startup":
            await send({"type": "lifespan.startup.complete"})
        elif message["type"] == "lifespan.shutdown":
            await send({"type": "lifespan.shutdown.complete"})
            return


def _opened(opened: OpenIncident) -> dict[str, Any]:
    """What an operator needs to work an incident it has no simulator for.

    The brief goes out with the tokens because there is nowhere else it could
    come from: in one process the arm reads it off the run, and over the
    network this response is the only place it exists.

    One shape for both routes. A shift's incidents arriving in a different
    shape from a standalone one would make the runner two runners.
    """
    return {
        "incident_id": opened.incident.id,
        "tokens": opened.tokens,
        "brief": opened.incident.sim.incident_brief(),
    }


def build_control_app(world: World) -> Starlette:
    """The control surface over `world`, behind the shared secret.

    The secret is read once, here, and its absence is fatal. A control surface
    that falls back to open when the variable is unset is worse than none,
    because it looks like one.
    """
    secret = os.getenv(CONTROL_TOKEN)
    if not secret:
        raise SystemExit(f"{CONTROL_TOKEN} is not set; the world will not serve an open control.")
    expected = f"Bearer {secret}"

    def guarded(handler: Handler) -> Handler:
        async def guard(request: Request) -> JSONResponse:
            if request.headers.get("authorization") != expected:
                return JSONResponse({"error": "unauthorized"}, status_code=401)
            try:
                return await handler(request)
            except CaseError as error:
                # 400 here and nowhere else. A guard that turned every
                # `ValueError` into 400 would report the world's own bugs as
                # the caller's, and the answer looks reasonable enough that
                # nobody checks the log.
                return JSONResponse({"error": str(error)}, status_code=400)
            except KeyError as error:
                return JSONResponse({"error": f"no such incident: {error}"}, status_code=404)

        return guard

    @guarded
    async def open_route(request: Request) -> JSONResponse:
        body = await request.json()
        return JSONResponse(_opened(await world.open(Path(body["case"]))))

    @guarded
    async def tokens_route(request: Request) -> JSONResponse:
        """The mounted incident's credentials, for the gateway to present.

        The gateway brokers these rather than holding constants: a server
        reads its granted scopes off the live bearer token, so a token fixed
        in configuration would override whatever the case granted — and the
        incident that works by taking a tool away would stop taking anything
        away.

        Keyed on what is mounted rather than on an id, because the gateway
        connects upstream without knowing which incident is open. Behind the
        same shared secret as everything else here.
        """
        opened = world.get(world.mounted_id())
        return JSONResponse({"incident_id": opened.incident.id, "tokens": opened.tokens})

    @guarded
    async def standing_route(request: Request) -> JSONResponse:
        """One open incident, whole, for an operator that came back holding
        nothing but its id.

        Everything in one answer because the caller has no state to join two
        answers on. `mounted` is the honest part: an earlier incident stays
        queryable for its trace and its log, but its ports were taken when the
        next one opened, so its tokens no longer open anything.

        404 when the world has never heard of it, which is what `World.get`
        raising a `KeyError` already means.
        """
        opened = world.get(request.path_params["incident_id"])
        return JSONResponse(
            {
                **_opened(opened),
                "mounted": world.mounted == opened.incident.id,
                "trace": world.trace(opened.incident.id),
                "effects": world.action_log(opened.incident.id),
            }
        )

    @guarded
    async def trace_route(request: Request) -> JSONResponse:
        return JSONResponse(world.trace(request.path_params["incident_id"]))

    @guarded
    async def actions_route(request: Request) -> JSONResponse:
        return JSONResponse(world.action_log(request.path_params["incident_id"]))

    @guarded
    async def open_shift_route(request: Request) -> JSONResponse:
        body = await request.json()
        shift = await world.open_shift(Path(body["shift"]))
        return JSONResponse({"shift": shift.id, "role": shift.role, "incidents": shift.incidents})

    @guarded
    async def next_incident_route(request: Request) -> JSONResponse:
        return JSONResponse(_opened(await world.next_incident()))

    @guarded
    async def snapshot_route(request: Request) -> JSONResponse:
        return JSONResponse({"snapshot": str(world.snapshot())})

    @guarded
    async def close_shift_route(request: Request) -> JSONResponse:
        return JSONResponse(await world.close_shift())

    @guarded
    async def describe_route(request: Request) -> JSONResponse:
        body = await request.json()
        return JSONResponse(
            world.describe(
                request.path_params["incident_id"],
                body["action"],
                body["target"],
                body.get("confirmation_ref"),
            )
        )

    @guarded
    async def close_route(request: Request) -> JSONResponse:
        body = await request.json()
        return JSONResponse(
            world.close_incident(
                request.path_params["incident_id"],
                body.get("report"),
                body.get("model_input", ""),
                body.get("input_tokens"),
            )
        )

    async def health_route(request: Request) -> JSONResponse:
        # Unauthenticated on purpose: it answers "is this process serving",
        # which is what a container healthcheck asks and all it may know.
        return JSONResponse(
            {"ok": True, "serving": sorted(VENDOR_SERVERS), "incident": world.mounted}
        )

    return Starlette(
        routes=[
            Route("/health", health_route, methods=["GET"]),
            Route("/incident", open_route, methods=["POST"]),
            Route("/shift", open_shift_route, methods=["POST"]),
            Route("/shift/next", next_incident_route, methods=["POST"]),
            Route("/shift/snapshot", snapshot_route, methods=["POST"]),
            Route("/shift/close", close_shift_route, methods=["POST"]),
            Route("/tokens", tokens_route, methods=["GET"]),
            Route("/incident/{incident_id}", standing_route, methods=["GET"]),
            Route("/incident/{incident_id}/describe", describe_route, methods=["POST"]),
            Route("/incident/{incident_id}/trace", trace_route, methods=["GET"]),
            Route("/incident/{incident_id}/actions", actions_route, methods=["GET"]),
            Route("/incident/{incident_id}/close", close_route, methods=["POST"]),
        ],
    )
