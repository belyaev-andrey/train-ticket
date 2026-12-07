# Docker Desktop Kubernetes

This local deployment builds all 46 application images from this checkout. It
uses the `desktop-linux` Docker context and the `docker-desktop` Kubernetes
context explicitly, and creates resources in the `train-ticket-local` namespace.
Application images are never pushed or pulled from a registry. Infrastructure
images and build dependencies are downloaded on the first run.

## Prerequisites

Install [Docker Desktop](https://docs.docker.com/desktop/),
[kubectl](https://kubernetes.io/docs/tasks/tools/), Git, Make, and Python 3.8 or
newer. On macOS, Make is included in the Xcode Command Line Tools. A host Java
installation, Maven, Helm, and minikube are not needed. The first build needs
internet access for base images and dependencies, plus disk space for build
caches and images.

Start Docker Desktop and open **Settings → Resources**. Allocate at least 16 GiB
of VM memory; **24 GiB is recommended** for all 41 Java services plus the UI,
avatar, news, ticket-office, and voucher services. Leave memory for the host OS.
In **Settings → Kubernetes**, enable Kubernetes and choose **kind with one node**.
Apply the settings and wait for the cluster to finish starting. The cluster needs
a default storage class for its MySQL volume; `desktop-check` verifies this.

The complete deployment was tested on macOS with Apple Silicon using Docker
Desktop's single-node kind cluster. The Dockerfiles select native images on
Intel machines too. The script also supports the kubeadm provisioner with its
`docker-desktop` node and shared image store, but that mode was not validated in
this setup. With kubeadm, start Kubernetes through Docker Desktop and omit
`desktop-cluster-start`. The cluster start/stop commands below are specific to
single-node kind.

## Platforms

| Host environment | Status |
| --- | --- |
| macOS, Apple Silicon, Docker Desktop | Verified from fresh clones, including an empty database and cluster restart. |
| Linux with Docker Desktop | Expected to work with the same single-node kind setup; not tested on a Linux host. |
| Linux with Docker Engine alone | The current helper does not support this setup; it explicitly targets Docker Desktop and its contexts. |
| Windows with Docker Desktop | Not validated. The current quick start is not a complete Windows setup guide; use the WSL 2 considerations below. |

On Linux, use [Docker Desktop for Linux](https://docs.docker.com/desktop/setup/install/linux/),
enable its Kubernetes cluster, and install Git, Make, Python 3.8+, and `kubectl`.
The helper requires the `desktop-linux` Docker context and `docker-desktop`
Kubernetes context. A separate system Docker Engine uses different image storage
and does not substitute for Desktop in this workflow.

For Windows, the intended route is Docker Desktop with the **WSL 2 engine**, Linux
containers, and [WSL integration](https://docs.docker.com/desktop/features/wsl/)
enabled for the Linux distribution. Run the workflow from that distribution,
with Git, Make, Python 3.8+, and `kubectl` installed there. Check `docker context ls`
and `kubectl config get-contexts` in that same shell: the helper's hardcoded
`desktop-linux` and `docker-desktop` contexts must exist and point to Desktop;
WSL's default Docker context alone does not satisfy this requirement. Access to
the Desktop Kubernetes kubeconfig must also be configured inside WSL. For the
WSL 2 engine, configure the 16–24 GiB memory allocation through
[`.wslconfig`](https://learn.microsoft.com/en-us/windows/wsl/wsl-config#global-configuration-options-with-wslconfig),
rather than assuming the Mac Resources settings apply. These Windows steps have
not been exercised here, so Windows startup is not yet verified.

## Build and start

For the first run, clone this fork and run from its root:

```bash
git clone https://github.com/belyaev-andrey/train-ticket.git
cd train-ticket
make desktop-cluster-start
make desktop-check
make desktop-up
make desktop-open
```

Open http://localhost:8080. Keep the port-forward command running while using the
application. All services are internal to the namespace; the port forward binds
to localhost by default.

The Java package build runs in a Java 8 Maven container, independent of the host
JDK. Maven downloads are cached in the `train-ticket-maven-cache` Docker volume.
The local Dockerfiles use native images for Intel and Apple Silicon, replacing
the old Java and UI base images for this deployment. The avatar image uses
Python 3.11 compatible dependency versions; its dlib compilation is slow on the
first build. Original application Dockerfiles and production manifests remain
available for the existing deployment workflows.

The local UI proxy sends Java API requests through the gateway and routes avatar,
news, ticket-office, and voucher requests directly to their services. Those
auxiliary services do not register themselves with Nacos.

Docker Desktop kind nodes have a separate image store. The deployment script
automatically streams the locally built images into each `desktop` kind node.
The kubeadm provisioner uses Docker Desktop's shared image store. Every application
container uses `imagePullPolicy: Never`, so a missing local image produces a
visible error instead of silently running a published image.

## Start again later

Start the Docker Desktop application, then run from the repository root:

```bash
make desktop-cluster-start
make desktop-deploy
make desktop-open
```

Visit http://localhost:8080 and keep `desktop-open` running. `desktop-deploy`
imports existing local images and restores all deployments to one replica,
including deployments previously stopped by `desktop-stop`. It retains the
database. After changing source or pulling updates, use `make desktop-up` in
place of `make desktop-deploy` to rebuild first. If you removed the local images,
you also need `desktop-up`.

## Stop the application and cluster

Press Ctrl+C in the terminal running `desktop-open`, then stop the application:

```bash
make desktop-stop
kubectl --context docker-desktop -n train-ticket-local wait --for=delete pod --all --timeout=120s
```

This scales all 49 deployments (including MySQL, Nacos, and RabbitMQ) to zero.
It retains the MySQL volume, namespace, and local images. To also stop the
single-node kind cluster while keeping its container and data:

```bash
docker --context desktop-linux stop --timeout 60 desktop-control-plane
```

That container name applies to Docker Desktop's single-node kind setup. Check
`docker --context desktop-linux ps -a` if it is missing; kubeadm does not have
this kind node container. You can also quit Docker Desktop to release its VM
resources and reopen it later. **Do not reset/delete the cluster or remove its
volumes if you want to keep your database.**

## Rebuild and manage

```bash
make desktop-cluster-start  # Start existing single-node kind and wait for networking
make desktop-build          # Package Java and build all images
make desktop-deploy         # Import images, start infrastructure, deploy applications
make desktop-status
make desktop-stop          # Stop pods, retaining the MySQL volume
make desktop-deploy        # Start again using existing images
```

`desktop-up` combines the build and deploy steps. To reuse JARs you already built:

```bash
python3 hack/desktop-k8s.py build --skip-package
make desktop-deploy
```

An optional tag keeps a build separate from the default `local` images:

```bash
make desktop-build DesktopTag=my-change
make desktop-deploy DesktopTag=my-change
```

Deploy waits for MySQL, Nacos, and RabbitMQ before starting applications. It also
restarts application deployments when reusing a tag so that rebuilt images take
effect. After rollouts, it requests the seeded station list through the UI proxy,
gateway, station service, and MySQL. A failed or empty response prevents it from
reporting success; it retries for up to three minutes while data initializes.
To review the generated Kubernetes manifest without contacting a cluster:

```bash
make desktop-render > /tmp/train-ticket-local.json
```

## Data and diagnostics

`desktop-cluster-start` uses the existing `desktop-control-plane` container; it
does not create or reset a cluster. On Docker Desktop versions that report both
IPv4 and IPv6 node addresses while kind configures kubelet with only IPv4, the
node addresses can alternate and crash `kube-proxy`, breaking service routing.
The command aligns kubelet's `--node-ip` with that container's addresses, keeps
the original flags in `/var/lib/kubelet/kubeadm-flags.env.train-ticket-backup`
inside the node, and restarts kubelet and the proxy only when a correction is
needed. It refuses to modify an unrecognized node or kubelet configuration and
waits for the node, service proxy, and DNS. `desktop-check` also checks proxy and
DNS availability before a build.

One MySQL 8 instance stores a separate schema for each database-backed service.
The schemas are created during the first initialization of the 5 GiB volume.
Each Java service creates and seeds its tables through the existing application
initializers. A local JVM property selects Hibernate's MySQL 8 dialect so table
creation uses InnoDB and supports the server's default utf8mb4 character set.
Nacos runs standalone with embedded storage, and RabbitMQ runs as
a single instance. Their transient state is recreated when their pods restart.
The credentials in the generated manifest are fixed local development values.

```bash
kubectl --context docker-desktop -n train-ticket-local get pods,pvc
kubectl --context docker-desktop -n train-ticket-local get events --sort-by=.lastTimestamp
kubectl --context docker-desktop -n train-ticket-local logs deployment/ts-auth-service
```

If pods report `ErrImageNeverPull`, verify that Docker Desktop's selected cluster
is the one shown in `kubectl --context docker-desktop get nodes`, and rerun
`make desktop-deploy` to import the images. If PVCs stay Pending, check the default
storage class. If pods are Pending due to memory, increase Docker Desktop's VM
memory allocation. An API connection failure can mean Kubernetes is still starting.

If the `desktop-linux` context is missing or the Docker daemon is unavailable,
start Docker Desktop and check `docker context ls`. If the `docker-desktop`
Kubernetes context is missing, enable Kubernetes in Docker Desktop and wait for
setup to finish. The scripts explicitly use these contexts regardless of the
current context selected in your shell.

If port 8080 is already in use, stop the other listener or forward another port:

```bash
kubectl --context docker-desktop -n train-ticket-local port-forward service/ts-ui-dashboard 8081:8080
```

Then open http://localhost:8081. After a rollout timeout, inspect pods, events,
and the failing deployment's logs with the commands above. Once the cause is
resolved, rerun `make desktop-deploy`; a full rebuild is only needed if images
are missing or source changed.

This path configures infrastructure and builds the existing application. External
email delivery still depends on the application's SMTP configuration.

## Verification

The fresh-checkout startup was verified on macOS with Apple Silicon, 24 GiB
allocated to Docker Desktop, Docker Engine 29.10.1, and kind Kubernetes 1.37.0.
All 43 Maven projects and 46 application images built successfully. Additional
builds used an empty Maven cache and uncached dependency layers for avatar, news,
ticket-office, and voucher. A separate empty MySQL volume initialized without
manual SQL: all 49 deployments became ready, and the station and configuration
APIs returned seeded data through the UI proxy. Cluster restart and automatic
node-address correction were also exercised.

Run the offline deployment checks without starting Docker or Kubernetes:

```bash
python3 -m unittest discover -s deployment/docker-desktop -v
```
