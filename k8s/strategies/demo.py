"""Run against the dedicated minikube namespace and record terminal output."""
import json
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from urllib.request import Request, urlopen
from uuid import uuid4

NS = "my-eats-strategies"
K = ["kubectl", "--context=minikube", "-n", NS]
BLUE, GREEN = "backend-service", "backend-green"
V1, V2 = "1.0.0", "2.0.0"
BASE = "http://127.0.0.1:18081"
ROUTE = "httproute/app-http-route"


def kubectl(*args):
    return subprocess.check_output([*K, *args], text=True).strip()


def eventually(check, timeout=90):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if result := check():
            return result
        time.sleep(0.5)
    raise RuntimeError(f"Timed out waiting for {check.__name__}")


def rule(service, path="/api", **match):
    return {"matches": [{"path": {"type": "PathPrefix", "value": path}, **match}],
            "backendRefs": [{"name": service, "port": 8000}]}


def route(*rules):
    frontend = rule("frontend-service", "/")
    frontend["backendRefs"][0]["port"] = 80
    patch = {"spec": {"rules": [*rules, frontend]}}
    kubectl("patch", ROUTE, "--type=merge", "-p", json.dumps(patch))

    def accepted():
        obj = json.loads(kubectl("get", ROUTE, "-o", "json"))
        for parent in obj.get("status", {}).get("parents", []):
            conditions = {c["type"] for c in parent["conditions"]
                          if c["observedGeneration"] == obj["metadata"]["generation"]
                          and c["status"] == "True"}
            if {"Accepted", "ResolvedRefs"} <= conditions:
                return True
        return False

    eventually(accepted)


def request(path="/api/version", headers=None):
    with urlopen(Request(BASE + path, headers=headers or {}), timeout=4) as response:
        return json.load(response)


def sample(n, headers=None):
    return Counter(request(headers=headers)["version"] for _ in range(n))


def expect_version(version, headers=None):
    eventually(lambda: request(headers=headers)["version"] == version)
    counts = sample(12, headers)
    print(f"headers={headers or {}} responses={dict(counts)}")
    if counts != {version: 12}:
        raise RuntimeError(f"Expected all responses from {version}")


def release(version):
    print(kubectl("set", "image", "deployment/backend-deployment",
                  f"backend-1=my-eats-backend:{version}"))


def rolled():
    print(kubectl("rollout", "status", "deployment/backend-deployment", "--timeout=3m"))


def demonstrate():
    route(rule(BLUE))
    release(V1)
    rolled()
    expect_version(V1)
    with urlopen(BASE + "/", timeout=5) as frontend:
        print("Frontend:", frontend.status, frontend.headers.get_content_type())
    print("PostgreSQL menu items:", len(request("/api/v1/menu")))
    print("ROLLING | two replicas, maxUnavailable=0, maxSurge=1")
    release(V2)
    for _ in range(90):
        rs = kubectl("get", "rs", "-l", "app=backend-1", "--no-headers",
                     "-o", "custom-columns=IMAGE:.spec.template.spec.containers[0].image,READY:.status.readyReplicas")
        print(rs, " gateway:", dict(sample(8)))
        obj = json.loads(kubectl("get", "deployment/backend-deployment", "-o", "json"))
        status = obj["status"]
        if (status.get("observedGeneration") == obj["metadata"]["generation"]
                and status.get("updatedReplicas") == status.get("availableReplicas") == status.get("replicas") == 2):
            break
        time.sleep(1)
    rolled()
    expect_version(V2)
    release(V1)
    rolled()

    print("BLUE/GREEN | switch and rollback")
    for service, version in [(BLUE, V1), (GREEN, V2), (BLUE, V1)]:
        route(rule(service))
        print("target", service)
        expect_version(version)

    print("CANARY | weighted requests")
    for old, new in [(90, 10), (50, 50), (0, 100)]:
        weighted = rule(BLUE)
        weighted["backendRefs"] = [{"name": service, "port": 8000, "weight": weight}
                                   for service, weight in [(BLUE, old), (GREEN, new)]]
        route(weighted)
        if old == 0:
            expect_version(V2)
        counts = sample(300)
        print(f"weights {old}/{new}, 300 requests: {dict(counts)}")
        tolerance = 0 if new == 100 else 12
        if abs(counts[V2] / 3 - new) > tolerance or (old and not counts[V2]):
            raise RuntimeError("Unexpected canary responses")

    print("A/B | X-Audience: beta")
    header = {"X-Audience": "beta"}
    route(rule(GREEN, headers=[{"name": "X-Audience", "value": "beta"}]), rule(BLUE))
    expect_version(V1)
    expect_version(V2, header)

    print("SHADOW | mirror GET /api/version, compare pod access logs")
    mirror = rule(BLUE, "/api/version", method="GET")
    mirror["matches"][0]["path"]["type"] = "Exact"
    mirror["filters"] = [{"type": "RequestMirror", "requestMirror": {
        "backendRef": {"name": GREEN, "port": 8000}}}]
    route(mirror, rule(BLUE))
    marker = uuid4().hex[:12]
    reply = request("/api/version?trace=" + marker)
    print("client", reply, "trace", marker)
    if reply["version"] != V1:
        raise RuntimeError("Unexpected shadow response")
    for label in ["backend-1", GREEN]:
        def access_log():
            lines = kubectl("logs", "-l", f"app={label}", "--prefix", "--since=2m", "--tail=500")
            return next((line for line in lines.splitlines() if marker in line), "")
        print(eventually(access_log))


def main():
    out = Path(__file__).parent / "recordings" / datetime.now().strftime("%Y%m%d-%H%M%S")
    out.mkdir(parents=True)
    print(out, flush=True)
    start = time.monotonic()
    with (out / "demo.log").open("w") as log, (out / "demo.cast").open("w") as cast:
        cast.write(json.dumps({"version": 2, "width": 110, "height": 30}) + "\n")
        console = sys.stdout

        class Recorder:
            def write(self, chunk):
                console.write(chunk)
                log.write(chunk)
                cast.write(json.dumps([round(time.monotonic() - start, 3), "o",
                                       chunk.replace("\n", "\r\n")]) + "\n")
                self.flush()

            def flush(self):
                for stream in (console, log, cast):
                    stream.flush()

        sys.stdout = Recorder()
        selector = (f"gateway.envoyproxy.io/owning-gateway-namespace={NS},"
                    "gateway.envoyproxy.io/owning-gateway-name=app-gateway")
        try:
            svc = eventually(lambda: kubectl("-n", "envoy-gateway-system", "get", "svc",
                                              "-l", selector, "-o", "name"))
            with subprocess.Popen([*K, "-n", "envoy-gateway-system", "port-forward",
                                   svc, "18081:80"], stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL) as proxy:
                try:
                    def connected():
                        if proxy.poll() is not None:
                            raise RuntimeError("port-forward exited")
                        try:
                            return request()
                        except OSError:
                            return False
                    eventually(connected, timeout=300)
                    try:
                        demonstrate()
                    finally:
                        route(rule(BLUE))
                        release(V1)
                        rolled()
                finally:
                    proxy.terminate()
        finally:
            sys.stdout = console


if __name__ == "__main__":
    main()
