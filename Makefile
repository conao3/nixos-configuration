SHELL := bash
.SHELLFLAGS := -o pipefail -c

all:

UNAME_S := $(shell uname -s)
NOM := nix run nixpkgs\#nix-output-monitor --

.PHONY: switch
switch:
ifeq ($(UNAME_S),Darwin)
	sudo -H nix run nix-darwin -- switch --flake . --show-trace |& $(NOM)
else
	nix flake archive >/dev/null
	@if [ -f "$(VUG_LOCK)" ] && command -v "$(VUG)" >/dev/null 2>&1 && "$(VUG)" switch --help 2>&1 | grep -q -- '--os-candidate'; then \
		nix build --no-link ".#nixosConfigurations.$(VUG_HOST).config.system.build.toplevel" --log-format internal-json -v 2>&1 | $(NOM) --json; \
		os_candidate=$$(nix build --no-link --print-out-paths ".#nixosConfigurations.$(VUG_HOST).config.system.build.toplevel"); \
		old_sys=$$(readlink -f /run/current-system); \
		$(VUG) switch --file vug.star --lock "$(VUG_LOCK)" --os-candidate "$$os_candidate" $(VUG_SWITCH_FLAGS); \
		if [ "$$(readlink -f /run/current-system)" != "$$old_sys" ]; then \
			systemctl --user daemon-reload || true; \
			systemctl --user restart timers.target || true; \
			pkill -f '^xfce4-appfinder( |$$)' || true; \
			pkill -USR1 -x sxhkd || true; \
			cat $(HOME)/.claude/settings-warnings.log 2>/dev/null || true; \
		fi; \
	else \
		sudo nixos-rebuild switch --flake . --log-format internal-json -v 2>&1 | $(NOM) --json; \
		systemctl --user daemon-reload || true; \
		systemctl --user restart timers.target || true; \
		pkill -f '^xfce4-appfinder( |$$)' || true; \
		pkill -USR1 -x sxhkd || true; \
		cat $(HOME)/.claude/settings-warnings.log 2>/dev/null || true; \
	fi
endif

.PHONY: switch-dry-run
switch-dry-run:
ifeq ($(UNAME_S),Darwin)
	sudo -H nix run nix-darwin -- switch --flake . --dry-run --show-trace |& $(NOM)
else
	sudo nixos-rebuild switch --flake . --dry-run --log-format internal-json -v 2>&1 | $(NOM) --json
endif

.PHONY: lint
lint:
	nix eval .#nixosConfigurations.conao-nixos-agent.config.system.build.toplevel.drvPath 2>&1 >/dev/null | grep "evaluation warning:" && exit 1 || true

.PHONY: lint-all
lint-all:
	nix eval .#nixosConfigurations.conao-nixos-helios.config.system.build.toplevel.drvPath 2>&1 >/dev/null | grep "evaluation warning:" && exit 1 || true
	nix eval .#nixosConfigurations.conao-nixos-eos.config.system.build.toplevel.drvPath 2>&1 >/dev/null | grep "evaluation warning:" && exit 1 || true
	nix eval .#nixosConfigurations.conao-nixos-agent.config.system.build.toplevel.drvPath 2>&1 >/dev/null | grep "evaluation warning:" && exit 1 || true
	nix eval .#nixosConfigurations.conao-nixos-minimal.config.system.build.toplevel.drvPath 2>&1 >/dev/null | grep "evaluation warning:" && exit 1 || true
	nix eval .#darwinConfigurations.[REDACTED-HOST] 2>&1 >/dev/null | grep "evaluation warning:" && exit 1 || true

.PHONY: update
update:
	nix flake update --log-format internal-json -v 2>&1 | $(NOM) --json
	$(MAKE) check-t3code

.PHONY: check-t3code
check-t3code:
	nix build --impure --no-link --expr 'let f = builtins.getFlake (toString ./.); system = "x86_64-linux"; in (import ./pkgs/t3code.nix { inputs = f.inputs; inherit system; pkgs = f.inputs.nixpkgs.legacyPackages.$${system}; }).t3code-desktop' --log-format internal-json -v 2>&1 | $(NOM) --json

MEMORY ?= 4096
CORES ?= 2
DISK_SIZE ?= 100G

.PHONY: edit-secrets
edit-secrets:
	[REDACTED-SECRET-TOOL] [REDACTED-SECRETS]/secrets.yaml

.PHONY: vm-agent
vm-agent:
	nix build -L .#nixosConfigurations.conao-nixos-agent.config.system.build.vm --log-format internal-json -v 2>&1 | $(NOM) --json
	@if [ -e conao-nixos-agent.qcow2 ]; then \
		QEMU_IMG=$$(nix build --no-link --print-out-paths nixpkgs#qemu-utils)/bin/qemu-img; \
		CUR=$$($$QEMU_IMG info --output=json conao-nixos-agent.qcow2 | nix run nixpkgs#jq -- -r '."virtual-size"'); \
		WANT=$$(numfmt --from=iec $(DISK_SIZE)); \
		if [ -n "$$CUR" ] && [ "$$CUR" -lt "$$WANT" ]; then $$QEMU_IMG resize conao-nixos-agent.qcow2 $(DISK_SIZE); fi; \
	fi
	rm -f /tmp/virtiofsd-dev-repos.sock
	nix run nixpkgs#virtiofsd -- --socket-path=/tmp/virtiofsd-dev-repos.sock --shared-dir=$(HOME)/ghq --sandbox none & \
	VIRTIOFSD_PID=$$!; \
	while [ ! -S /tmp/virtiofsd-dev-repos.sock ]; do sleep 0.1; done; \
	QEMU_OPTS="-m $(MEMORY) -smp $(CORES) -object memory-backend-memfd,id=mem,share=on,size=$(MEMORY)M -machine memory-backend=mem" ./result/bin/run-conao-nixos-agent-vm; \
	kill $$VIRTIOFSD_PID 2>/dev/null || true

.PHONY: vm-minimal
vm-minimal:
	nix build -L .#nixosConfigurations.conao-nixos-minimal.config.system.build.vm --out-link result-minimal --log-format internal-json -v 2>&1 | $(NOM) --json
	./result-minimal/bin/run-conao-nixos-minimal-vm

.PHONY: vm-agent-switch
vm-agent-switch:
	NIX_SSHOPTS="-p 2222" nixos-rebuild switch --flake .#conao-nixos-agent --target-host conao@localhost --sudo --log-format internal-json -v 2>&1 | $(NOM) --json

.PHONY: vm-agent-fix-openclaw
vm-agent-fix-openclaw:
	cat prompts/fix-openclaw.md | claude --dangerously-skip-permissions

VUG ?= vug
VUG_HOST ?= $(shell hostname -s)
VUG_USER ?= $(shell id -un)
VUG_LOCK := vug/locks/$(VUG_HOST).lock
VUG_CONFIG_DIR ?= $(or $(XDG_CONFIG_HOME),$(HOME)/.config)/vug
VUG_REGISTRY ?= ../vug-packages

.PHONY: vug-plan vug-switch vug-lock
vug-plan:
	$(VUG) plan --file vug.star --lock "$(VUG_LOCK)"

vug-switch:
	$(VUG) switch --file vug.star --lock "$(VUG_LOCK)"

vug-lock:
	@mkdir -p vug/locks
	@vug_out=$$(nix build --option cores 3 --max-jobs 1 --no-link --print-out-paths --impure \
		--expr '(builtins.getFlake ("git+file://" + toString ./.)).inputs.vug.packages.x86_64-linux.default') && \
	NIX_CONFIG="$$NIX_CONFIG"$$'\ncores = 3\nmax-jobs = 1' \
	"$$vug_out/bin/vug" record lock --file vug.star --lock "$(VUG_LOCK)" \
		--host "$(VUG_HOST)" --user "$(VUG_USER)" \
		--signing-key "$(VUG_CONFIG_DIR)/lock.key" --trust "$(VUG_CONFIG_DIR)/trust.toml" \
		--runtime "vug=$$vug_out:bin/vug" --registry "vug-packages=$(VUG_REGISTRY)" --allow-local-build
