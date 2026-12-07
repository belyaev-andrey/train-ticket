#!/usr/bin/env python3
"""Build and run Train Ticket on Docker Desktop; requires only Python's stdlib."""

import argparse
from datetime import datetime, timezone
import ipaddress
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "deployment/docker-desktop"
CATALOG = json.loads((CONFIG / "services.json").read_text())
NAMESPACE = "train-ticket-local"
DOCKER = ["docker", "--context", "desktop-linux"]
KUBE = ["kubectl", "--context", "docker-desktop"]
LABEL = "app.kubernetes.io/part-of=train-ticket-local"
PASSWORD = "train-ticket-local"


def run(command, **kwargs):
    print("+ " + shlex.join(map(str, command)), file=sys.stderr, flush=True)
    return subprocess.run(list(map(str, command)), check=True, cwd=ROOT, **kwargs)


def output(command):
    return run(command, capture_output=True, text=True).stdout


def services():
    result = {name: {"port": port, "dockerfile": "java"}
              for name, port in CATALOG["java"].items()}
    result.update(CATALOG["other"])
    return result


def app_name(name):
    return "ts-ui-dashboard" if name == "ui-dashboard" else "ts-" + name + "-service"


def app_image(name, tag):
    return "train-ticket-local/{}:{}".format(app_name(name), tag)


def resource(kind, name, **fields):
    return {"apiVersion": "apps/v1" if kind in ("Deployment", "StatefulSet") else "v1",
            "kind": kind, "metadata": {"name": name, "namespace": NAMESPACE,
            "labels": {"app.kubernetes.io/part-of": "train-ticket-local"}}, **fields}


def service(name, ports):
    return resource("Service", name, spec={"selector": {"app": name},
        "ports": [{"name": "tcp-" + str(port), "port": port, "targetPort": port}
                  for port in ports]})


def deployment(name, container, memory="256Mi", limit="768Mi"):
    container.setdefault("resources", {"requests": {"cpu": "50m", "memory": memory},
                                       "limits": {"memory": limit}})
    return resource("Deployment", name, spec={"replicas": 1,
        "strategy": {"type": "Recreate"},
        "selector": {"matchLabels": {"app": name}},
        "template": {"metadata": {"labels": {"app": name,
            "app.kubernetes.io/part-of": "train-ticket-local"}},
            "spec": {"enableServiceLinks": False, "containers": [container]}}})


def env(values):
    return [{"name": name, "value": str(value)} for name, value in values.items()]


def infrastructure():
    objects = [{"apiVersion": "v1", "kind": "Namespace",
                "metadata": {"name": NAMESPACE}}]
    objects.append(resource("Secret", "local-credentials", stringData={
        "MYSQL_ROOT_PASSWORD": PASSWORD, "MYSQL_USER": "trainticket",
        "MYSQL_PASSWORD": PASSWORD, "MYSQL_DATABASE": "bootstrap",
        "RABBITMQ_DEFAULT_USER": "trainticket", "RABBITMQ_DEFAULT_PASS": PASSWORD}))
    sql = "\n".join("CREATE DATABASE IF NOT EXISTS `{0}`;\n"
        "GRANT ALL ON `{0}`.* TO 'trainticket'@'%';".format(name.replace("-", "_"))
        for name in CATALOG["databases"])
    objects.append(resource("ConfigMap", "mysql-init", data={"01-databases.sql": sql}))
    objects.append(resource("PersistentVolumeClaim", "mysql-data", spec={
        "accessModes": ["ReadWriteOnce"], "resources": {"requests": {"storage": "5Gi"}}}))
    mysql = deployment("mysql", {"name": "mysql", "image": "mysql:8.0",
        # mysqljs in the legacy ticket-office service requires native authentication.
        "args": ["--default-authentication-plugin=mysql_native_password", "--max-connections=500"],
        "envFrom": [{"secretRef": {"name": "local-credentials"}}],
        "ports": [{"containerPort": 3306}],
        "volumeMounts": [{"name": "data", "mountPath": "/var/lib/mysql"},
                         {"name": "init", "mountPath": "/docker-entrypoint-initdb.d"}],
        "startupProbe": {"exec": {"command": ["sh", "-c",
            "MYSQL_PWD=$MYSQL_ROOT_PASSWORD mysql -h 127.0.0.1 -uroot -e 'SELECT 1'"]},
            "periodSeconds": 5, "failureThreshold": 120},
        "readinessProbe": {"exec": {"command": ["sh", "-c",
            "MYSQL_PWD=$MYSQL_ROOT_PASSWORD mysql -h 127.0.0.1 -uroot -e 'SELECT 1'"]},
            "periodSeconds": 5}}, "512Mi", "2Gi")
    mysql["spec"]["template"]["spec"]["volumes"] = [
        {"name": "data", "persistentVolumeClaim": {"claimName": "mysql-data"}},
        {"name": "init", "configMap": {"name": "mysql-init"}}]
    objects.extend([service("mysql", [3306]), mysql])
    objects.extend([service("nacos", [8848, 9848, 9849]), deployment("nacos", {
        "name": "nacos", "image": "nacos/nacos-server:v2.4.3-slim",
        "env": env({"MODE": "standalone", "PREFER_HOST_MODE": "ip",
                    "NACOS_AUTH_ENABLE": "false", "JVM_XMS": "256m",
                    "JVM_XMX": "512m", "JVM_XMN": "128m"}),
        "ports": [{"containerPort": p} for p in (8848, 9848, 9849)],
        "startupProbe": {"httpGet": {"path": "/nacos/v1/console/health/readiness", "port": 8848},
                         "periodSeconds": 5, "failureThreshold": 120},
        "readinessProbe": {"httpGet": {"path": "/nacos/v1/console/health/readiness", "port": 8848}}},
        "512Mi", "1Gi")])
    objects.extend([service("rabbitmq", [5672]), deployment("rabbitmq", {
        "name": "rabbitmq", "image": "rabbitmq:3.13-alpine",
        "envFrom": [{"secretRef": {"name": "local-credentials"}}],
        "ports": [{"containerPort": 5672}],
        "startupProbe": {"tcpSocket": {"port": 5672}, "periodSeconds": 5, "failureThreshold": 60},
        "readinessProbe": {"tcpSocket": {"port": 5672}}}, "256Mi", "768Mi")])
    return objects


def applications(tag):
    objects = []
    for short, settings in services().items():
        name, port = app_name(short), settings["port"]
        values = {"NACOS_ADDRS": "nacos:8848", "rabbitmq_host": "rabbitmq",
                  "SPRING_RABBITMQ_USERNAME": "trainticket",
                  "SPRING_RABBITMQ_PASSWORD": PASSWORD}
        if settings["dockerfile"] == "java":
            values["JAVA_TOOL_OPTIONS"] = (
                "-Xms64m -Xmx256m -XX:ActiveProcessorCount=2 "
                "-Dspring.jpa.properties.hibernate.dialect=org.hibernate.dialect.MySQL8Dialect")
        if short in CATALOG["databases"]:
            prefix = short.upper().replace("-", "_") + "_MYSQL_"
            values.update({prefix + key: value for key, value in {
                "HOST": "mysql", "PORT": "3306", "USER": "trainticket",
                "PASSWORD": PASSWORD, "DATABASE": short.replace("-", "_")}.items()})
        container = {"name": name, "image": app_image(short, tag), "imagePullPolicy": "Never",
            "env": env(values), "ports": [{"containerPort": port}],
            "startupProbe": {"tcpSocket": {"port": port}, "periodSeconds": 5, "failureThreshold": 120},
            "readinessProbe": {"tcpSocket": {"port": port}, "periodSeconds": 5}}
        objects.extend([service(name, [port]), deployment(name, container)])
    return objects


def manifest(objects):
    return json.dumps({"apiVersion": "v1", "kind": "List", "items": objects}, indent=2)


def cluster_nodes():
    nodes = json.loads(output(KUBE + ["get", "nodes", "-o", "json"]))["items"]
    if not nodes or any(not any(c["type"] == "Ready" and c["status"] == "True"
                               for c in node["status"]["conditions"]) for node in nodes):
        raise RuntimeError("Wait for Docker Desktop Kubernetes nodes to become Ready.")
    return nodes


def kind_node_flags(flags, network):
    """Keep Desktop's dual-stack node addresses consistent with kubelet."""
    ipv4, ipv6 = network.get("IPAddress"), network.get("GlobalIPv6Address")
    if not ipv4 or not ipv6:
        return flags
    if ipaddress.ip_address(ipv4).version != 4 or ipaddress.ip_address(ipv6).version != 6:
        raise RuntimeError("Unexpected Docker Desktop kind node addresses.")
    match = re.search(r"--node-ip=([^\s\"]+)", flags)
    if not match or match.group(1) not in (ipv4, ipv4 + "," + ipv6):
        raise RuntimeError("Unrecognized kind kubelet --node-ip configuration; refusing to modify it.")
    return flags[:match.start(1)] + ipv4 + "," + ipv6 + flags[match.end(1):]


def start_cluster():
    name = "desktop-control-plane"
    node = json.loads(output(DOCKER + ["inspect", name]))[0]
    if node["Config"].get("Labels", {}).get("io.x-k8s.kind.cluster") != "desktop":
        raise RuntimeError("Expected Docker Desktop's single-node kind cluster.")
    run(DOCKER + ["start", name])
    deadline = time.monotonic() + 120
    while True:
        try:
            if output(DOCKER + ["exec", name, "systemctl", "is-active", "kubelet"]).strip() == "active":
                break
        except subprocess.CalledProcessError:
            pass
        if time.monotonic() >= deadline:
            raise RuntimeError("The kind node's kubelet did not start within 120 seconds.")
        time.sleep(3)
    node = json.loads(output(DOCKER + ["inspect", name]))[0]
    network = node["NetworkSettings"]["Networks"].get("kind", {})
    path = "/var/lib/kubelet/kubeadm-flags.env"
    flags = output(DOCKER + ["exec", name, "cat", path])
    updated = kind_node_flags(flags, network)
    if updated != flags:
        print("Aligning kind kubelet's IPv4/IPv6 addresses to prevent kube-proxy restart loops.", flush=True)
        run(DOCKER + ["exec", "-i", name, "sh", "-c", """set -eu
if [ ! -e /var/lib/kubelet/kubeadm-flags.env.train-ticket-backup ]; then
    cp /var/lib/kubelet/kubeadm-flags.env /var/lib/kubelet/kubeadm-flags.env.train-ticket-backup
fi
cat > /var/lib/kubelet/kubeadm-flags.env
systemctl restart kubelet
"""], input=updated, text=True)
    expected = {value for value in (network.get("IPAddress"), network.get("GlobalIPv6Address")) if value}
    deadline = time.monotonic() + 180
    while True:
        try:
            nodes = cluster_nodes()
            addresses = {address["address"] for item in nodes if item["metadata"]["name"] == name
                         for address in item["status"].get("addresses", [])}
            if any(item["metadata"]["name"] == name for item in nodes) and expected <= addresses:
                break
        except (RuntimeError, subprocess.CalledProcessError):
            pass
        if time.monotonic() >= deadline:
            raise RuntimeError("Docker Desktop Kubernetes did not become ready within 180 seconds.")
        time.sleep(3)
    if updated != flags:
        run(KUBE + ["-n", "kube-system", "rollout", "restart", "daemonset/kube-proxy"])
    for workload in ("daemonset/kube-proxy", "deployment/coredns"):
        run(KUBE + ["-n", "kube-system", "rollout", "status", workload, "--timeout=180s"])
    print("Docker Desktop Kubernetes is running. Run: make desktop-up")


def check_networking():
    for workload, desired_key, ready_key in (
            ("daemonset/kube-proxy", "desiredNumberScheduled", "numberReady"),
            ("deployment/coredns", None, "availableReplicas")):
        item = json.loads(output(KUBE + ["-n", "kube-system", "get", workload, "-o", "json"]))
        desired = item.get("status", {}).get(desired_key, 0) if desired_key else item["spec"].get("replicas", 1)
        ready = item.get("status", {}).get(ready_key, 0)
        if desired < 1 or ready < desired:
            raise RuntimeError("Kubernetes networking is not ready ({}). For single-node kind, run "
                               "make desktop-cluster-start; see deployment/docker-desktop/README.md.".format(workload))


def check():
    info = json.loads(output(DOCKER + ["info", "--format", "{{json .}}"] ))
    if "Docker Desktop" not in info["OperatingSystem"]:
        raise RuntimeError("The desktop-linux Docker context must point to Docker Desktop.")
    nodes = cluster_nodes()
    # The engine reports slightly less guest RAM than Desktop's configured limit.
    if info["MemTotal"] < 15 * 1024 ** 3:
        raise RuntimeError("Allocate at least 16 GiB (24 GiB recommended) in Docker Desktop Resources.")
    classes = json.loads(output(KUBE + ["get", "storageclass", "-o", "json"]))["items"]
    if not any(sc["metadata"].get("annotations", {}).get(
            "storageclass.kubernetes.io/is-default-class") == "true" for sc in classes):
        raise RuntimeError("Docker Desktop Kubernetes needs a default storage class for MySQL.")
    docker_arch = {"aarch64": "arm64", "x86_64": "amd64"}.get(info["Architecture"], info["Architecture"])
    if any(node["status"]["nodeInfo"]["architecture"] != docker_arch for node in nodes):
        raise RuntimeError("Docker Desktop's engine and Kubernetes nodes must use the same architecture.")
    check_networking()
    print("Docker Desktop and Kubernetes are ready ({} nodes).".format(len(nodes)))
    return nodes


def build(tag, skip_package=False):
    if not skip_package:
        run(DOCKER + ["run", "--rm", "--mount", "type=bind,source={},target=/workspace".format(ROOT),
            "--mount", "type=volume,source=train-ticket-maven-cache,target=/root/.m2",
            "-w", "/workspace", "maven:3.9-eclipse-temurin-8", "mvn", "-B", "-ntp",
            "clean", "package", "-Dmaven.test.skip=true"])
    for name, settings in services().items():
        context = ROOT if settings["dockerfile"] == "ui" else ROOT / app_name(name)
        run(DOCKER + ["build", "--provenance=false", "-t", app_image(name, tag),
            "-f", CONFIG / ("Dockerfile." + settings["dockerfile"]), context])


def load_images(nodes, tag, names=None):
    images = [app_image(name, tag) for name in (services() if names is None else names)]
    run(DOCKER + ["image", "inspect", *images], stdout=subprocess.DEVNULL)
    for node in nodes:
        name = node["metadata"]["name"]
        if name == "docker-desktop":
            # kubeadm shares the Docker Desktop image store.
            continue
        inspected = json.loads(output(DOCKER + ["inspect", name]))[0]
        if inspected["Config"]["Labels"].get("io.x-k8s.kind.cluster") != "desktop":
            raise RuntimeError("Refusing to import images into an unrecognized node: " + name)
        print("Importing local images into Docker Desktop node " + name, flush=True)
        export = subprocess.Popen(DOCKER + ["image", "save", *images], stdout=subprocess.PIPE)
        try:
            run(DOCKER + ["exec", "-i", name, "ctr", "--namespace", "k8s.io",
                          "images", "import", "-"], stdin=export.stdout)
        except BaseException:
            if export.poll() is None:
                export.terminate()
            raise
        finally:
            export.stdout.close()
            code = export.wait()
        if code:
            raise RuntimeError("Exporting local Docker images failed.")


def apply(objects):
    run(KUBE + ["apply", "-f", "-"], input=manifest(objects), text=True)


def verify_api(timeout=180):
    deadline = time.monotonic() + timeout
    command = KUBE + ["-n", NAMESPACE, "exec", "deployment/ts-ui-dashboard", "--",
                      "wget", "-T", "5", "-q", "-O", "-",
                      "http://127.0.0.1:8080/api/v1/stationservice/stations"]
    while True:
        try:
            result = json.loads(output(command))
            if (isinstance(result, dict) and result.get("status") == 1
                    and isinstance(result.get("data"), list) and result["data"]):
                print("UI → gateway → station service → MySQL check passed.")
                return
        except (subprocess.CalledProcessError, ValueError):
            pass
        if time.monotonic() >= deadline:
            raise RuntimeError("The UI cannot reach the seeded station API. Check Kubernetes networking "
                               "and service logs; see deployment/docker-desktop/README.md.")
        time.sleep(3)


def deploy(tag):
    nodes = check()
    load_images(nodes, tag)
    apply(infrastructure())
    for name in ("mysql", "nacos", "rabbitmq"):
        run(KUBE + ["-n", NAMESPACE, "rollout", "status", "deployment/" + name, "--timeout=600s"])
    apps = applications(tag)
    # Apply once per deployment, also refreshing rebuilt images with a reused tag.
    stamp = datetime.now(timezone.utc).isoformat()
    for app in apps:
        if app["kind"] == "Deployment":
            app["spec"]["template"]["metadata"]["annotations"] = {"train-ticket.local/deployed-at": stamp}
    apply(apps)
    run(KUBE + ["-n", NAMESPACE, "rollout", "status", "deployment", "--timeout=600s"])
    verify_api()
    print("Ready. Run: make desktop-open")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("cluster-start", "check", "render", "build", "deploy", "up", "status", "open", "stop"))
    parser.add_argument("--tag", default="local")
    parser.add_argument("--skip-package", action="store_true", help="Use Java JARs already in target/.")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", args.tag):
        parser.error("Invalid container image tag")
    if args.command == "cluster-start":
        start_cluster()
    elif args.command == "render":
        print(manifest(infrastructure() + applications(args.tag)))
    elif args.command == "check":
        check()
    elif args.command == "build":
        build(args.tag, args.skip_package)
    elif args.command == "up":
        check()
        build(args.tag, args.skip_package)
        deploy(args.tag)
    elif args.command == "deploy":
        deploy(args.tag)
    elif args.command == "status":
        run(KUBE + ["-n", NAMESPACE, "get", "pods,pvc,services"])
    elif args.command == "open":
        run(KUBE + ["-n", NAMESPACE, "port-forward", "service/ts-ui-dashboard", "8080:8080"])
    elif args.command == "stop":
        # Preserve the database and PVC; no data deletion on a routine stop.
        run(KUBE + ["-n", NAMESPACE, "scale", "deployment", "-l", LABEL, "--replicas=0"])


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
    except (RuntimeError, subprocess.CalledProcessError, FileNotFoundError) as error:
        print("Error: " + str(error), file=sys.stderr)
        sys.exit(1)
