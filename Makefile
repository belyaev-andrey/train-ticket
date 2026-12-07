# Codewisdom Train-Ticket system

Repo=codewisdom
Tag=latest
Namespace="default"
DeployArgs=""
DesktopTag=local


# build image
.PHONY: build
build: clean-image package build-image

.PHONY: package
package:
	@mvn clean package -Dmaven.test.skip=true

.PHONY: build-image
build-image:
	@hack/build-image.sh $(Repo) $(Tag)

# push image
.PHONY: push-image
push-image:
	@hack/push-image.sh $(Repo)

.PHONY: publish-image
publish-image:
	@script/publish-docker-images.sh $(Repo) $(Tag)

# deploy
# DeployArgs ""                    : deploy train-ticket with all-in-one mysql cluster
# DeployArgs "--independent-db"    : deploy train-ticket with mysql cluster each service
# DeployArgs "--with-monitoring"   : deploy train-ticket with prometheus
# DeployArgs "--with-tracing"      : deploy train-ticket with skywalking
# DeployArgs "--all"               : deploy train-ticket with mysql cluster each service
.PHONY: deploy
deploy:
	@hack/deploy/deploy.sh $(Namespace) "$(DeployArgs)"

# deploy
.PHONY: reset-deploy
reset-deploy:
	@hack/deploy/reset.sh $(Namespace)

.PHONY: clean
clean:
	@mvn clean
	@hack/clean-image.sh $(Repo)

# clean image
.PHONY: clean-image
clean-image:
	@hack/clean-image.sh $(Repo)

# Native local images and an isolated Docker Desktop Kubernetes deployment.
.PHONY: desktop-cluster-start desktop-check desktop-render desktop-build desktop-deploy desktop-up desktop-status desktop-open desktop-stop
desktop-cluster-start:
	@python3 hack/desktop-k8s.py cluster-start

desktop-check:
	@python3 hack/desktop-k8s.py check

desktop-render:
	@python3 hack/desktop-k8s.py render --tag "$(DesktopTag)"

desktop-build:
	@python3 hack/desktop-k8s.py build --tag "$(DesktopTag)"

desktop-deploy:
	@python3 hack/desktop-k8s.py deploy --tag "$(DesktopTag)"

desktop-up:
	@python3 hack/desktop-k8s.py up --tag "$(DesktopTag)"

desktop-status:
	@python3 hack/desktop-k8s.py status

desktop-open:
	@python3 hack/desktop-k8s.py open

desktop-stop:
	@python3 hack/desktop-k8s.py stop
